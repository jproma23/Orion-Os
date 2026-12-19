"""Gravar ATE O FIM DA FRASE, e nao janela fixa (2026-11-17).

Dono: "precisamos trabalhar uma forma dele responder mais rapido". O pedido
era gravado em janelas fixas de 5 s: "que horas sao?" (1,5 s) esperava 3,5 s
de silencio antes de o Whisper comecar. Sem ESP32 e sem rede: o buffer dos
ouvidos e alimentado direto.
"""
from __future__ import annotations

import asyncio
import logging
import time

import pytest

pytest.importorskip("numpy")
pytest.importorskip("sounddevice")
pytest.importorskip("faster_whisper")
pytest.importorskip("piper")

import numpy as np  # noqa: E402

from orion.kernel.event_bus import EventBus  # noqa: E402
from orion.voice.captura_audio import ErroAudio  # noqa: E402
from orion.voice.ouvidos_esp32 import OuvidosESP32  # noqa: E402
from orion.voice.vad import DetectorAtividadeSonora  # noqa: E402
from orion.voice.voice_core import TAXA_AUDIO, VoiceCore  # noqa: E402

TAXA = 16000


def _trecho(segundos: float, amp: float) -> np.ndarray:
    """Seno de 300 Hz (fala) ou quase nada (silencio), mono."""
    t = np.arange(int(segundos * TAXA)) / TAXA
    return (amp * np.sin(2 * np.pi * 300 * t)).astype(np.float32)


def _bytes(*trechos: np.ndarray) -> bytes:
    """Mono -> estereo int16 LE intercalado, como o ESP32 manda."""
    mono = np.concatenate(trechos)
    estereo = np.empty(mono.size * 2, dtype="<i2")
    estereo[0::2] = estereo[1::2] = (mono * 32767).astype("<i2")
    return estereo.tobytes()


def _ouvidos_com(cru: bytes) -> OuvidosESP32:
    ouvidos = OuvidosESP32("teste", 0)
    ouvidos._conectado = True
    ouvidos._bruto.extend(cru)
    return ouvidos


def _e_fala(trecho) -> bool:
    return float(np.sqrt(np.mean(np.square(trecho)))) > 0.02


FALA, SILENCIO = 0.2, 0.001


@pytest.mark.asyncio
async def test_para_logo_depois_que_a_pessoa_para_de_falar():
    """1 s de fala no meio de 6 s de audio: volta com fala + 0,7 s, nao 5 s."""
    cru = _bytes(_trecho(0.3, SILENCIO), _trecho(1.0, FALA), _trecho(5.0, SILENCIO))
    ouvidos = _ouvidos_com(cru)

    audio = await ouvidos.gravar_frase(
        maximo_s=12.0, e_fala=_e_fala, silencio_fim_s=0.7, esperar_inicio_s=5.0, continuar=True
    )

    assert len(audio) / TAXA == pytest.approx(0.3 + 1.0 + 0.7, abs=0.15)
    # o resto fica no buffer, para a proxima fala
    assert len(ouvidos._bruto) == len(cru) - len(audio) * 4


@pytest.mark.asyncio
async def test_ninguem_falou_volta_no_tempo_de_espera():
    ouvidos = _ouvidos_com(_bytes(_trecho(6.0, SILENCIO)))
    audio = await ouvidos.gravar_frase(
        maximo_s=12.0, e_fala=_e_fala, esperar_inicio_s=2.0, continuar=True
    )
    assert len(audio) / TAXA == pytest.approx(2.0, abs=0.11)


@pytest.mark.asyncio
async def test_falatorio_sem_fim_para_no_teto():
    ouvidos = _ouvidos_com(_bytes(_trecho(10.0, FALA)))
    audio = await ouvidos.gravar_frase(maximo_s=3.0, e_fala=_e_fala, continuar=True)
    assert len(audio) / TAXA == pytest.approx(3.0, abs=0.11)


