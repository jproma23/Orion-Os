"""Cancelar uma fala nao pode soltar a trava com o audio ainda tocando.

Achado C6-03 da auditoria de 2026-11-09: `Professor.parar()` e o "para"
falado cancelam a tarefa que esta em `Sintetizador.falar`. O cancelamento
saia do `async with self._trava_fala` na hora, com a thread do
`asyncio.to_thread` AINDA dentro de `sd.wait()`. A fala seguinte ("Ta bom,
parei.") entrava num segundo `sd.play()` simultaneo - o SEGV de 05/08 - e
`falando` virava False com o audio no ar (a escuta religava e ouvia a propria
voz).

D12/D13 (2026-11-21): o conserto de 10/11 ainda deixava DUAS threads fechando
o mesmo stream - o `sd.stop()` do cancelamento e o `finally` do `sd.wait()` da
fala. Resultado no Notebook: `double free or corruption` e um travamento com
todas as threads em futex. O duble antigo deixava `stop`/`wait` sem fechar
nada, e por isso a corrida passava verde. O duble de agora e RIGOROSO: anota a
thread de cada chamada no stream, falha se alguem usa um stream ja fechado e
conta os `close`.

Usa o Sintetizador REAL; troca so o piper e o sounddevice por dubles. Roda
sem placa de som nem modelo (os dubles entram em sys.modules quando o pacote
real falta).
"""
from __future__ import annotations

import asyncio
import importlib
import sys
import threading
import time
import types

import pytest

np = pytest.importorskip("numpy")


class _StreamFalso:
    """`sd.OutputStream` rigoroso: cada `write` "toca" 50 ms de verdade."""

    def __init__(self, som, **_kwargs):
        self._som = som
        self.threads: set[int] = set()
        self.fechamentos = 0
        self.abortado = False
        self._aberto = True
        som.streams.append(self)

    def _uso(self, nome):
        self.threads.add(threading.get_ident())
        if not self._aberto:
            raise AssertionError(f"{nome}() num stream ja fechado - e o double free do D12")

    def start(self):
        self._uso("start")
        with self._som.trava:
            self._som.ativos += 1
            self._som.pico = max(self._som.pico, self._som.ativos)

    def write(self, bloco):
        self._uso("write")
        time.sleep(0.05)

    def stop(self):
        self._uso("stop")

    def abort(self):
        self._uso("abort")
        self.abortado = True

    def close(self):
        self._uso("close")
        self.fechamentos += 1
        self._aberto = False
        with self._som.trava:
            self._som.ativos -= 1


class _SomFalso:
    """sounddevice de mentira que so oferece o stream rigoroso.

    `play`/`wait`/`stop` globais EXPLODEM: o conserto de 21/11 nao pode voltar
    a eles sem que um teste perceba."""

    def __init__(self):
        self.trava = threading.Lock()
        self.ativos = 0
        self.pico = 0
        self.streams: list[_StreamFalso] = []

    def OutputStream(self, **kwargs):  # noqa: N802 - nome da API do sounddevice
        return _StreamFalso(self, **kwargs)

    def proibido(self, *args, **kwargs):
        raise AssertionError("sd.play/sd.wait/sd.stop globais: a corrida do D12/D13")


@pytest.fixture
def sintese_com_som_falso(monkeypatch):
    som = _SomFalso()
    try:
        import sounddevice  # noqa: F401
    except ImportError:
        monkeypatch.setitem(sys.modules, "sounddevice", types.ModuleType("sounddevice"))
    try:
        import piper  # noqa: F401
    except ImportError:
        piper_falso = types.ModuleType("piper")
        piper_falso.PiperVoice = type("PiperVoice", (), {"load": staticmethod(lambda c: object())})
        monkeypatch.setitem(sys.modules, "piper", piper_falso)
    # O reimport abaixo tambem religa o ATRIBUTO `orion.voice.sintese` do pacote,
    # que o delitem nao devolve: sem isto os testes seguintes faziam monkeypatch
    # na copia nova enquanto a classe usava a original (14/11, so no Pi/Notebook).
    import orion.voice as pacote_voz

    monkeypatch.setattr(
        pacote_voz, "sintese", sys.modules.get("orion.voice.sintese"), raising=False
    )
    monkeypatch.delitem(sys.modules, "orion.voice.sintese", raising=False)
    sintese = importlib.import_module("orion.voice.sintese")
    sd = sintese.sd
    monkeypatch.setattr(sd, "OutputStream", som.OutputStream, raising=False)
    for nome in ("play", "wait", "stop"):
        monkeypatch.setattr(sd, nome, som.proibido, raising=False)
    monkeypatch.setattr(
        sd, "query_devices", lambda idx=None: {"default_samplerate": 22050}, raising=False
    )

    s = sintese.Sintetizador.__new__(sintese.Sintetizador)
    s._trava_fala = asyncio.Lock()
    s._trava_sintese = threading.Lock()
    s.falando = False
    s.fim_ultima_fala = float("-inf")
    s._indice_dispositivo_saida = None
    # 0,5 s de audio = 10 blocos de 50 ms
    s._sintetizar = lambda texto: (np.zeros(11025, dtype=np.int16), 22050)
    return s, som


