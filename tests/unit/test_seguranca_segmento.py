"""Seguranca do segmento de movimento do Motion Core (decisoes do dono, 13/12/2026).

1. Nunca avancar com obstaculo a menos de min_front_distance_cm (25 cm).
2. Durante o mapeamento so o Nav2 comanda o movimento: o Motion Core nao manda segmento.
"""
import asyncio

import pytest

from conftest import FakeTransporte
from motion_core.navigation.navigation_core import NavigationCore
from orion.communication.service import ComunicacaoService
from orion.kernel.event_bus import EventBus

CONFIG_MOTION = {"max_speed_percent": 60, "min_front_distance_cm": 25, "mission_timeout_s": 30}
CONFIG_NAVIGATION = {"patrol_scan_before_segment": True, "obstacle_retry_max": 2,
                     "follow_lost_timeout_s": 0.3, "reduced_speed_near_person_percent": 30}


def _nav():
    bus = EventBus()
    comm = ComunicacaoService("motion_core", bus, max_retries=2, ack_timeout_ms=100)
    comm.adicionar_link("hardware_core", FakeTransporte())
    return NavigationCore(bus, comm, CONFIG_MOTION, CONFIG_NAVIGATION)


def _preparar(nav, monkeypatch, enviados):
    """Varredura diz 'livre' (o caminho que deixou o robo bater), sem esperas."""

    async def enviar(destino, payload, *args, **kwargs):
        enviados.append(payload)

    async def sem_espera():
        return None

    async def varredura():
        return [{"angulo": 0.0, "distancia_cm": 200.0, "valida": True}]

    monkeypatch.setattr(nav._comm, "send", enviar)
    monkeypatch.setattr(nav, "_aguardar_ocioso", sem_espera)
    monkeypatch.setattr(nav, "_escanear_a_frente", varredura)
    monkeypatch.setattr(nav, "_obstaculo_na_varredura", lambda leituras: False)
    monkeypatch.setattr(nav, "_varredura_confirma_frente_livre", lambda leituras: True)


async def _tentar_segmento(nav):
    try:
        await asyncio.wait_for(nav._executar_segmento(0.0, 10.0, 50), timeout=3)
    except asyncio.TimeoutError:
        pass


@pytest.mark.asyncio
async def test_segmento_nao_avanca_com_parede_a_22_cm(monkeypatch):
    # DECISAO DO DONO (13/12/2026): nunca avancar com obstaculo a menos de 25 cm.
    # ANTES DA CORRECAO: a varredura "livre" passava por cima da distancia frontal de
    # 22 cm, e o segmento de 10 cm era mandado (log de 17:21:18).
    nav = _nav()
    nav._distancia_frontal_atual_cm = 22.0
    enviados = []
    _preparar(nav, monkeypatch, enviados)

    await _tentar_segmento(nav)

    assert not any(p.get("comando") == "MOVE_DISTANCE" for p in enviados)


@pytest.mark.asyncio
async def test_durante_o_mapeamento_o_motion_core_nao_manda_segmento(monkeypatch):
    # DECISAO DO DONO (13/12/2026): durante o mapeamento so o Nav2 comanda o movimento.
    # ANTES DA CORRECAO: o Motion Core mandava segmentos de 10 cm por cima do Nav2.
    nav = _nav()
    nav._distancia_frontal_atual_cm = 200.0
    nav._mapeando = True
    enviados = []
    _preparar(nav, monkeypatch, enviados)

    await _tentar_segmento(nav)

    assert not any(p.get("comando") == "MOVE_DISTANCE" for p in enviados)


@pytest.mark.asyncio
async def test_recusa_da_trava_avisa_a_ia_com_o_motivo(monkeypatch):
    # DECISAO DO DONO (13/12/2026): a IA precisa saber quando o robo recusou andar,
    # para escolher outra manobra. ANTES DA CORRECAO: a recusa ficava so no log e no
    # evento de obstaculo; nenhum evento dizia o motivo nem a distancia da frente.
    nav = _nav()
    nav._distancia_frontal_atual_cm = 22.0
    enviados = []
    _preparar(nav, monkeypatch, enviados)
    publicados = []

    async def publicar(topico, dados, prioridade=None):
        publicados.append((topico, dados))

    monkeypatch.setattr(nav._event_bus, "publish", publicar)

    await _tentar_segmento(nav)

    recusas = [dados for topico, dados in publicados if topico == "navigation.movimento_recusado"]
    assert len(recusas) == 1
    assert recusas[0]["motivo"] == "obstaculo_frontal"
    assert recusas[0]["distancia_frente_cm"] == 22.0


@pytest.mark.asyncio
async def test_segmento_que_termina_dentro_da_trava_e_recusado(monkeypatch):
    # DECISAO DO DONO (13/12/2026): a trava vale para a parada FINAL, nao so para a
    # distancia de agora. ANTES DA CORRECAO: com a frente a 35,7 cm, um segmento de
    # 15 cm era aceito e terminava a 20,7 cm (dentro dos 25 cm). Foi o caso do
    # teste de aceite de 17:34.
    nav = _nav()
    nav._distancia_frontal_atual_cm = 35.7
    enviados = []
    _preparar(nav, monkeypatch, enviados)

    try:
        await asyncio.wait_for(nav._executar_segmento(0.0, 15.0, 50), timeout=3)
    except asyncio.TimeoutError:
        pass

    assert not any(p.get("comando") == "MOVE_DISTANCE" for p in enviados)


