"""Testes da ponte memoria <-> comm.request (Cap 14 s.7; Cap 11 s.6)."""
import asyncio

import pytest
from orion.communication.service import ErroComunicacao
from conftest import FakeTransporte

from motion_core.memory.api import MemoryAPI
from motion_core.memory.bridge import PonteMemoria
from motion_core.memory.database import DatabaseManager
from motion_core.memory.vault import VaultConhecimento
from orion.communication.service import ComunicacaoService
from orion.kernel.event_bus import EventBus


async def _rodar_bus(bus: EventBus) -> asyncio.Task:
    return asyncio.create_task(bus.iniciar())


@pytest.fixture
def par_conectado():
    """Dois ComunicacaoService (mission_core e motion_core) ligados por um
    par de FakeTransporte, como em test_discovery.py."""

    def _construir():
        canal_a_para_b: asyncio.Queue = asyncio.Queue()
        canal_b_para_a: asyncio.Queue = asyncio.Queue()

        transporte_a = FakeTransporte()
        transporte_a._entrada = canal_b_para_a
        transporte_a.enviar = canal_a_para_b.put

        transporte_b = FakeTransporte()
        transporte_b._entrada = canal_a_para_b
        transporte_b.enviar = canal_b_para_a.put

        return transporte_a, transporte_b

    return _construir


@pytest.mark.asyncio
async def test_memory_recall_via_comm_request(tmp_path, par_conectado):
    bus_mission = EventBus()
    bus_motion = EventBus()
    tarefa_mission = await _rodar_bus(bus_mission)
    tarefa_motion = await _rodar_bus(bus_motion)

    servico_mission = ComunicacaoService("mission_core", bus_mission)
    servico_motion = ComunicacaoService("motion_core", bus_motion)
    transporte_mission, transporte_motion = par_conectado()
    servico_mission.adicionar_link("motion_core", transporte_mission)
    servico_motion.adicionar_link("mission_core", transporte_motion)

    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    api = MemoryAPI(db, bus_motion)
    ponte = PonteMemoria(api, servico_motion)
    ponte.registrar(bus_motion)

    id_pessoa = await api.remember("pessoas", {"nome": "Joao", "autorizacao": "membro_familia"})

    resposta = await servico_mission.request(
        "motion_core",
        {"comando": "memory.recall", "categoria": "pessoas", "filtro": {"id": id_pessoa}},
        timeout_s=2,
    )

    assert resposta.payload["ok"] is True
    assert resposta.payload["resultado"][0]["nome"] == "Joao"

    await servico_mission.encerrar()
    await servico_motion.encerrar()
    db.fechar()
    bus_mission.parar()
    bus_motion.parar()
    await tarefa_mission
    await tarefa_motion


@pytest.mark.asyncio
async def test_memory_remember_via_comm_request(tmp_path, par_conectado):
    bus_mission = EventBus()
    bus_motion = EventBus()
    tarefa_mission = await _rodar_bus(bus_mission)
    tarefa_motion = await _rodar_bus(bus_motion)

    servico_mission = ComunicacaoService("mission_core", bus_mission)
    servico_motion = ComunicacaoService("motion_core", bus_motion)
    transporte_mission, transporte_motion = par_conectado()
    servico_mission.adicionar_link("motion_core", transporte_mission)
    servico_motion.adicionar_link("mission_core", transporte_motion)

    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    api = MemoryAPI(db, bus_motion)
    ponte = PonteMemoria(api, servico_motion)
    ponte.registrar(bus_motion)

    resposta = await servico_mission.request(
        "motion_core",
        {
            "comando": "memory.remember",
            "categoria": "conhecimento",
            "dados": {"chave": "cor_favorita", "valor": "azul"},
        },
        timeout_s=2,
    )

    assert resposta.payload["ok"] is True
    novo_id = resposta.payload["resultado"]
    linhas = await api.recall("conhecimento", {"id": novo_id})
    assert linhas[0]["valor"] == "azul"

    await servico_mission.encerrar()
    await servico_motion.encerrar()
    db.fechar()
    bus_mission.parar()
    bus_motion.parar()
    await tarefa_mission
    await tarefa_motion


