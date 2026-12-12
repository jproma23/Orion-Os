"""As experiencias chegam a IA (2026-12-12, plano de 15/11 item 2).

O "avancar falhou" foi gravado 17x no banco do Pi e a conversa nunca viu: a IA
mandava avancar de novo com a mesma confianca. So o FOLLOW lia as dele.
"""

from __future__ import annotations

import pytest

from orion.mission.ai_manager import AiManager
from orion.mission.grounding import MAX_LICOES, bloco_experiencias, montar_contexto
from orion.mission.mission_planner import MissionPlanner

from test_mission_planner import AiManagerFalso, MemoryClientFalso


def _falha_de_avanco(quando: str = "2026-11-15T09:08:31.120") -> dict:
    return {
        "situacao": "avancar",
        "o_que_aconteceu": "nao pode avancar - obstaculo a 18 cm",
        "o_que_funcionou": "",
        "o_que_falhou": "obstaculo a 18 cm",
        "resultado": "falhou",
        "criado_em": quando,
    }


class _MemoriaComExperiencias(MemoryClientFalso):
    def __init__(self, experiencias: list[dict]) -> None:
        super().__init__()
        self._experiencias = experiencias
        self.recalls: list[tuple[str, int]] = []

    async def recall(self, categoria, filtro=None, limite=20):
        self.recalls.append((categoria, limite))
        return self._experiencias[:limite]


# ------------------------------------------------------------------ o bloco
def test_falhas_repetidas_viram_uma_licao_contada():
    bloco = bloco_experiencias([_falha_de_avanco() for _ in range(17)])

    assert "avancar: falhou (obstaculo a 18 cm) - 17x" in bloco
    assert "2026-11-15 09:08" in bloco
    assert "proponha outro jeito" in bloco


def test_sem_experiencias_o_bloco_some():
    """'Nunca falhei' nao e fato que valha afirmar: sem registro, sem bloco."""
    assert bloco_experiencias(None) == ""
    assert bloco_experiencias([]) == ""
    assert "JÁ ME ACONTECEU" not in montar_contexto()


def test_registro_sem_situacao_ou_resultado_e_ignorado():
    assert bloco_experiencias([{"situacao": "", "resultado": "falhou"}]) == ""


def test_acerto_entra_com_o_que_funcionou():
    bloco = bloco_experiencias(
        [{"situacao": "mover", "resultado": "funcionou",
          "o_que_funcionou": "trecho concluido sem obstaculo"}]
    )
    assert "mover: funcionou (trecho concluido sem obstaculo) - 1x" in bloco


def test_limite_de_licoes():
    experiencias = [
        {"situacao": f"acao_{i}", "resultado": "falhou", "o_que_falhou": "x"}
        for i in range(MAX_LICOES + 4)
    ]
    bloco = bloco_experiencias(experiencias)
    assert bloco.count("\n- acao_") == MAX_LICOES


# ------------------------------------------------- a conversa (Notebook)
@pytest.mark.asyncio
async def test_conversa_recebe_as_experiencias_do_pi():
    memoria = _MemoriaComExperiencias([_falha_de_avanco() for _ in range(17)])
    planner = MissionPlanner(ai_manager=AiManagerFalso(), memory_client=memoria)

    contexto = await planner._consultar_contexto(None, "anda pra frente")

    assert memoria.recalls and memoria.recalls[0][0] == "experiencias"
    assert len(contexto["experiencias"]) == 17


@pytest.mark.asyncio
async def test_memoria_sem_recall_nao_derruba_a_conversa():
    planner = MissionPlanner(ai_manager=AiManagerFalso(), memory_client=MemoryClientFalso())

    contexto = await planner._consultar_contexto(None, "anda pra frente")

    assert "experiencias" not in (contexto or {})


def test_prompt_da_conversa_leva_a_licao(tmp_path):
    caminho = tmp_path / "prompt.txt"
    caminho.write_text("Voce e o Atom.", encoding="utf-8")
    ai = AiManager(caminho_prompt_sistema=caminho)

    prompt = ai._montar_prompt_sistema({"experiencias": [_falha_de_avanco()] * 3})

    assert "avancar: falhou (obstaculo a 18 cm) - 3x" in prompt
