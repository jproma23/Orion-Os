"""Testes do DetectorGestos (Cap 8, gestos do Kamal) - mãos sintéticas,
sem câmera nem mediapipe: só os 21 pontos normalizados.

Vocabulário desde 2026-11-17: joinha = SIM, indicador balançando = NÃO, mão
aberta balançando de lado = TCHAU, de cima a baixo = VEM CÁ, 1 a 3 dedos
parados = NÚMERO.
"""

from orion.vision.gestos import DetectorGestos, eh_joinha, mao_aberta


def _mao_neutra() -> list[tuple[float, float]]:
    """Mão aberta parada - a pose do chamado, sem o movimento."""
    pontos = [(0.5, 0.5)] * 21
    # todos os dedos esticados (pontas acima das juntas)
    for ponta, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
        pontos[pip] = (0.5, 0.45)
        pontos[ponta] = (0.5, 0.35)
    pontos[2] = (0.42, 0.55)
    pontos[3] = (0.40, 0.53)
    pontos[4] = (0.38, 0.52)
    return pontos


def _joinha() -> list[tuple[float, float]]:
    pontos = [(0.5, 0.5)] * 21
    # polegar esticado para cima
    pontos[2] = (0.45, 0.60)
    pontos[3] = (0.45, 0.52)
    pontos[4] = (0.45, 0.45)
    # os quatro dedos dobrados (ponta abaixo da junta)
    for ponta, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
        pontos[pip] = (0.55, 0.55)
        pontos[ponta] = (0.55, 0.62)
    return pontos


def _mao_chamando(x: float = 0.5, y: float = 0.35) -> list[tuple[float, float]]:
    """Mão aberta com a ponta do dedo médio (ponto 12) numa posição dada -
    é esse ponto que o detector segue para medir o balanço."""
    pontos = _mao_neutra()
    pontos[12] = (x, y)
    return pontos


def _punho() -> list[tuple[float, float]]:
    """Mão fechada: nem joinha (polegar dobrado), nem aberta."""
    pontos = [(0.5, 0.5)] * 21
    for ponta, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
        pontos[pip] = (0.5, 0.45)
        pontos[ponta] = (0.5, 0.60)
    pontos[2] = (0.45, 0.55)
    pontos[3] = (0.45, 0.57)
    pontos[4] = (0.45, 0.60)
    return pontos


def test_poses_estaticas():
    assert eh_joinha(_joinha())
    assert not eh_joinha(_mao_neutra())
    assert mao_aberta(_mao_neutra())
    assert not mao_aberta(_punho())
    assert not mao_aberta(_joinha())


def test_joinha_estavel_vira_sim():
    detector = DetectorGestos(frames_joinha=3)
    resultado = None
    for i in range(4):
        resultado = detector.alimentar(_joinha(), agora=10.0 + i * 0.2) or resultado
    assert resultado == "sim"


def test_sem_mao_no_quadro_nao_dispara_nada():
    detector = DetectorGestos()
    for i in range(10):
        assert detector.alimentar(None, agora=10.0 + i * 0.2) is None


def test_mao_aberta_parada_nao_chama():
    """Mão levantada e parada NÃO é chamado - falta o balanço. Sem isso,
    qualquer pessoa com a mão erguida no quadro mandaria o robô vir."""
    detector = DetectorGestos()
    for i in range(8):
        assert detector.alimentar(_mao_neutra(), agora=10.0 + i * 0.2) is None


def test_mao_balancando_de_lado_vira_tchau():
    """MUDOU EM 17/11 (dono: "tchau"). Ate aqui os dois eixos davam "vem", e
    o tchau do Kamal chamava o robo. De lado e tchau; chamar e de cima a baixo."""
    detector = DetectorGestos()
    resultado = None
    for i, x in enumerate((0.40, 0.50, 0.40, 0.50, 0.40, 0.50)):
        resultado = detector.alimentar(_mao_chamando(x=x), agora=10.0 + i * 0.2) or resultado
    assert resultado == "tchau"


