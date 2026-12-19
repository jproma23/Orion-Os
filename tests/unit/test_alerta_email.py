"""Aviso de estranho por e-mail: foto anexada, cooldown e sem config nao envia."""
import asyncio

import pytest

from orion.kernel.event_bus import EventBus
from orion.vision.alerta_email import AlertaEmail

CONF = {"habilitado": True, "remetente": "atom@exemplo.com",
        "destinatario": "dono@exemplo.com", "cooldown_s": 300}


@pytest.mark.asyncio
async def test_envia_com_foto_e_respeita_cooldown(tmp_path):
    foto = tmp_path / "estranho_1.jpg"
    foto.write_bytes(b"\xff\xd8foto")
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    enviadas = []
    AlertaEmail(bus, CONF, enviar=enviadas.append, senha="x").registrar()
    dados = {"tipo": "pessoa", "desconhecidos": 1, "foto": str(foto),
             "hora": "2026-12-15 12:30:00", "na_patrulha": True}
    await bus.publish("sentinela.alerta", dados)
    await bus.publish("sentinela.alerta", dados)  # cooldown: nao repete
    await bus.aguardar_fila_vazia()
    assert len(enviadas) == 1
    msg = enviadas[0]
    assert msg["To"] == "dono@exemplo.com"
    assert "patrulha" in msg["Subject"]
    anexos = list(msg.iter_attachments())
    assert len(anexos) == 1 and anexos[0].get_filename() == "estranho_1.jpg"
    bus.parar()
    await tarefa


@pytest.mark.asyncio
async def test_sem_senha_ou_destinatario_nao_envia_nem_quebra():
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    enviadas = []
    AlertaEmail(bus, CONF, enviar=enviadas.append, senha="").registrar()
    AlertaEmail(bus, {**CONF, "destinatario": ""}, enviar=enviadas.append, senha="x").registrar()
    await bus.publish("sentinela.alerta", {"tipo": "pessoa", "desconhecidos": 1})
    await bus.publish("sentinela.alerta", {"tipo": "barulho"})
    await bus.aguardar_fila_vazia()
    assert enviadas == []
    bus.parar()
    await tarefa
