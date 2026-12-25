"""Parada de reflexo (contrato v2, passo 3): para o que anda agora, sem travar o modo."""
import asyncio

import pytest

from conftest import FakeTransporte
from motion_core.navigation.navigation_core import ModoNavegacao, NavigationCore
from orion.communication.service import ComunicacaoService
from orion.kernel.event_bus import Evento, EventBus

CONFIG_MOTION = {"max_speed_percent": 60, "min_front_distance_cm": 25, "mission_timeout_s": 30}
CONFIG_NAVIGATION = {"patrol_scan_before_segment": True, "obstacle_retry_max": 2,
                     "follow_lost_timeout_s": 0.3, "reduced_speed_near_person_percent": 30}


def _nav():
    bus = EventBus()
    comm = ComunicacaoService("motion_core", bus, max_retries=2, ack_timeout_ms=100)
    comm.adicionar_link("hardware_core", FakeTransporte())
    return NavigationCore(bus, comm, CONFIG_MOTION, CONFIG_NAVIGATION)


@pytest.mark.asyncio
async def test_parada_cancela_o_movimento_e_mantem_o_modo():
    nav = _nav()
    nav._modo = ModoNavegacao.EXPLORE
    movimento = asyncio.create_task(asyncio.sleep(60))  # um movimento em curso
    nav._tarefa_comando = movimento
    nav._comando_pendente = {"acao": "EXPLORE"}
    nav.parada_reflexo_ja("visao_chao")
    await asyncio.sleep(0)
    assert movimento.cancelled() or movimento.done()
    assert nav._tarefa_comando is None
    assert nav._comando_pendente is None
    assert nav._modo is ModoNavegacao.EXPLORE  # NAO vira HOLD: o plano da IA pode rodar depois


@pytest.mark.asyncio
async def test_parada_manda_stop_ao_corpo_e_avisa_o_nav2(monkeypatch):
    nav = _nav()
    enviados, publicados = [], []

    async def send(destino, dados, **kwargs):
        enviados.append(dados)

    async def publish(topico, dados, prioridade=None):
        publicados.append(topico)

    monkeypatch.setattr(nav._comm, "send", send)
    monkeypatch.setattr(nav._event_bus, "publish", publish)
    nav.parada_reflexo_ja("visao_chao")
    for _ in range(5):
        await asyncio.sleep(0)
    assert any(d.get("comando") == "STOP" for d in enviados)
    assert "navigation.parar" in publicados


@pytest.mark.asyncio
async def test_o_plano_roda_depois_da_parada_de_reflexo(monkeypatch):
    nav = _nav()
    nav._modo = ModoNavegacao.EXPLORE
    nav.parada_reflexo_ja("visao_chao")
    await asyncio.sleep(0)
    chamadas = []

    async def girar(graus, sentido, velocidade_percent=None):
        chamadas.append(("GIRAR", graus, sentido))

    async def goto(graus, distancia_cm, velocidade_percent=None):
        chamadas.append(("ANDAR", distancia_cm))
        return True

    monkeypatch.setattr(nav, "girar", girar)
    monkeypatch.setattr(nav, "executar_goto", goto)
    await nav._despachar_comando({"acao": "PLANO_CHAO",
                                  "passos": [["GIRAR", 45, "DIREITA"], ["ANDAR", 20], ["PARAR"]]})
    assert chamadas == [("GIRAR", 45, "DIREITA"), ("ANDAR", 20.0)]


@pytest.mark.asyncio
async def test_a_parada_entra_pela_fila_mesmo_com_movimento_em_curso():
    nav = _nav()
    nav._modo = ModoNavegacao.EXPLORE
    movimento = asyncio.create_task(asyncio.sleep(60))
    nav._tarefa_comando = movimento
    await nav._ao_receber_comando(Evento("navigation.comando",
                                         {"acao": "PARADA_REFLEXO", "origem": "visao_chao"}))
    await asyncio.sleep(0)
    assert movimento.cancelled() or movimento.done()


@pytest.mark.asyncio
async def test_chao_com_frente_livre_nao_cancela_o_movimento(monkeypatch):
    # DECISAO DO DONO (13/12/2026, 17:03): obstaculo so no chao + LiDAR livre ->
    # desviar devagar, SEM parar. ANTES DA CORRECAO: a parada de reflexo do chao
    # cancelava o movimento em curso mesmo com a frente livre (7 paradas desde 16h).
    nav = _nav()
    monkeypatch.setattr(nav, "_obstaculo_a_frente", lambda: False)
    monkeypatch.setattr(nav, "frente_desconhecida", lambda: False)
    nav._modo = ModoNavegacao.EXPLORE
    movimento = asyncio.create_task(asyncio.sleep(60))
    nav._tarefa_comando = movimento
    nav._comando_pendente = {"acao": "EXPLORE"}

    nav.parada_reflexo_ja("visao_chao")
    await asyncio.sleep(0)

    assert not movimento.cancelled()
    assert nav._tarefa_comando is movimento
    movimento.cancel()


@pytest.mark.asyncio
async def test_chao_com_obstaculo_confirmado_pelo_lidar_ainda_para(monkeypatch):
    # Guarda: obstaculo que o LiDAR tambem ve na frente continua parando o movimento.
    nav = _nav()
    monkeypatch.setattr(nav, "_obstaculo_a_frente", lambda: True)
    nav._modo = ModoNavegacao.EXPLORE
    movimento = asyncio.create_task(asyncio.sleep(60))
    nav._tarefa_comando = movimento
    nav._comando_pendente = {"acao": "EXPLORE"}

    nav.parada_reflexo_ja("visao_chao")
    await asyncio.sleep(0)

    assert movimento.cancelled() or movimento.done()


@pytest.mark.asyncio
async def test_chao_sem_medida_do_lidar_ainda_para(monkeypatch):
    # Guarda: sem medida confiavel da frente, NAO e "livre": a parada continua.
    nav = _nav()
    monkeypatch.setattr(nav, "frente_desconhecida", lambda: True)
    nav._modo = ModoNavegacao.EXPLORE
    movimento = asyncio.create_task(asyncio.sleep(60))
    nav._tarefa_comando = movimento
    nav._comando_pendente = {"acao": "EXPLORE"}

    nav.parada_reflexo_ja("visao_chao")
    await asyncio.sleep(0)

    assert movimento.cancelled() or movimento.done()
