"""Respostas curtas COM NUMERO (2026-11-22, dono: "as respostas estao longas
demais"). Medido no log de 22/11: 40 respostas, mediana 23 palavras, maxima 46,
ate 3 frases (resposta + comentario + pergunta). O prompt pedia "frases curtas"
sem numero - e sem numero o modelo decide o que e curto.
"""
from pathlib import Path

PROMPT = Path("config/prompt_sistema.txt").read_text(encoding="utf-8")


def test_prompt_tem_limite_com_numero():
    assert "NO MÁXIMO DUAS FRASES" in PROMPT
    assert "20 palavras" in PROMPT


def test_a_regra_vaga_saiu_no_lugar_de_ganhar_outra_por_cima():
    """Nao empilhar camadas: o numero SUBSTITUI o "frases curtas" vago."""
    assert "Frases curtas e diretas" not in PROMPT
