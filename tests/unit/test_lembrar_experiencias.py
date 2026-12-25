"""A porta unica da experiencia (2026-11-15): quem DECIDE recebe o que ja falhou.

Antes so o "me siga" lia a tabela `experiencias`; a conversa e a IA
estrategica decidiam sem saber que "avancar" ja tinha falhado 17 vezes.
Estes testes cobrem a contagem (`MemoryAPI.lembrar`), o texto que vai ao
prompt (`bloco_experiencias`) e as duas pontas que o recebem.
"""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from motion_core.memory.api import MemoryAPI
from motion_core.memory.database import DatabaseManager
from motion_core.memory.experiencias import bloco_experiencias
from orion.kernel.event_bus import EventBus
from orion.mission.ai_manager import AiManager


@pytest_asyncio.fixture
async def api(tmp_path):
    bus = EventBus()
    tarefa_bus = asyncio.create_task(bus.iniciar())
    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    yield MemoryAPI(db, bus)
    db.fechar()
    bus.parar()
    await tarefa_bus


async def _gravar(api, situacao, resultado, falhou="", funcionou="", ha_horas=0.0):
    quando = (datetime.now(UTC) - timedelta(hours=ha_horas)).isoformat()
    await api.saber_guardar(
        "experiencias",
        {
            "situacao": situacao,
            "o_que_aconteceu": f"{situacao} {resultado}",
            "o_que_falhou": falhou,
            "o_que_funcionou": funcionou,
            "resultado": resultado,
            "criado_em": quando,
        },
    )


@pytest.mark.asyncio
async def test_conta_falhas_e_acertos_da_situacao(api):
    for _ in range(3):
        await _gravar(api, "avancar", "falhou", falhou="obstaculo a 18 cm")
    await _gravar(api, "avancar", "funcionou", funcionou="girei e segui")

    (resumo,) = await api.lembrar("avancar")

    assert (resumo["total"], resumo["falhas"], resumo["acertos"]) == (4, 3, 1)
    assert resumo["ultimo_falhou"] == "obstaculo a 18 cm"
    # o acerto mais novo nao apaga o motivo da falha anterior
    assert resumo["ultimo_funcionou"] == "girei e segui"


@pytest.mark.asyncio
async def test_variante_com_detalhe_conta_junto_da_situacao(api):
    await _gravar(api, "avancar_sem_medida (explorar)", "risco_assumido")
    resumos = await api.lembrar("avancar_sem_medida")
    assert [r["situacao"] for r in resumos] == ["avancar_sem_medida (explorar)"]


@pytest.mark.asyncio
async def test_sem_situacao_traz_o_que_mais_falhou_na_janela(api):
    for _ in range(5):
        await _gravar(api, "avancar", "falhou")
    await _gravar(api, "seguir_pessoa", "falhou")
    await _gravar(api, "mover", "funcionou")  # so acerto: nao e "o que deu errado"
    await _gravar(api, "girar", "falhou", ha_horas=48)  # fora da janela de 24 h

    resumos = await api.lembrar(limite=3)

    assert [r["situacao"] for r in resumos] == ["avancar", "seguir_pessoa"]


@pytest.mark.asyncio
async def test_banco_vazio_nao_gera_bloco(api):
    assert await api.lembrar() == []
    assert bloco_experiencias([]) == ""


@pytest.mark.asyncio
async def test_bloco_traz_numero_e_motivo(api):
    for _ in range(2):
        await _gravar(api, "avancar", "falhou", falhou="obstaculo a 18 cm")

    bloco = bloco_experiencias(await api.lembrar())

    assert bloco.startswith("O QUE A EXPERIENCIA ME MOSTROU")
    assert "avancar: falhou 2 de 2 vezes" in bloco
    assert "Falhou por: obstaculo a 18 cm" in bloco


@pytest.mark.asyncio
async def test_contexto_da_conversa_leva_a_experiencia_sem_ida_a_mais(api):
    """A conversa ja chama `context` a cada fala: o bloco vem nele."""
    await _gravar(api, "avancar", "falhou", falhou="parede")
    contexto = await api.context(None, sobre="anda pra frente")
    assert "avancar: falhou 1 de 1 vezes" in contexto["experiencias"]


