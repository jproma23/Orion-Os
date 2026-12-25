"""Testes do detector de atividade sonora (src/orion/voice/vad.py).

Audio sintetico via numpy: "silencio" = ruido de baixa amplitude,
"fala" = senoide de amplitude bem maior.
"""
import pytest

pytest.importorskip("numpy")

import numpy as np  # noqa: E402

from orion.voice.vad import DetectorAtividadeSonora  # noqa: E402


def _silencio(amplitude: float = 0.001, n: int = 16000) -> np.ndarray:
    rng = np.random.default_rng(42)
    return (rng.standard_normal(n) * amplitude).astype("float32")


def _som_alto(amplitude: float = 0.2, n: int = 16000) -> np.ndarray:
    t = np.linspace(0, 1, n, dtype="float32")
    return (amplitude * np.sin(2 * np.pi * 440 * t)).astype("float32")


def test_silencio_e_pulado_e_contado():
    detector = DetectorAtividadeSonora()
    for _ in range(5):
        assert detector.tem_som(_silencio()) is False
    assert detector.janelas_puladas == 5


def test_som_alto_passa_pelo_portao():
    detector = DetectorAtividadeSonora()
    detector.tem_som(_silencio())  # aprende o piso da "sala"
    assert detector.tem_som(_som_alto()) is True


def test_piso_adapta_a_sala_mais_barulhenta():
    """Numa sala com ruido de fundo maior, som pouco acima do ruido nao
    dispara - o piso adaptativo acompanha o ambiente."""
    detector = DetectorAtividadeSonora(fator_acima_do_ruido=2.5, rms_minimo=0.003)
    for _ in range(10):
        detector.tem_som(_silencio(amplitude=0.02))  # sala barulhenta
    # som apenas ~1.4x o ruido de fundo: abaixo do fator 2.5 -> ignorado
    assert detector.tem_som(_silencio(amplitude=0.028)) is False
    # fala de verdade (bem acima do fundo) -> dispara mesmo na sala barulhenta
    assert detector.tem_som(_som_alto(amplitude=0.3)) is True


def test_rms_minimo_evita_disparo_em_sala_muito_silenciosa():
    """Com piso quase zero, qualquer sussurro seria 'fator x piso' - o
    limiar absoluto rms_minimo segura disparos por ruido infimo."""
    detector = DetectorAtividadeSonora(fator_acima_do_ruido=2.5, rms_minimo=0.003)
    for _ in range(10):
        detector.tem_som(_silencio(amplitude=0.0001))
    # 3x o piso, mas ainda abaixo do rms_minimo absoluto -> ignorado
    assert detector.tem_som(_silencio(amplitude=0.0003)) is False


# --- N2 (25/12): a pergunta do dono que nao apareceu no log -----------------

TAXA_HZ = 16000


def _ruido(segundos: float, rms: float, semente: int) -> np.ndarray:
    onda = np.random.default_rng(semente).standard_normal(int(TAXA_HZ * segundos))
    return onda * (rms / np.sqrt(np.mean(onda**2)))


def _detector_na_sala_de_25_12() -> DetectorAtividadeSonora:
    """Sala medida em 25/12: ruido 0,032, com o corte de producao (2,5x)."""
    detector = DetectorAtividadeSonora(fator_acima_do_ruido=2.5, rms_minimo=0.012)
    for i in range(30):
        detector.tem_som(_ruido(3.0, 0.032, i))
    return detector


def test_palavra_curta_nao_se_dilui_na_janela_de_3_segundos():
    """"Atom" dura ~0,5 s: na media da janela ele fica abaixo do corte."""
    detector = _detector_na_sala_de_25_12()
    janela = _ruido(3.0, 0.032, 100)
    inicio = TAXA_HZ
    janela[inicio : inicio + TAXA_HZ // 2] += _ruido(0.5, 0.11, 101)
    media = float(np.sqrt(np.mean(janela**2)))
    assert 0.05 < media < 0.07  # a faixa que o robo descartava
    assert media < detector.limiar()

    assert detector.tem_som(janela) is True


def test_estalo_unico_e_sala_vazia_continuam_sem_gastar_o_whisper():
    detector = _detector_na_sala_de_25_12()
    assert detector.tem_som(_ruido(3.0, 0.032, 200)) is False

    estalo = _ruido(3.0, 0.032, 201)
    estalo[8000:8800] += _ruido(0.05, 0.2, 202)  # 50 ms: batida, nao palavra
    assert detector.tem_som(estalo) is False


def test_quase_fala_descartada_aparece_no_log(caplog):
    """Descarte por pouco deixa rastro em INFO; silencio puro continua em DEBUG."""
    detector = _detector_na_sala_de_25_12()
    with caplog.at_level("INFO", logger="orion.voice.vad"):
        detector.tem_som(_ruido(3.0, 0.032, 300))
        assert caplog.records == []
        detector.tem_som(_ruido(3.0, 0.06, 301))
    assert "descartado por pouco" in caplog.text
