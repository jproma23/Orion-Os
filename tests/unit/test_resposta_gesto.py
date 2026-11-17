"""O gesto vira resposta na conversa (2026-11-17) - mission/resposta_gesto.py."""
from __future__ import annotations

import random

import pytest

from orion.kernel.event_bus import EventBus, Evento
from orion.mission.resposta_gesto import RespostaPorGesto


class _Cena:
    def __init__(self, ultima_fala="Kamal, quer ouvir uma historinha?", terminou=100.0):
        self.t = 105.0
        self.fala_robo = (ultima_fala, terminou)
        self.respondidos: list[str] = []
        self.falas: list[str] = []
        self.sessoes = 0

        async def responder(texto):
            self.respondidos.append(texto)
            return "Era uma vez o Optimus Prime..."

        async def falar(texto):
            self.falas.append(texto)

        def abrir():
            self.sessoes += 1

        self.r = RespostaPorGesto(
            EventBus(),
            responder=responder,
            falar=falar,
            ultima_fala=lambda: self.fala_robo,
            abrir_sessao=abrir,
            agora=lambda: self.t,
            sorteio=random.Random(0),
        )

    async def gesto(self, tipo, **dados):
        await self.r._ao_gesto(Evento("gesto.detectado", {"tipo": tipo, **dados}))


@pytest.mark.asyncio
async def test_joinha_depois_da_pergunta_e_sim():
    cena = _Cena()
    await cena.gesto("sim")
    assert cena.respondidos == ["sim"]
    assert cena.falas == ["Era uma vez o Optimus Prime..."]
    assert cena.sessoes == 1


@pytest.mark.asyncio
async def test_nao_e_numero_viram_texto():
    cena = _Cena()
    await cena.gesto("nao")
    cena2 = _Cena(ultima_fala="Quantos anos voce tem?")
    await cena2.gesto("numero", valor=3)
    assert cena.respondidos == ["não"] and cena2.respondidos == ["3"]


@pytest.mark.asyncio
async def test_sem_pergunta_o_joinha_nao_gasta_ia():
    cena = _Cena(ultima_fala="Tudo em ordem por aqui, senhor.")
    await cena.gesto("sim")
    assert cena.respondidos == [] and cena.falas == []


@pytest.mark.asyncio
async def test_pergunta_velha_nao_e_respondida():
    cena = _Cena()
    cena.t = 100.0 + 46.0
    await cena.gesto("sim")
    assert cena.respondidos == []


@pytest.mark.asyncio
async def test_responde_uma_vez_so():
    """Dois joinhas, ou joinha e "sim" falado: a pergunta ja foi respondida."""
    cena = _Cena()
    await cena.gesto("sim")
    cena.t += 4
    await cena.gesto("sim")
    assert cena.respondidos == ["sim"]

    falada = _Cena()
    await falada.r._ao_responderem(Evento("voice.command_received", {"texto": "quero"}))
    await falada.gesto("sim")
    assert falada.respondidos == []


@pytest.mark.asyncio
async def test_falando_ele_nao_e_interrompido_pelo_gesto():
    cena = _Cena()
    await cena.r._ao_mudar_voz(Evento("voice.status", {"estado": "SPEAKING"}))
    await cena.gesto("sim")
    await cena.gesto("tchau")
    assert cena.respondidos == [] and cena.falas == []


@pytest.mark.asyncio
async def test_tchau_com_o_nome_de_quem_acenou_e_uma_vez_por_minuto():
    cena = _Cena(ultima_fala="")
    await cena.r._ao_ver(Evento("vision.person_recognized", {"nome": "Kamal"}))
    await cena.gesto("tchau")
    cena.t += 30
    await cena.gesto("tchau")
    assert len(cena.falas) == 1 and "Kamal" in cena.falas[0]
    assert cena.respondidos == []  # despedida nao passa pela IA


@pytest.mark.asyncio
async def test_tchau_sem_ninguem_reconhecido():
    cena = _Cena(ultima_fala="")
    await cena.gesto("tchau")
    assert cena.falas and "{nome}" not in cena.falas[0]


@pytest.mark.asyncio
async def test_vem_fica_com_o_pi():
    cena = _Cena()
    await cena.gesto("vem")
    assert cena.respondidos == [] and cena.falas == []


@pytest.mark.asyncio
async def test_erro_na_resposta_nao_derruba_quem_publicou():
    cena = _Cena()

    async def quebra(texto):
        raise RuntimeError("IA fora")

    cena.r._responder = quebra
    await cena.gesto("sim")  # nao levanta
