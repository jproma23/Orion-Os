"""Consciencia, nivel 2 (2026-11-19): a fala conferida contra a MEDIDA.

O bloco "seu ultimo movimento, conferido" ja ia ao prompt, e o modelo podia
dizer "virei 90 graus" com a bussola medindo 25 - nada conferia a fala.
"""

from __future__ import annotations

import asyncio

import pytest
from test_corpo_agora import _estado
from test_mission_planner import AiManagerFalso

from orion.mission import corpo_agora
from orion.mission.corpo_agora import FALHOU, FUNCIONOU, CorpoAgora, contradiz
from orion.mission.mission_planner import MissionPlanner

GIRO_CURTO = {
    "comando": "TURN_LEFT",
    "texto": "pedi 90 graus para a esquerda e a bússola mediu 25 graus para a esquerda.",
    "desfecho": FALHOU,
}


@pytest.mark.parametrize(
    "frase",
    ["Pronto, virei 90 graus para a esquerda!", "Já girei, olha só.", "Me virei pra você."],
)
def test_afirmar_o_giro_que_falhou_e_corrigido(frase):
    assert contradiz(frase, GIRO_CURTO) == (
        "Corrigindo o que eu ia dizer: conferi, e pedi 90 graus para a esquerda "
        "e a bússola mediu 25 graus para a esquerda."
    )


@pytest.mark.parametrize(
    "frase, ultimo",
    [
        ("Virei 90 graus.", {**GIRO_CURTO, "desfecho": FUNCIONOU}),  # a medida confirma
        ("Vou virar para a esquerda.", GIRO_CURTO),  # intencao, nao afirmacao
        ("Virando agora!", GIRO_CURTO),
        ("Eu não virei ainda.", GIRO_CURTO),  # negacao
        ("Ainda não consegui virar.", GIRO_CURTO),
        ("Andei 30 cm.", GIRO_CURTO),  # outra especie de movimento
        ("Virei 90 graus.", None),  # nada conferido
        ("O Optimus é o líder dos Autobots.", GIRO_CURTO),
    ],
)
def test_o_que_nao_e_contradicao(frase, ultimo):
    assert contradiz(frase, ultimo) is None


def test_sem_medida_ele_diz_que_nao_sabe():
    ultimo = {
        "comando": "MOVE_DISTANCE",
        "texto": "pedi 30 cm para frente, mas o LiDAR nao tinha eco desse lado.",
        "desfecho": None,
    }
    assert contradiz("Andei os 30 cm!", ultimo).startswith("Na verdade eu não sei se deu certo")


@pytest.fixture
def rapido(monkeypatch):
    async def dormir(_s):
        return None

    monkeypatch.setattr(corpo_agora.asyncio, "sleep", dormir)


def test_com_movimento_a_caminho_nao_ha_ultimo(rapido):
    """A fala provavelmente e sobre o movimento que ainda nao terminou."""
    corpo = CorpoAgora(ler=lambda: _estado(rumo=0.0, calibrada=True))
    observado = {}

    async def rodar():
        async def enviar():
            return None

        async def terminar():
            outras = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            await asyncio.gather(*outras)

        # um giro ja conferido...
        await corpo.conferir("TURN_LEFT", {"graus": 90.0}, enviar)
        await terminar()
        observado["antes"] = corpo.ultimo_conferido()
        # ...e outro mandado agora: o "ultimo" nao pode ser o anterior
        await corpo.conferir("TURN_RIGHT", {"graus": 45.0}, enviar)
        observado["durante"] = corpo.ultimo_conferido()
        await terminar()
        observado["depois"] = corpo.ultimo_conferido()

    asyncio.run(rodar())
    assert observado["antes"]["comando"] == "TURN_LEFT"
    assert observado["durante"] is None
    assert observado["depois"]["comando"] == "TURN_RIGHT"
    assert observado["depois"]["desfecho"] == FALHOU  # a bussola nao viu girar


# ---------------------------------------------------------------- no planejador


@pytest.mark.asyncio
async def test_resposta_inteira_com_a_contradicao_sai_corrigida():
    planner = MissionPlanner(ai_manager=AiManagerFalso("Pronto, virei 90 graus!"))
    planner.registrar_ultimo_movimento(lambda: GIRO_CURTO)
    resposta = await planner.processar("e aí, virou?")
    assert resposta.startswith("Corrigindo o que eu ia dizer: conferi")


@pytest.mark.asyncio
async def test_resposta_que_manda_o_movimento_nao_e_conferida():
    """A medida DESTE giro ainda nao existe: a "ultima" e de outro."""
    enviados = []

    async def corpo(comando, parametros=None):
        enviados.append(comando)

    planner = MissionPlanner(
        ai_manager=AiManagerFalso("#acao:virar_esquerda 90" + chr(10) + "Pronto, virei!"),
        enviar_comando_hardware=corpo,
    )
    planner.registrar_ultimo_movimento(lambda: GIRO_CURTO)
    resposta = await planner.processar("vira para a esquerda")
    assert enviados == ["TURN_LEFT"]
    assert resposta == "Vou virar à esquerda."  # a intencao do catalogo: nada de "virei" antes do corpo


class _IaEmFrases(AiManagerFalso):
    def __init__(self, frases):
        super().__init__()
        self._frases = frases

    async def responder_em_frases(self, texto_usuario, contexto=None, **kwargs):
        for frase in self._frases:
            yield frase


@pytest.mark.asyncio
async def test_por_frases_so_a_frase_que_contradiz_e_trocada():
    planner = MissionPlanner(
        ai_manager=_IaEmFrases(["Claro!", "Virei 90 graus.", "Girei certinho.", "Mais algo?"])
    )
    planner.registrar_ultimo_movimento(lambda: GIRO_CURTO)
    frases = [f async for f in planner.responder_em_frases("virou?")]
    assert frases[0] == "Claro!"
    assert frases[1].startswith("Corrigindo o que eu ia dizer")
    # a correcao sai UMA vez, e a afirmacao errada seguinte e calada
    assert frases[2:] == ["Mais algo?"]