def test_mao_balancando_na_vertical_vira_vem():
    """Chamar com a mão: os dedos sobem e descem."""
    detector = DetectorGestos()
    resultado = None
    for i, y in enumerate((0.30, 0.40, 0.30, 0.40, 0.30, 0.40)):
        resultado = detector.alimentar(_mao_chamando(y=y), agora=10.0 + i * 0.2) or resultado
    assert resultado == "vem"


def test_punho_balancando_nao_chama():
    """O movimento sozinho não basta: sem a mão ABERTA não é chamado."""
    detector = DetectorGestos()
    for i, x in enumerate((0.40, 0.50, 0.40, 0.50, 0.40, 0.50)):
        pontos = _punho()
        pontos[12] = (x, 0.60)
        assert detector.alimentar(pontos, agora=10.0 + i * 0.2) is None


def test_cooldown_segura_repeticao():
    detector = DetectorGestos(frames_joinha=3, cooldown_s=3.0)
    for i in range(4):
        detector.alimentar(_joinha(), agora=10.0 + i * 0.2)
    # logo depois do "sim", mais joinha NAO repete (crianca segura o gesto)
    for i in range(4):
        assert detector.alimentar(_joinha(), agora=11.0 + i * 0.2) is None
    # passado o cooldown, pode de novo
    resultado = None
    for i in range(4):
        resultado = detector.alimentar(_joinha(), agora=15.0 + i * 0.2) or resultado
    assert resultado == "sim"


# ---------- 17/11: tchau, nao e numero ----------


def _dedos(n: int, x: float = 0.5) -> list[tuple[float, float]]:
    """`n` dedos esticados (do indicador para o mindinho), os outros dobrados;
    polegar dobrado (nao e joinha). `x` move a mao inteira de lado."""
    pontos = [(x, 0.5)] * 21
    for i, (ponta, pip) in enumerate(((8, 6), (12, 10), (16, 14), (20, 18))):
        pontos[pip] = (x, 0.45)
        pontos[ponta] = (x, 0.35 if i < n else 0.60)
    pontos[2] = (x - 0.05, 0.55)
    pontos[3] = (x - 0.05, 0.57)
    pontos[4] = (x - 0.05, 0.60)
    return pontos


def test_indicador_balancando_e_nao():
    detector = DetectorGestos()
    resultado = None
    for i, x in enumerate((0.40, 0.50, 0.40, 0.50, 0.40, 0.50)):
        resultado = detector.alimentar(_dedos(1, x=x), agora=10.0 + i * 0.2) or resultado
    assert resultado == "nao"


def test_indicador_parado_e_o_numero_um():
    """O "um" e o "nao" tem a mesma pose: o que separa e estar PARADO."""
    detector = DetectorGestos()
    resultado = None
    for i in range(3):
        resultado = detector.alimentar(_dedos(1), agora=10.0 + i * 0.6) or resultado
    assert resultado == "numero"
    assert detector.ultimo_valor == 1


def test_dois_e_tres_dedos():
    for n in (2, 3):
        detector = DetectorGestos()
        resultado = None
        for i in range(3):
            resultado = detector.alimentar(_dedos(n), agora=10.0 + i * 0.6) or resultado
        assert (resultado, detector.ultimo_valor) == ("numero", n)


def test_quatro_dedos_parados_nao_viram_numero():
    """4 e 5 sao uma mao levantada: disparariam sem ninguem querer."""
    detector = DetectorGestos()
    for i in range(6):
        assert detector.alimentar(_dedos(4), agora=10.0 + i * 0.6) is None


def test_numero_precisa_de_tres_quadros_iguais():
    detector = DetectorGestos()
    assert detector.alimentar(_dedos(2), agora=10.0) is None
    assert detector.alimentar(_dedos(1), agora=10.6) is None
    assert detector.alimentar(_dedos(2), agora=11.2) is None


def test_joinha_ganha_do_numero():
    detector = DetectorGestos(frames_joinha=2)
    resultado = None
    for i in range(3):
        resultado = detector.alimentar(_joinha(), agora=10.0 + i * 0.6) or resultado
    assert resultado == "sim"
