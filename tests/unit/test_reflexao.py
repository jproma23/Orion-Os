"""Consciencia, nivel 2 (2026-11-19): reflexao - o desfecho MEDIDO vira experiencia.

Ate aqui so a navegacao do Pi gravava experiencia. A acao falada era conferida
pelo LiDAR/bussola so no ModuloMissao (que nao e o processo que roda) e, mesmo
la, o resultado sumia em 10 min. O caso que motivou: *"sempre mando 90 graus
ele roda menos de 30"* (dono, 17/11) - o robo nunca soube.
"""

from __future__ import annotations

import asyncio

import pytest
from conftest import FakeTransporte
from test_corpo_agora import _estado

from motion_core.memory.api import MemoryAPI
from motion_core.memory.bridge import PonteMemoria
from motion_core.memory.database import DatabaseManager
from motion_core.memory.experiencias import bloco_experiencias
from orion.communication.service import ComunicacaoService
from orion.kernel.event_bus import EventBus
from orion.mission import corpo_agora
from orion.mission.corpo_agora import FALHOU, FUNCIONOU, CorpoAgora, experiencia
from orion.mission.memory_client import MemoryClient


@pytest.fixture
def rapido(monkeypatch):
    async def dormir(_s):
        return None

    monkeypatch.setattr(corpo_agora.asyncio, "sleep", dormir)


def _desfecho(comando, parametros, antes, depois):
    return CorpoAgora._comparar(comando, parametros, antes, depois)[1]


@pytest.mark.parametrize(
    "comando, graus, rumo_depois, esperado",
    [
        ("TURN_LEFT", 90.0, 335.0, FALHOU),  # 25 graus: o defeito do dono
        ("TURN_LEFT", 90.0, 272.0, FUNCIONOU),  # 88 graus para a esquerda
        ("TURN_RIGHT", 90.0, 88.0, FUNCIONOU),
        ("TURN_RIGHT", 90.0, 300.0, FALHOU),  # girou para o lado ERRADO
        ("TURN_RIGHT", 90.0, 1.0, FALHOU),  # nem girou
    ],
)
def test_giro_medido_pela_bussola(comando, graus, rumo_depois, esperado):
    antes = _estado(rumo=0.0, calibrada=True)
    depois = _estado(rumo=rumo_depois, calibrada=True)
    assert _desfecho(comando, {"graus": graus}, antes, depois) == esperado


@pytest.mark.parametrize(
    "frente_depois, esperado",
    [(172.0, FUNCIONOU), (195.0, FALHOU), (199.0, FALHOU), (140.0, FALHOU)],
)
def test_andar_medido_pelo_lidar(frente_depois, esperado):
    # pedido 30 cm, frente livre 200: 28 ok; 5 pouco; 1 nem saiu; 60 demais
    antes, depois = _estado(frente=200.0), _estado(frente=frente_depois)
    assert _desfecho("MOVE_DISTANCE", {"distancia_cm": 30.0}, antes, depois) == esperado


def test_sem_medida_nao_e_desfecho():
    """Sem bussola calibrada ou sem eco: nao se sabe - e nao se grava."""
    assert _desfecho("TURN_LEFT", {"graus": 90.0}, _estado(), _estado()) is None
    assert _desfecho("MOVE_DISTANCE", {"distancia_cm": 30.0}, None, _estado()) is None


def _conferir(leituras, comando, parametros):
    fila = list(leituras)
    guardadas = []

    async def guardar(dados):
        guardadas.append(dados)

    corpo = CorpoAgora(ler=lambda: fila.pop(0) if len(fila) > 1 else fila[0], ao_conferir=guardar)

    async def enviar():
        return None

    async def rodar():
        await corpo.conferir(comando, parametros, enviar)
        await asyncio.gather(*[t for t in asyncio.all_tasks() if t is not asyncio.current_task()])
        return await corpo.ultimo_movimento()

    ultimo = asyncio.run(rodar())
    return guardadas, ultimo


def test_giro_curto_vira_experiencia_de_falha(rapido):
    guardadas, ultimo = _conferir(
        [_estado(rumo=0.0, calibrada=True), _estado(rumo=335.0, calibrada=True)],
        "TURN_LEFT", {"graus": 90.0},
    )
    assert guardadas == [
        {
            "situacao": "virar_esquerda",
            "o_que_aconteceu": "pedi 90 graus para a esquerda e a bussola mediu 25 graus "
            "para a esquerda.",
            "o_que_funcionou": "",
            "o_que_falhou": "pedi 90 graus para a esquerda e a bussola mediu 25 graus "
            "para a esquerda.",
            "resultado": "falhou",
            "contexto": "acao falada, conferida pelo LiDAR/bussola",
        }
    ]
    assert ultimo.startswith("Seu ultimo movimento, conferido: pedi 90 graus")


def test_sem_bussola_nada_e_guardado(rapido):
    guardadas, _ = _conferir([_estado(), _estado()], "TURN_LEFT", {"graus": 90.0})
    assert guardadas == []


def test_situacao_da_re_e_do_andar():
    assert experiencia("MOVE_DISTANCE", {"distancia_cm": -20}, "x", FALHOU)["situacao"] == (
        "andar_para_tras"
    )
    assert experiencia("MOVE_DISTANCE", {"distancia_cm": 20}, "x", FUNCIONOU)["situacao"] == (
        "andar_para_frente"
    )


@pytest.mark.asyncio
async def test_a_falha_volta_contada_para_a_conversa(tmp_path):
    """Notebook guarda pelo link; o Pi conta; a conversa recebe o numero."""
    bus_nb, bus_pi = EventBus(), EventBus()
    tarefas = [asyncio.create_task(bus_nb.iniciar()), asyncio.create_task(bus_pi.iniciar())]
    nb, pi = ComunicacaoService("mission_core", bus_nb), ComunicacaoService("motion_core", bus_pi)
    a, b = FakeTransporte(), FakeTransporte()
    fila_ab, fila_ba = asyncio.Queue(), asyncio.Queue()
    a._entrada, a.enviar = fila_ba, fila_ab.put
    b._entrada, b.enviar = fila_ab, fila_ba.put
    nb.adicionar_link("motion_core", a)
    pi.adicionar_link("mission_core", b)
    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    api = MemoryAPI(db, bus_pi)
    PonteMemoria(api, pi).registrar(bus_pi)

    cliente = MemoryClient(nb)
    for _ in range(3):
        await cliente.remember(
            "experiencias",
            experiencia("TURN_LEFT", {"graus": 90.0}, "pedi 90 e a bussola mediu 25", FALHOU),
        )
    await cliente.remember(
        "experiencias", experiencia("TURN_RIGHT", {"graus": 90.0}, "mediu 88", FUNCIONOU)
    )
    contexto = await cliente.context(None, sobre="vira para a esquerda")

    assert "virar_esquerda: falhou 3 de 3 vezes" in contexto["experiencias"]
    assert "Falhou por: pedi 90 e a bussola mediu 25" in contexto["experiencias"]
    assert contexto["experiencias"] == bloco_experiencias(await api.lembrar())

    await nb.encerrar()
    await pi.encerrar()
    db.fechar()
    bus_nb.parar()
    bus_pi.parar()
    await asyncio.gather(*tarefas)
