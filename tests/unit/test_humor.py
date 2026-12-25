"""O humor (2026-11-15): um estado so, com causa, para rosto, voz e conversa."""

import asyncio

import pytest

from orion.mission import humor as h
from orion.mission.humor import Humor


def _sentindo(familia, urgencia=0.8, descricao="faz tempo que nao vejo ninguem"):
    return {"familia": familia, "nome": "x", "urgencia": urgencia, "descricao": descricao}


def test_sem_nada_esta_sereno_e_nao_vai_ao_prompt():
    estado = Humor().atual(0.0)
    assert estado.nome == h.SERENO
    assert estado.linha_para_prompt() == ""


def test_impulso_do_pi_vira_humor_com_a_causa_dele():
    humor = Humor()
    humor.ao_evento("behavior.sentindo", _sentindo("social"), 0.0)

    estado = humor.atual(1.0)

    assert estado.nome == h.SOZINHO
    assert estado.porque == "faz tempo que nao vejo ninguem"
    assert estado.expressao == "triste"
    assert "porque faz tempo que nao vejo ninguem" in estado.linha_para_prompt()


def test_humor_sem_causa_nao_existe():
    humor = Humor()
    humor.ao_evento("behavior.sentindo", _sentindo("curiosidade", descricao=""), 0.0)
    humor.ao_evento("vision.person_recognized", {"nome": ""}, 0.0)
    assert humor.atual(1.0).nome == h.SERENO


def test_alguem_chegar_vence_a_solidao_e_a_apaga():
    humor = Humor()
    humor.ao_evento("behavior.sentindo", _sentindo("social", 0.6), 0.0)
    humor.ao_evento("vision.person_recognized", {"nome": "Kamal"}, 10.0)

    estado = humor.atual(11.0)
    assert (estado.nome, estado.porque) == (h.ANIMADO, "Kamal esta aqui comigo")

    # passada a alegria, a solidao NAO volta sozinha: companhia chegou
    assert humor.atual(11.0 + 10 * h.MEIA_VIDA_S[h.ANIMADO]).nome == h.SERENO


def test_animacao_decai_ate_sereno():
    humor = Humor()
    humor.ao_evento("voice.saudacao", {"nome": "Marah"}, 0.0)
    assert humor.atual(1.0).nome == h.ANIMADO
    assert humor.atual(5 * h.MEIA_VIDA_S[h.ANIMADO]).nome == h.SERENO


def test_pi_sem_impulso_acaba_o_humor_de_impulso_na_hora():
    humor = Humor()
    humor.ao_evento("behavior.sentindo", _sentindo("curiosidade"), 0.0)
    humor.ao_evento("behavior.sentindo", {"familia": "", "urgencia": 0.0, "descricao": ""}, 5.0)
    assert humor.atual(6.0).nome == h.SERENO


def test_familia_nova_substitui_a_anterior():
    humor = Humor()
    humor.ao_evento("behavior.sentindo", _sentindo("curiosidade", 0.9, "parado ha 20 min"), 0.0)
    humor.ao_evento(
        "behavior.sentindo", _sentindo("protecao", 0.5, "tem coisa na minha frente"), 1.0
    )
    estado = humor.atual(2.0)
    assert (estado.nome, estado.expressao) == (h.ALERTA, "ouvindo")


def test_todo_humor_tem_expressao_que_o_rosto_conhece_e_ritmo_contido():
    from orion.display.rosto_estado import EXPRESSOES_DE_HUMOR

    for nome, expressao in h.EXPRESSAO_DO_HUMOR.items():
        assert expressao in EXPRESSOES_DE_HUMOR, nome
        assert 0.85 <= h.RITMO_DA_VOZ[nome] <= 1.15, nome


class _Bus:
    def __init__(self):
        self.assinantes = {}

    def subscribe(self, topico, f):
        self.assinantes[topico] = f


class _Evento:
    def __init__(self, dados):
        self.dados = dados


@pytest.mark.asyncio
async def test_acompanhar_avisa_so_quando_muda():
    bus, avisos, agora = _Bus(), [], [0.0]

    async def ao_mudar(estado):
        avisos.append(estado.nome)

    tarefa = asyncio.create_task(
        h.acompanhar(bus, Humor(), ao_mudar, lambda: agora[0], intervalo_s=0.01)
    )
    await asyncio.sleep(0.05)
    await bus.assinantes["vision.person_recognized"](_Evento({"nome": "Kamal"}))
    await asyncio.sleep(0.05)
    tarefa.cancel()

    assert avisos == [h.SERENO, h.ANIMADO]


# ----- o lado do Pi: a IA estrategica anuncia o que sente -----


class _BusPi:
    def __init__(self):
        self.publicados = []

    async def publish(self, topico, dados, **_):
        self.publicados.append((topico, dados))


class _Medido:
    def __init__(self, nome, familia, urgencia, descricao):
        from types import SimpleNamespace

        self.nome, self.familia, self.urgencia = nome, familia, urgencia
        self.impulso = SimpleNamespace(descricao=descricao)


@pytest.mark.asyncio
async def test_ia_estrategica_anuncia_o_impulso_mais_forte_so_quando_muda():
    from motion_core.behavior.comportamentos import IaEstrategica

    ia = IaEstrategica.__new__(IaEstrategica)
    ia._event_bus = _BusPi()
    medidos = [
        _Medido("tedio", "curiosidade", 0.4, "faz tempo que estou parado"),
        _Medido("solidao", "social", 0.7, "faz tempo que nao vejo ninguem"),
    ]

    await ia._anunciar_sentindo(medidos)
    await ia._anunciar_sentindo(medidos)  # igual: nao repete
    await ia._anunciar_sentindo([])

    assert ia._event_bus.publicados == [
        (
            "behavior.sentindo",
            {
                "familia": "social",
                "nome": "solidao",
                "urgencia": 0.7,
                "descricao": "faz tempo que nao vejo ninguem",
            },
        ),
        ("behavior.sentindo", {"familia": "", "nome": "", "urgencia": 0.0, "descricao": ""}),
    ]


def test_prompt_da_conversa_leva_o_humor(tmp_path):
    from orion.mission.ai_manager import AiManager

    caminho = tmp_path / "prompt.txt"
    caminho.write_text("Voce e o Atom.", encoding="utf-8")
    ia = AiManager(caminho_prompt_sistema=caminho)
    linha = "MEU HUMOR AGORA: curioso, porque parado ha 20 min."

    assert linha in ia._montar_prompt_sistema({"humor": linha})
