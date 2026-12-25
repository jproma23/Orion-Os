"""Consciencia, nivel 1 (2026-11-19): o que ele MEDIU de si chega a conversa.

Ate aqui o inventario do Pi chegava ao Notebook a cada 5 min e so era usado
quando pediam "ver os meus sistemas". No resto da conversa, o que o robo
"sabia" de si era a lista fixa do prompt.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from orion.kernel.event_bus import EventBus
from orion.mission.mission_planner import MissionPlanner
from orion.mission.sistema import INVENTARIO_ANTIGO_S, SEM_AUTOPERCEPCAO, ControleSistema

from test_mission_planner import AiManagerFalso

INVENTARIO = (
    "MEUS SISTEMAS POR DENTRO (fofao-pi, 2026-11-19 10:00:00):\n"
    "- codigo: consciencia em abc1234\n"
    "- USB (1): LiDAR STL-50B2\n"
    "- barramentos I2C: i2c-1\n"
    "- temperatura: 61 C\n"
    "- memoria: 2100 MB livres de 3800 MB\n"
    "- MPU6050: aceleracao_g (0.0, 0.0, 1.0)"
)


async def _nada(*_):
    return None


def _controle(relogio):
    return ControleSistema(EventBus(), _nada, _nada, agora=lambda: relogio[0])


async def _chega(texto=INVENTARIO):
    """O inventario chega PELO BARRAMENTO, como vem do Pi (repassado)."""
    bus = EventBus()
    relogio = [1000.0]
    controle = ControleSistema(bus, _nada, _nada, agora=lambda: relogio[0])


    tarefa = asyncio.create_task(bus.iniciar())
    await bus.publish("sistema.inventario", {"texto": texto})
    await bus.aguardar_fila_vazia()
    bus.parar()
    await tarefa
    return controle, relogio


def test_sem_medicao_ele_diz_que_nao_sabe():
    controle = _controle([0.0])
    assert controle.autopercepcao() == SEM_AUTOPERCEPCAO
    assert "NÃO sei" in SEM_AUTOPERCEPCAO


@pytest.mark.asyncio
async def test_o_que_o_pi_mediu_vai_para_a_conversa_com_a_idade():
    controle, relogio = await _chega()
    relogio[0] += 3 * 60
    texto = controle.autopercepcao()
    assert texto.startswith("O QUE EU MEDI DE MIM (no Raspberry, há 3 min")
    for medido in ("LiDAR STL-50B2", "temperatura: 61 C", "MPU6050", "abc1234"):
        assert medido in texto
    assert "MEUS SISTEMAS POR DENTRO" not in texto
    assert "ANTIGA" not in texto


@pytest.mark.asyncio
async def test_medicao_velha_vai_marcada_como_antiga():
    controle, relogio = await _chega()
    relogio[0] += INVENTARIO_ANTIGO_S
    assert "medição ANTIGA" in controle.autopercepcao()


@pytest.mark.asyncio
async def test_inventario_vazio_nao_vira_medicao():
    controle, _ = await _chega(texto="MEUS SISTEMAS POR DENTRO (fofao-pi, ?):")
    assert controle.autopercepcao() == SEM_AUTOPERCEPCAO


@pytest.mark.asyncio
async def test_planner_leva_a_autopercepcao_ate_o_prompt(tmp_path: Path):
    controle, _ = await _chega()
    planner = MissionPlanner(ai_manager=AiManagerFalso())
    planner.registrar_autopercepcao(controle.autopercepcao)
    contexto = await planner._consultar_contexto(None, "qual a sua temperatura?")
    assert "temperatura: 61 C" in contexto["autopercepcao"]

    from orion.mission.ai_manager import AiManager

    caminho = tmp_path / "prompt.txt"
    caminho.write_text("Voce e o Atom.", encoding="utf-8")
    prompt = AiManager(caminho_prompt_sistema=caminho)._montar_prompt_sistema(contexto)
    assert "O QUE EU MEDI DE MIM" in prompt and "temperatura: 61 C" in prompt


def test_humor_e_declarado_como_estado_calculado():
    from orion.mission.humor import CURIOSO, EstadoHumor

    linha = EstadoHumor(CURIOSO, 0.8, "parado ha 20 min").linha_para_prompt()
    assert "não um sentimento como o de uma pessoa" in linha


def test_prompt_de_verdade_estende_o_nao_invente_a_ele_mesmo():
    texto = (Path(__file__).parents[2] / "config" / "prompt_sistema.txt").read_text(
        encoding="utf-8"
    )
    assert "A mesma regra vale para VOCÊ MESMO" in texto
    assert "O QUE EU MEDI DE MIM" in texto  # o nome do bloco bate com o codigo
    assert "não se lembra" in texto


def test_relogio_padrao_e_monotonic():
    # o relogio padrao nao pode ser o de parede: ajuste de hora nao envelhece medicao
    controle = ControleSistema(EventBus(), _nada, _nada)
    assert controle._agora is time.monotonic
