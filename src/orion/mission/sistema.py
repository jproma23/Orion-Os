"""O lado do Notebook da autocura (2026-11-17): falar e pedir.

A autocura mora no Pi (`orion/autocura/servico.py`); aqui ficam as pontas que
so o Notebook tem:

- `PonteConserto`: o Pi pede um conserto (`autocura.escrever_conserto`) e a IA
  daqui o escreve - com prompt de TRABALHO, sem a persona e sem o limite de
  100 tokens da conversa (`AiManager.completar`).
- `ControleSistema`: fala os avisos do Pi (`sistema.aviso`) e atende as acoes
  faladas de entrega "sistema": inventario, o que ele sabe fazer, tentar se
  consertar e tentar se melhorar.

APROVAR MUDANCA DE CODIGO NAO PASSA POR AQUI (revisao 17/11, A6). A versao
anterior aceitava "pode aplicar o conserto" com o criador VISTO pela camera no
ultimo minuto - e quem falava podia ser o Kamal, o chat da webui (sem senha),
a propria IA ou um joinha. Bug pequeno ele aplica sozinho; o resto e
`tools/autocura.py aprovar <id>`, no Pi, por SSH.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable

from orion.communication.protocol import Mensagem
from orion.kernel import tarefas
from orion.kernel.event_bus import EventBus, Evento

logger = logging.getLogger("orion.mission.sistema")

COMANDO_CONSERTO = "autocura.escrever_conserto"

#: O Pi manda o inventario a cada 5 min (autocura/servico.py). Mais velho que
#: isto, a medicao vai ao prompt marcada como antiga: temperatura e o que esta
#: plugado mudam, e um numero velho dito como de agora e invencao com data.
INVENTARIO_ANTIGO_S = 15 * 60

#: Sem nenhuma medicao, a conversa recebe ISTO - e nao silencio. Campo
#: ausente convida o modelo a chutar (grounding.py, medido em 19/07).
SEM_AUTOPERCEPCAO = (
    "O QUE EU MEDI DE MIM: ainda não recebi a medição dos meus sistemas. "
    "Temperatura, memória, versão do código e o que esta plugado em mim: "
    "eu NÃO sei agora - se perguntarem, diga isso."
)

#: acao falada -> (topico pedido ao Pi, o que ele diz na hora)
PEDIDOS = {
    "inventario": ("sistema.inventario_pedido", "Vou olhar meus sistemas por dentro."),
    "capacidades": ("sistema.capacidades_pedido", "Vou olhar tudo o que eu sei fazer."),
    "consertar": (
        "sistema.consertar_pedido",
        "Vou ler os meus erros e tentar me consertar. Te conto o que achar.",
    ),
    "melhorar": (
        "sistema.melhorar_pedido",
        "Vou ver no que eu mais erro e pensar numa melhoria. Te conto o que achar.",
    ),
}


class PonteConserto:
    """Atende o pedido de conserto do Pi com a IA daqui."""

    def __init__(self, completar: Callable[[str, str], Awaitable[str]], servico) -> None:
        self._completar = completar
        self._servico = servico

    def registrar(self, event_bus: EventBus) -> None:
        event_bus.subscribe("comm.mensagem.command", self._ao_receber_comando)

    async def _ao_receber_comando(self, evento: Evento) -> None:
        if evento.dados.get("payload", {}).get("comando", "") != COMANDO_CONSERTO:
            return
        mensagem = Mensagem.from_dict(evento.dados)
        # fora do despacho do bus (A1): a IA leva segundos
        tarefas.disparar(self._responder(mensagem), "ponte_conserto")

    async def _responder(self, mensagem: Mensagem) -> None:
        dados = mensagem.payload or {}
        try:
            texto = await self._completar(
                str(dados.get("prompt_sistema") or ""), str(dados.get("texto") or "")
            )
            await self._servico.responder(mensagem, {"ok": True, "texto": texto})
        except Exception:
            logger.exception("autocura: a IA nao escreveu o conserto")
            await self._servico.responder(mensagem, {"ok": False, "texto": ""})


def _resumo_falado(texto: str, linhas: int = 4) -> str:
    """O inventario e longo para falar: o titulo sai, as primeiras linhas ficam."""
    corpo = [linha.lstrip("- ").strip() for linha in texto.splitlines()[1:] if linha.strip()]
    return ". ".join(corpo[:linhas]) + "." if corpo else "Ainda não tenho o meu inventario."


class ControleSistema:
    def __init__(
        self,
        event_bus: EventBus,
        pedir_ao_pi: Callable[[str, dict], Awaitable[None]],
        falar: Callable[[str], Awaitable[None]],
        horario_silencio: tuple[int, int] | None = (22, 7),
        relogio: Callable[[], time.struct_time] = time.localtime,
        agora: Callable[[], float] = time.monotonic,
    ) -> None:
        self._pedir_ao_pi = pedir_ao_pi
        self._agora = agora
        self._inventario_em = float("-inf")
        self._falar = falar
        self._silencio = horario_silencio
        self._relogio = relogio
        self.ultimo_inventario = ""
        event_bus.subscribe("sistema.aviso", self._ao_aviso)
        event_bus.subscribe("sistema.inventario", self._ao_inventario)

    def _de_madrugada(self) -> bool:
        if not self._silencio:
            return False
        inicio, fim = self._silencio
        hora = self._relogio().tm_hour
        return inicio <= hora or hora < fim if inicio > fim else inicio <= hora < fim

    async def _ao_aviso(self, evento: Evento) -> None:
        texto = str((evento.dados or {}).get("texto") or "").strip()
        if not texto:
            return
        if self._de_madrugada():
            # a casa dorme: fica no log, e a proposta nao se perde
            logger.info("aviso do sistema (madrugada, nao falado): %s", texto)
            return
        await self._falar(texto)

    async def _ao_inventario(self, evento: Evento) -> None:
        dados = evento.dados or {}
        self.ultimo_inventario = str(dados.get("texto") or "")
        self._inventario_em = self._agora()
        if dados.get("pedido") and self.ultimo_inventario:
            await self._falar(_resumo_falado(self.ultimo_inventario))

    def autopercepcao(self) -> str:
        """O que ele MEDIU de si, para o prompt da conversa (consciencia, nivel 1).

        Ate 19/11 o inventario chegava aqui a cada 5 min e so era usado quando
        pediam "ver os meus sistemas": no resto da conversa, o que o robo
        "sabia" de si era a lista fixa do prompt. Agora vai junto, com a idade
        da medicao - e, sem medicao, com o "nao sei" escrito.
        """
        corpo = self.ultimo_inventario.splitlines()[1:]
        if not any(linha.strip() for linha in corpo):
            return SEM_AUTOPERCEPCAO
        idade_min = int((self._agora() - self._inventario_em) // 60)
        cabeca = f"O QUE EU MEDI DE MIM (no Raspberry, ha {idade_min} min"
        if idade_min * 60 >= INVENTARIO_ANTIGO_S:
            cabeca += " - medição ANTIGA, pode ter mudado; diga que e de antes"
        cabeca += "; o que não esta aqui eu não medi):"
        return "\n".join([cabeca, *(linha for linha in corpo if linha.strip())])

    async def executar(self, acao: str) -> str:
        """As acoes faladas de entrega "sistema". Devolve o que ele FALA agora."""
        if acao not in PEDIDOS:
            raise ValueError(f"ação de sistema desconhecida: {acao!r}")
        topico, fala = PEDIDOS[acao]
        await self._pedir_ao_pi(topico, {})
        return fala
