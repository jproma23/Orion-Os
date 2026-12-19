"""Nav2Goal._cancelar: Nav2 recusando o cancelamento e falha; Nav2 fora do ar e rotina."""

import urllib.error

import pytest

from motion_core.navigation.nav2_goal import Nav2Goal
from orion.kernel.event_bus import EventBus


@pytest.mark.asyncio
async def test_nav2_recusar_o_cancelamento_vira_aviso(monkeypatch, caplog):
    # ANTES DA CORRECAO: o HTTP 500 do /cancelar (o Nav2 respondeu, mas NAO
    # cancelou) caia no mesmo `except` de "Nav2 fora do ar" e saia como INFO
    # "nao chegou", que some com o filtro de log.
    caplog.set_level(30)

    def recusado(self):
        raise urllib.error.HTTPError("http://127.0.0.1:8081/cancelar", 500, "falhou", None, None)

    monkeypatch.setattr(Nav2Goal, "_enviar_cancelar", recusado)
    goal = Nav2Goal(EventBus())

    await goal._cancelar("teste")

    assert any(r.levelno == 30 and "NAO consegui cancelar" in r.getMessage()
               for r in caplog.records)


@pytest.mark.asyncio
async def test_nav2_fora_do_ar_continua_rotina_sem_aviso(monkeypatch, caplog):
    # Guarda: Nav2 sob demanda fora do ar e o caso normal e NAO pode virar aviso.
    caplog.set_level(30)

    def fora_do_ar(self):
        raise ConnectionRefusedError(111, "Connection refused")

    monkeypatch.setattr(Nav2Goal, "_enviar_cancelar", fora_do_ar)
    goal = Nav2Goal(EventBus())

    await goal._cancelar("teste")

    assert not any(r.levelno >= 30 for r in caplog.records)
