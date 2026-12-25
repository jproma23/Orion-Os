"""Relógio sem IA e a resposta cortada (2026-11-22, medido no robô).

O dono perguntou o dia: "que que é hoje" foi para a IA, levou 11,4 s até o 1º
som e saiu cortado ("Doming") - sem uma linha de erro no log. Dois consertos:
a DATA entra no atalho local da hora, e o streaming passa a dizer no log POR
QUE a IA parou quando a resposta sai cortada.
"""
from __future__ import annotations

import logging
from datetime import datetime
from types import SimpleNamespace

import pytest

from orion.mission.ai_manager import AiManager
from orion.mission.mission_planner import MissionPlanner

PERGUNTAS_DE_DATA = [
    "que dia é hoje",
    "que dia e hoje?",
    "Atom, que dia é hoje?",
    "hoje é que dia",
    "qual a data de hoje",
    "qual é a data?",
    "em que dia estamos",
    "que dia da semana é hoje",
    "que que é hoje",  # como o Whisper ouviu em 22/11 07:44:50
]

PERGUNTAS_SOBRE_O_MUNDO = [
    "que dia é o aniversário do Kamal",
    "que dia a Marah volta de viagem",
    "qual a data da prova da escola",
    "que dia você fez a ronda",
]


@pytest.mark.parametrize("frase", PERGUNTAS_DE_DATA)
def test_pergunta_de_data_cai_no_relogio(frase):
    assert MissionPlanner._eh_pergunta_de_data(frase), frase


@pytest.mark.parametrize("frase", PERGUNTAS_SOBRE_O_MUNDO)
def test_pergunta_sobre_o_mundo_nao_vira_data(frase):
    assert not MissionPlanner._eh_pergunta_de_data(frase), frase


class _IaQueNaoDeviaSerChamada:
    async def responder(self, *a, **k):
        raise AssertionError("a data/hora não pode ir para a IA")

    async def responder_em_frases(self, *a, **k):
        raise AssertionError("a data/hora não pode ir para a IA")
        yield  # pragma: no cover


@pytest.mark.asyncio
async def test_data_sai_do_relogio_sem_ia():
    planner = MissionPlanner(ai_manager=_IaQueNaoDeviaSerChamada())
    planner._agora_local = lambda: datetime(2026, 11, 22, 7, 44)
    resposta = await planner.processar("que dia é hoje?")
    assert resposta == "Hoje é domingo, 22 de novembro de 2026."


@pytest.mark.asyncio
async def test_dia_e_hora_juntos():
    planner = MissionPlanner(ai_manager=_IaQueNaoDeviaSerChamada())
    planner._agora_local = lambda: datetime(2026, 11, 22, 7, 44)
    resposta = await planner.processar("que dia é hoje e que horas são?")
    assert resposta.startswith("Hoje é domingo, 22 de novembro de 2026. Agora são ")


# ---- o corte da resposta passa a deixar o motivo no log ----


def _ai_com_fluxo(pedacos):
    ai = AiManager.__new__(AiManager)
    ai._openai_model = "teste"
    ai._temperatura = 0.6
    ai._max_tokens_resposta = 100
    fluxo = [
        SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=texto), finish_reason=fim)])
        for texto, fim in pedacos
    ]
    ai._cliente_openai = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **k: iter(fluxo)))
    )
    return ai


def test_resposta_cortada_deixa_o_motivo_no_log(caplog):
    ai = _ai_com_fluxo([("Doming", None), ("", "length")])
    with caplog.at_level(logging.WARNING, logger="orion.mission.ai_manager"):
        frases = list(ai._openai_em_frases([]))
    assert frases == ["Doming"]
    aviso = [r.getMessage() for r in caplog.records if "CORTADA" in r.getMessage()]
    assert aviso and "finish_reason=length" in aviso[0] and "Doming" in aviso[0]


def test_resposta_completa_nao_avisa(caplog):
    ai = _ai_com_fluxo([("Domingo, 22 de novembro de 2026. ", None), ("Bom dia!", "stop")])
    with caplog.at_level(logging.WARNING, logger="orion.mission.ai_manager"):
        list(ai._openai_em_frases([]))
    assert not [r for r in caplog.records if "CORTADA" in r.getMessage()]
