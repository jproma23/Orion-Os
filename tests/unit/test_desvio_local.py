"""Desvio local do EXPLORE (2026-11-01, EDR-0037).

Caso real que o originou: com 25,7 cm livres a frente o EXPLORE mandou andar
30 cm e bateu na comoda; a IA mandou explorar de novo e ele bateu na parede.
O dono: o problema nao e decidir andar, e nao desviar.
"""
import math

import pytest

from motion_core.navigation.desvio_local import (
    AVANCAR,
    BLOQUEADO,
    GIRAR,
    escolher_passo,
    livre_na_direcao,
)


def _sala(padrao=300.0, **faixas):
    """360 raios a `padrao` cm, com faixas sobrescritas: f70_110=25 poe 25 cm
    de 70 a 110 graus (0 esquerda, 90 frente, 180 direita)."""
    raios = [padrao] * 360
    for nome, distancia in faixas.items():
        inicio, fim = (int(x) for x in nome[1:].split("_"))
        for angulo in range(inicio, fim + 1):
            raios[angulo % 360] = distancia
    return raios


def _parede_a_frente(distancia_cm, meia_abertura=60, padrao=300.0):
    """Parede RETA perpendicular a frente, a `distancia_cm` do LiDAR: o raio
    no angulo a mede distancia / cos(a - 90). Um leque com a mesma distancia
    em todos os angulos fica mais perto nas bordas do corredor."""
    raios = [padrao] * 360
    for delta in range(-meia_abertura, meia_abertura + 1):
        raios[(90 + delta) % 360] = distancia_cm / math.cos(math.radians(delta))
    return raios


def test_frente_aberta_avanca_o_passo_inteiro():
    passo = escolher_passo(_sala())
    assert passo.acao == AVANCAR
    assert passo.valor == 30.0


def test_frente_a_65_cm_avanca_so_o_que_cabe_ate_o_limite():
    passo = escolher_passo(_parede_a_frente(65.0), limite_cm=50.0)
    assert passo.acao == AVANCAR
    assert passo.valor == 15.0


def test_caso_da_comoda_gira_para_o_lado_aberto_e_nao_avanca():
    """Frente a 25,7 cm (a comoda), direita fechada a 30 cm, esquerda aberta."""
    raios = _sala(f60_120=25.7, f121_200=30.0)
    passo = escolher_passo(raios, limite_cm=50.0)
    assert passo.acao == GIRAR
    assert passo.valor < 0, "a esquerda e o lado aberto (giro negativo = esquerda)"


def test_prefere_o_menor_giro_que_ja_permite_passo_inteiro():
    """Caixa estreita a 55 cm: a 60 graus ja passa - nao da meia-volta."""
    raios = _sala(f85_95=55.0)
    passo = escolher_passo(raios, limite_cm=50.0)
    assert passo.acao == GIRAR
    assert abs(passo.valor) <= 60


def test_cercado_por_todos_os_lados_fica_bloqueado():
    passo = escolher_passo(_sala(padrao=30.0), limite_cm=50.0)
    assert passo.acao == BLOQUEADO


def test_frente_sem_eco_nao_e_caminho_livre():
    """Sem eco na frente pode ser vidro ou algo perto demais: nao avanca."""
    raios = _sala()
    for angulo in range(60, 121):
        raios[angulo] = None
    assert livre_na_direcao(raios, 90.0, 25.0) is None
    assert escolher_passo(raios).acao != AVANCAR


def test_sem_leitura_fica_bloqueado():
    assert escolher_passo(None).acao == BLOQUEADO


def test_o_avanco_nunca_passa_do_limite():
    for frente in (61.0, 70.0, 79.0, 85.0, 200.0):
        passo = escolher_passo(_parede_a_frente(frente), limite_cm=50.0)
        assert passo.acao == AVANCAR
        assert frente - passo.valor >= 50.0 - 0.5, f"frente {frente}: andou {passo.valor}"


def test_frente_meio_cega_com_pontos_longe_nos_cantos_nao_avanca():
    """Os cantos do corredor medem longe, o meio nao tem eco: nao e livre."""
    raios = _sala()
    for angulo in range(72, 109):
        raios[angulo] = None
    assert escolher_passo(raios).acao != AVANCAR


# --- 08/11: auto alinhamento - meio da passagem, paralelo a parede, meio do corredor ---

