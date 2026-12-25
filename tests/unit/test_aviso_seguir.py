"""Siga-me que desiste avisa por voz (2026-11-22 19:39).

Log: o follow perdeu a pessoa, gravou "seguir_pessoa - falhou" e ficou calado.
`navigation.target_lost` so tinha a memoria e a webui de assinantes no Pi - o
"publicar no vazio" de novo. O dono: "ele so falou que ia me seguir".
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from orion.kernel.event_bus import EventBus
from orion.mission.aviso_seguir import FRASE_PERDI, ligar_aviso_seguir

RAIZ = Path(__file__).resolve().parents[2]


def test_pi_repassa_o_perdi_a_pessoa_ao_notebook():
    """Fiacao: so o Notebook fala; sem o repasse o aviso morre no Pi."""
    fonte = (RAIZ / "motion_core" / "__main__.py").read_text(encoding="utf-8")
    assert re.search(r'subscribe\("navigation\.target_lost",\s*_repassar_ao_notebook\)', fonte)


@pytest.mark.asyncio
async def test_notebook_fala_quando_o_siga_me_desiste():
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    ditas = []

    async def falar(texto):
        ditas.append(texto)

    ligar_aviso_seguir(bus, falar)
    await bus.publish("navigation.target_lost", {"resultado": "falhou"})
    await bus.aguardar_fila_vazia()
    await asyncio.sleep(0.05)
    bus.parar()
    await tarefa
    assert ditas == [FRASE_PERDI]
    assert "ã" in FRASE_PERDI or "ê" in FRASE_PERDI  # texto falado com acento
