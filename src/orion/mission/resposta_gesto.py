"""O gesto vira RESPOSTA na conversa (2026-11-17).

Dono: *"reconhecimento de gestos"*, *"tchau, um, nao"*. O Kamal tem 3 anos e
ainda nao escreve: quando o robo pergunta "Kamal, quer ouvir uma historinha?",
o joinha DELE e a resposta. Ate aqui o gesto so ia ao Pi (`AtenderGesto`,
que so usa o "vem") e a conversa nunca o via.

## Quando um gesto responde

So depois de uma PERGUNTA dele (a ultima fala terminou em "?"), dentro de
`janela_s`, e se ninguem respondeu ainda - nem por voz, nem por outro gesto.
Fora disso o gesto e ignorado: um joinha qualquer no meio da sala nao pode
virar uma chamada a IA (cota de 500/dia) nem uma fala que ninguem pediu.

    joinha  -> "sim"      indicador balancando -> "nao"      2 dedos -> "2"

A resposta entra pelo MESMO caminho da fala (`responder`), entao a IA a
entende com o historico da conversa: "sim" depois de "quer ouvir uma
historinha?" e um sim a historinha.

## O tchau

Responde "Tchau, Kamal!" (com o nome de quem a camera viu por ultimo), no
maximo uma vez por `intervalo_tchau_s`. Sem IA: despedida e frase curta.
"""
from __future__ import annotations

import logging
import random
import time
from collections.abc import Awaitable, Callable

from orion.kernel.event_bus import EventBus, Evento

logger = logging.getLogger("orion.mission.resposta_gesto")

#: gesto -> o que ele "diz" na conversa (numero vira o proprio valor)
TEXTO_DO_GESTO = {"sim": "sim", "nao": "não"}

#: Estados da voz em que ele esta ocupado (`voice.status`).
VOZ_OCUPADA = frozenset({"WAKE_DETECTED", "TRANSCRIBING", "THINKING", "SPEAKING"})

#: Visto ha menos que isto = foi essa pessoa que acenou.
VISTO_HA_S = 10.0

DESPEDIDAS = ("Tchau, {nome}!", "Tchau, {nome}! Até mais!", "Até logo, {nome}!")
DESPEDIDAS_SEM_NOME = ("Tchau!", "Tchau, até mais!", "Até logo!")


class RespostaPorGesto:
    def __init__(
        self,
        event_bus: EventBus,
        responder: Callable[[str], Awaitable[str]],
        falar: Callable[[str], Awaitable[None]],
        ultima_fala: Callable[[], tuple[str, float]],
        abrir_sessao: Callable[[], None] | None = None,
        janela_s: float = 45.0,
        intervalo_tchau_s: float = 60.0,
        agora: Callable[[], float] = time.monotonic,
        sorteio: random.Random | None = None,
    ) -> None:
        self._responder = responder
        self._falar = falar
        #: (o texto da ultima fala dele, quando ela terminou - monotonic)
        self._ultima_fala = ultima_fala
        self._abrir_sessao = abrir_sessao
        self._janela_s = janela_s
        self._intervalo_tchau_s = intervalo_tchau_s
        self._agora = agora
        self._sorteio = sorteio or random.Random()
        self._voz_ocupada = False
        #: quando alguem respondeu pela ultima vez (voz ou gesto)
        self._ultima_resposta = float("-inf")
        self._ultimo_tchau = float("-inf")
        #: nome -> ultima vez visto
        self._vistos: dict[str, float] = {}
        event_bus.subscribe("gesto.detectado", self._ao_gesto)
        event_bus.subscribe("voice.status", self._ao_mudar_voz)
        event_bus.subscribe("voice.command_received", self._ao_responderem)
        event_bus.subscribe("vision.person_recognized", self._ao_ver)

    async def _ao_mudar_voz(self, evento: Evento) -> None:
        self._voz_ocupada = str((evento.dados or {}).get("estado") or "") in VOZ_OCUPADA

    async def _ao_responderem(self, evento: Evento) -> None:
        self._ultima_resposta = self._agora()

    async def _ao_ver(self, evento: Evento) -> None:
        if nome := str((evento.dados or {}).get("nome") or "").strip():
            self._vistos[nome] = self._agora()

    def _quem_acenou(self) -> str:
        agora = self._agora()
        recentes = [(t, n) for n, t in self._vistos.items() if agora - t < VISTO_HA_S]
        return max(recentes)[1] if recentes else ""

    async def _ao_gesto(self, evento: Evento) -> None:
        dados = evento.dados or {}
        tipo = str(dados.get("tipo") or "")
        try:
            if tipo == "tchau":
                await self._despedir()
            elif tipo in TEXTO_DO_GESTO or tipo == "numero":
                texto = TEXTO_DO_GESTO.get(tipo) or str(int(dados.get("valor") or 0))
                if texto != "0":
                    await self._responder_pergunta(tipo, texto)
        except Exception:
            # gesto e acessorio: nunca derruba quem publicou
            logger.warning("falha ao responder ao gesto %r", tipo, exc_info=True)

    async def _despedir(self) -> None:
        agora = self._agora()
        if self._voz_ocupada or agora - self._ultimo_tchau < self._intervalo_tchau_s:
            return
        self._ultimo_tchau = agora
        nome = self._quem_acenou()
        frase = (
            self._sorteio.choice(DESPEDIDAS).format(nome=nome)
            if nome
            else self._sorteio.choice(DESPEDIDAS_SEM_NOME)
        )
        logger.info("gesto: tchau de %s", nome or "alguem")
        await self._falar(frase)

    async def _responder_pergunta(self, tipo: str, texto: str) -> None:
        if self._voz_ocupada:
            return
        fala, terminou = self._ultima_fala()
        agora = self._agora()
        if not (fala or "").rstrip().endswith("?"):
            logger.debug("gesto %s sem pergunta pendente - ignorado", tipo)
            return
        if agora - terminou > self._janela_s or self._ultima_resposta >= terminou:
            logger.debug("gesto %s: pergunta velha ou ja respondida - ignorado", tipo)
            return
        self._ultima_resposta = agora
        logger.info("gesto vira resposta: %s -> %r (a pergunta: %.60s)", tipo, texto, fala)
        resposta = await self._responder(texto)
        if resposta:
            await self._falar(resposta)
        if self._abrir_sessao is not None:
            # a resposta dele pode ter sido outra pergunta: escuta a seguinte
            self._abrir_sessao()