from motion_core.navigation.desvio_local import ajuste_de_rumo  # noqa: E402


def _paredes(esquerda_cm=None, direita_cm=None, robo_virado_direita_graus=0.0, fundo=None):
    """Raios de um corredor reto, na convencao do projeto (0 esquerda, 90 frente).

    Coordenadas do robo: x para a esquerda, y para a frente. Com o robo virado
    para a DIREITA de theta, a direcao do corredor fica theta a esquerda dele:
    cada parede e a reta x = c + tan(theta)*y. Fundo None = sem eco nas pontas.
    """
    m = math.tan(math.radians(robo_virado_direita_graus))
    raios = [fundo] * 360
    for angulo in range(360):
        a = math.radians(angulo)
        cos_a, sin_a = math.cos(a), math.sin(a)
        melhor = None
        for c in (esquerda_cm, None if direita_cm is None else -direita_cm):
            if c is None:
                continue
            den = cos_a - m * sin_a
            if abs(den) < 1e-9:
                continue
            r = c / den
            if r > 0 and (melhor is None or r < melhor):
                melhor = r
        if melhor is not None and melhor < 800:
            raios[angulo] = round(melhor, 1)
    return raios


def test_paralelo_a_parede_nao_corrige():
    assert ajuste_de_rumo(_paredes(esquerda_cm=40)) is None


def test_virado_para_a_direita_com_parede_a_esquerda_gira_para_a_esquerda():
    giro, motivo = ajuste_de_rumo(_paredes(esquerda_cm=40, robo_virado_direita_graus=15))
    assert giro == pytest.approx(-15, abs=1.5)
    assert "esquerda" in motivo


def test_virado_para_a_esquerda_com_parede_a_direita_gira_para_a_direita():
    giro, _ = ajuste_de_rumo(_paredes(direita_cm=45, robo_virado_direita_graus=-12))
    assert giro == pytest.approx(12, abs=1.5)


def test_no_corredor_vai_para_o_meio():
    """Paralelo, mas 20 cm mais perto da direita: gira para a esquerda."""
    giro, motivo = ajuste_de_rumo(_paredes(esquerda_cm=60, direita_cm=20))
    assert giro < 0
    assert giro == pytest.approx(-math.degrees(math.atan(20 / 100)), abs=1.5)
    assert "corredor" in motivo


def test_desvio_pequeno_e_ruido():
    assert ajuste_de_rumo(_paredes(esquerda_cm=40, robo_virado_direita_graus=3)) is None


def test_sem_parede_perto_nao_corrige():
    assert ajuste_de_rumo([300.0] * 360) is None
    assert ajuste_de_rumo(_paredes(esquerda_cm=150)) is None


def test_moveis_soltos_nao_sao_parede():
    raios = [300.0] * 360
    for angulo in (340, 350, 0, 10, 20):
        raios[angulo] = 30.0 + (angulo % 7) * 6  # pontos espalhados, sem reta
    assert ajuste_de_rumo(raios) is None


def test_gira_para_o_meio_da_porta_e_nao_para_a_borda():
    """Porta a direita: abre de 120 a 160 graus (30 a 70 graus a direita da
    frente). Antes ele girava para a primeira direcao de 30 em 30 que cabia -
    a borda; agora para o meio."""
    raios = [60.0] * 360
    for angulo in range(120, 161):
        raios[angulo] = 400.0
    passo = escolher_passo(raios, limite_cm=50.0, passo_max_cm=30.0, meia_largura_cm=5.0)
    assert passo.acao == GIRAR
    assert passo.valor == pytest.approx(50, abs=10)
    assert "passagem" in passo.motivo


# --- EDR-0039: recuperacao quando o passo fica BLOQUEADO ---

from motion_core.navigation.desvio_local import RECUAR, escolher_recuperacao  # noqa: E402


def _parede_atras(distancia_cm, frente_cm=30.0, lado_cm=40.0):
    """Sala retangular: frente a 30, lados a 40, parede de tras a `distancia`.

    Cada raio bate na primeira parede que encontra - um padrao fixo nos
    outros angulos poria obstaculo de 40 cm na diagonal da re e o corredor
    traseiro mediria 31 cm mesmo com a parede a 55.
    """
    raios = []
    for angulo in range(360):
        a = math.radians(angulo)
        x, y = math.cos(a), math.sin(a)
        candidatos = []
        if y > 1e-9:
            candidatos.append(frente_cm / y)
        if y < -1e-9:
            candidatos.append(distancia_cm / -y)
        if abs(x) > 1e-9:
            candidatos.append(lado_cm / abs(x))
        raios.append(min(candidatos))
    return raios


