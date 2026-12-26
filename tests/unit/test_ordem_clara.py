"""Ordem simples nao espera a IA (dono, 26/12/2026).

Medido em 26/12: o mesmo pedido levava de 0,6 a 5 s para a IA responder, com
erros 503 do Google e a internet boa. Ordem em que a frase INTEIRA e o pedido
nao precisa de modelo; qualquer palavra a mais continua indo para ele.
"""
import pytest

from orion.mission.comando_local import casar_ordem_clara
from orion.mission.mission_planner import MissionPlanner


@pytest.mark.parametrize("frase, nome, argumento", [
    # frases reais do log do robo (13, 19, 25 e 26/12)
    ("anda 30 centimetros para frente", "andar_para_frente", "30"),
    ("para frente, andar", "andar_para_frente", ""),
    ("gira 30 graus para a esquerda", "virar_esquerda", "30"),
    ("um giro de 45 graus a direita", "virar_direita", "45"),
    ("me siga!", "me_siga", ""),
    # variacoes
    ("Atom, vá em frente.", "andar_para_frente", ""),
    ("vai para frente meio metro", "andar_para_frente", "50"),
    ("anda 1 metro para a frente agora", "andar_para_frente", "100"),
    ("por favor vira à direita 90 graus", "virar_direita", "90"),
    ("anda 20 cm para trás", "andar_para_tras", "20"),
])
def test_ordem_clara_vira_acao_com_o_numero_dito(frase, nome, argumento):
    ordem = casar_ordem_clara(frase)

    assert ordem is not None, frase
    assert (ordem.acao.nome, ordem.argumento) == (nome, argumento)


@pytest.mark.parametrize("frase", [
    "não anda para frente",
    "você consegue me siga",
    "por que você não foi para frente?",
    "anda para frente e depois vira a direita",
    "vai para frente da televisão",
    "anda 1,5 metro para frente",
    "anda 0 centimetros para frente",
    "Vai em frente agora, um meio!",
    "para",
    "a Mara me siga no Instagram",
    "",
])
def test_frase_que_nao_e_so_a_ordem_vai_para_a_ia(frase):
    assert casar_ordem_clara(frase) is None


class _IaQueNaoPodeSerChamada:
    def __getattr__(self, nome):
        raise AssertionError(f"a IA foi chamada ({nome})")


@pytest.mark.asyncio
async def test_ordem_clara_chega_ao_corpo_sem_ia():
    enviados = []

    async def enviar(comando, parametros=None):
        enviados.append((comando, parametros))

    planner = MissionPlanner(ai_manager=_IaQueNaoPodeSerChamada(), enviar_comando_hardware=enviar)

    frases = [f async for f in planner.responder_em_frases("Atom, anda 30 centimetros para frente")]

    assert enviados == [("MOVE_DISTANCE", {"distancia_cm": 30.0, "velocidade_percent": 50.0})]
    assert frases == ["Indo para frente."]


@pytest.mark.asyncio
async def test_a_data_mal_transcrita_sai_do_relogio():
    planner = MissionPlanner(ai_manager=_IaQueNaoPodeSerChamada())

    frases = [f async for f in planner.responder_em_frases("E dia é hoje, Atom!")]

    assert len(frases) == 1 and " de " in frases[0]
