"""O lado do Notebook da autocura (2026-11-17): falar, pedir e aprovar.

A autocura mora no Pi (`orion/autocura/servico.py`); aqui ficam as pontas que
so o Notebook tem:

- `PonteConserto`: o Pi pede um conserto (`autocura.escrever_conserto`) e a IA
  daqui o escreve - com prompt de TRABALHO, sem a persona e sem o limite de
  100 tokens da conversa (`AiManager.completar`).
- `ControleSistema`: fala os avisos do Pi (`sistema.aviso`) e atende as acoes
  faladas de entrega "sistema": ver o inventario, tentar se consertar, aplicar
  ou descartar o conserto.

A APROVACAO e conferida aqui, porque e aqui que esta a camera: "pode aplicar o
conserto" so vale com o CRIADOR (familia, relacao "criador") visto pela camera
no ultimo minuto. A voz sozinha nao basta - o Kamal tambem fala.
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
#: O criador visto ha menos que isto pode aprovar um conserto.
APROVACAO_VALE_S = 60.0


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
    return ". ".join(corpo[:linhas]) + "." if corpo else "Ainda nao tenho o meu inventario."


class ControleSistema:
    def __init__(
        self,
        event_bus: EventBus,
        pedir_ao_pi: Callable[[str, dict], Awaitable[None]],
        falar: Callable[[str], Awaitable[None]],
        familia: list[dict] | None = None,
        horario_silencio: tuple[int, int] | None = (22, 7),
        agora: Callable[[], float] = time.monotonic,
        relogio: Callable[[], time.struct_time] = time.localtime,
    ) -> None:
        self._pedir_ao_pi = pedir_ao_pi
        self._falar = falar
        self._criadores = {
            str(p.get("nome")) for p in familia or [] if p.get("relacao") == "criador"
        }
        self._silencio = horario_silencio
        self._agora = agora
        self._relogio = relogio
        self._visto: dict[str, float] = {}
        self.ultimo_inventario = ""
        event_bus.subscribe("sistema.aviso", self._ao_aviso)
        event_bus.subscribe("sistema.inventario", self._ao_inventario)
        event_bus.subscribe("vision.person_recognized", self._ao_ver)

    def _de_madrugada(self) -> bool:
        if not self._silencio:
            return False
        inicio, fim = self._silencio
        hora = self._relogio().tm_hour
        return inicio <= hora or hora < fim if inicio > fim else inicio <= hora < fim

    async def _ao_ver(self, evento: Evento) -> None:
        if nome := str((evento.dados or {}).get("nome") or "").strip():
            self._visto[nome] = self._agora()

    async def _ao_aviso(self, evento: Evento) -> None:
        texto = str((evento.dados or {}).get("texto") or "").strip()
        if not texto:
            return
        if self._de_madrugada():
            # a casa dorme: fica no log, e o inventario/proposta nao se perdem
            logger.info("aviso do sistema (madrugada, nao falado): %s", texto)
            return
        await self._falar(texto)

    async def _ao_inventario(self, evento: Evento) -> None:
        dados = evento.dados or {}
        self.ultimo_inventario = str(dados.get("texto") or "")
        if dados.get("pedido") and self.ultimo_inventario:
            await self._falar(_resumo_falado(self.ultimo_inventario))

    def _criador_presente(self) -> str:
        agora = self._agora()
        for nome in self._criadores:
            if agora - self._visto.get(nome, float("-inf")) < APROVACAO_VALE_S:
                return nome
        return ""

    async def executar(self, acao: str) -> str:
        """As acoes faladas de entrega "sistema". Devolve o que ele FALA agora."""
        if acao == "inventario":
            await self._pedir_ao_pi("sistema.inventario_pedido", {})
            return "Vou olhar meus sistemas por dentro."
        if acao == "consertar":
            await self._pedir_ao_pi("sistema.consertar_pedido", {})
            return "Vou ler os meus erros e tentar me consertar. Te conto o que achar."
        if acao == "aplicar":
            if not (quem := self._criador_presente()):
                return (
                    "So aplico um conserto com o meu criador aqui na minha frente, "
                    "para a camera ver."
                )
            await self._pedir_ao_pi("sistema.aplicar_conserto", {"aprovado_por": quem})
            return f"Combinado, {quem}. Vou aplicar o conserto."
        if acao == "descartar":
            await self._pedir_ao_pi("sistema.descartar_conserto", {})
            return "Certo, vou jogar fora o conserto."
        raise ValueError(f"acao de sistema desconhecida: {acao!r}")