def test_recuperacao_recua_para_criar_espaco_quando_a_re_esta_livre():
    """Vao de ~85 cm: frente e lados curtos, atras 55 cm. Recua o teto, 20."""
    passo = escolher_recuperacao(_parede_atras(55.0))
    assert passo.acao == RECUAR
    assert passo.valor == 20.0


def test_recuperacao_recuo_respeita_o_piso_de_tras():
    """Atras a 45 cm: so recua 10, para parar a 35 cm do LiDAR."""
    passo = escolher_recuperacao(_parede_atras(45.0))
    assert passo.acao == RECUAR
    assert passo.valor == 10.0


def test_recuperacao_nao_recua_com_a_re_curta():
    """Atras a 44 cm nao cabe nem o recuo minimo sem furar o piso."""
    assert escolher_recuperacao(_parede_atras(44.0)).acao == BLOQUEADO


def test_recuperacao_re_sem_eco_nao_e_re_livre():
    """Sem eco atras pode ser vidro ou coisa colada: nao recua as cegas."""
    raios = _sala(padrao=40.0)
    for angulo in range(240, 301):
        raios[angulo] = None
    assert escolher_recuperacao(raios).acao == BLOQUEADO


def test_recuperacao_sem_re_gira_para_a_direcao_mais_aberta():
    """Re fechada, esquerda com 55 cm: gira para la em vez de desistir."""
    raios = _sala(padrao=40.0)
    for delta in range(-60, 61):
        raios[delta % 360] = max(40.0, 55.0 / math.cos(math.radians(delta)))
    passo = escolher_recuperacao(raios)
    assert passo.acao == GIRAR
    assert passo.valor < 0, "a esquerda e o lado aberto (giro negativo = esquerda)"


def test_recuperacao_cercado_desiste():
    assert escolher_recuperacao(_sala(padrao=30.0)).acao == BLOQUEADO


def test_recuperacao_sem_leitura_desiste():
    assert escolher_recuperacao(None).acao == BLOQUEADO


# --- EDR-0039 fatia 2: lado do desvio de obstaculo no chao ---

from motion_core.navigation.desvio_local import escolher_lado_desvio_chao  # noqa: E402


def test_desvio_chao_vai_para_o_lado_oposto_ao_obstaculo():
    raios = _sala()  # tudo aberto
    assert escolher_lado_desvio_chao(raios, "ESQUERDA") == ("DIREITA", 40.0)
    assert escolher_lado_desvio_chao(raios, "DIREITA") == ("ESQUERDA", 40.0)


def test_desvio_chao_no_centro_vai_para_o_lado_mais_aberto():
    raios = _sala(f150_210=70.0)  # direita curta: so cabem 20 cm de deslocamento
    lado, deslocamento = escolher_lado_desvio_chao(raios, "CENTRO")
    assert lado == "ESQUERDA"
    assert deslocamento == 40.0


def test_desvio_chao_sem_espaco_no_oposto_usa_o_outro_lado():
    """Obstaculo a esquerda, parede a direita: deslocar a esquerda mesmo
    assim, se la houver espaco confirmado - parar e o ultimo recurso."""
    raios = _sala(f150_210=40.0)
    assert escolher_lado_desvio_chao(raios, "ESQUERDA") == ("ESQUERDA", 40.0)


def test_desvio_chao_deslocamento_e_o_que_cabe_ate_o_limite():
    raios = _sala(f150_210=70.0)
    lado, deslocamento = escolher_lado_desvio_chao(raios, "ESQUERDA")
    assert lado == "DIREITA"
    # O corredor mede a projecao: os pontos da diagonal encurtam os 70 cm
    # para ~66 livres, entao desloca ~16 e para a 50 do obstaculo lateral.
    assert deslocamento == pytest.approx(15.8, abs=1.0)


def test_desvio_chao_cercado_nao_desvia():
    assert escolher_lado_desvio_chao(_sala(padrao=40.0), "CENTRO") is None
    assert escolher_lado_desvio_chao(None, "ESQUERDA") is None
