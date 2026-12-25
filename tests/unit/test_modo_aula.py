"""Testes do modo aula (2026-08-09).

Pedido do dono: "ativar modo aula - ele entra com o sistema de cursos e
aulas disponiveis e pergunta qual aula ou curso voce gostaria de comecar".

O que protegem: o cardapio sai com a pergunta, a resposta seguinte vale
como escolha MESMO SEM a palavra "aula", a escuta expira em um turno (modo
grudento e sequestro), e fora do modo o nome seco nao inicia aula nenhuma.
"""
import time
from types import SimpleNamespace

import pytest

from orion.mission.mission_planner import MissionPlanner


class AiManagerFalso:
    def __init__(self, resposta: str = "resposta da IA") -> None:
        self._resposta = resposta
        self.chamadas = []

    async def responder(self, texto_usuario, contexto=None, **kwargs):
        self.chamadas.append(texto_usuario)
        return self._resposta


class ProfessorFalso:
    dando_aula = False

    def __init__(self) -> None:
        self.dadas = []
        self.cardapio_pedido = 0

    def apresentar_cardapio(self) -> str:
        self.cardapio_pedido += 1
        return "Modo aula ativado. Qual aula ou curso voce gostaria de comecar?"

    def procurar(self, texto: str, nivel: str | None = None):
        if "banco de dados" in texto.lower():
            return SimpleNamespace(nivel="avancado", titulo="Banco de dados")
        return None

    async def dar_aula(self, aula) -> None:
        self.dadas.append(aula)

    async def parar(self) -> None:
        pass

    def oferecer_o_que_tem(self) -> str:
        return "Dessa eu ainda nao tenho aula. Por enquanto eu sei dar de programacao."


@pytest.mark.asyncio
async def test_modo_aula_apresenta_cardapio_com_a_pergunta():
    ai = AiManagerFalso()
    professor = ProfessorFalso()
    planner = MissionPlanner(ai_manager=ai, professor=professor)

    resposta = await planner.processar("ativar modo aula")

    assert "Qual aula ou curso" in resposta
    assert professor.cardapio_pedido == 1
    assert professor.dadas == []  # cardapio nao e escolha: nenhuma aula comeca
    assert ai.chamadas == []  # sem IA: o cardapio vem do banco


@pytest.mark.asyncio
async def test_escolha_sem_a_palavra_aula_inicia_a_aula():
    professor = ProfessorFalso()
    planner = MissionPlanner(ai_manager=AiManagerFalso(), professor=professor)

    await planner.processar("ativar modo aula")
    resposta = await planner.processar("banco de dados")

    assert len(professor.dadas) == 1
    assert "Banco de dados" in resposta
    assert "avancada" in resposta  # a abertura diz o nivel escolhido


@pytest.mark.asyncio
async def test_fora_do_modo_o_nome_seco_nao_inicia_aula():
    """Sem o cardapio antes, "banco de dados" e conversa, nao escolha."""
    ai = AiManagerFalso()
    professor = ProfessorFalso()
    planner = MissionPlanner(ai_manager=ai, professor=professor)

    resposta = await planner.processar("banco de dados")

    assert resposta == "resposta da IA"
    assert professor.dadas == []


@pytest.mark.asyncio
async def test_escolha_desconhecida_oferece_o_que_tem_e_a_escuta_expira():
    ai = AiManagerFalso()
    professor = ProfessorFalso()
    planner = MissionPlanner(ai_manager=ai, professor=professor)

    await planner.processar("ativar modo aula")
    resposta = await planner.processar("aula de fisica quantica")
    assert "nao tenho aula" in resposta

    # a escuta era de UM turno: o nome seco seguinte ja e conversa normal
    resposta = await planner.processar("banco de dados")
    assert resposta == "resposta da IA"
    assert professor.dadas == []


