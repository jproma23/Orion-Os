"""A autocura rodando: o vigia, o inventario, o medico e a observacao.

Mora no Pi, dentro do Motion Core (e la que estao o codigo de verdade, o I2C,
o ESP32 e o LiDAR). Fala com as pessoas pelo barramento: `sistema.aviso`
{texto} vai ao Notebook, que fala com calma; `sistema.inventario` {texto} vai
para o contexto da conversa. Recebe de la os pedidos (`TOPICOS_PEDIDO`).

Nada aqui levanta para fora: autocura que derruba o robo seria a doenca.
"""

from __future__ import annotations

import asyncio
import glob
import json
import logging
import time
from pathlib import Path

from orion.autocura import dispositivos as disp
from orion.autocura import guarda
from orion.autocura import inventario as inv
from orion.autocura.medico import PROMPT_SISTEMA, Tentados, erros_no_log, extrair_diff, pedido
from orion.autocura.oficina import Oficina, Proposta

logger = logging.getLogger("orion.autocura.servico")

TOPICO_AVISO = "sistema.aviso"
TOPICO_INVENTARIO = "sistema.inventario"
TOPICOS_PEDIDO = (
    "sistema.inventario_pedido",
    "sistema.consertar_pedido",
    "sistema.aplicar_conserto",
    "sistema.descartar_conserto",
)
INTERVALO_DISPOSITIVOS_S = 10.0
INTERVALO_INVENTARIO_S = 300.0
#: Depois de aplicar um conserto, quanto tempo bem ate confirmar.
ESPERA_SAUDE_S = 300.0
#: Quanto do fim do log o medico le (bytes).
FIM_DO_LOG = 2_000_000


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
        servicos_vigiados: tuple[str, ...] = (),
        abrir_i2c=_abrir_i2c_de_verdade,
        executar=inv.executar_de_verdade,
        oficina: Oficina | None = None,
        agora=time.monotonic,
    ) -> None:
        self._bus = event_bus
        self._raiz = Path(raiz)
        self._dados = self._raiz / "data" / "autocura"
        self._servico = servico_systemd
        self._log = Path(arquivo_log)
        self._pedir_ia = pedir_ia
        self._servicos = servicos_vigiados
        self._abrir_i2c = abrir_i2c
        self._executar = executar
        self._oficina = oficina or Oficina(self._raiz, self._dados, executar=executar)
        self._agora = agora
        self._vigia = disp.VigiaDispositivos(self._dados / "dispositivos.json")
        self._tentados = Tentados(self._dados / "tentados.json")
        self._inicio = agora()
        #: onde o log estava quando este processo nasceu: erro DEPOIS disto e
        #: erro do codigo novo
        self._log_no_inicio = self._tamanho_log()
        self._leitores: dict[str, asyncio.Task] = {}
        self._consertando = False
        self.ultimo_inventario = ""
        for topico in TOPICOS_PEDIDO:
            event_bus.subscribe(topico, self._ao_pedirem)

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

    # ------------------------------------------------------------ degrau 1

    def inventario(self) -> str:
        foto = inv.coletar(str(self._raiz), self._servicos, executar=self._executar)
        self.ultimo_inventario = inv.texto(foto, nomes_usb=disp.nome_usb)
        return self.ultimo_inventario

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
                    f"Ja liguei o {identidade.nome}: estou lendo aceleracao e giro "
                    f"(agora sinto {z:.1f} g para baixo, "
                    f"e {primeira['temperatura_c']:.0f} graus nele)."
                )
            while True:
                await self._bus.publish(
                    "sensor.imu",
                    {
                        "modulo": identidade.nome,
                        "endereco": identidade.endereco,
                        **await asyncio.to_thread(leitor.ler),
                    },
                )
                await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - tirado do barramento, fio solto
            logger.warning("autocura: parei de ler o %s", identidade.nome, exc_info=True)
        finally:
            self._leitores.pop(identidade.chave, None)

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

    def saudavel(self) -> bool:
        """Desde que este processo nasceu, nenhum traceback novo no log."""
        return "Traceback (most recent call last)" not in self._ler_log(self._log_no_inicio)

    async def observar(self) -> None:
        """Conserto aplicado em observacao: confirma bem, ou volta."""
        if guarda.em_observacao(self._dados) is None:
            return
        if self._agora() - self._inicio < ESPERA_SAUDE_S:
            return
        if self.saudavel():
            guarda.confirmar(self._dados)
        else:
            guarda.reverter(self._raiz, self._dados, "apareceu erro novo no meu log")
            self._executar(["systemctl", "--user", "--no-block", "restart", self._servico], 10.0)
        await self._avisos_guardados()

    async def consertar(self) -> str:
        """Le os erros, escolhe um novo, pede o conserto, testa. Devolve o que dizer."""
        if self._consertando:
            return "Ja estou trabalhando num conserto."
        if self._pedir_ia is None:
            return "Nao tenho como pedir um conserto a IA daqui."
        self._consertando = True
        try:
            texto_log = await asyncio.to_thread(self._ler_log)
            novos = [
                e
                for e in erros_no_log(texto_log, self._raiz)
                if not self._tentados.ja(e.assinatura)
            ]
            if not novos:
                return "Olhei o meu log e nao achei erro novo no meu codigo para consertar."
            erro = novos[-1]
            self._tentados.marcar(erro.assinatura)
            resposta = await self._pedir_ia(
                PROMPT_SISTEMA, await asyncio.to_thread(pedido, erro, self._raiz)
            )
            diff = extrair_diff(resposta or "")
            if diff is None:
                return f"Achei o erro {erro.final[:80]}, mas nao achei um conserto seguro."
            proposta = Proposta(
                id=time.strftime("%Y%m%d-%H%M%S"), motivo=erro.final[:120], diff=diff
            )
            proposta = await asyncio.to_thread(self._oficina.preparar, proposta)
            if proposta.estado == "pronta":
                return (
                    f"Achei o erro {erro.final[:80]} e escrevi um conserto: os testes passaram "
                    f"({proposta.resultado}). Posso aplicar? So aplico com a sua ordem."
                )
            return f"Tentei consertar {erro.final[:80]}, mas {proposta.resultado}. Nao vou aplicar."
        except Exception:  # noqa: BLE001
            logger.exception("autocura: o conserto falhou no meio")
            return "Tive um problema tentando me consertar. Esta no meu log."
        finally:
            self._consertando = False

    def aplicar(self) -> str:
        proposta = self._oficina.pronta_mais_recente()
        if proposta is None:
            return "Nao tenho nenhum conserto pronto para aplicar."
        return self._oficina.aplicar(proposta, self._servico)

    def descartar(self) -> str:
        proposta = self._oficina.pronta_mais_recente()
        if proposta is None:
            return "Nao tenho nenhum conserto pronto."
        self._oficina.descartar(proposta)
        return "Joguei fora o conserto."

    # ------------------------------------------------------------ pedidos

    async def _ao_pedirem(self, evento) -> None:
        try:
            if evento.topico == "sistema.inventario_pedido":
                texto = await asyncio.to_thread(self.inventario)
                await self._bus.publish(TOPICO_INVENTARIO, {"texto": texto, "pedido": True})
            elif evento.topico == "sistema.consertar_pedido":
                await self.avisar(await self.consertar())
            elif evento.topico == "sistema.aplicar_conserto":
                # A APROVACAO e conferida no Notebook (o dono visto pela
                # camera); aqui so chega pedido aprovado - ver aprovado_por.
                if not (evento.dados or {}).get("aprovado_por"):
                    await self.avisar("So aplico um conserto com a aprovacao do meu criador.")
                    return
                await self.avisar(await asyncio.to_thread(self.aplicar))
            elif evento.topico == "sistema.descartar_conserto":
                await self.avisar(await asyncio.to_thread(self.descartar))
        except Exception:  # noqa: BLE001
            logger.exception("autocura: falhou ao atender %s", evento.topico)

    async def vigiar(self) -> None:
        await self._avisos_guardados()
        ultimo_inventario = float("-inf")
        while True:
            try:
                await self.vigiar_dispositivos()
                await self.observar()
                if self._agora() - ultimo_inventario >= INTERVALO_INVENTARIO_S:
                    ultimo_inventario = self._agora()
                    texto = await asyncio.to_thread(self.inventario)
                    await self._bus.publish(TOPICO_INVENTARIO, {"texto": texto})
            except Exception:  # noqa: BLE001
                logger.warning("autocura: volta do vigia falhou", exc_info=True)
            await asyncio.sleep(INTERVALO_DISPOSITIVOS_S)
