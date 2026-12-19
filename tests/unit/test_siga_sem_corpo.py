"""'Me siga' sem o corpo na rede (2026-12-13, dono): o robo dizia "Estou te seguindo" com o corpo desligado."""
import pytest

from orion.communication.service import ErroComunicacao
from orion.mission.mission_planner import MissionPlanner

FALA_DA_IA = "#acao:me_siga\nEstou te seguindo."


class _IaQueEscolheOMeSiga:
    async def responder(self, *a, **k):
        return FALA_DA_IA

    async def responder_em_frases(self, *a, **k):
        yield FALA_DA_IA


@pytest.mark.asyncio
async def test_me_siga_sem_corpo_nao_diz_que_esta_seguindo():
    async def sem_corpo(dados):
        raise ErroComunicacao("Sem rota conhecida para o destino 'motion_core'")

    planner = MissionPlanner(ai_manager=_IaQueEscolheOMeSiga(), comandar_navegacao=sem_corpo)
    resposta = await planner.processar("me siga")

    assert "seguindo" not in resposta.lower()
    assert "corpo" in resposta.lower()


@pytest.mark.asyncio
async def test_me_siga_com_corpo_continua_dizendo_que_segue():
    pedidos = []

    async def com_corpo(dados):
        pedidos.append(dados)

    planner = MissionPlanner(ai_manager=_IaQueEscolheOMeSiga(), comandar_navegacao=com_corpo)
    resposta = await planner.processar("me siga")

    assert pedidos == [{"acao": "FOLLOW"}]
    assert "vou te seguir" in resposta.lower()


def test_sem_link_nao_tem_rota():
    from orion.communication.service import ComunicacaoService
    from orion.kernel.event_bus import EventBus

    comm = ComunicacaoService("motion_core", EventBus())
    assert comm.tem_rota("motion_core") is False


class _IaEmFrases:
    def __init__(self, frases):
        self.frases = frases

    async def responder(self, *a, **k):
        return "".join(self.frases)

    async def responder_em_frases(self, *a, **k):
        for frase in self.frases:
            yield frase


@pytest.mark.asyncio
async def test_sem_corpo_a_fala_para_e_nao_segue_com_a_ia():
    """O log de 13/12 00:26: depois do aviso, a IA ainda falou "Certo, senhor" e
    "Mantendo a distancia regulamentar" - frases que afirmam que ele segue."""

    async def sem_corpo(dados):
        raise ErroComunicacao("corpo desligado: sem rota para motion_core")

    ia = _IaEmFrases(["#acao:me_siga\n", "Estou te seguindo.", " Certo, senhor.",
                      " Mantendo a distância regulamentar."])
    planner = MissionPlanner(ai_manager=ia, comandar_navegacao=sem_corpo)
    faladas = [frase async for frase in planner.responder_em_frases("me siga")]

    assert faladas == ["Não consigo fazer isso agora: o corpo está desligado."]
