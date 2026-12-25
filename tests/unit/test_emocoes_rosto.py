"""Emocoes no rosto (2026-11-17): o "!"/"?"/"zzz" no canto, a cara pedida
("fica bravo") e o gesto alegrando. Dono: "interagir com emocoes a tudo,
gesto, conversa", "uma exclamacao ou uma interrogacao", "antes de hibernar
uns zzzzz", "quando mandar ele ficar bravo ou feliz ele deve expressar"."""
from __future__ import annotations

import random

import pytest

from orion.display import rosto_estado as re_
from orion.display.rosto_estado import EstadoRosto
from orion.mission import mission_planner as mp
from orion.mission.acoes_faladas import SINONIMOS_EXPRESSAO, expressao_pedida
from orion.mission.comando_local import casar


def _estado(agora=0.0):
    return EstadoRosto(agora, sorteio=random.Random(1))


# ---------------------------------------------------------------- o sinal no canto


def test_gesto_acende_a_exclamacao_por_um_instante():
    e = _estado()
    e.ao_evento("gesto.detectado", {"tipo": "numero", "valor": 2, "centro_x": 0.8}, 1.0)
    assert e.quadro(1.1).simbolo == "!"
    assert e.quadro(1.0 + re_.DURACAO_EXCLAMACAO_S + 0.1).simbolo == ""


def test_pergunta_dele_deixa_o_interrogacao_ate_a_resposta():
    e = _estado()
    e.ao_evento("voice.falando", {"texto": "Kamal, quer ouvir uma historinha?"}, 1.0)
    assert e.quadro(5.0).simbolo == "?"
    e.ao_evento("voice.command_received", {"texto": "quero"}, 6.0)
    assert e.quadro(6.1).simbolo == ""


def test_interrogacao_some_sozinho_se_ninguem_responder():
    e = _estado()
    e.ao_evento("voice.falando", {"texto": "Vai sair hoje?"}, 1.0)
    assert e.quadro(1.0 + re_.ESPERA_RESPOSTA_S + 0.1).simbolo == ""


def test_fala_sem_pergunta_nao_acende_nada():
    e = _estado()
    e.ao_evento("voice.falando", {"texto": "Tudo em ordem por aqui."}, 1.0)
    assert e.quadro(1.1).simbolo == ""


def test_zzz_quando_fica_com_sono():
    """Antes de a tela apagar ele fica sonolento - e e ai que aparece o zzz."""
    e = _estado()
    rosto = e.quadro(re_.OCIOSO_PARA_SONOLENTO_S + 5.0)
    assert rosto.expressao == re_.SONOLENTO
    assert rosto.simbolo == "z"


def test_exclamacao_ganha_do_zzz():
    e = _estado()
    agora = re_.OCIOSO_PARA_SONOLENTO_S + 5.0
    e.ao_evento("gesto.detectado", {"tipo": "tchau"}, agora)
    assert e.quadro(agora + 0.1).simbolo == "!"


def test_chegada_de_alguem_e_exclamacao():
    e = _estado()
    e.ao_evento("voice.saudacao", {"nome": "Kamal"}, 1.0)
    assert e.quadro(1.1).simbolo == "!"


# ---------------------------------------------------------------- a cara pedida


def test_fica_bravo_aparece_mesmo_com_ele_falando():
    """A resposta a "fica bravo" e falada BRAVA - nao com a cara de fala."""
    e = _estado()
    e.ao_evento("display.expressao", {"expressao": "bravo"}, 1.0)
    e.ao_evento("voice.status", {"estado": "SPEAKING"}, 1.1)
    assert e.quadro(1.2).expressao == re_.BRAVO
    assert e.quadro(1.0 + re_.DURACAO_PEDIDA_S + 0.1).expressao == re_.FALANDO


def test_cara_pedida_nao_e_atropelada_pelo_feliz_de_quem_aparece():
    e = _estado()
    e.ao_evento("display.expressao", {"expressao": "triste"}, 1.0)
    e.ao_evento("vision.person_recognized", {"nome": "Kamal"}, 1.5)
    assert e.quadro(1.6).expressao == re_.TRISTE


def test_cara_que_nao_existe_e_ignorada():
    e = _estado()
    e.ao_evento("display.expressao", {"expressao": "furioso-roxo"}, 1.0)
    assert e.quadro(1.1).expressao == re_.NEUTRO


def test_joinha_e_tchau_alegram():
    e = _estado()
    e.ao_evento("gesto.detectado", {"tipo": "sim"}, 1.0)
    assert e.quadro(1.1).expressao == re_.FELIZ


def test_todo_sinonimo_vira_uma_cara_que_o_rosto_desenha():
    """Prometer uma cara que ele nao sabe fazer seria a promessa vazia."""
    assert set(SINONIMOS_EXPRESSAO.values()) <= re_.EXPRESSOES_PEDIDAS


@pytest.mark.parametrize(
    "texto, cara",
    [("bravo", "bravo"), ("bem zangado", "bravo"), ("Feliz!", "feliz"),
     ("muito triste", "triste"), ("surpreso", "susto"), ("dancarino", None)],
)
def test_expressao_pedida(texto, cara):
    assert expressao_pedida(texto) == cara


def test_faz_cara_de_triste_sem_ia():
    casamento = casar("Atom, faz cara de triste")
    assert casamento is not None and casamento.acao.nome == "fazer_cara"
    assert casamento.argumento == "triste"


def test_fica_quieto_nao_vira_cara():
    casamento = casar("fica quieto ai")
    assert casamento is None or casamento.acao.nome != "fazer_cara"


class _IaQueNaoDeviaSerChamada:
    async def responder(self, texto, contexto=None, **kwargs):
        raise AssertionError("nao devia chamar a IA")


@pytest.mark.asyncio
async def test_planner_mostra_a_cara_e_fala_no_tom():
    mostradas = []

    async def mostrar(expressao):
        mostradas.append(expressao)

    planner = mp.MissionPlanner(_IaQueNaoDeviaSerChamada(), mostrar_expressao=mostrar)
    fala = await planner._cumprir_acao_pedida(
        "#acao:fazer_cara bravo\nGrrr! Estou furioso!", "fica bravo"
    )
    assert mostradas == ["bravo"]
    assert fala == "Grrr! Estou furioso!"
    fala = await planner._cumprir_acao_pedida("#acao:fazer_cara dancarino", "faz cara de x")
    assert fala == "Essa cara eu ainda não sei fazer." and mostradas == ["bravo"]


# ---------------------------------------------------------------- desenho


def test_desenha_cada_sinal_e_a_cara_brava(monkeypatch):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    from orion.display.rosto_desenho import desenhar

    pygame.display.init()
    try:
        tela = pygame.Surface((960, 540))
        for simbolo in ("", "!", "?", "z"):
            for expressao in (re_.BRAVO, re_.SONOLENTO, re_.NEUTRO):
                desenhar(tela, re_.Rosto(expressao, 1.0, 0.0, 0.0, 0.0, simbolo))
        # o sinal fica no canto de cima, a direita - fora dos olhos
        tela.fill((0, 0, 0))
        desenhar(tela, re_.Rosto(re_.NEUTRO, 1.0, 0.0, 0.0, 0.0, "!"))
        assert tela.get_at((int(960 * 0.88), int(540 * 0.15)))[:3] != (0, 0, 0)
    finally:
        pygame.display.quit()
