"""Consciencia, nivel 2 (2026-11-19): lembrar de OUTRO dia - ou dizer que nao lembra.

Dono: *"quando faltar uma lembranca, Atom podera dizer que nao se recorda. Nao
devera inventar uma experiencia para preencher a memoria."* Ate aqui so existia
o hoje: "o que fizemos ontem?" chegava a IA sem bloco nenhum sobre ontem.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import FakeTransporte

from motion_core.memory.api import MemoryAPI
from motion_core.memory.bridge import PonteMemoria
from motion_core.memory.database import DatabaseManager
from orion.communication.service import ComunicacaoService
from orion.kernel.event_bus import EventBus
from orion.mission.diario import (
    ORIGEM,
    TIPO_PEDIDO_OUVIDO,
    TIPO_PESSOA_VISTA,
    DiarioObservacoes,
    dia_lembrado,
)
from orion.mission.grounding import bloco_lembranca
from orion.mission.memory_client import MemoryClient
from orion.mission.mission_planner import MissionPlanner

HOJE = date(2026, 11, 19)  # uma quinta-feira


def _local_utc(dia: date, hora: int, minuto: int = 0) -> str:
    """Um instante de hora LOCAL, gravado como o banco grava (ISO-UTC)."""
    return datetime(dia.year, dia.month, dia.day, hora, minuto).astimezone(UTC).isoformat()


# ---------------------------------------------------------------- que dia?


@pytest.mark.parametrize(
    "frase, esperado",
    [
        ("o que a gente fez ontem?", date(2026, 11, 18)),
        ("e anteontem, quem veio?", date(2026, 11, 17)),
        ("na segunda quem passou aqui?", date(2026, 11, 16)),
        ("o que conversamos na terça-feira?", date(2026, 11, 17)),
        ("quinta passada o Kamal brincou?", date(2026, 11, 12)),  # hoje e quinta
        ("no domingo você viu a Mara?", date(2026, 11, 16) - timedelta(days=1)),
        ("lembra do dia 15?", date(2026, 11, 15)),
        ("e no dia 25?", date(2026, 10, 25)),  # dia 25 ainda nao chegou: o de outubro
        ("o que houve em 02/11?", date(2026, 11, 2)),
        ("e em 24/12?", date(2025, 12, 24)),
    ],
)
def test_dia_da_pergunta(frase, esperado):
    assert dia_lembrado(frase, HOJE) == esperado


@pytest.mark.parametrize(
    "frase",
    [
        "o que você viu hoje?",
        "pela segunda vez eu te peço",  # ordinal, nao dia da semana
        "anda 20 cm para frente",
        "semana passada foi corrida",  # nao e UM dia: nada de palpite
        "lembra do dia 31/02?",  # nao e data
        "me dá 5 minutos",
    ],
)
def test_frase_sem_dia_anterior_nao_vira_lembranca(frase):
    assert dia_lembrado(frase, HOJE) is None


# ---------------------------------------------------------------- o bloco


def test_sem_registro_ele_diz_que_nao_se_lembra():
    bloco = bloco_lembranca({"dia": date(2026, 11, 18), "ok": True}, HOJE)
    assert bloco.startswith("O QUE EU REGISTREI ONTEM (quarta, 18/11):")
    assert "não tenho NENHUM registro" in bloco and "não crie uma lembrança" in bloco


def test_memoria_fora_do_ar_nao_vira_nada_aconteceu():
    bloco = bloco_lembranca({"dia": date(2026, 11, 17), "ok": False}, HOJE)
    assert "NÃO CONSEGUI LER" in bloco and "não é que nada aconteceu" in bloco
    assert "NENHUM registro" not in bloco


def test_com_registro_ele_lembra_e_avisa_que_e_tudo():
    lembranca = {
        "dia": date(2026, 11, 12),
        "ok": True,
        "vistas": [{"quando": "09:10", "o_que": "vi Kamal"}],
        "conversas": [{"quando": "09:12", "o_que": 'me disseram: "bom dia"'}],
    }
    bloco = bloco_lembranca(lembranca, HOJE)
    assert "HÁ 7 DIAS (quinta, 12/11)" in bloco
    assert "às 09:10: vi Kamal" in bloco and 'me disseram: "bom dia"' in bloco
    assert "isto é TUDO" in bloco


# ---------------------------------------------------------------- o diario


class _MemoriaVelha:
    """Um Pi de versao VELHA: ignora o periodo e devolve os mais recentes."""

    def __init__(self, eventos, conversas, explodir=False):
        self.eventos, self.conversas, self.explodir = eventos, conversas, explodir

    async def recall(self, categoria, filtro=None, limite=20, periodo=None):
        if self.explodir:
            raise RuntimeError("Pi fora do ar")
        return list(self.eventos if categoria == "eventos" else self.conversas)[:limite]


def _evento(tipo, quando, **dados):
    return {"origem": ORIGEM, "tipo": tipo, "payload_json": json.dumps(dados), "timestamp": quando}


@pytest.mark.asyncio
async def test_so_entra_o_que_e_daquele_dia_mesmo_com_pi_velho():
    ontem, hoje = date(2026, 11, 18), HOJE
    memoria = _MemoriaVelha(
        eventos=[
            _evento(TIPO_PESSOA_VISTA, _local_utc(hoje, 8), nome="Mara"),
            _evento(TIPO_PEDIDO_OUVIDO, _local_utc(ontem, 20), texto="toca uma musica"),
            _evento(TIPO_PESSOA_VISTA, _local_utc(ontem, 19, 30), nome="Kamal"),
        ],
        conversas=[
            {"papel": "robo", "texto": "Vou tocar samba.", "timestamp": _local_utc(ontem, 20, 1)},
            {"papel": "usuario", "texto": "toca uma musica", "timestamp": _local_utc(ontem, 20)},
        ],
    )
    lembranca = await DiarioObservacoes(EventBus(), memoria).lembrar_dia(ontem)
    assert lembranca["ok"] is True
    assert lembranca["vistas"] == [{"quando": "19:30", "o_que": "vi Kamal"}]
    assert [c["o_que"] for c in lembranca["conversas"]] == [
        'me disseram: "toca uma musica"',
        'eu disse: "Vou tocar samba."',
    ]


@pytest.mark.asyncio
async def test_memoria_que_falha_e_dita_como_falha():
    memoria = _MemoriaVelha([], [], explodir=True)
    lembranca = await DiarioObservacoes(EventBus(), memoria).lembrar_dia(date(2026, 11, 18))
    assert lembranca["ok"] is False


# ---------------------------------------------------------------- ponta a ponta


@pytest.mark.asyncio
async def test_ontem_atravessa_o_link_ate_o_banco_do_pi_e_volta(tmp_path):
    """Banco de verdade no "Pi", ponte, link e cliente no "Notebook"."""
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

    ontem = date(2026, 11, 18)
    for quando, nome in ((_local_utc(ontem, 10), "Mara"), (_local_utc(HOJE, 9), "Kamal")):
        await api.remember(
            "eventos",
            {"origem": ORIGEM, "tipo": TIPO_PESSOA_VISTA,
             "payload_json": json.dumps({"nome": nome}), "timestamp": quando},
        )
    # 40 registros de HOJE depois: sem o periodo, ontem sairia da janela
    for i in range(40):
        await api.remember(
            "eventos",
            {"origem": ORIGEM, "tipo": TIPO_PESSOA_VISTA,
             "payload_json": json.dumps({"nome": f"p{i}"}), "timestamp": _local_utc(HOJE, 10)},
        )

    diario = DiarioObservacoes(bus_nb, MemoryClient(nb))
    planner = MissionPlanner(ai_manager=None, diario=diario)
    planner._hoje = lambda: HOJE
    contexto = await planner._consultar_contexto(None, "quem você viu ontem?")

    assert "O QUE EU REGISTREI ONTEM (quarta, 18/11):" in contexto["lembranca"]
    assert "vi Mara" in contexto["lembranca"] and "Kamal" not in contexto["lembranca"]

    sem_dia = await planner._consultar_contexto(None, "quem você viu?")
    assert "lembranca" not in sem_dia

    await nb.encerrar()
    await pi.encerrar()
    db.fechar()
    bus_nb.parar()
    bus_pi.parar()
    await asyncio.gather(*tarefas)


def test_prompt_leva_a_lembranca(tmp_path):
    from orion.mission.ai_manager import AiManager

    caminho = tmp_path / "prompt.txt"
    caminho.write_text("Voce e o Atom.", encoding="utf-8")
    bloco = bloco_lembranca({"dia": date(2026, 11, 18), "ok": True}, HOJE)
    prompt = AiManager(caminho_prompt_sistema=caminho)._montar_prompt_sistema({"lembranca": bloco})
    assert "O QUE EU REGISTREI ONTEM" in prompt


# ---------------------------------------------------------------- e o hoje


class _DiarioQueFalha:
    async def observacoes_de_hoje(self, sem_o_pedido="", levantar_se_falhar=False):
        if levantar_se_falhar:
            raise RuntimeError("Pi fora do ar")
        return []


@pytest.mark.asyncio
async def test_hoje_com_a_memoria_fora_nao_vira_nada_aconteceu(tmp_path):
    """O mesmo buraco no HOJE: memoria fora do ar dizia "nada aconteceu hoje"."""
    from orion.mission.ai_manager import AiManager

    planner = MissionPlanner(ai_manager=None, diario=_DiarioQueFalha())
    contexto = await planner._consultar_contexto(None, "quem veio aqui hoje?")
    assert contexto.get("diario_ilegivel") is True and "observacoes" not in contexto

    caminho = tmp_path / "prompt.txt"
    caminho.write_text("Voce e o Atom.", encoding="utf-8")
    prompt = AiManager(caminho_prompt_sistema=caminho)._montar_prompt_sistema(contexto)
    assert "NÃO CONSEGUI LER meu diário" in prompt
    assert "nada aconteceu hoje" not in prompt


@pytest.mark.asyncio
async def test_diario_de_verdade_levanta_so_quando_pedem():
    memoria = _MemoriaVelha([], [], explodir=True)
    diario = DiarioObservacoes(EventBus(), memoria)
    assert await diario.observacoes_de_hoje() == []  # quem nao pede continua igual
    with pytest.raises(RuntimeError):
        await diario.observacoes_de_hoje(levantar_se_falhar=True)