@pytest.mark.asyncio
async def test_cancelar_fala_nao_deixa_dois_play_simultaneos(sintese_com_som_falso):
    s, som = sintese_com_som_falso
    aula = asyncio.create_task(s.falar("frase da aula"))  # Professor._conduzir
    await asyncio.sleep(0.1)
    aula.cancel()  # Professor.parar() -> self._tarefa.cancel()
    with pytest.raises(asyncio.CancelledError):
        await aula

    # Quando o cancelamento termina, o audio ja parou de verdade.
    assert som.ativos == 0, "a trava foi solta com a frase ainda tocando"
    assert s.falando is False
    cancelada = som.streams[0]
    assert cancelada.abortado, "cancelar tem que calar o audio na hora"

    await s.falar("Ta bom, parei.")  # RESPOSTA_PARAR falada em seguida
    assert som.pico == 1, f"{som.pico} falas tocando juntas - e o SEGV de 05/08"


@pytest.mark.asyncio
async def test_so_a_thread_da_fala_mexe_no_stream_e_fecha_uma_vez(sintese_com_som_falso):
    """REGRESSAO D12/D13 (2026-11-21): o cancelamento fechava o stream de uma
    thread e a fala fechava o mesmo stream de outra."""
    s, som = sintese_com_som_falso
    fala = asyncio.create_task(s.falar("Ah, muito melhor, senhor."))
    await asyncio.sleep(0.12)  # ja tocando
    fala.cancel()  # o "para" pelo chat
    with pytest.raises(asyncio.CancelledError):
        await fala
    await s.falar("Ta bom, parei.")

    for stream in som.streams:
        assert len(stream.threads) == 1, "duas threads mexeram no mesmo stream"
        assert stream.fechamentos == 1, f"stream fechado {stream.fechamentos} vezes"


@pytest.mark.asyncio
async def test_cancelar_cala_em_menos_de_um_bloco_e_meio(sintese_com_som_falso):
    """O "para" nao pode esperar a frase acabar: ela tem 0,5 s aqui."""
    s, _som = sintese_com_som_falso
    fala = asyncio.create_task(s.falar("uma frase comprida"))
    await asyncio.sleep(0.1)
    inicio = time.monotonic()
    fala.cancel()
    with pytest.raises(asyncio.CancelledError):
        await fala
    assert time.monotonic() - inicio < 0.075 * 2


@pytest.mark.asyncio
async def test_falando_so_desliga_quando_o_audio_acaba(sintese_com_som_falso):
    s, som = sintese_com_som_falso
    aula = asyncio.create_task(s.falar("frase da aula"))
    await asyncio.sleep(0.1)
    aula.cancel()
    await asyncio.sleep(0)  # o cancelamento chegou, mas a thread ainda toca
    # Enquanto houver audio no ar, a escuta tem que continuar surda.
    if som.ativos:
        assert s.falando is True
    with pytest.raises(asyncio.CancelledError):
        await aula
    assert s.falando is False and som.ativos == 0


@pytest.mark.asyncio
async def test_cancelar_durante_a_sintese_nem_comeca_a_tocar(sintese_com_som_falso):
    s, som = sintese_com_som_falso

    def _sintese_lenta(texto):
        time.sleep(0.3)  # Piper pensando
        return np.zeros(10, dtype=np.int16), 22050

    s._sintetizar = _sintese_lenta
    tarefa = asyncio.create_task(s.falar("uma frase comprida"))
    await asyncio.sleep(0.05)
    tarefa.cancel()
    with pytest.raises(asyncio.CancelledError):
        await tarefa
    await asyncio.sleep(0.4)  # tempo de sobra para a thread velha tocar
    assert som.pico == 0, "a frase cancelada na sintese nao pode ir ao alto-falante"


# ---------------------------------------------------------------------------
# O "PARA" CALA (2026-11-22). Medido no robô às 07:27:54: o "para" pelo chat
# parou as rodas e o robô seguiu falando a explicação inteira - o
# `interromper_fala` existia e ninguém chamava. `calar()` corta a fala que
# está saindo, pela mesma bandeira do D12 (só a thread dela mexe no stream).
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_calar_corta_a_fala_em_andamento_sem_erro(sintese_com_som_falso):
    s, som = sintese_com_som_falso
    fala = asyncio.create_task(s.falar("O meu LiDAR é do tipo tempo de voo..."))
    await asyncio.sleep(0.12)  # já tocando
    inicio = time.monotonic()
    s.calar()
    await fala  # termina NORMALMENTE: calar não é erro
    assert time.monotonic() - inicio < 0.15, "calar tem que cortar em até um bloco"
    assert som.streams[0].abortado
    assert s.falando is False


@pytest.mark.asyncio
async def test_calar_nao_corta_a_fala_que_espera_na_fila(sintese_com_som_falso):
    """O "Parado." espera a fala longa soltar a trava e tem que sair inteiro."""
    s, som = sintese_com_som_falso
    longa = asyncio.create_task(s.falar("explicação longa"))
    await asyncio.sleep(0.12)
    parado = asyncio.create_task(s.falar("Parado."))
    await asyncio.sleep(0)
    s.calar()
    await longa
    await parado
    assert som.streams[0].abortado
    assert not som.streams[1].abortado, "o 'Parado.' foi cortado junto"


def test_calar_sem_fala_nao_faz_nada(sintese_com_som_falso):
    s, _som = sintese_com_som_falso
    s.calar()  # não pode levantar
