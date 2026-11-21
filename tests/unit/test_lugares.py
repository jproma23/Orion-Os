"""Consciencia - nocao de ESPACO (2026-11-19): o comodo pelo que a camera ve.

A posicao do encoder zera a cada boot e o mapa do Nav2 so localiza com o
container ligado: "estou na sala" por coordenada seria chute com cara de medida.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from test_mission_planner import AiManagerFalso

from orion.kernel.event_bus import EventBus, Evento
from orion.mission.ai_manager import AiManager
from orion.mission.diario import _descrever
from orion.mission.lugares import JANELA_S, Lugares, no_ou_na
from orion.mission.mission_planner import MissionPlanner


class _Memoria:
    def __init__(self, ambientes=None):
        self.gravados: list[tuple[str, dict]] = []
        self._ambientes = ambientes or []

    async def remember(self, categoria, dados):
        self.gravados.append((categoria, dados))
        return len(self.gravados)

    async def recall(self, categoria, filtro=None, limite=20, **_):
        return self._ambientes if categoria == "ambientes" else []


def _lugares(memoria=None):
    relogio = [1000.0]
    return Lugares(EventBus(), memoria=memoria, agora=lambda: relogio[0]), relogio


async def _ve(lugares, *classes, confianca=0.9):
    for classe in classes:
        dados = {"classe": classe, "confianca": confianca}
        await lugares._ao_ver(Evento("vision.object_detected", dados))


@pytest.mark.asyncio
async def test_sofa_e_televisao_e_a_sala_e_vem_com_o_porque():
    lugares, _ = _lugares()
    await _ve(lugares, "couch", "tv")
    assert lugares.onde_estou()["lugar"] == "sala"
    bloco = lugares.bloco()
    assert "provavelmente na sala - vi" in bloco and "sofá" in bloco and "televisão" in bloco
    assert "palpite" in bloco


@pytest.mark.asyncio
async def test_cama_e_o_quarto_com_o_artigo_certo():
    lugares, _ = _lugares()
    await _ve(lugares, "bed")
    assert "provavelmente no quarto" in lugares.bloco()
    assert no_ou_na("sala de jantar") == "na sala de jantar"


@pytest.mark.asyncio
async def test_sem_evidencia_velha_ou_duvidosa_ele_nao_sabe():
    lugares, relogio = _lugares()
    assert "não sei em que cômodo estou" in lugares.bloco()
    await _ve(lugares, "bed", confianca=0.3)  # duvidoso
    assert lugares.onde_estou() is None
    await _ve(lugares, "bed")
    relogio[0] += JANELA_S + 1  # visto ha muito tempo
    assert lugares.onde_estou() is None


@pytest.mark.asyncio
async def test_empate_e_nao_sei():
    lugares, _ = _lugares()
    await _ve(lugares, "bed", "toilet")  # quarto 1 x banheiro 1
    assert lugares.onde_estou() is None


@pytest.mark.asyncio
async def test_o_dono_ensina_e_ele_reconhece_depois():
    memoria = _Memoria()
    lugares, relogio = _lugares(memoria)
    await _ve(lugares, "laptop", "book")
    resposta = await lugares.aprender("o escritório")
    assert resposta.startswith("Guardei: aqui é o escritório.")
    assert memoria.gravados[0][0] == "ambientes"
    assert json.loads(memoria.gravados[0][1]["descricao"]) == ["book", "laptop"]

    relogio[0] += JANELA_S + 1  # saiu dali; depois volta e ve o notebook
    await _ve(lugares, "laptop")
    assert lugares.onde_estou()["lugar"] == "escritório"


@pytest.mark.asyncio
async def test_ensinar_sem_ver_nada_nao_guarda_vazio():
    memoria = _Memoria()
    lugares, _ = _lugares(memoria)
    assert "Ainda não vejo nada aqui" in await lugares.aprender("cozinha")
    assert memoria.gravados == []


@pytest.mark.asyncio
async def test_lugares_ensinados_voltam_do_pi_depois_do_boot():
    memoria = _Memoria(ambientes=[{"nome": "garagem", "descricao": json.dumps(["car"])}])
    lugares, _ = _lugares(memoria)
    await lugares.carregar()
    await _ve(lugares, "car")
    assert lugares.onde_estou()["lugar"] == "garagem"


@pytest.mark.asyncio
async def test_a_passagem_vai_ao_diario_uma_vez_e_ele_lembra():
    memoria = _Memoria()
    lugares, _ = _lugares(memoria)
    await _ve(lugares, "refrigerator", "sink", "refrigerator")
    passagens = [d for c, d in memoria.gravados if c == "eventos"]
    assert len(passagens) == 1
    assert _descrever({"tipo": "lugar", "payload_json": passagens[0]["payload_json"]}) == (
        "estive na cozinha"
    )


@pytest.mark.asyncio
async def test_planner_leva_onde_estou_ao_prompt_e_nomeia_pela_fala(tmp_path):
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    memoria = _Memoria()
    lugares = Lugares(bus, memoria=memoria)
    await bus.publish("vision.object_detected", {"classe": "couch", "confianca": 0.9})
    await bus.publish("vision.object_detected", {"classe": "tv", "confianca": 0.9})
    await bus.aguardar_fila_vazia()

    planner = MissionPlanner(ai_manager=AiManagerFalso("#acao:nomear_lugar sala de tv"))
    planner.registrar_lugares(lugares)
    contexto = await planner._consultar_contexto(None, "onde você está?")
    caminho = tmp_path / "prompt.txt"
    caminho.write_text("Voce e o Atom.", encoding="utf-8")
    prompt = AiManager(caminho_prompt_sistema=caminho)._montar_prompt_sistema(contexto)
    assert "ONDE ESTOU (pelo que a câmera vê): provavelmente na sala" in prompt

    resposta = await planner.processar("aqui é a sala de tv")
    assert resposta.startswith("Guardei: aqui é a sala de tv.")
    assert ("ambientes", {"nome": "sala de tv", "descricao": json.dumps(["couch", "tv"])}) in (
        memoria.gravados
    )
    bus.parar()
    await tarefa


class _MemoriaQueSobeDepois(_Memoria):
    """O enlace com o Pi ainda subindo: as primeiras leituras falham."""

    def __init__(self, falhas, ambientes):
        super().__init__(ambientes=ambientes)
        self.falhas = falhas
        self.chamadas = 0

    async def recall(self, categoria, filtro=None, limite=20, **_):
        self.chamadas += 1
        if self.chamadas <= self.falhas:
            raise RuntimeError("Sem rota conhecida para 'motion_core'")
        return await super().recall(categoria, filtro, limite)


@pytest.mark.asyncio
async def test_lugares_insistem_ate_o_enlace_subir():
    """D16 (2026-11-21): uma tentativa so, no segundo em que o enlace subia -
    5 falhas em dois dias, e ele esquecia a cozinha ate reiniciar de novo."""
    memoria = _MemoriaQueSobeDepois(2, [{"nome": "garagem", "descricao": json.dumps(["car"])}])
    lugares, _ = _lugares(memoria)
    assert await lugares.carregar(tentativas=5, intervalo_s=0.0) is True
    assert memoria.chamadas == 3
    await _ve(lugares, "car")
    assert lugares.onde_estou()["lugar"] == "garagem"


@pytest.mark.asyncio
async def test_lugares_desistem_sem_derrubar_nada():
    memoria = _MemoriaQueSobeDepois(99, [])
    lugares, _ = _lugares(memoria)
    assert await lugares.carregar(tentativas=3, intervalo_s=0.0) is False
    assert memoria.chamadas == 3