@pytest.mark.asyncio
async def test_eco_da_propria_voz_nao_abre_a_frase():
    """Som que chega antes de `ignorar_ate` e o rastro dele pelo WiFi."""
    cru = _bytes(_trecho(0.5, FALA), _trecho(3.0, SILENCIO))
    ouvidos = _ouvidos_com(cru)
    audio = await ouvidos.gravar_frase(
        maximo_s=12.0,
        e_fala=_e_fala,
        silencio_fim_s=0.3,
        esperar_inicio_s=2.0,
        continuar=True,
        ignorar_ate=1.0,
        relogio=lambda: 0.0,  # sempre "antes": todo som e eco
    )
    # sem o portao, o eco abriria a frase e 0,3 s de silencio a fecharia (0,8 s)
    assert len(audio) / TAXA == pytest.approx(2.0, abs=0.11)


@pytest.mark.asyncio
async def test_sem_continuar_o_audio_velho_e_jogado_fora():
    ouvidos = _ouvidos_com(_bytes(_trecho(2.0, FALA)))  # velho: fala alta

    async def _chegando():
        await asyncio.sleep(0.01)
        ouvidos._bruto.extend(_bytes(_trecho(1.5, SILENCIO)))
        ouvidos._chegou.set()

    alimentador = asyncio.create_task(_chegando())
    audio = await ouvidos.gravar_frase(maximo_s=12.0, e_fala=_e_fala, esperar_inicio_s=1.0)
    await alimentador
    assert float(np.sqrt(np.mean(np.square(audio)))) < 0.01


@pytest.mark.asyncio
async def test_ouvidos_fora_levanta_erro_de_audio():
    ouvidos = OuvidosESP32("teste", 0)
    with pytest.raises(ErroAudio):
        await ouvidos.gravar_frase(maximo_s=5.0, e_fala=_e_fala)


def test_e_fala_nao_mexe_no_piso_de_ruido():
    """Dez pedacos de fala por segundo no historico subiriam o piso."""
    detector = DetectorAtividadeSonora(rms_minimo=0.001)
    for _ in range(10):
        detector.tem_som(_trecho(1.0, SILENCIO))
    piso = detector.piso_de_ruido()

    for _ in range(50):
        assert detector.e_fala(_trecho(0.1, FALA))
    assert not detector.e_fala(_trecho(0.1, SILENCIO))
    assert detector.piso_de_ruido() == piso


# ---------------------------------------------------------------- VoiceCore


class _Transcritor:
    def __init__(self, textos):
        self._textos = list(textos)

    async def transcrever(self, audio) -> str:
        return self._textos.pop(0) if self._textos else ""


class _Sintetizador:
    def __init__(self):
        self.falas = []
        self.falando = False
        self.fim_ultima_fala = 100.0
        self.inicio_ultimo_som = float("-inf")

    async def falar(self, texto):
        self.inicio_ultimo_som = time.monotonic()
        self.falas.append(texto)

    def falou_desde(self, instante, rastro_s):
        return False


async def _sessao(gravar_frase, detector, gravar_audio=None):
    """Uma sessao sem palavra de ativacao: uma fala e dois silencios."""
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    sintetizador = _Sintetizador()

    async def processar(texto):
        return "sao dez horas"

    async def _janela_fixa(duracao):
        raise AssertionError("gravou em janela fixa")

    voz = VoiceCore(
        bus,
        indice_microfone=0,
        transcritor=_Transcritor(["que horas sao"]),
        sintetizador=sintetizador,
        processar_comando=processar,
        gravar_audio=gravar_audio or _janela_fixa,
        exigir_palavra_ativacao=False,
        detector_atividade=detector,
        assentamento_pos_fala_s=0.0,
        gravar_frase=gravar_frase,
        silencio_fim_frase_s=0.6,
        maximo_frase_s=9.0,
        # a sessao fecha com os DOIS silencios de 5 s do roteiro; o padrao do
        # robo e 40 s (dono, 22/11) e nao e o que este teste mede
        silencio_para_fechar_s=10.0,
    )
    await voz.ciclo_uma_vez()
    bus.parar()
    await tarefa
    return sintetizador


