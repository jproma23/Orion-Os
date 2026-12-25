"""A autocura rodando: o vigia, o inventario, o medico e a observacao.

Mora no Pi, dentro do Motion Core (e la que estao o codigo de verdade, o I2C,
o ESP32 e o LiDAR). Fala com as pessoas pelo barramento: `sistema.aviso`
{texto} vai ao Notebook, que fala com calma; `sistema.inventario` {texto} vai
para o contexto da conversa. Recebe de la os pedidos (`TOPICOS_PEDIDO`).

Revisao independente de 17/11 (as letras sao as dela):
- A4: consertar e melhorar rodam em TAREFA PROPRIA, fora do despacho do
  barramento - antes travavam o Motion Core inteiro por ate 12 min;
- A6: NADA aprova pela conversa (nem voz, nem chat, nem a IA, nem joinha).
  Bug PEQUENO ele aplica sozinho (regra do dono, 17/11); o resto espera
  `tools/autocura.py aprovar <id>` no Pi;
- A9: so aplica com o robo PARADO (navegacao em HOLD);
- A8: "saudavel" = nenhum traceback novo que passe pelos ARQUIVOS MEXIDOS;
- A10: a leitura do MPU6050 vai para o inventario, e nao para um topico vazio.

Nada aqui levanta para fora: autocura que derruba o robo seria a doenca.
"""

from __future__ import annotations

import asyncio
import glob
import importlib.util
import json
import logging
import time
from pathlib import Path

from orion.autocura import dispositivos as disp
from orion.autocura import inventario as inv
from orion.autocura import mapa
from orion.autocura.medico import (
    MAPA_NO_PEDIDO,
    PROMPT_MELHORIA,
    PROMPT_SISTEMA,
    Tentados,
    erros_no_log,
    extrair_diff,
    pedido,
    pedido_melhoria,
)
from orion.autocura.oficina import Oficina, Proposta, pequeno
from orion.kernel import tarefas

logger = logging.getLogger("orion.autocura.servico")

TOPICO_AVISO = "sistema.aviso"
TOPICO_INVENTARIO = "sistema.inventario"
#: O que a conversa pode PEDIR. Aplicar e descartar nao estao aqui de proposito
#: (A6): aprovar mudanca de codigo e so no Pi, por SSH.
TOPICOS_PEDIDO = (
    "sistema.inventario_pedido",
    "sistema.capacidades_pedido",
    "sistema.consertar_pedido",
    "sistema.melhorar_pedido",
)
INTERVALO_DISPOSITIVOS_S = 10.0
INTERVALO_INVENTARIO_S = 300.0
#: Depois de aplicar um conserto, quanto tempo bem ate confirmar.
ESPERA_SAUDE_S = 300.0
#: Quanto do fim do log o medico le (bytes).
FIM_DO_LOG = 2_000_000
#: Modo da navegacao em que pode reiniciar (A9).
MODOS_PARADOS = frozenset({"HOLD"})
#: ...e sem comando ao corpo ha pelo menos isto (revisao 18/11, B2). "Anda 20
#: cm" e "calibra a bussola" (25 s girando) vao do Notebook DIRETO ao corpo,
#: e a navegacao continua em HOLD: reiniciar ali tirava a trava do LiDAR com
#: as rodas girando.
CALMA_DO_CORPO_S = 60.0
#: Uma experiencia so vira pedido de melhoria se falhou ao menos isto.
FALHAS_PARA_MELHORAR = 5


def carregar_guarda(raiz: Path):
    """O `tools/guarda_autocura.py` como modulo, pelo CAMINHO (A2): o guarda
    e um arquivo so, sem import do robo, e a autocura usa o mesmo."""
    caminho = Path(raiz) / "tools" / "guarda_autocura.py"
    especificacao = importlib.util.spec_from_file_location("guarda_autocura", caminho)
    modulo = importlib.util.module_from_spec(especificacao)
    especificacao.loader.exec_module(modulo)
    return modulo


