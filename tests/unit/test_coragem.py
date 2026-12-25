"""Coragem para andar (2026-11-22, medido no robô às 07:51).

"Pode vir direto": o modelo escreveu "#acao:olhar_esquerda" e, na linha de
baixo, "acao:andarparafrente 100 Movendo-me..." - sem "#" e sem "_". Ele olhou,
e a ordem de andar foi FALADA em voz alta em vez de feita.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from orion.mission import acoes_faladas
from orion.mission import mission_planner as mp


def test_marcador_sem_cerquilha_e_sem_sublinhado_e_entendido():
    acao, argumento, _resto = acoes_faladas.extrair("acao:andarparafrente 100\nIndo.")
    assert acao is not None and acao.nome == "andar_para_frente"
    assert argumento == "100"


def test_marcador_malformado_nunca_vira_fala():
    assert acoes_faladas.sem_marcador("acao:andarparafrente Indo agora.") == "Indo agora."


def test_fala_normal_com_a_palavra_acao_nao_e_marcador():
    acao, _arg, resto = acoes_faladas.extrair("Ação rápida, senhor: já estou indo.")
    assert acao is None and resto.startswith("Ação rápida")


class _IaQueNaoDeviaSerChamada:
    async def responder(self, *a, **k):
        raise AssertionError

    async def responder_em_frases(self, *a, **k):
        raise AssertionError
        yield  # pragma: no cover


@pytest.mark.asyncio
async def test_olhar_e_andar_em_sequencia():
    """As duas ações do começo da resposta são feitas, e sobra só a fala."""
    feitas = []
    planner = mp.MissionPlanner(ai_manager=_IaQueNaoDeviaSerChamada())

    async def comando(acao, argumento):
        feitas.append((acao.nome, argumento))

    async def cabeca(acao):
        feitas.append((acao.nome, ""))

    planner._despachar_comando = comando
    planner._despachar_cabeca = cabeca
    falado = await planner._cumprir_acao_pedida(
        "#acao:olhar_esquerda\nacao:andarparafrente 100\nIndo, senhor.", "pode vir direto"
    )
    assert [n for n, _ in feitas] == ["olhar_esquerda", "andar_para_frente"]
    assert "acao" not in falado.lower()


def test_um_minuto_no_singular(monkeypatch):
    class _Relogio(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 22, 8, 1)

    monkeypatch.setattr(mp, "datetime", _Relogio)
    assert mp.MissionPlanner._responder_hora() == "Agora são 8 horas e 1 minuto."
