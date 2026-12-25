"""Trava do LiDAR (contrato v2, passo 4): ela NAO recusa nem para mais nada.

O LiDAR mede e informa; quem decide o movimento e a IA, com a camera. A classe
so guarda qual movimento esta em curso, que a varredura ao andar le.
"""
import pytest

from motion_core.navigation.trava_lidar import FRENTE, GIRO, TravaLidar, sentido_do_comando
from orion.kernel.event_bus import Evento, EventBus


def _raios(frente_cm: float = 200.0) -> list[float]:
    raios = [200.0] * 360  # livre por todo lado
    raios[90] = frente_cm  # 90 graus = frente
    return raios


def test_sentido_de_cada_comando():
    assert sentido_do_comando({"comando": "MOVE_FORWARD"}) == FRENTE
    assert sentido_do_comando({"comando": "TURN_LEFT"}) == GIRO
    assert sentido_do_comando({"comando": "STOP"}) is None


@pytest.mark.asyncio
async def test_comando_nunca_e_recusado_mesmo_com_obstaculo_na_frente():
    trava = TravaLidar(EventBus())
    await trava._ao_receber_scan(Evento("lidar.scan", {"raios_cm": _raios(frente_cm=10.0)}))
    assert trava.observar_comando({"comando": "MOVE_FORWARD"}) is None


def test_movimento_em_curso_e_marcado_para_a_varredura():
    trava = TravaLidar(EventBus())
    trava.observar_comando({"comando": "MOVE_FORWARD"})
    assert trava.sentido_em_curso == FRENTE
    trava.observar_comando({"comando": "STOP"})
    assert trava.sentido_em_curso is None


@pytest.mark.asyncio
async def test_obstaculo_no_meio_do_avanco_so_e_informado():
    trava = TravaLidar(EventBus())
    trava.observar_comando({"comando": "MOVE_FORWARD"})
    await trava._ao_receber_scan(Evento("lidar.scan", {"raios_cm": _raios(frente_cm=8.0)}))
    assert trava.sentido_em_curso == FRENTE  # o movimento segue: nada para o robo


def test_nao_ha_mais_watchdog_nem_parada_ligada():
    assert not hasattr(TravaLidar, "vigiar")
    assert not hasattr(TravaLidar, "ligar_parada")
    assert not hasattr(TravaLidar, "motivo_recusa")


def test_tetos_cortam_velocidade_distancia_e_giro():
    """Tetos da auditoria de 15/12, com a velocidade do dono (70%, 22/11)."""
    trava = TravaLidar(EventBus())
    payload = {"comando": "MOVE_DISTANCE", "distancia_cm": 5000, "velocidade_percent": 100}
    assert trava.observar_comando(payload) is None
    assert payload["distancia_cm"] == 300 and payload["velocidade_percent"] == 70
    giro = {"comando": "TURN_LEFT", "graus": 5000, "velocidade_percent": 60}
    assert trava.observar_comando(giro) is None
    assert giro["graus"] == 720 and giro["velocidade_percent"] == 60
    assert trava.observar_comando({"comando": "MOVE_DISTANCE", "distancia_cm": float("nan")})
