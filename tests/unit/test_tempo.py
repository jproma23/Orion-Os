"""Consciencia - nocao de TEMPO (2026-11-19): ele sabe que dia, mes, ano e hora sao.

Ate aqui o prompt nao levava a data nem a hora ("o modelo nao sabe que horas
sao", anotado no proprio planner): o diario dizia "as 09:12 vi o Bruno" e a IA
nao sabia se eram 09:15 ou 22:00, nem ha quanto tempo nao falava com alguem.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from test_mission_planner import AiManagerFalso, MemoryClientFalso

from orion.mission.ai_manager import AiManager
from orion.mission.grounding import bloco_tempo, ha_quanto, montar_contexto, periodo_do_dia
from orion.mission.mission_planner import MissionPlanner

AGORA = datetime(2026, 11, 19, 14, 32)  # quinta-feira, tarde


def _utc(local: datetime) -> str:
    return local.astimezone(UTC).isoformat()


def test_data_por_extenso_com_dia_mes_e_ano():
    bloco = bloco_tempo(AGORA)
    assert "hoje é quinta-feira, 19 de novembro de 2026 (19/11/2026)" in bloco
    assert "agora são 14:32, tarde" in bloco
    assert "sábado, 21 de novembro de 2026" in bloco_tempo(datetime(2026, 11, 21, 9, 0))


@pytest.mark.parametrize(
    "hora, periodo", [(3, "madrugada"), (8, "manhã"), (15, "tarde"), (21, "noite")]
)
def test_periodo_do_dia(hora, periodo):
    assert periodo_do_dia(hora) == periodo


@pytest.mark.parametrize(
    "segundos, texto",
    [(30, "agora há pouco"), (600, "há 10 min"), (3 * 3600, "há 3 h"), (30 * 3600, "há 1 dia"),
     (3 * 86400, "há 3 dias"), (21 * 86400, "há 3 semanas"), (90 * 86400, "há 3 meses")],
)
def test_ha_quanto(segundos, texto):
    assert ha_quanto(segundos) == texto


def test_ligado_e_ultima_conversa():
    bloco = bloco_tempo(
        AGORA,
        ligado_desde=datetime(2026, 11, 19, 11, 30),
        ultima_conversa=datetime(2026, 11, 17, 20, 1),
        com_quem="João Paulo",
    )
    assert "estou ligado desde 19/11/2026 11:30 (3 h)" in bloco
    assert "a última conversa com João Paulo foi anteontem (17/11/2026 20:01)" in bloco


@pytest.mark.parametrize(
    "ultima, texto",
    [(datetime(2026, 11, 19, 11, 32), "hoje, há 3 h"), (datetime(2026, 11, 18, 23, 50), "ontem"),
     (datetime(2026, 11, 10, 9, 0), "há 9 dias")],
)
def test_ultima_conversa_pelo_calendario(ultima, texto):
    assert f"foi {texto} (" in bloco_tempo(AGORA, ultima_conversa=ultima)


def test_instante_no_futuro_nao_vira_bobagem():
    futuro = datetime(2026, 11, 20, 8, 0)
    bloco = bloco_tempo(AGORA, ligado_desde=futuro, ultima_conversa=futuro)
    assert "ligado desde" not in bloco and "última conversa" not in bloco


def test_sem_conversa_anterior_ele_nao_finge_lembrar():
    bloco = bloco_tempo(AGORA, com_quem="Mara")
    assert "não tenho registro de conversa anterior com Mara" in bloco
    assert "não diga que se lembra" in bloco


@pytest.mark.asyncio
async def test_planner_leva_o_agora_ate_o_prompt(tmp_path):
    memoria = MemoryClientFalso(contexto={
        "pessoa": {"nome": "João Paulo"},
        "conversas_recentes": [
            {"papel": "usuario", "texto": "boa noite",
             "timestamp": _utc(datetime(2026, 11, 17, 20, 0))},
            {"papel": "robo", "texto": "Boa noite!",
             "timestamp": _utc(datetime(2026, 11, 17, 20, 1))},
        ],
    })
    planner = MissionPlanner(ai_manager=AiManagerFalso(), memory_client=memoria)
    planner._agora_local = lambda: AGORA
    planner._ligado_em = datetime(2026, 11, 19, 14, 0)
    contexto = await planner._consultar_contexto(1, "oi, lembra de mim?")
    assert "a última conversa com João Paulo foi anteontem (17/11/2026 20:01)" in contexto["tempo"]
    assert "estou ligado desde 19/11/2026 14:00 (32 min)" in contexto["tempo"]

    caminho = tmp_path / "prompt.txt"
    caminho.write_text("Voce e o Atom.", encoding="utf-8")
    prompt = AiManager(caminho_prompt_sistema=caminho)._montar_prompt_sistema(contexto)
    assert "AGORA (relógio do sistema)" in prompt
    # o AGORA vem antes do diario: o "as 09:12" do diario so faz sentido depois dele
    assert prompt.index("AGORA (relógio do sistema)") < prompt.index("TUDO O QUE EU VI HOJE")
    # e cada fala da conversa recente leva a data completa
    assert "- (17/11/2026 20:00) usuario: boa noite" in prompt


def test_montar_contexto_sem_tempo_continua_igual():
    assert "AGORA (relógio" not in montar_contexto()


# D8 (2026-11-21): "qual foi o ultimo dia antes de hoje?" - as conversas
# recentes eram todas de hoje, e a IA inventou que os registros se perderam.


def test_ultima_conversa_antes_de_hoje_entra_no_agora():
    bloco = bloco_tempo(
        AGORA,
        ultima_conversa=datetime(2026, 11, 19, 14, 0),
        antes_de_hoje=datetime(2026, 11, 15, 21, 42),
    )
    assert "antes de hoje, a última conversa foi há 4 dias (15/11/2026 21:42)" in bloco


def test_sem_conversa_antes_de_hoje_ele_diz_que_nao_ha():
    bloco = bloco_tempo(AGORA, ultima_conversa=datetime(2026, 11, 19, 14, 0), antes_de_hoje=None)
    assert "antes de hoje não há nenhuma conversa registrada" in bloco


def test_pi_antigo_sem_a_chave_nao_inventa_linha():
    bloco = bloco_tempo(AGORA, ultima_conversa=datetime(2026, 11, 19, 14, 0))
    assert "antes de hoje" not in bloco


@pytest.mark.asyncio
async def test_planner_leva_o_dia_anterior_do_pi_ao_agora():
    memoria = MemoryClientFalso(contexto={
        "conversas_recentes": [
            {"papel": "usuario", "texto": "oi", "timestamp": _utc(datetime(2026, 11, 19, 14, 0))},
        ],
        "ultima_conversa_antes_de_hoje": _utc(datetime(2026, 11, 15, 21, 42)),
    })
    planner = MissionPlanner(ai_manager=AiManagerFalso(), memory_client=memoria)
    planner._agora_local = lambda: AGORA
    contexto = await planner._consultar_contexto(None, "qual foi o último dia antes de hoje?")
    assert "antes de hoje, a última conversa foi há 4 dias (15/11/2026 21:42)" in contexto["tempo"]