@pytest.mark.asyncio
async def test_segmento_com_folga_de_sobra_continua_andando(monkeypatch):
    # Guarda: com frente livre de sobra o segmento de 15 cm continua sendo mandado.
    nav = _nav()
    nav._distancia_frontal_atual_cm = 200.0
    enviados = []
    _preparar(nav, monkeypatch, enviados)

    await _tentar_segmento(nav)

    assert any(p.get("comando") == "MOVE_DISTANCE" for p in enviados)


async def _pedir_segmento_pela_ia(nav, distancia_cm):
    """O Notebook manda SEGMENTO pelo navigation.comando (passo 3, 13/12/2026)."""
    from orion.kernel.event_bus import Evento

    await nav._ao_receber_comando(
        Evento("navigation.comando", {"acao": "SEGMENTO", "graus": 0.0,
                                      "distancia_cm": distancia_cm,
                                      "velocidade_percent": 50.0})
    )
    tarefa = nav._tarefa_comando
    if tarefa is not None:
        try:
            await asyncio.wait_for(tarefa, timeout=3)
        except asyncio.TimeoutError:
            pass


@pytest.mark.asyncio
async def test_pedido_de_andar_vindo_da_ia_passa_pela_trava(monkeypatch):
    # DECISAO DO DONO (13/12/2026): andar pedido pela IA passa pela trava do Pi.
    # ANTES DA CORRECAO: o Pi nao conhecia o pedido SEGMENTO; nada era recusado nem andado.
    nav = _nav()
    nav._distancia_frontal_atual_cm = 23.0
    enviados = []
    _preparar(nav, monkeypatch, enviados)
    publicados = []

    async def publicar(topico, dados, prioridade=None):
        publicados.append((topico, dados))

    monkeypatch.setattr(nav._event_bus, "publish", publicar)

    await _pedir_segmento_pela_ia(nav, 15.0)

    assert not any(p.get("comando") == "MOVE_DISTANCE" for p in enviados)
    assert any(topico == "navigation.movimento_recusado" for topico, _ in publicados)


@pytest.mark.asyncio
async def test_pedido_de_andar_com_folga_chega_ao_corpo(monkeypatch):
    # Guarda: com frente livre de sobra, o pedido da IA vira MOVE_DISTANCE.
    nav = _nav()
    nav._distancia_frontal_atual_cm = 200.0
    enviados = []
    _preparar(nav, monkeypatch, enviados)

    await _pedir_segmento_pela_ia(nav, 15.0)

    assert any(p.get("comando") == "MOVE_DISTANCE" for p in enviados)


def _setores_lidar(esquerda_cm, direita_cm, frente_cm=20.0):
    """Setores do LiDAR: esquerda = 0 graus, frente = 90 graus, direita = 180 graus."""
    return [
        {"inicio_graus": -30.0, "fim_graus": 30.0, "distancia_cm": esquerda_cm},
        {"inicio_graus": 60.0, "fim_graus": 120.0, "distancia_cm": frente_cm},
        {"inicio_graus": 150.0, "fim_graus": 210.0, "distancia_cm": direita_cm},
    ]


def _gravar_desvios(nav, monkeypatch):
    desvios = []

    async def desviar(lado, mm):
        desvios.append((lado, mm))
        return True

    monkeypatch.setattr(nav, "desviar", desviar)
    return desvios


@pytest.mark.asyncio
async def test_recusa_na_frente_desvia_pelo_lado_mais_livre(monkeypatch):
    # DECISAO DO DONO (13/12/2026): o robo desvia dos obstaculos (frente, esquerda e
    # direita). Com a frente bloqueada, desvia para o lado mais livre.
    # ANTES DA CORRECAO: a recusa parava e nao havia desvio.
    nav = _nav()
    nav._distancia_frontal_atual_cm = 20.0
    nav._setores_lidar = _setores_lidar(esquerda_cm=80.0, direita_cm=30.0)
    enviados = []
    _preparar(nav, monkeypatch, enviados)
    desvios = _gravar_desvios(nav, monkeypatch)

    await _tentar_segmento(nav)

    assert [lado for lado, _ in desvios] == ["ESQUERDA"]


@pytest.mark.asyncio
async def test_recusa_com_os_dois_lados_bloqueados_nao_desvia(monkeypatch):
    # Guarda: sem lado livre de 35 cm, o robo nao desvia (espera a IA decidir).
    nav = _nav()
    nav._distancia_frontal_atual_cm = 20.0
    nav._setores_lidar = _setores_lidar(esquerda_cm=20.0, direita_cm=25.0)
    enviados = []
    _preparar(nav, monkeypatch, enviados)
    desvios = _gravar_desvios(nav, monkeypatch)

    await _tentar_segmento(nav)

    assert desvios == []