@pytest.mark.asyncio
async def test_comando_de_memoria_invalido_responde_ok_falso(tmp_path, par_conectado):
    bus_mission = EventBus()
    bus_motion = EventBus()
    tarefa_mission = await _rodar_bus(bus_mission)
    tarefa_motion = await _rodar_bus(bus_motion)

    servico_mission = ComunicacaoService("mission_core", bus_mission)
    servico_motion = ComunicacaoService("motion_core", bus_motion)
    transporte_mission, transporte_motion = par_conectado()
    servico_mission.adicionar_link("motion_core", transporte_mission)
    servico_motion.adicionar_link("mission_core", transporte_motion)

    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    api = MemoryAPI(db, bus_motion)
    ponte = PonteMemoria(api, servico_motion)
    ponte.registrar(bus_motion)

    resposta = await servico_mission.request(
        "motion_core",
        {"comando": "memory.recall", "categoria": "categoria_fantasma"},
        timeout_s=2,
    )

    assert resposta.payload["ok"] is False
    assert "categoria_fantasma" in resposta.payload["erro"]

    await servico_mission.encerrar()
    await servico_motion.encerrar()
    db.fechar()
    bus_mission.parar()
    bus_motion.parar()
    await tarefa_mission
    await tarefa_motion


@pytest.mark.asyncio
async def test_comando_nao_memoria_e_ignorado_pela_ponte(tmp_path, par_conectado):
    """Um COMMAND que nao comeca com 'memory.' nao deve gerar RESPONSE da
    ponte - fica para outro modulo tratar (ex.: MOVE_FORWARD no Fase 4)."""
    bus_mission = EventBus()
    bus_motion = EventBus()
    tarefa_mission = await _rodar_bus(bus_mission)
    tarefa_motion = await _rodar_bus(bus_motion)

    servico_mission = ComunicacaoService("mission_core", bus_mission)
    servico_motion = ComunicacaoService("motion_core", bus_motion)
    transporte_mission, transporte_motion = par_conectado()
    servico_mission.adicionar_link("motion_core", transporte_mission)
    servico_motion.adicionar_link("mission_core", transporte_motion)

    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    api = MemoryAPI(db, bus_motion)
    ponte = PonteMemoria(api, servico_motion)
    ponte.registrar(bus_motion)

    with pytest.raises(ErroComunicacao):
        await servico_mission.request(
            "motion_core", {"comando": "MOVE_FORWARD"}, timeout_s=0.3
        )

    await servico_mission.encerrar()
    await servico_motion.encerrar()
    db.fechar()
    bus_mission.parar()
    bus_motion.parar()
    await tarefa_mission
    await tarefa_motion


@pytest.mark.asyncio
async def test_memory_nota_escrever_e_buscar_via_comm_request(tmp_path, par_conectado):
    bus_mission = EventBus()
    bus_motion = EventBus()
    tarefa_mission = await _rodar_bus(bus_mission)
    tarefa_motion = await _rodar_bus(bus_motion)

    servico_mission = ComunicacaoService("mission_core", bus_mission)
    servico_motion = ComunicacaoService("motion_core", bus_motion)
    transporte_mission, transporte_motion = par_conectado()
    servico_mission.adicionar_link("motion_core", transporte_mission)
    servico_motion.adicionar_link("mission_core", transporte_motion)

    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    api = MemoryAPI(db, bus_motion)
    vault = VaultConhecimento(tmp_path / "vault")
    ponte = PonteMemoria(api, servico_motion, vault)
    ponte.registrar(bus_motion)

    resposta_escrita = await servico_mission.request(
        "motion_core",
        {
            "comando": "memory.nota_escrever",
            "titulo": "Cor favorita do Bruno",
            "conteudo": "Bruno gosta de azul.",
        },
        timeout_s=2,
    )
    assert resposta_escrita.payload["ok"] is True

    resposta_busca = await servico_mission.request(
        "motion_core", {"comando": "memory.nota_buscar", "consulta": "bruno"}, timeout_s=2
    )
    assert resposta_busca.payload["ok"] is True
    assert resposta_busca.payload["resultado"][0]["titulo"] == "Cor favorita do Bruno"

    await servico_mission.encerrar()
    await servico_motion.encerrar()
    db.fechar()
    bus_mission.parar()
    bus_motion.parar()
    await tarefa_mission
    await tarefa_motion


