"""Degrau 3 (parte 2): o guarda - desfaz o conserto que nao deixou ele bem.

SO BIBLIOTECA PADRAO, e nenhum import do resto do robo: o guarda roda ANTES
de cada partida do servico (`tools/guarda_autocura.py`, ExecStartPre), e tem
que funcionar justamente quando o codigo novo nao consegue nem ser importado.

Duas portas de volta:
- **nao sobe**: cada partida conta uma tentativa; passou de MAX_TENTATIVAS
  sem o servico confirmar que esta bem, o codigo volta para o `anterior`;
- **sobe doente**: o proprio servico, passados alguns minutos, confere a saude
  (`servico.ServicoAutocura`) e chama `reverter` se nao estiver bem.

Volta com `git reset --keep`, NUNCA `--hard`: o dono costuma ter trabalho sem
commit no Pi (31/10), e um guarda que apaga o trabalho de alguem e pior que o
defeito que ele veio desfazer.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

MAX_TENTATIVAS = 3


def _git(raiz: Path, *args: str) -> tuple[int, str]:
    try:
        feito = subprocess.run(
            ["git", "-C", str(raiz), *args], capture_output=True, text=True, timeout=30
        )
    except Exception as erro:  # noqa: BLE001
        return 127, str(erro)
    return feito.returncode, (feito.stdout or "") + (feito.stderr or "")


def _ler(dados: Path) -> dict | None:
    try:
        return json.loads((dados / "pendente.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _gravar(dados: Path, pendente: dict) -> None:
    (dados / "pendente.json").write_text(json.dumps(pendente, ensure_ascii=False), encoding="utf-8")


def avisar(dados: Path, texto: str) -> None:
    """Deixa um recado para o robo FALAR quando subir (avisos.jsonl)."""
    dados.mkdir(parents=True, exist_ok=True)
    with (dados / "avisos.jsonl").open("a", encoding="utf-8") as arquivo:
        arquivo.write(
            json.dumps(
                {"quando": time.strftime("%Y-%m-%d %H:%M:%S"), "texto": texto}, ensure_ascii=False
            )
            + "\n"
        )


def em_observacao(dados: Path) -> dict | None:
    """O conserto aplicado que ainda nao provou que deixou o robo bem."""
    pendente = _ler(dados)
    if not pendente or pendente.get("confirmado") or pendente.get("revertido"):
        return None
    return pendente


def antes_de_subir(raiz: Path, dados: Path, git=_git) -> str | None:
    """Uma partida a mais. Passou do limite = volta. Devolve o que fez, ou None."""
    pendente = em_observacao(dados)
    if pendente is None:
        return None
    pendente["tentativas"] = int(pendente.get("tentativas") or 0) + 1
    _gravar(dados, pendente)
    if pendente["tentativas"] <= MAX_TENTATIVAS:
        return None
    return reverter(raiz, dados, f"nao consegui subir {MAX_TENTATIVAS} vezes depois dele", git=git)


def reverter(raiz: Path, dados: Path, motivo: str, git=_git) -> str:
    pendente = _ler(dados) or {}
    anterior, novo = pendente.get("anterior"), pendente.get("novo")
    qual = pendente.get("proposta")
    _, agora = git(raiz, "rev-parse", "HEAD")
    if not anterior or agora.strip() != novo:
        # alguem (o dono?) ja mexeu no codigo depois: nao e mais o conserto
        # que esta ali, e voltar apagaria o que essa pessoa fez
        texto = (
            f"O conserto {qual} deu problema ({motivo}), mas o codigo ja mudou "
            "depois dele: nao voltei nada."
        )
    else:
        codigo, saida = git(raiz, "reset", "--keep", anterior)
        if codigo == 0:
            texto = (
                f"Voltei para a versao anterior: o conserto {qual} nao me deixou bem ({motivo})."
            )
        else:
            texto = f"O conserto {qual} deu problema e NAO consegui voltar: {saida[-200:]}"
    pendente["revertido"] = True
    _gravar(dados, pendente)
    avisar(dados, texto)
    return texto


def confirmar(dados: Path) -> bool:
    pendente = em_observacao(dados)
    if pendente is None:
        return False
    pendente["confirmado"] = True
    _gravar(dados, pendente)
    avisar(dados, f"O conserto {pendente.get('proposta')} passou na observacao: estou bem com ele.")
    return True
