"""Pacote da fala honesta (2026-12-13, dono: "pode fazer o pacote").

1. Acao de movimento diz a intencao ("Vou virar..."), nunca "Virando..." antes do corpo.
2. Depois da acao de navegacao, a IA nao continua a fala.
3. O prompt proibe dizer que esta fazendo algo sem medir.
4. "Nao entendi" nao se repete seguido.
"""
from pathlib import Path

import pytest

from orion.mission.mission_planner import MissionPlanner


class _IaEmFrases:
    def __init__(self, frases):
        self.frases = frases

    async def responder(self, *a, **k):
        return "".join(self.frases)

    async def responder_em_frases(self, *a, **k):
        for frase in self.frases:
            yield frase


async def _falas(planner, texto):
    return [frase async for frase in planner.responder_em_frases(texto)]


@pytest.mark.asyncio
async def test_virar_diz_a_intencao_e_nao_a_fala_da_ia():
    pedidos = []

    async def com_corpo(comando, parametros=None):
        pedidos.append(comando)

    ia = _IaEmFrases(["#acao:virar_esquerda\n", "Girando noventa graus para a esquerda.",
                      " Estou girando agora."])
    planner = MissionPlanner(ai_manager=ia, enviar_comando_hardware=com_corpo)
    faladas = await _falas(planner, "vira para a esquerda")

    assert pedidos, "o comando devia ter chegado ao corpo"
    assert faladas == ["Vou virar à esquerda."]


@pytest.mark.asyncio
async def test_depois_da_acao_a_ia_para_de_falar():
    async def com_corpo(comando, parametros=None):
        pass

    ia = _IaEmFrases(["#acao:virar_direita\n", "Virando agora.", " Ja virei."])
    planner = MissionPlanner(ai_manager=ia, enviar_comando_hardware=com_corpo)
    faladas = await _falas(planner, "vira para a direita")

    assert faladas == ["Vou virar à direita."]


def test_prompt_proibe_dizer_que_esta_fazendo_sem_medir():
    texto = Path("config/prompt_sistema.txt").read_text(encoding="utf-8")
    assert "Nunca diga que está fazendo algo agora" in texto


@pytest.mark.asyncio
async def test_nao_entendi_nao_se_repete_seguido():
    async def com_corpo(dados):
        pass

    planner = MissionPlanner(ai_manager=_IaEmFrases(["Não entendi, senhor. Poderia repetir?"]),
                             comandar_navegacao=com_corpo)
    primeira = await _falas(planner, "xxx qqq")
    segunda = await _falas(planner, "yyy zzz")

    assert primeira == ["Não entendi, senhor. Poderia repetir?"]
    assert segunda == []
