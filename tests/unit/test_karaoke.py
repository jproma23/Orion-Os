"""Karaoke: LRC, escolha da musica e letra na tela."""
import asyncio

import pytest

from orion.display.karaoke import Karaoke, ler_lrc
from orion.kernel.event_bus import EventBus


def test_ler_lrc_ordena_e_ignora_lixo():
    linhas = ler_lrc("[00:10.00] segunda\nlixo\n[00:02.50] primeira\n[00:10.00]\n")
    assert linhas == [(2.5, "primeira"), (10.0, "segunda")]


@pytest.mark.asyncio
async def test_sem_musica_diz_o_que_tem(tmp_path):
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    karaoke = Karaoke(bus, pasta=str(tmp_path))
    resposta = await karaoke.tocar("qualquer")
    assert "Não achei" in resposta and "data/karaoke" in resposta
    bus.parar()
    await tarefa


@pytest.mark.asyncio
async def test_toca_e_publica_linhas_na_tela(tmp_path):
    (tmp_path / "minha-musica.lrc").write_text(
        "[00:00.10] primeira linha\n[00:00.30] segunda linha\n", encoding="utf-8"
    )
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    eventos = []
    bus.subscribe("display.karaoke", lambda e: eventos.append(e.dados))
    karaoke = Karaoke(bus, pasta=str(tmp_path))
    resposta = await karaoke.tocar("minha musica")
    assert "Karaokê" in resposta
    await asyncio.sleep(0.6)
    await bus.aguardar_fila_vazia()
    linhas = [e["linha"] for e in eventos if e["estado"] == "cantando"]
    assert linhas == ["primeira linha", "segunda linha"]
    assert eventos[0]["proxima"] == "segunda linha"
    await karaoke.parar()
    bus.parar()
    await tarefa


@pytest.mark.asyncio
async def test_lista_mostra_musicas_na_tela(tmp_path):
    (tmp_path / "jingle-bells.lrc").write_text("[00:01.00] oi\n", encoding="utf-8")
    (tmp_path / "bella-ciao.lrc").write_text("[00:01.00] oi\n", encoding="utf-8")
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    eventos = []
    bus.subscribe("display.karaoke", lambda e: eventos.append(e.dados))
    karaoke = Karaoke(bus, pasta=str(tmp_path))
    resposta = await karaoke.tocar("lista")
    await bus.aguardar_fila_vazia()
    assert "2 músicas" in resposta
    assert eventos[-1]["estado"] == "lista"
    assert eventos[-1]["musicas"] == ["bella-ciao", "jingle-bells"]
    bus.parar()
    await tarefa
