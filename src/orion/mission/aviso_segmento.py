"""O "vá em frente" que não foi conta por quê (2026-12-25).

Medido em 25/12 às 19:05 e 19:06: a voz disse "Indo para frente", o Pi recusou
por obstáculo e ninguém avisou. O dono reclamou e a IA, sem saber da recusa,
negou. O Pi publica `navigation.segmento_nao_feito`; aqui vira frase FIXA.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from orion.kernel import tarefas
from orion.kernel.event_bus import EventBus, Evento

logger = logging.getLogger(__name__)


def frase_nao_fui(dados: dict) -> str:
    if dados.get("motivo") == "mapeando":
        return "Não fui em frente porque ainda estou mapeando a casa."
    distancia = dados.get("distancia_frente_cm")
    if distancia is None:
        return "Não consegui ir em frente: não tenho certeza de que o caminho está livre."
    return f"Não consegui ir em frente: tem algo a {float(distancia):.0f} centímetros de mim."


def ligar_aviso_segmento(event_bus: EventBus, falar: Callable[[str], Awaitable[None]]) -> None:
    async def _ao_nao_andar(evento: Evento) -> None:
        logger.info("nao foi em frente (%s) - avisando por voz", evento.dados)
        # Fora do despacho do barramento: falar leva segundos.
        tarefas.disparar(falar(frase_nao_fui(evento.dados)), "aviso_segmento")

    event_bus.subscribe("navigation.segmento_nao_feito", _ao_nao_andar)
