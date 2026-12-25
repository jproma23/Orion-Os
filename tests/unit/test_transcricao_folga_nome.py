"""Com o nome, folga no portao de confianca (2026-11-15).

"Oi Atom!" saiu do Whisper com -1,14 e o portao de -1,0 o jogou fora: o dono
chamou e o robo ficou calado. As frases sao as do log de 13-15/11.
"""
from types import SimpleNamespace

import pytest

from orion.voice import transcricao


def _transcritor(com_nome=-1.3, nomes=("atom", "ato", "jarvis")):
    t = transcricao.Transcritor.__new__(transcricao.Transcritor)
    t._no_speech_threshold = 0.6
    t._log_prob_threshold = -1.0
    t._compression_ratio_threshold = 2.4
    t._limiar_com_nome = com_nome
    t._nomes = frozenset(nomes)
    t.descartados_por_confianca = []
    return t


def _seg(texto, confianca):
    return SimpleNamespace(text=texto, avg_logprob=confianca, no_speech_prob=0.1)


@pytest.mark.parametrize("texto,conf", [("Oi Atom!", -1.14), ("e oi ato!", -1.14)])
def test_chamado_pelo_nome_com_confianca_baixa_passa(texto, conf):
    assert _transcritor()._aceitos([_seg(texto, conf)]) == [texto]


def test_sem_o_nome_o_portao_continua_inteiro():
    t = _transcritor()
    lixo = "Eu sou um bairro do Fernando, que já tem o link de terror."
    assert t._aceitos([_seg(lixo, -1.09)]) == []
    assert t._aceitos([_seg("Venha!", -1.01)]) == []


def test_nome_com_confianca_baixa_demais_continua_fora():
    assert _transcritor()._aceitos([_seg("e atom, para o herói.", -1.45)]) == []


def test_sem_folga_configurada_nada_muda():
    assert _transcritor(com_nome=None)._aceitos([_seg("Oi Atom!", -1.14)]) == []
