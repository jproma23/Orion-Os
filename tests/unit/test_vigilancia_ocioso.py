"""Vigilancia de obstaculo: so avisa com o robo ANDANDO (decisao do dono, 13/12/2026).

Parado (IDLE) a distancia de desvio nao dispara aviso nem pressa da IA.
"""
import asyncio
from types import SimpleNamespace

from motion_core.behavior.comportamentos import TOPICO_RECONSIDERAR, VigilanciaObstaculo
from orion.kernel.event_bus import Evento, EventBus


def _vigilancia(estado_hardware, frente_cm):
    avisos = []
    bus = EventBus()

    async def publicar(topico, dados, prioridade=None):
        avisos.append(topico)

    bus.publish = publicar
    retrato = SimpleNamespace(obstaculo_frente_cm=frente_cm, estado_hardware=estado_hardware)
    vig = VigilanciaObstaculo(bus, ler_retrato=lambda: retrato, relogio=lambda: 1000.0)
    return vig, avisos


def test_parado_nao_avisa_obstaculo_mesmo_perto():
    # ANTES DA CORRECAO: com o robo IDLE, qualquer leitura de obstaculo disparava aviso
    # e pressa da IA (log de 17:39 e 17:51 de 13/12, robo parado).
    vig, avisos = _vigilancia("IDLE", 10.0)
    asyncio.run(vig._ao_receber_lidar(Evento("lidar.scan", {})))
    assert TOPICO_RECONSIDERAR not in avisos


def test_andando_com_obstaculo_perto_continua_avisando():
    # Guarda: andando, o aviso de obstaculo continua valendo.
    vig, avisos = _vigilancia("EXECUTING_MISSION", 10.0)
    asyncio.run(vig._ao_receber_lidar(Evento("lidar.scan", {})))
    assert TOPICO_RECONSIDERAR in avisos