@pytest.mark.asyncio
async def test_memory_nota_sem_vault_responde_ok_falso(tmp_path, par_conectado):
    """Sem SSD/vault disponivel, os comandos de nota falham com erro claro
    em vez de derrubar a ponte (Cap 6 s.8 - mesma tolerancia do banco)."""
    bus_mission = EventBus()
    bus_motion = EventBus()
    tarefa_mission = await _rodar_bus(bus_mission)
    tarefa_motion = await _rodar_bus(bus_motion)

    servico_mission = ComunicacaoService("mission_core", bus_mission)
    servico_motion = ComunicacaoService("motion_core", bus_motion)
    transporte_mission, transporte_motion = par_conectado()
    servico_mission.adicionar_link("motion_core", transporte_mission)
    servico_motion.adicionar_link("mission_core", transporte_motion)

    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    api = MemoryAPI(db, bus_motion)
    ponte = PonteMemoria(api, servico_motion)  # sem vault
    ponte.registrar(bus_motion)

    resposta = await servico_mission.request(
        "motion_core",
        {"comando": "memory.nota_buscar", "consulta": "bruno"},
        timeout_s=2,
    )
    assert resposta.payload["ok"] is False
    assert "indisponivel" in resposta.payload["erro"]

    await servico_mission.encerrar()
    await servico_motion.encerrar()
    db.fechar()
    bus_mission.parar()
    bus_motion.parar()
    await tarefa_mission
    await tarefa_motion


def test_recall_embrulha_e_cliente_desembrulha_o_embedding():
    """Recall de pessoas devolve embedding_face (BLOB). A ponte embrulha em
    base64 (não cabe no JSON como bytes) e o MemoryClient desembrulha -
    round-trip para o reconhecimento facial ler bytes de volta."""
    import base64

    from motion_core.memory.bridge import _codificar_binarios
    from orion.mission.memory_client import _decodificar_binarios

    emb = bytes(range(200)) * 5  # bytes binários arbitrários (com \x00)
    resultado_api = [{"id": 1, "nome": "Ana", "embedding_face": emb}]

    transportado = _codificar_binarios(resultado_api)  # lado do Pi (bridge)
    assert transportado[0]["embedding_face"]["_bytes_b64"] == base64.b64encode(emb).decode()

    recebido = _decodificar_binarios(transportado)  # lado do Notebook (client)
    assert recebido[0]["embedding_face"] == emb
    assert recebido[0]["nome"] == "Ana"


# ------------------------------------------- memoria do PROJETO sobre si


def _indice_de_mentira(tmp_path):
    """Um indice minusculo, montado pelo construtor de verdade."""
    from tools.mission_memory import construir

    raiz = tmp_path / "repo"
    (raiz / "docs").mkdir(parents=True)
    (raiz / "docs/journal.md").write_text(
        "## Sessao de 2026-08-06 - a reconexao da serial\n"
        "\n"
        "Tirar o ESP32 do USB travava tudo ate reiniciar o servico.\n",
        encoding="utf-8",
    )
    db = tmp_path / "mm.db"
    construir(db, raiz)
    return db


@pytest.mark.asyncio
async def test_memory_projeto_buscar_via_comm_request(tmp_path, par_conectado, monkeypatch):
    """O robo consulta a propria historia e recebe a REFERENCIA junto.

    Sem a referencia o modelo repete o trecho com a mesma cara de certeza
    que teria inventando - e o que separa consulta de alucinacao.
    """
    from motion_core.memory import projeto

    monkeypatch.setattr(projeto, "CAMINHO_PADRAO", _indice_de_mentira(tmp_path))

    bus_mission = EventBus()
    bus_motion = EventBus()
    tarefa_mission = await _rodar_bus(bus_mission)
    tarefa_motion = await _rodar_bus(bus_motion)

    servico_mission = ComunicacaoService("mission_core", bus_mission)
    servico_motion = ComunicacaoService("motion_core", bus_motion)
    transporte_mission, transporte_motion = par_conectado()
    servico_mission.adicionar_link("motion_core", transporte_mission)
    servico_motion.adicionar_link("mission_core", transporte_motion)

    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    api = MemoryAPI(db, bus_motion)
    ponte = PonteMemoria(api, servico_motion)
    ponte.registrar(bus_motion)

    resposta = await servico_mission.request(
        "motion_core",
        {"comando": "memory.projeto_buscar", "consulta": "reconexao serial ESP32"},
        timeout_s=5,
    )

    assert resposta.payload["ok"] is True
    achados = resposta.payload["resultado"]
    assert achados, "a busca no proprio projeto voltou vazia"
    assert achados[0]["ref"], "achado sem referencia - nao da para conferir"
    assert "trecho" in achados[0]

    await servico_mission.encerrar()
    await servico_motion.encerrar()
    db.fechar()
    bus_mission.parar()
    bus_motion.parar()
    await tarefa_mission
    await tarefa_motion