def test_prompt_da_conversa_mostra_a_experiencia(tmp_path):
    caminho = tmp_path / "prompt.txt"
    caminho.write_text("Voce e o Atom.", encoding="utf-8")
    ia = AiManager(caminho_prompt_sistema=caminho)
    bloco = "O QUE A EXPERIENCIA ME MOSTROU (...):\n- avancar: falhou 3 de 3 vezes."

    assert bloco in ia._montar_prompt_sistema({"experiencias": bloco})
    assert "EXPERIENCIA" not in ia._montar_prompt_sistema({"experiencias": ""})


class _MemoriaLenta:
    """Cada ida ao Pi demora; antes elas se somavam uma atras da outra."""

    ESPERA_S = 0.2

    async def context(self, pessoa_id, sobre=None):
        await asyncio.sleep(self.ESPERA_S)
        return {"experiencias": "O QUE A EXPERIENCIA ME MOSTROU: x"}

    async def nota_buscar(self, texto):
        await asyncio.sleep(self.ESPERA_S)
        return []

    async def saber_buscar(self, texto, limite=3):
        await asyncio.sleep(self.ESPERA_S)
        return [{"titulo": "BME280", "corpo": "sensor de clima"}]


class _DiarioLento:
    async def observacoes_de_hoje(self, sem_o_pedido=""):
        await asyncio.sleep(_MemoriaLenta.ESPERA_S)
        return []


@pytest.mark.asyncio
async def test_consultas_da_conversa_vao_juntas():
    from orion.mission.mission_planner import MissionPlanner

    async def corpo():
        await asyncio.sleep(_MemoriaLenta.ESPERA_S)
        return "CORPO: livre"

    planner = MissionPlanner(
        object(), memory_client=_MemoriaLenta(), diario=_DiarioLento(), estado_corpo=corpo
    )
    inicio = asyncio.get_running_loop().time()
    contexto = await planner._consultar_contexto(None, "o que e um BME280?")
    gasto = asyncio.get_running_loop().time() - inicio

    # cinco consultas de 0,2 s: em fila seria 1,0 s; juntas, ~0,2 s
    assert gasto < 3 * _MemoriaLenta.ESPERA_S
    assert contexto["experiencias"].startswith("O QUE A EXPERIENCIA")
    assert contexto["observacoes"] == []
    assert contexto["acervo"] == [("BME280", "sensor de clima")]
    assert contexto["acoes"].endswith("CORPO: livre")


# ----- o cache de decisoes aprende o RESULTADO (Fase 3) -----


def _contexto_ia(experiencia: str, urgencia: str = "0.50") -> str:
    """O formato que a IA estrategica monta: sentidos, experiencia, impulsos."""
    return (
        "O QUE EU SINTO AGORA:\n- frente livre por 80 cm\n\n"
        + experiencia
        + f"\no que eu estou sentindo:\n- tedio: parado ha 20 min [urgencia {urgencia}]"
        + "\ncomportamento_ativo: repouso"
    )


def test_falha_nova_muda_a_situacao_e_a_ia_e_perguntada_de_novo():
    from motion_core.behavior.memoria_decisoes import assinatura

    opcoes = ["explorar", "observar_ambiente"]
    uma = bloco_experiencias([{"situacao": "avancar", "total": 1, "falhas": 1}])
    duas = bloco_experiencias([{"situacao": "avancar", "total": 2, "falhas": 2}])

    assert assinatura(_contexto_ia(uma), opcoes) != assinatura(_contexto_ia(duas), opcoes)


def test_urgencia_dos_impulsos_nao_quebra_o_cache():
    from motion_core.behavior.memoria_decisoes import assinatura

    opcoes = ["explorar"]
    bloco = bloco_experiencias([{"situacao": "avancar", "total": 2, "falhas": 2}])

    assert assinatura(_contexto_ia(bloco, "0.50"), opcoes) == assinatura(
        _contexto_ia(bloco, "0.57"), opcoes
    )
