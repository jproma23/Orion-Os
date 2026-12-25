"""Fala em esteira: a frase seguinte e gerada enquanto a atual toca (2026-11-22).

Dono, 22/11: *"ele nao precisa esperar o Piper transcrever para comecar a
falar, isso atrasa demais; Piper gerando e ele ja falando"*. Lido no codigo:
cada frase era gerada INTEIRA, tocada, seguida de 0,9 s de assentamento, e so
entao a proxima comecava a ser gerada - um buraco de (0,9 s + sintese) entre
TODAS as frases da resposta.

SIMULADOR DO PIPER (pedido do dono): o `Sintetizador` aqui e o de verdade, com
a trava e o caminho real; so o Piper e o alto-falante sao falsos, com tempos
conhecidos. Assim o teste mede o buraco entre as frases sem som nenhum.
"""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

pytest.importorskip("numpy")
pytest.importorskip("sounddevice")
pytest.importorskip("faster_whisper")
pytest.importorskip("piper")

from orion.kernel.event_bus import EventBus  # noqa: E402
from orion.voice import sintese  # noqa: E402
from orion.voice.voice_core import VoiceCore  # noqa: E402

#: Tempos do simulador (s). A sintese real do Piper no Notebook nao foi medida;
#: estes so precisam ser conhecidos para a conta do buraco.
SINTESE_S = 0.3
TOCAR_S = 0.4
ASSENTAMENTO_S = 0.9


class PiperSimulado:
    """Gera silencio em SINTESE_S e conta quantas sinteses correm juntas."""

    def __init__(self):
        self._trava = threading.Lock()
        self.simultaneas = 0
        self.max_simultaneas = 0

    def synthesize_wav(self, texto, wav_out, syn_config=None):
        with self._trava:
            self.simultaneas += 1
            self.max_simultaneas = max(self.max_simultaneas, self.simultaneas)
        time.sleep(SINTESE_S)
        wav_out.setnchannels(1)
        wav_out.setsampwidth(2)
        wav_out.setframerate(22050)
        wav_out.writeframes(b"\x00\x00" * 2205)
        with self._trava:
            self.simultaneas -= 1


@pytest.fixture
def simulador(monkeypatch):
    piper = PiperSimulado()
    tocadas: list[tuple[float, float]] = []

    def _tocar(audio, taxa, dispositivo, cancelada, ao_comecar=None):
        if cancelada.is_set():
            return
        if ao_comecar is not None:
            ao_comecar()
        inicio = time.monotonic()
        time.sleep(TOCAR_S)
        tocadas.append((inicio, time.monotonic()))

    monkeypatch.setattr(sintese.PiperVoice, "load", staticmethod(lambda caminho: piper), raising=False)
    monkeypatch.setattr(sintese.sd, "query_devices", lambda indice=None: {"default_samplerate": 22050})
    monkeypatch.setattr(sintese, "_tocar_cancelavel", _tocar)
    sintetizador = sintese.Sintetizador("modelo-falso.onnx", aplicar_timbre=False)
    return sintetizador, piper, tocadas


def _voz(bus, frases, sintetizador):
    async def em_frases(texto):
        for f in frases:
            yield f

    async def inteiro(texto):
        return " ".join(frases)

    return VoiceCore(
        event_bus=bus,
        indice_microfone=0,
        transcritor=None,
        sintetizador=sintetizador,
        processar_comando=inteiro,
        processar_comando_em_frases=em_frases,
        assentamento_pos_fala_s=ASSENTAMENTO_S,
    )


async def _responder(frases, sintetizador):
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    voz = _voz(bus, frases, sintetizador)
    await voz._responder_falando_por_frases("conta uma historia")
    fim = time.monotonic()
    bus.parar()
    await tarefa
    return voz, fim


@pytest.mark.asyncio
async def test_sem_buraco_entre_as_frases(simulador):
    """O alvo do pacote: < 0,2 s entre o fim de uma frase e o comeco da outra.
    No codigo velho o buraco era ASSENTAMENTO_S + SINTESE_S (~1,2 s aqui)."""
    sintetizador, _, tocadas = simulador
    await _responder(["Era uma vez.", "Um robo.", "Que falava."], sintetizador)

    assert len(tocadas) == 3
    buracos = [tocadas[i + 1][0] - tocadas[i][1] for i in range(len(tocadas) - 1)]
    assert max(buracos) < 0.2, f"buracos entre frases: {buracos}"


@pytest.mark.asyncio
async def test_assentamento_continua_no_fim_da_resposta(simulador):
    """O microfone so volta depois do rastro do Wi-Fi: a espera sai do MEIO da
    resposta, nao do fim (e o que impede ele de ouvir a propria voz)."""
    sintetizador, _, tocadas = simulador
    _, fim = await _responder(["Primeira.", "Segunda."], sintetizador)

    assert fim - tocadas[-1][1] >= ASSENTAMENTO_S - 0.05


@pytest.mark.asyncio
async def test_piper_nunca_gera_duas_frases_ao_mesmo_tempo(simulador):
    """O PiperVoice e um objeto C++ sem reentrancia (o SEGV de 05/08)."""
    sintetizador, piper, _ = simulador
    await _responder(["Uma.", "Duas.", "Tres.", "Quatro."], sintetizador)

    assert piper.max_simultaneas == 1


@pytest.mark.asyncio
async def test_fala_de_fora_no_meio_nao_gera_junto(simulador):
    """A saudacao chama `sintetizador.falar` direto, por fora da resposta:
    mesmo assim, nunca duas sinteses juntas."""
    sintetizador, piper, tocadas = simulador
    await asyncio.gather(
        _responder(["Uma.", "Duas.", "Tres."], sintetizador),
        sintetizador.falar("Oi, Kamal!"),
    )

    assert piper.max_simultaneas == 1
    assert len(tocadas) == 4


@pytest.mark.asyncio
async def test_interrompida_nao_toca_as_que_ja_estavam_prontas(simulador):
    """Gerada antes nao quer dizer dita: o 'para' descarta a frase pronta."""
    sintetizador, _, tocadas = simulador
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    voz = _voz(bus, ["Uma.", "Duas.", "Tres."], sintetizador)

    async def interromper_no_meio_da_primeira():
        await asyncio.sleep(SINTESE_S + TOCAR_S / 2)
        voz.interromper_fala()

    await asyncio.gather(
        voz._responder_falando_por_frases("conta"),
        interromper_no_meio_da_primeira(),
    )
    bus.parar()
    await tarefa

    assert len(tocadas) == 1