def _abrir_i2c_de_verdade(numero: int):
    from smbus2 import SMBus  # so no Pi; sem ele, nada de I2C (e sem erro)

    return SMBus(numero)


class ServicoAutocura:
    def __init__(
        self,
        event_bus,
        raiz: Path,
        servico_systemd: str,
        arquivo_log: Path,
        pedir_ia=None,
        lembrar=None,
        servicos_vigiados: tuple[str, ...] = (),
        abrir_i2c=_abrir_i2c_de_verdade,
        executar=inv.executar_de_verdade,
        oficina: Oficina | None = None,
        guarda=None,
        aplicar_pequenos_sozinho: bool = True,
        agora=time.monotonic,
    ) -> None:
        self._bus = event_bus
        self._raiz = Path(raiz)
        self._dados = self._raiz / "data" / "autocura"
        self._servico = servico_systemd
        self._log = Path(arquivo_log)
        #: (prompt_sistema, texto) -> resposta da IA (no Notebook)
        self._pedir_ia = pedir_ia
        #: () -> as experiencias que mais falham (MemoryAPI.lembrar)
        self._lembrar = lembrar
        self._servicos = servicos_vigiados
        self._abrir_i2c = abrir_i2c
        self._executar = executar
        self._guarda = guarda if guarda is not None else carregar_guarda(self._raiz)
        self._oficina = oficina or Oficina(
            self._raiz, self._dados, executar=executar, guarda=self._guarda
        )
        self._pequenos_sozinho = aplicar_pequenos_sozinho
        self._agora = agora
        self._vigia = disp.VigiaDispositivos(self._dados / "dispositivos.json")
        self._tentados = Tentados(self._dados / "tentados.json")
        self._inicio = agora()
        #: onde o log estava quando este processo nasceu: erro DEPOIS disto e
        #: erro do codigo novo
        self._log_no_inicio = self._tamanho_log()
        self._leitores: dict[str, asyncio.Task] = {}
        #: a ultima leitura de cada sensor ligado sozinho (vai ao inventario)
        self.leituras: dict[str, dict] = {}
        self._trabalhando = False
        self._modo_navegacao = "HOLD"
        self._ultimo_comando_corpo = float("-inf")
        self.ultimo_inventario = ""
        for topico in TOPICOS_PEDIDO:
            event_bus.subscribe(topico, self._ao_pedirem)
        event_bus.subscribe("navigation.mode_changed", self._ao_mudar_modo)

    # ------------------------------------------------------------ avisos

    async def avisar(self, texto: str) -> None:
        logger.info("autocura: %s", texto)
        await self._bus.publish(TOPICO_AVISO, {"texto": texto})

    async def _avisos_guardados(self) -> None:
        """O que o guarda deixou escrito enquanto o servico estava parado."""
        arquivo = self._dados / "avisos.jsonl"
        try:
            linhas = arquivo.read_text(encoding="utf-8").splitlines()
            arquivo.unlink()
        except OSError:
            return
        for linha in linhas[-5:]:
            try:
                await self.avisar(json.loads(linha)["texto"])
            except (ValueError, KeyError):
                continue

    async def _ao_mudar_modo(self, evento) -> None:
        self._modo_navegacao = str((evento.dados or {}).get("modo") or "")

    def corpo_comandado(self) -> None:
        """O Pi repassou um comando de movimento ao corpo (__main__.py)."""
        self._ultimo_comando_corpo = self._agora()

    @property
    def parado(self) -> bool:
        return (
            self._modo_navegacao in MODOS_PARADOS
            and self._agora() - self._ultimo_comando_corpo >= CALMA_DO_CORPO_S
        )

    # ------------------------------------------------------------ degrau 1

    def inventario(self) -> str:
        foto = inv.coletar(str(self._raiz), self._servicos, executar=self._executar)
        texto = inv.texto(foto, nomes_usb=disp.nome_usb)
        for chave, leitura in sorted(self.leituras.items()):
            texto += f"\n- {chave}: " + ", ".join(f"{k} {v}" for k, v in leitura.items())
        self.ultimo_inventario = texto
        return texto

    def capacidades(self, completo: bool = False) -> str:
        return mapa.texto_capacidades(mapa.capacidades(self._raiz), completo=completo)

    def _mapa_para_o_medico(self) -> str:
        return mapa.texto_modulos(mapa.modulos(self._raiz), limite=MAPA_NO_PEDIDO)

    # ------------------------------------------------------------ degrau 2

    def _identificar_tudo(self) -> list[disp.Identidade]:
        achados: list[disp.Identidade] = []
        for caminho in sorted(glob.glob("/dev/i2c-*")):
            numero = int(caminho.rsplit("-", 1)[1])
            try:
                barramento = self._abrir_i2c(numero)
            except Exception:  # noqa: BLE001 - sem smbus2 ou sem permissao
                logger.debug("autocura: i2c-%d nao abriu", numero, exc_info=True)
                continue
            try:
                for endereco in disp.varrer_i2c(barramento.read_byte):
                    achados.append(
                        disp.identificar_i2c(f"i2c-{numero}", endereco, barramento.read_byte_data)
                    )
            finally:
                try:
                    barramento.close()
                except Exception:  # noqa: BLE001
                    pass
        for aparelho in inv._usb(inv.ler_arquivo_de_verdade, glob.glob):
            if (identidade := disp.identificar_usb(aparelho)) is not None:
                achados.append(identidade)
        return achados

    async def vigiar_dispositivos(self) -> None:
        achados = await asyncio.to_thread(self._identificar_tudo)
        for novidade in self._vigia.comparar(achados):
            await self.avisar(novidade.frase())
            if novidade.tipo == "chegou":
                await self._ligar_se_souber(novidade.identidade, avisar=True)
        # o que ja estava plugado quando ele nasceu tambem e lido
        for identidade in achados:
            await self._ligar_se_souber(identidade, avisar=False)

    async def _ligar_se_souber(self, identidade: disp.Identidade, avisar: bool) -> None:
        """Liga SOZINHO so o que tem driver e e so leitura (ver dispositivos.py)."""
        if not disp.DRIVERS.get(identidade.driver) or identidade.chave in self._leitores:
            return
        if not identidade.certeza:
            return  # sem a identidade conferida, nao escreve nem no chip
        if identidade.driver == "mpu6050":
            tarefa = asyncio.create_task(self._ler_mpu6050(identidade, avisar))
            self._leitores[identidade.chave] = tarefa

    async def _ler_mpu6050(self, identidade: disp.Identidade, avisar: bool) -> None:
        numero = int(identidade.barramento.split("-")[1])
        endereco = int(identidade.endereco, 16)
        try:
            barramento = self._abrir_i2c(numero)
            leitor = disp.LeitorMPU6050(
                barramento.write_byte_data, barramento.read_i2c_block_data, endereco
            )
            await asyncio.to_thread(leitor.ligar)
            primeira = await asyncio.to_thread(leitor.ler)
            if avisar:
                z = primeira["aceleracao_g"][2]
                await self.avisar(
                    f"Já liguei o {identidade.nome}: estou lendo aceleração e giro "
                    f"(agora sinto {z:.1f} g para baixo, "
                    f"e {primeira['temperatura_c']:.0f} graus nele)."
                )
            while True:
                # vai para o INVENTARIO (A10): publicar a 1 Hz num topico que
                # ninguem assina seria o "publicar no vazio" de sempre
                self.leituras[identidade.nome] = await asyncio.to_thread(leitor.ler)
                await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - tirado do barramento, fio solto
            logger.warning("autocura: parei de ler o %s", identidade.nome, exc_info=True)
        finally:
            self._leitores.pop(identidade.chave, None)
            self.leituras.pop(identidade.nome, None)

    # ------------------------------------------------------------ degrau 3

    def _tamanho_log(self) -> int:
        try:
            return self._log.stat().st_size
        except OSError:
            return 0

    def _ler_log(self, desde: int | None = None) -> str:
        try:
            with self._log.open("rb") as arquivo:
                tamanho = arquivo.seek(0, 2)
                inicio = max(desde if desde is not None else 0, tamanho - FIM_DO_LOG)
                arquivo.seek(inicio)
                return arquivo.read().decode("utf-8", errors="replace")
        except OSError:
            return ""

    def saudavel(self, arquivos: list[str]) -> bool:
        """Desde a partida, nenhum traceback que passe pelos arquivos mexidos (A8).

        Antes qualquer traceback contava - inclusive uma queda do LiDAR - e um
        conserto bom era desfeito por um erro que nao tinha nada a ver com ele.
        """
        mexidos = set(arquivos)
        for erro in erros_no_log(self._ler_log(self._log_no_inicio), self._raiz):
            if any(arquivo in mexidos for arquivo, _ in erro.quadros):
                return False
        return True

    async def observar(self) -> None:
        """Conserto aplicado em observacao: confirma bem, ou volta."""
        pendente = self._guarda.em_observacao(self._dados)
        if pendente is None or self._agora() - self._inicio < ESPERA_SAUDE_S:
            return
        if self.saudavel(list(pendente.get("arquivos") or [])):
            self._guarda.confirmar(self._dados)
        else:
            self._guarda.reverter(self._raiz, self._dados, "apareceu erro no código que mexi")
            self._executar(["systemctl", "--user", "--no-block", "restart", self._servico], 10.0)
        await self._avisos_guardados()

    async def _preparar_e_contar(self, proposta: Proposta, assunto: str) -> str:
        proposta = await asyncio.to_thread(self._oficina.preparar, proposta)
        if proposta.estado != "pronta":
            return f"Tentei {assunto}, mas {proposta.resultado}. Não vou aplicar."
        if self._pequenos_sozinho and pequeno(proposta):
            self._oficina.aprovar(proposta.id, "autocura (bug pequeno)")
            return (
                f"Achei e consertei {assunto}: um bug pequeno, e os testes passaram. "
                "Aplico sozinho na próxima vez que estiver parado."
            )
        return (
            f"Preparei {'uma melhoria' if proposta.tipo == 'melhoria' else 'um conserto'} "
            f"para {assunto} ({proposta.resultado}). Ele espera o meu criador aprovar no "
            f"Pi: proposta {proposta.id}."
        )

    async def consertar(self) -> str:
        """Le os erros, escolhe um novo, pede o conserto, testa. Devolve o que dizer."""
        if self._pedir_ia is None:
            return "Não tenho como pedir um conserto a IA daqui."
        texto_log = await asyncio.to_thread(self._ler_log)
        novos = [
            e for e in erros_no_log(texto_log, self._raiz) if not self._tentados.ja(e.assinatura)
        ]
        if not novos:
            return "Olhei o meu log e não achei erro novo no meu código para consertar."
        erro = novos[-1]
        self._tentados.marcar(erro.assinatura)
        texto = await asyncio.to_thread(pedido, erro, self._raiz, self._mapa_para_o_medico())
        diff = extrair_diff(await self._pedir_ia(PROMPT_SISTEMA, texto) or "")
        if diff is None:
            return f"Achei o erro {erro.final[:80]}, mas não achei um conserto seguro."
        proposta = Proposta(id=time.strftime("%Y%m%d-%H%M%S"), motivo=erro.final[:120], diff=diff)
        return await self._preparar_e_contar(proposta, f"o erro {erro.final[:80]}")

    async def melhorar(self) -> str:
        """ "Se melhorar" (dono, 17/11): a experiencia que mais falha vira proposta."""
        if self._pedir_ia is None or self._lembrar is None:
            return "Não tenho como pedir uma melhoria daqui."
        experiencias = [
            e
            for e in (await self._lembrar() or [])
            if int(e.get("falhas") or 0) >= FALHAS_PARA_MELHORAR
            and not self._tentados.ja(f"melhoria:{e.get('situacao')}")
        ]
        if not experiencias:
            return "Não achei nada que eu erre vezes o bastante para valer uma melhoria."
        experiencia = experiencias[0]
        situacao = str(experiencia.get("situacao") or "?")
        self._tentados.marcar(f"melhoria:{situacao}")
        arquivos = await asyncio.to_thread(mapa.onde_aparece, self._raiz, situacao.split(" (")[0])
        if not arquivos:
            return f"'{situacao}' falha muito, mas não achei o código que decide isso."
        texto = await asyncio.to_thread(
            pedido_melhoria, experiencia, arquivos, self._raiz, self._mapa_para_o_medico()
        )
        diff = extrair_diff(await self._pedir_ia(PROMPT_MELHORIA, texto) or "")
        if diff is None:
            return f"Pensei numa melhoria para '{situacao}', mas nenhuma segura."
        proposta = Proposta(
            id=time.strftime("%Y%m%d-%H%M%S"),
            motivo=f"melhorar '{situacao}' ({experiencia.get('falhas')} falhas)",
            diff=diff,
            tipo="melhoria",
        )
        return await self._preparar_e_contar(proposta, f"'{situacao}'")

    async def aplicar_aprovadas(self) -> None:
        """A proposta APROVADA entra quando o robo estiver parado (A9)."""
        if not self.parado or self._guarda.em_observacao(self._dados) is not None:
            return
        for proposta in self._oficina.todas():
            if proposta.estado == "aprovada":
                fala = await asyncio.to_thread(self._oficina.aplicar, proposta, self._servico)
                await self.avisar(fala)
                return  # uma por vez; o restart vem em seguida

    # ------------------------------------------------------------ pedidos

    async def _trabalho(self, acao) -> None:
        """Consertar/melhorar numa tarefa propria (A4), um de cada vez."""
        if self._trabalhando:
            await self.avisar("Já estou trabalhando em mim mesmo.")
            return
        self._trabalhando = True
        try:
            await self.avisar(await acao())
        except Exception:  # noqa: BLE001
            logger.exception("autocura: o trabalho falhou no meio")
            await self.avisar("Tive um problema trabalhando em mim mesmo. Esta no meu log.")
        finally:
            self._trabalhando = False

    async def _ao_pedirem(self, evento) -> None:
        topico = evento.topico
        try:
            if topico == "sistema.inventario_pedido":
                texto = await asyncio.to_thread(self.inventario)
                await self._bus.publish(TOPICO_INVENTARIO, {"texto": texto, "pedido": True})
            elif topico == "sistema.capacidades_pedido":
                texto = await asyncio.to_thread(self.capacidades)
                await self.avisar(texto)
            elif topico == "sistema.consertar_pedido":
                tarefas.disparar(self._trabalho(self.consertar), "autocura_consertar")
            elif topico == "sistema.melhorar_pedido":
                tarefas.disparar(self._trabalho(self.melhorar), "autocura_melhorar")
        except Exception:  # noqa: BLE001
            logger.exception("autocura: falhou ao atender %s", topico)

    async def vigiar(self) -> None:
        await self._avisos_guardados()
        ultimo_inventario = float("-inf")
        while True:
            try:
                await self.vigiar_dispositivos()
                await self.observar()
                await self.aplicar_aprovadas()
                if self._agora() - ultimo_inventario >= INTERVALO_INVENTARIO_S:
                    ultimo_inventario = self._agora()
                    texto = await asyncio.to_thread(self.inventario)
                    await self._bus.publish(TOPICO_INVENTARIO, {"texto": texto})
            except Exception:  # noqa: BLE001
                logger.warning("autocura: volta do vigia falhou", exc_info=True)
            await asyncio.sleep(INTERVALO_DISPOSITIVOS_S)
