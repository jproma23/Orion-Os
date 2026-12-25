"""Plano de saida do obstaculo no chao (contrato v2, aprovado em 12/12/2026).

O Notebook (a IA) calcula o plano. Aqui o Pi confere os limites de novo e
executa: so GIRAR, ANDAR e PARAR, ate 3 passos, nunca re.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

logger = logging.getLogger("motion_core.navigation.plano_chao")

MAX_PASSOS = 3
LIMITE_GIRO_GRAUS = 90
LIMITE_ANDAR_CM = 20
SENTIDOS = ("ESQUERDA", "DIREITA")


def _inteiro_entre(valor, minimo: int, maximo: int) -> bool:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return False
    return float(valor).is_integer() and minimo <= valor <= maximo


def validar_plano(passos) -> list[tuple] | None:
    """Os passos normalizados, ou None se algo sair do contrato."""
    if not isinstance(passos, (list, tuple)) or not 1 <= len(passos) <= MAX_PASSOS:
        return None
    normalizados: list[tuple] = []
    for i, passo in enumerate(passos):
        if not isinstance(passo, (list, tuple)) or not passo:
            return None
        acao = str(passo[0]).upper()
        if acao == "GIRAR" and len(passo) == 3:
            graus, sentido = passo[1], str(passo[2]).upper()
            if not (_inteiro_entre(graus, 1, LIMITE_GIRO_GRAUS) and sentido in SENTIDOS):
                return None
            normalizados.append(("GIRAR", int(graus), sentido))
        elif acao == "ANDAR" and len(passo) == 2:
            if not _inteiro_entre(passo[1], 1, LIMITE_ANDAR_CM):
                return None
            normalizados.append(("ANDAR", int(passo[1])))
        elif acao == "PARAR" and len(passo) == 1 and i == len(passos) - 1:
            normalizados.append(("PARAR",))
        else:
            return None
    if not any(passo[0] == "GIRAR" for passo in normalizados):
        return None  # plano sem giro nao diz para que lado sair
    return normalizados


async def executar_plano(
    passos: list[tuple],
    girar: Callable[[int, str], Awaitable[None]],
    andar: Callable[[int], Awaitable[bool]],
    parado: Callable[[], bool],
) -> bool:
    """Executa um plano ja validado, passo a passo. True se chegou ao fim.

    `parado()` e lido antes de cada passo: se virar True (alguem mandou parar),
    o plano acaba ali. `andar` devolve False quando a navegacao recusou o
    trecho; nesse caso o plano tambem acaba.
    """
    for passo in passos:
        if parado():
            logger.info("plano do chao: interrompido antes de %s", passo[0])
            return False
        if passo[0] == "GIRAR":
            await girar(passo[1], passo[2])
        elif passo[0] == "ANDAR":
            if not await andar(passo[1]):
                logger.info("plano do chao: ANDAR de %d cm recusado - plano interrompido", passo[1])
                return False
        else:  # PARAR: fim do plano
            break
    return True
