"""D7 (2026-11-21): o rosto NAO reconhecido passa a deixar o numero no log.

Em 20/11, de frente e a noite, ele levou ~29 tentativas para reconhecer o
dono, e o log nao dizia por que: a distancia ate o mais parecido era calculada
e jogada fora. Sem ela nao da para separar limiar apertado, rosto longe e
falta de luz.
"""
from __future__ import annotations

import logging
import sys
import types

import pytest

np = pytest.importorskip("numpy")


@pytest.fixture
def reconhecedor(monkeypatch):
    try:
        import face_recognition  # noqa: F401
    except ImportError:
        monkeypatch.setitem(sys.modules, "face_recognition", types.ModuleType("face_recognition"))
    from orion.vision.reconhecimento_facial import ReconhecedorFacial

    r = ReconhecedorFacial(limiar_distancia=0.6)
    conhecido = np.zeros(128, dtype=np.float64)
    r.carregar_pessoas_conhecidas([{"id": 1, "nome": "João Paulo", "embedding_face": conhecido.tobytes()}])
    return r


def test_nao_reconhecido_diz_quem_era_o_mais_parecido_tamanho_e_luz(reconhecedor, caplog):
    longe = np.full(128, 0.07)  # distancia ~0,79: acima do limiar
    recorte = np.full((40, 40, 3), 30, dtype=np.uint8)  # rosto escuro
    with caplog.at_level(logging.INFO, logger="orion.vision.reconhecimento_facial"):
        reconhecedor._registrar_nao_reconhecido(longe, recorte, 40)
    linha = caplog.records[-1].getMessage()
    assert "João Paulo a 0.792" in linha
    assert "rosto de 40 px" in linha
    assert "brilho 30/255" in linha


def test_nao_inunda_o_log(reconhecedor, caplog):
    longe = np.full(128, 0.07)
    recorte = np.full((10, 10, 3), 100, dtype=np.uint8)
    with caplog.at_level(logging.INFO, logger="orion.vision.reconhecimento_facial"):
        for _ in range(5):
            reconhecedor._registrar_nao_reconhecido(longe, recorte, 10)
    assert len(caplog.records) == 1
