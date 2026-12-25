"""EXPLORE: frente sem medida nao gira no escuro (protecao do explorar).

Caso real (13/12, 00:44 a 00:47): o explorar bateu num movel. Com a frente sem
eco, escolher_passo mandou GIRAR sem saber o que havia ao lado. O giro so pode
acontecer com a frente medida.
"""

from motion_core.navigation.desvio_local import AVANCAR, BLOQUEADO, GIRAR, escolher_passo


def _frente_sem_eco_lados_livres():
    raios = [300.0] * 360
    for angulo in range(70, 111):  # a faixa da frente (90 graus) sem retorno
        raios[angulo] = None
    return raios


def test_frente_sem_medida_nao_gira():
    # ANTES DA CORRECAO: os lados livres faziam a escolha virar GIRAR.
    passo = escolher_passo(_frente_sem_eco_lados_livres())
    assert passo.acao != GIRAR
    assert passo.acao == BLOQUEADO


def test_frente_medida_livre_continua_avancando():
    # Regressao: com a frente medida e livre, o passo segue normal.
    passo = escolher_passo([300.0] * 360)
    assert passo.acao == AVANCAR
