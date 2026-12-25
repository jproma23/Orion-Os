"""A fisica do proprio corpo e o mundo natural (2026-11-19).

Dono: *"nocao de tempo e espaco, conceitos fisicos e entendimento do mundo
natural fisico quimico e quantico"*. Cada sensor ligado ao conceito que o faz
funcionar - respondido do arquivo, sem IA, porque o modelo nao conhece este
hardware e, perguntado, inventa.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from orion.ensino.autoconhecimento import Autoconhecimento, carregar_arquivo
from orion.ensino.banco_aulas import carregar_pasta
from orion.ensino.ementa import carregar_arquivo as carregar_ementa
from orion.ensino.ementa import contar_cobertura

RAIZ = Path(__file__).resolve().parents[2]


@pytest.fixture
def saber(tmp_path):
    auto = Autoconhecimento(tmp_path / "saber.db")
    auto.construir(carregar_arquivo(RAIZ / "content" / "sobre_mim.yaml"))
    yield auto
    auto.fechar()


@pytest.mark.parametrize(
    "pergunta, trecho",
    [
        ("como o seu lidar funciona?", "pulso de laser"),
        ("você tem física quântica dentro de você?", "efeito fotoelétrico"),
        ("como a sua bússola funciona?", "campo magnético da Terra"),
        ("como você sabe quanto andou?", "3696 pulsos por volta"),
        ("como você ouve?", "onda de pressão"),
        ("você sente a gravidade?", "não tenho acelerômetro instalado hoje"),
        ("como você sabe que horas são?", "relógio dos meus computadores"),
        ("como você sabe em que cômodo está?", "pelo que a câmera vê"),
    ],
)
def test_pergunta_sobre_a_fisica_dele_cai_na_ficha_certa(saber, pergunta, trecho):
    resposta = saber.responder(pergunta)
    assert resposta is not None and trecho in resposta, resposta


def test_o_que_nao_esta_instalado_nao_e_afirmado(saber):
    """Regra do arquivo: so o que e verdade HOJE. O MPU6050 nao esta no robo."""
    assert "não tenho acelerômetro instalado hoje" in saber.responder("você tem acelerômetro?")


def test_as_aulas_novas_existem_e_a_ementa_aponta_para_elas():
    aulas = {a.id for a in carregar_pasta(RAIZ / "content" / "aulas")}
    novas = {
        "fisica.quantica.basico",
        "fisica.luz.basico",
        "fisica.ondas-som.basico",
        "fisica.eletromagnetismo.basico",
        "fisica.relatividade-tempo-espaco.basico",
    }
    assert novas <= aulas
    ementa = carregar_ementa(RAIZ / "content" / "ementas" / "fisica.yaml")
    apontadas = {t.aula for lista in ementa.topicos.values() for t in lista if t.aula}
    assert novas <= apontadas, "aula escrita que a ementa nao oferece fica escondida"
    assert contar_cobertura([ementa], aulas)[0] == 13
