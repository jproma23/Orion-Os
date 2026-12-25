"""O "vá em frente" que girava e voltava ao mesmo lugar (dono, 25/12/2026, 19:05).

Medido no robo: pedido de 50 cm com obstaculo a 29 cm -> recusado; girou 90
graus para contornar; "recusado - obstaculo a 50 cm na frente"; girou de volta.
O lado foi aceito com 35 cm livres, mas o trecho lateral fixo de 35 cm precisa
de 35 + 23 de folga = 58 cm. O giro ja nascia perdido, e ninguem avisou o dono.
"""
import asyncio
from pathlib import Path

import pytest

from conftest import FakeTransporte
from motion_core.navigation import navigation_core as modulo
from motion_core.navigation.navigation_core import NavigationCore
from orion.communication.service import ComunicacaoService
from orion.kernel.event_bus import EventBus, Evento

CONFIG_MOTION = {"max_speed_percent": 60, "min_front_distance_cm": 23, "mission_timeout_s": 30}
CONFIG_NAVIGATION = {"patrol_scan_before_segment": True, "obstacle_retry_max": 2,
                     "follow_lost_timeout_s": 0.3, "reduced_speed_near_person_percent": 30}


def _setores(esquerda, direita):
    return [{"inicio_graus": -15, "fim_graus": 15, "distancia_cm": esquerda},
            {"inicio_graus": 165, "fim_graus": 195, "distancia_cm": direita}]


def _robo(monkeypatch, frentes, esquerda=20.0, direita=50.0):
    """`frentes`: distancia da frente antes de cada giro e depois de cada um."""
    bus = EventBus()
    comm = ComunicacaoService("motion_core", bus, max_retries=2, ack_timeout_ms=100)
    comm.adicionar_link("hardware_core", FakeTransporte())
    nav = NavigationCore(bus, comm, CONFIG_MOTION, CONFIG_NAVIGATION)
    nav._setores_lidar = _setores(esquerda, direita)
    fila = list(frentes)
    nav._distancia_frontal_atual_cm = fila.pop(0)
    movimentos, publicados = [], []

    async def enviar(destino, payload, *args, **kwargs):
        comando = payload.get("comando")
        if comando in ("TURN_LEFT", "TURN_RIGHT"):
            movimentos.append((comando, payload["graus"]))
            if fila:
                nav._distancia_frontal_atual_cm = fila.pop(0)
        elif comando == "MOVE_DISTANCE":
            movimentos.append((comando, payload["distancia_cm"]))

    async def terminou(*args, **kwargs):
        return True

    async def varredura():
        return []

    async def publicar(topico, dados, prioridade=None):
        publicados.append((topico, dados))

    monkeypatch.setattr(modulo, "ESPERA_VARREDURA_APOS_GIRO_S", 0.0)
    monkeypatch.setattr(nav._comm, "send", enviar)
    monkeypatch.setattr(nav, "_aguardar_ocioso", terminou)
    monkeypatch.setattr(nav, "_aguardar_movimento_terminar", terminou)
    monkeypatch.setattr(nav, "_escanear_a_frente", varredura)
    monkeypatch.setattr(nav, "_obstaculo_na_varredura", lambda leituras: False)
    monkeypatch.setattr(nav, "_varredura_confirma_frente_livre", lambda leituras: True)
    monkeypatch.setattr(nav._event_bus, "publish", publicar)
    return nav, movimentos, publicados


async def _pedir(nav, cm=50.0):
    await nav._ao_receber_comando(Evento("navigation.comando", {
        "acao": "SEGMENTO", "graus": 0.0, "distancia_cm": cm, "velocidade_percent": 50.0}))
    if nav._tarefa_comando is not None:
        await asyncio.wait_for(nav._tarefa_comando, timeout=5)


def _avisos(publicados):
    return [d for t, d in publicados if t == "navigation.segmento_nao_feito"]


@pytest.mark.asyncio
async def test_contorna_com_o_espaco_que_tem_e_segue_em_frente(monkeypatch):
    # frente 29; virado para a direita 50 (caso real); de volta ao rumo, livre
    nav, movimentos, publicados = _robo(monkeypatch, [29.0, 50.0, 200.0])

    await _pedir(nav)

    assert movimentos == [("TURN_RIGHT", 90.0), ("MOVE_DISTANCE", 27.0),
                          ("TURN_LEFT", 90.0), ("MOVE_DISTANCE", 50.0)]
    assert _avisos(publicados) == []


@pytest.mark.asyncio
async def test_contornou_e_a_frente_segue_fechada_avisa_sem_girar_de_novo(monkeypatch):
    nav, movimentos, publicados = _robo(monkeypatch, [29.0, 50.0, 30.0])

    await _pedir(nav)

    assert [c for c, _ in movimentos] == ["TURN_RIGHT", "MOVE_DISTANCE", "TURN_LEFT"]
    assert len(_avisos(publicados)) == 1
    assert _avisos(publicados)[0]["distancia_frente_cm"] == 30.0


@pytest.mark.asyncio
async def test_sem_lado_livre_nao_gira_e_avisa(monkeypatch):
    nav, movimentos, publicados = _robo(monkeypatch, [29.0], esquerda=20.0, direita=30.0)

    await _pedir(nav)

    assert movimentos == []
    assert _avisos(publicados) == [{"motivo": "obstaculo_frontal", "distancia_frente_cm": 29.0,
                                    "distancia_pedida_cm": 50.0}]


@pytest.mark.asyncio
async def test_desviar_pedido_pela_ia_nao_abre_outro_desvio_dentro(monkeypatch):
    # virou e a frente fechou: volta ao rumo, sem um segundo desvio no meio
    nav, movimentos, _ = _robo(monkeypatch, [29.0, 25.0, 29.0])

    assert await asyncio.wait_for(nav.desviar(lado="DIREITA", mm=350.0), timeout=5) is False

    assert [c for c, _ in movimentos] == ["TURN_RIGHT", "TURN_LEFT"]


@pytest.mark.asyncio
async def test_a_voz_conta_por_que_nao_foi():
    from orion.mission.aviso_segmento import ligar_aviso_segmento

    bus, falas = EventBus(), []

    async def falar(texto):
        falas.append(texto)

    ligar_aviso_segmento(bus, falar)
    tarefa = asyncio.create_task(bus.iniciar())
    await bus.publish("navigation.segmento_nao_feito",
                      {"motivo": "obstaculo_frontal", "distancia_frente_cm": 29.4})
    await bus.aguardar_fila_vazia()
    await asyncio.sleep(0.05)
    tarefa.cancel()

    assert falas == ["Não consegui ir em frente: tem algo a 29 centímetros de mim."]


def test_o_pi_repassa_e_o_notebook_liga_o_aviso():
    raiz = Path(__file__).resolve().parents[2]
    pi = (raiz / "motion_core/__main__.py").read_text(encoding="utf-8")
    notebook = (raiz / "src/orion/montagem.py").read_text(encoding="utf-8")

    assert 'subscribe("navigation.segmento_nao_feito", _repassar_ao_notebook)' in pi
    assert "ligar_aviso_segmento(bus, voz.falar)" in notebook
