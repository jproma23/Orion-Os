"""O "me siga" que desiste avisa por voz (2026-11-22).

Medido em 22/11 19:38: ele disse "Estou te seguindo", nao achou a pessoa na
camera, procurou 20 s e parou - gravou "seguir_pessoa: falhou" e nao disse
nada. O dono: "ele so falou que ia me seguir". O Pi publica
`navigation.target_lost` ao desistir e o repassa para ca; aqui vira uma frase
FIXA (sem IA: a cota e o tempo de resposta nao entram num aviso).
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from orion.kernel import tarefas
from orion.kernel.event_bus import EventBus, Evento

logger = logging.getLogger(__name__)

FRASE_PERDI = "Perdi você de vista. Fica na minha frente e me pede de novo."


def ligar_aviso_seguir(event_bus: EventBus, falar: Callable[[str], Awaitable[None]]) -> None:
    async def _ao_perder(evento: Evento) -> None:
        logger.info("siga-me desistiu - avisando por voz")
        # Fora do despacho do barramento: falar leva segundos.
        tarefas.disparar(falar(FRASE_PERDI), "aviso_seguir")

    event_bus.subscribe("navigation.target_lost", _ao_perder)