@pytest.mark.asyncio
async def test_desistir_na_janela_cancela_sem_aula():
    professor = ProfessorFalso()
    planner = MissionPlanner(ai_manager=AiManagerFalso(), professor=professor)

    await planner.processar("ativar modo aula")
    resposta = await planner.processar("deixa pra la")

    assert "sem aula" in resposta
    assert professor.dadas == []


@pytest.mark.asyncio
async def test_pedir_o_cardapio_de_vem_na_janela_reapresenta():
    professor = ProfessorFalso()
    planner = MissionPlanner(ai_manager=AiManagerFalso(), professor=professor)

    await planner.processar("ativar modo aula")
    resposta = await planner.processar("modo aula")

    assert "Qual aula ou curso" in resposta
    assert professor.cardapio_pedido == 2
    assert professor.dadas == []


@pytest.mark.asyncio
async def test_escolha_depois_do_prazo_nao_e_mais_escolha():
    """O caso real de 09/08: o STT esvaziou todas as respostas ao cardapio
    (turno vazio nao chega ao planner) e, dez minutos depois, a primeira
    fala nao-vazia foi consumida como escolha de aula. A escuta tem teto de
    tempo: passado o prazo, ate um nome de aula e conversa normal."""
    ai = AiManagerFalso()
    professor = ProfessorFalso()
    planner = MissionPlanner(ai_manager=ai, professor=professor)

    await planner.processar("ativar modo aula")
    planner._escolha_aula_expira_em = time.monotonic() - 1  # prazo vencido

    resposta = await planner.processar("banco de dados")

    assert resposta == "resposta da IA"
    assert professor.dadas == []
    assert planner._aguardando_escolha_aula is False


@pytest.mark.asyncio
async def test_wake_word_tardio_nao_e_consumido_como_escolha():
    """A forma exata do sequestro medido: a fala tardia era o wake word."""
    ai = AiManagerFalso()
    professor = ProfessorFalso()
    planner = MissionPlanner(ai_manager=ai, professor=professor)

    await planner.processar("ativar modo aula")
    planner._escolha_aula_expira_em = time.monotonic() - 1

    resposta = await planner.processar("Jarvis! Jarvis! Jarvis!")

    assert resposta == "resposta da IA"
    assert "nao tenho aula" not in resposta
    assert professor.dadas == []


# ---------------------------------------------------------------------------
# D10 (2026-11-21): "chega de aula por hoje" virava PEDIDO de aula ("dessa eu
# ainda nao tenho aula" + a lista de materias), com a aula seguindo no quadro.
# ---------------------------------------------------------------------------


class ProfessorEmAula(ProfessorFalso):
    def __init__(self) -> None:
        super().__init__()
        self.dando_aula = True
        self.paradas = 0

    async def parar(self) -> None:
        self.paradas += 1
        self.dando_aula = False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "frase", ["chega de aula por hoje", "pode encerrar a aula", "não quero mais aula", "acabar a aula"]
)
async def test_chega_de_aula_encerra_a_aula_em_andamento(frase):
    ai = AiManagerFalso()
    professor = ProfessorEmAula()
    planner = MissionPlanner(ai_manager=ai, professor=professor)

    resposta = await planner.processar(frase)

    assert professor.paradas == 1
    assert "encerrei a aula" in resposta
    assert "Dessa eu ainda" not in resposta
    assert ai.chamadas == []


@pytest.mark.asyncio
async def test_chega_de_aula_sem_aula_nao_vira_pedido_de_aula():
    professor = ProfessorFalso()
    planner = MissionPlanner(ai_manager=AiManagerFalso(), professor=professor)

    resposta = await planner.processar("chega de aula por hoje")

    assert "sem aula por hoje" in resposta
    assert professor.dadas == []


@pytest.mark.asyncio
async def test_pergunta_sobre_o_fim_da_aula_nao_encerra():
    professor = ProfessorEmAula()
    planner = MissionPlanner(ai_manager=AiManagerFalso(), professor=professor)

    await planner.processar("quando acaba a aula?")

    assert professor.paradas == 0