@pytest.mark.asyncio
async def test_memory_projeto_buscar_sem_indice_responde_ok_falso(
    tmp_path, par_conectado, monkeypatch
):
    """Indice ausente some com a CAPACIDADE, nao com o robo (Cap 6 s.8).

    Mesmo contrato do vault sem SSD: responde ok=False em vez de derrubar
    a ponte inteira.
    """
    from motion_core.memory import projeto

    monkeypatch.setattr(projeto, "CAMINHO_PADRAO", tmp_path / "nao_existe.db")

    bus_mission = EventBus()
    bus_motion = EventBus()
    tarefa_mission = await _rodar_bus(bus_mission)
    tarefa_motion = await _rodar_bus(bus_motion)

    servico_mission = ComunicacaoService("mission_core", bus_mission)
    servico_motion = ComunicacaoService("motion_core", bus_motion)
    transporte_mission, transporte_motion = par_conectado()
    servico_mission.adicionar_link("motion_core", transporte_mission)
    servico_motion.adicionar_link("mission_core", transporte_motion)

    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    api = MemoryAPI(db, bus_motion)
    ponte = PonteMemoria(api, servico_motion)
    ponte.registrar(bus_motion)

    resposta = await servico_mission.request(
        "motion_core",
        {"comando": "memory.projeto_buscar", "consulta": "qualquer coisa"},
        timeout_s=5,
    )

    assert resposta.payload["ok"] is False

    await servico_mission.encerrar()
    await servico_motion.encerrar()
    db.fechar()
    bus_mission.parar()
    bus_motion.parar()
    await tarefa_mission
    await tarefa_motion


# ---------------------------------------------------------------------------
# C5-08 (auditoria 2026-11-09): vault.buscar / nota_escrever / projeto.buscar
# sao sincronos e rodavam DENTRO do laco asyncio do Pi - uma busca lenta no
# SSD parava trava LiDAR, heartbeat do corpo e webui juntos.
# ---------------------------------------------------------------------------


class _VaultLento:
    def buscar(self, consulta, limite=5):
        import time

        time.sleep(0.5)  # SSD USB lento
        return [{"titulo": "achado", "trecho": consulta}]

    def escrever_nota(self, titulo, conteudo, links=None):
        import time

        time.sleep(0.5)
        return titulo


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pedido",
    [
        {"comando": "memory.nota_buscar", "consulta": "bruno"},
        {"comando": "memory.nota_escrever", "titulo": "t", "conteudo": "c"},
        {"comando": "memory.projeto_buscar", "consulta": "serial"},
    ],
)
async def test_operacao_sincrona_do_ssd_nao_para_o_laco(
    tmp_path, par_conectado, monkeypatch, pedido
):
    from motion_core.memory import projeto

    def _projeto_lento(*args, **kwargs):
        import time

        time.sleep(0.5)
        return []

    monkeypatch.setattr(projeto, "buscar", _projeto_lento)

    bus_mission = EventBus()
    bus_motion = EventBus()
    tarefa_mission = await _rodar_bus(bus_mission)
    tarefa_motion = await _rodar_bus(bus_motion)
    servico_mission = ComunicacaoService("mission_core", bus_mission)
    servico_motion = ComunicacaoService("motion_core", bus_motion)
    transporte_mission, transporte_motion = par_conectado()
    servico_mission.adicionar_link("motion_core", transporte_mission)
    servico_motion.adicionar_link("mission_core", transporte_motion)

    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    PonteMemoria(MemoryAPI(db, bus_motion), servico_motion, _VaultLento()).registrar(bus_motion)

    batidas = 0

    async def _relogio():  # = trava LiDAR / heartbeat no mesmo laco
        nonlocal batidas
        while True:
            await asyncio.sleep(0.02)
            batidas += 1

    relogio = asyncio.create_task(_relogio())
    resposta = await servico_mission.request("motion_core", pedido, timeout_s=3)
    relogio.cancel()

    assert resposta.payload["ok"] is True
    # Laco livre durante os 0,5 s de disco: ~25 batidas. Bloqueado: ~1.
    assert batidas >= 10, f"o laco asyncio parou durante a operacao no SSD ({batidas} batidas)"

    await servico_mission.encerrar()
    await servico_motion.encerrar()
    db.fechar()
    bus_mission.parar()
    bus_motion.parar()
    await tarefa_mission
    await tarefa_motion
