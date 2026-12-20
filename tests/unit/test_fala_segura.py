"""A saudacao de arranque nao pode derrubar o processo.

Em 19/12 a saudacao "Oi! Eu sou o Atom" levantou PortAudioError (saida de audio
ocupada) sem protecao, e o orion-avatar caiu com status 1. Estes testes
protegem: falha de audio vira aviso e o robo segue mudo; cancelamento do
processo NAO e engolido.
"""
import asyncio
import logging

import pytest

from orion.voice.fala_segura import falar_sem_derrubar


class SintetizadorOk:
    def __init__(self):
        self.falou = []

    async def falar(self, frase):
        self.falou.append(frase)


class SintetizadorQuebrado:
    async def falar(self, frase):
        raise RuntimeError("Error opening OutputStream: Illegal combination of I/O devices")


class SintetizadorCancelado:
    async def falar(self, frase):
        raise asyncio.CancelledError()


def test_fala_ok_devolve_verdadeiro_e_fala():
    sint = SintetizadorOk()

    assert asyncio.run(falar_sem_derrubar(sint, "Oi")) is True
    assert sint.falou == ["Oi"]


def test_falha_de_audio_vira_aviso_e_nao_derruba(caplog):
    with caplog.at_level(logging.WARNING):
        resultado = asyncio.run(falar_sem_derrubar(SintetizadorQuebrado(), "Oi"))

    assert resultado is False
    assert "seguindo mudo" in caplog.text


def test_cancelamento_nao_e_engolido():
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(falar_sem_derrubar(SintetizadorCancelado(), "Oi"))
