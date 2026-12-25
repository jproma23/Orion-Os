"""O Notebook se identifica antes de assumir o link (EDR-0041, porta 5757)."""
import asyncio
import contextlib

import pytest

from orion.communication.transport import (
    ErroTransporte,
    TcpTransport,
    iniciar_servidor_tcp,
)

SEGREDO = "segredo-de-teste-0123456789"


@contextlib.asynccontextmanager
async def _servidor(segredo):
    aceitas = []

    async def ao_conectar(conexao):
        aceitas.append(conexao)

    servidor = await iniciar_servidor_tcp("127.0.0.1", 0, ao_conectar, segredo=segredo)
    try:
        yield servidor.sockets[0].getsockname()[1], aceitas
    finally:
        for conexao in aceitas:
            await conexao.fechar()
        servidor.close()


async def _esperar(condicao, prazo_s=2.0):
    async with asyncio.timeout(prazo_s):
        while not condicao():
            await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_estranho_nao_vira_notebook_e_o_link_verdadeiro_continua():
    async with _servidor(SEGREDO) as (porta, aceitas):
        notebook = TcpTransport("127.0.0.1", porta, segredo=SEGREDO)
        await notebook.conectar()
        await _esperar(lambda: len(aceitas) == 1)

        # Estranho que fala o protocolo sem saber o segredo.
        leitor, escritor = await asyncio.open_connection("127.0.0.1", porta)
        escritor.write((500).to_bytes(4, "big") + b"x" * 500)
        await escritor.drain()
        with contextlib.suppress(ConnectionError):
            async with asyncio.timeout(3):
                while await leitor.read(4096):
                    pass
        escritor.close()
        assert len(aceitas) == 1

        await aceitas[0].enviar(b"ola")
        assert await anext(notebook.receber()) == b"ola"
        await notebook.fechar()


@pytest.mark.asyncio
async def test_segredo_errado_e_recusado_nas_duas_pontas():
    async with _servidor(SEGREDO) as (porta, aceitas):
        intruso = TcpTransport("127.0.0.1", porta, segredo="outro")
        with pytest.raises(ErroTransporte, match="identifica"):
            await intruso.conectar()
        assert intruso.conectado is False
        assert aceitas == []


@pytest.mark.asyncio
async def test_notebook_recusa_pi_que_nao_se_identifica(monkeypatch):
    monkeypatch.setattr("orion.communication.identificacao.PRAZO_CLIENTE_S", 0.2)
    async with _servidor("") as (porta, _):
        notebook = TcpTransport("127.0.0.1", porta, segredo=SEGREDO)
        with pytest.raises(ErroTransporte, match="identifica"):
            await notebook.conectar()
        assert notebook.conectado is False


@pytest.mark.asyncio
async def test_conexao_calada_e_desligada_no_prazo(monkeypatch):
    monkeypatch.setattr("orion.communication.identificacao.PRAZO_SERVIDOR_S", 0.2)
    async with _servidor(SEGREDO) as (porta, aceitas):
        leitor, escritor = await asyncio.open_connection("127.0.0.1", porta)
        async with asyncio.timeout(2):
            while await leitor.read(4096):
                pass
        escritor.close()
        assert aceitas == []


@pytest.mark.asyncio
async def test_mensagem_colada_na_identificacao_nao_se_perde():
    async with _servidor(SEGREDO) as (porta, aceitas):
        notebook = TcpTransport("127.0.0.1", porta, segredo=SEGREDO)
        await notebook.conectar()
        await notebook.enviar(b"primeira")
        await _esperar(lambda: aceitas)
        assert await anext(aceitas[0].receber()) == b"primeira"
        await notebook.fechar()


@pytest.mark.asyncio
async def test_sem_segredo_a_porta_segue_aberta_mas_avisa(caplog, monkeypatch):
    monkeypatch.delenv("ORION_SEGREDO_LINK", raising=False)
    async with _servidor(None) as (porta, aceitas):
        assert "ORION_SEGREDO_LINK" in caplog.text
        notebook = TcpTransport("127.0.0.1", porta)
        await notebook.conectar()
        await _esperar(lambda: aceitas)
        await notebook.fechar()


@pytest.mark.asyncio
async def test_segredo_vem_da_variavel_de_ambiente(monkeypatch):
    monkeypatch.setenv("ORION_SEGREDO_LINK", SEGREDO)
    async with _servidor(None) as (porta, aceitas):
        notebook = TcpTransport("127.0.0.1", porta)
        await notebook.conectar()
        await _esperar(lambda: aceitas)
        await notebook.fechar()
        with pytest.raises(ErroTransporte):
            await TcpTransport("127.0.0.1", porta, segredo="outro").conectar()
        assert len(aceitas) == 1
