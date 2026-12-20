"""Falar sem derrubar o processo.

A saudacao de arranque e um extra: se a saida de audio falhar (ex.: PortAudio
-9993 quando outro processo segura a placa), o robo segue mudo em vez de cair.
O cancelamento (CancelledError) nao e engolido: ele precisa chegar ao dono
da tarefa.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


async def falar_sem_derrubar(sintetizador: Any, frase: str) -> bool:
    """Devolve True se falou; False se a saida de audio falhou (fica mudo)."""
    try:
        await sintetizador.falar(frase)
        return True
    except Exception:  # noqa: BLE001 - CancelledError nao e Exception: passa direto
        logger.warning("Falha ao falar %r - seguindo mudo", frase, exc_info=True)
        return False
