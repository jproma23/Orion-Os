"""Plano de saida do obstaculo no chao (contrato v2, 12/12/2026), no Pi.

O Notebook calcula o plano; o Pi confere os limites de novo e executa.
"""
import pytest

from conftest import FakeTransporte
from motion_core.navigation.navigation_core import ModoNavegacao, NavigationCore
from motion_core.navigation.plano_chao import executar_plano, validar_plano
from orion.communication.service import ComunicacaoService
from orion.kernel.event_bus import EventBus

CONFIG_MOTION = {"max_speed_percent": 60, "min_front_distance_cm": 25, "mission_timeout_s": 30}
CONFIG_NAVIGATION = {"patrol_scan_before_segment": True, "obstacle_retry_max": 2,
                     "follow_lost_timeout_s": 0.3, "reduced_speed_near_person_percent": 30}


@pytest.mark.parametrize("passos, esperado", [
    ([["GIRAR", 45, "DIREITA"], ["ANDAR", 20], ["PARAR"]],
     [("GIRAR", 45, "DIREITA"), ("ANDAR", 20), ("PARAR",)]),
    ([["girar", 30, "esquerda"], ["andar", 10]], [("GIRAR", 30, "ESQUERDA"), ("ANDAR", 10)]),
])
def test_validar_aceita_plano_dentro_do_contrato(passos, esperado):
    assert validar_plano(passos) == esperado


@pytest.mark.parametrize("passos", [
    None,
    [],
    [["GIRAR", 120, "DIREITA"]],               # giro acima de 90
    [["GIRAR", 45, "DIREITA"], ["ANDAR", 50]], # andar acima de 20
    [["GIRAR", 45, "DIREITA"], ["TRAS", 10]],  # re nao existe
    [["GIRAR", 10, "DIREITA"]] * 4,            # 4 passos
    [["ANDAR", 20], ["PARAR"]],                # sem giro: nao diz para que lado sair
    [["PARAR"], ["GIRAR", 45, "DIREITA"]],     # PARAR so no fim
    [["GIRAR", 45, "CIMA"]],                   # sentido inexistente
    [["GIRAR", 45.5, "DIREITA"]],              # grau nao inteiro
    [["GIRAR", True, "DIREITA"]],              # bool nao e numero de passo
    "GIRAR 45 DIREITA",
])
def test_validar_recusa_o_que_sai_do_contrato(passos):
    assert validar_plano(passos) is None


@pytest.mark.asyncio
async def test_executar_segue_a_ordem_e_para_no_parar():
    chamadas = []

    async def girar(graus, sentido):
        chamadas.append(("GIRAR", graus, sentido))

    async def andar(cm):
        chamadas.append(("ANDAR", cm))
        return True

    ok = await executar_plano([("GIRAR", 45, "DIREITA"), ("ANDAR", 20), ("PARAR",)],
                              girar, andar, parado=lambda: False)
    assert ok is True
    assert chamadas == [("GIRAR", 45, "DIREITA"), ("ANDAR", 20)]


@pytest.mark.asyncio
async def test_executar_nao_comeca_se_ja_estiver_parado():
    chamadas = []

    async def girar(graus, sentido):
        chamadas.append(graus)

    async def andar(cm):
        chamadas.append(cm)
        return True

    ok = await executar_plano([("GIRAR", 45, "DIREITA"), ("ANDAR", 20)],
                              girar, andar, parado=lambda: True)
    assert ok is False and chamadas == []


@pytest.mark.asyncio
async def test_executar_para_quando_alguem_manda_parar_no_meio():
    chamadas = []
    estado = {"parado": False}

    async def girar(graus, sentido):
        chamadas.append(("GIRAR", graus))
        estado["parado"] = True  # alguem mandou parar durante o giro

    async def andar(cm):
        chamadas.append(("ANDAR", cm))
        return True

    ok = await executar_plano([("GIRAR", 45, "DIREITA"), ("ANDAR", 20)],
                              girar, andar, parado=lambda: estado["parado"])
    assert ok is False and chamadas == [("GIRAR", 45)]


@pytest.mark.asyncio
async def test_executar_para_quando_a_navegacao_recusa_o_andar():
    chamadas = []

    async def girar(graus, sentido):
        chamadas.append("GIRAR")

    async def andar(cm):
        chamadas.append("ANDAR")
        return False  # a navegacao recusou o trecho

    ok = await executar_plano([("ANDAR", 20), ("GIRAR", 45, "DIREITA")],
                              girar, andar, parado=lambda: False)
    assert ok is False and chamadas == ["ANDAR"]


def _nav():
    bus = EventBus()
    comm = ComunicacaoService("motion_core", bus, max_retries=2, ack_timeout_ms=100)
    comm.adicionar_link("hardware_core", FakeTransporte())
    return NavigationCore(bus, comm, CONFIG_MOTION, CONFIG_NAVIGATION)


@pytest.mark.asyncio
async def test_o_despacho_executa_o_plano_chao(monkeypatch):
    nav = _nav()
    nav._modo = ModoNavegacao.EXPLORE  # robo andando sozinho; HOLD e o modo inicial (parado)
    chamadas = []

    async def girar(graus, sentido, velocidade_percent=None):
        chamadas.append(("GIRAR", graus, sentido))

    async def goto(graus, distancia_cm, velocidade_percent=None):
        chamadas.append(("ANDAR", graus, distancia_cm))
        return True

    monkeypatch.setattr(nav, "girar", girar)
    monkeypatch.setattr(nav, "executar_goto", goto)
    await nav._despachar_comando({"acao": "PLANO_CHAO",
                                  "passos": [["GIRAR", 45, "DIREITA"], ["ANDAR", 20], ["PARAR"]]})
    assert chamadas == [("GIRAR", 45, "DIREITA"), ("ANDAR", 0.0, 20.0)]


@pytest.mark.asyncio
async def test_o_despacho_recusa_plano_fora_do_contrato(monkeypatch):
    nav = _nav()
    chamadas = []

    async def girar(graus, sentido, velocidade_percent=None):
        chamadas.append("GIRAR")

    monkeypatch.setattr(nav, "girar", girar)
    await nav._despachar_comando({"acao": "PLANO_CHAO", "passos": [["TRAS", 10]]})
    assert chamadas == []


@pytest.mark.asyncio
async def test_o_despacho_nao_executa_plano_com_o_robo_em_hold(monkeypatch):
    nav = _nav()
    nav._modo = ModoNavegacao.HOLD
    chamadas = []

    async def girar(graus, sentido, velocidade_percent=None):
        chamadas.append("GIRAR")

    monkeypatch.setattr(nav, "girar", girar)
    await nav._despachar_comando({"acao": "PLANO_CHAO", "passos": [["GIRAR", 45, "DIREITA"]]})
    assert chamadas == []