@pytest.mark.asyncio
async def test_a_conversa_grava_ate_o_fim_da_frase(caplog):
    chamadas = []
    audios = [_trecho(1.5, FALA), _trecho(5.0, SILENCIO), _trecho(5.0, SILENCIO)]

    async def gravar_frase(**kwargs):
        chamadas.append(kwargs)
        return audios.pop(0)

    with caplog.at_level(logging.INFO, logger="orion.voice.voice_core"):
        sintetizador = await _sessao(gravar_frase, DetectorAtividadeSonora(rms_minimo=0.01))

    assert sintetizador.falas == ["sao dez horas"]
    assert len(chamadas) == 3  # a fala e os dois silencios que fecham a sessao
    primeira = chamadas[0]
    # a janela antiga (5 s) vira quanto se espera alguem COMECAR a falar
    assert primeira["esperar_inicio_s"] == 5.0
    assert primeira["silencio_fim_s"] == 0.6
    assert primeira["maximo_s"] == 9.0
    assert primeira["continuar"] is False
    # o eco da propria voz (fim da ultima fala + rastro de 1 s) nao abre a frase
    assert primeira["ignorar_ate"] == pytest.approx(101.0)
    medidas = [r.getMessage() for r in caplog.records if "tempo da resposta" in r.getMessage()]
    assert len(medidas) == 1
    assert "fim de frase 0.6 s" in medidas[0]


@pytest.mark.asyncio
async def test_sem_vad_continua_em_janela_fixa():
    janelas = []

    async def gravar_audio(duracao):
        janelas.append(duracao)
        return [_trecho(1.0, FALA), np.zeros(10, dtype=np.float32)][min(len(janelas) - 1, 1)]

    async def gravar_frase(**kwargs):
        raise AssertionError("sem VAD nao ha como achar o fim da frase")

    # sem detector a sessao nao sabe o que e silencio: o transcritor vazio fecha
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())

    async def processar(texto):
        return "ok"

    voz = VoiceCore(
        bus,
        indice_microfone=0,
        transcritor=_Transcritor(["que horas sao"]),
        sintetizador=_Sintetizador(),
        processar_comando=processar,
        gravar_audio=gravar_audio,
        exigir_palavra_ativacao=False,
        assentamento_pos_fala_s=0.0,
        gravar_frase=gravar_frase,
    )
    await voz.ciclo_uma_vez()
    bus.parar()
    await tarefa
    assert janelas and all(d == 5.0 for d in janelas)


def test_taxa_do_audio_e_a_dos_ouvidos():
    from orion.voice.ouvidos_esp32 import TAXA_ESP32

    assert TAXA_AUDIO == TAXA_ESP32


@pytest.mark.asyncio
async def test_o_log_diz_quanto_gravou_e_por_que_parou(caplog):
    """Medicao da espera real das falas (2026-12-13): cada gravacao termina
    com uma linha que diz quanto durou e por que parou."""
    caplog.set_level(logging.INFO, logger="orion.voice.ouvidos_esp32")
    ouvidos = _ouvidos_com(_bytes(_trecho(0.3, SILENCIO), _trecho(1.0, FALA), _trecho(5.0, SILENCIO)))
    await ouvidos.gravar_frase(maximo_s=12.0, e_fala=_e_fala, silencio_fim_s=0.7,
                               esperar_inicio_s=5.0, continuar=True)
    assert "terminou por fim da frase" in caplog.text
    caplog.clear()
    ouvidos = _ouvidos_com(_bytes(_trecho(10.0, FALA)))
    await ouvidos.gravar_frase(maximo_s=3.0, e_fala=_e_fala, continuar=True)
    assert "terminou por limite" in caplog.text
    caplog.clear()
    ouvidos = _ouvidos_com(_bytes(_trecho(6.0, SILENCIO)))
    await ouvidos.gravar_frase(maximo_s=12.0, e_fala=_e_fala, esperar_inicio_s=2.0, continuar=True)
    assert "terminou por ninguem falou" in caplog.text
