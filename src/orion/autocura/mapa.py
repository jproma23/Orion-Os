"""Conhecer todo o proprio codigo e tudo o que sabe fazer (2026-11-17).

Dono: *"o robo precisa conhecer todos seus codigos e tudo que ele e capaz de
fazer"*. Duas fotos, tiradas do proprio codigo (nunca de um documento escrito a
parte, que envelhece sozinho):

- `modulos`: cada arquivo .py do robo, com a PRIMEIRA linha da documentacao
  dele (o que ele e), e o tamanho. Lido com `ast`, sem importar nada: ler um
  modulo nao pode executar o modulo.
- `capacidades`: o que ele sabe fazer - as acoes faladas (o que se pede a ele),
  as acoes que a IA dele escolhe sozinha e os comportamentos do maestro.

Serve para ele responder "o que voce sabe fazer?" e "como funciona o X?", e
para o medico (`medico.py`) escrever consertos sabendo como ele e por dentro.
"""

from __future__ import annotations

import ast
import logging
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("orion.autocura.mapa")

#: Onde mora o codigo do robo (relativo a raiz do repositorio).
PASTAS_DE_CODIGO = ("src/orion", "motion_core", "tools")


@dataclass(frozen=True)
class Modulo:
    caminho: str
    resumo: str
    linhas: int


def _resumo(arvore: ast.Module) -> str:
    doc = ast.get_docstring(arvore) or ""
    return doc.strip().splitlines()[0].strip() if doc.strip() else ""


def modulos(raiz: Path) -> list[Modulo]:
    """Todos os .py do robo com o que cada um diz ser. Nunca levanta."""
    achados = []
    for pasta in PASTAS_DE_CODIGO:
        for arquivo in sorted((Path(raiz) / pasta).rglob("*.py")):
            if "__pycache__" in arquivo.parts:
                continue
            try:
                texto = arquivo.read_text(encoding="utf-8", errors="replace")
                resumo = _resumo(ast.parse(texto))
            except (OSError, SyntaxError, ValueError):
                texto, resumo = "", "(nao consegui ler)"
            achados.append(
                Modulo(arquivo.relative_to(raiz).as_posix(), resumo, texto.count("\n") + 1)
            )
    return achados


def _strings_de(no: ast.AST) -> str:
    """O texto de uma constante string (ou de strings concatenadas)."""
    if isinstance(no, ast.Constant) and isinstance(no.value, str):
        return no.value
    if isinstance(no, ast.JoinedStr):
        return "".join(v.value for v in no.values if isinstance(v, ast.Constant))
    return ""


def _chamadas_com(arquivo: Path, classe: str) -> list[tuple[str, str]]:
    """[(nome, descricao)] de cada `Classe(nome=..., descricao=...)` no arquivo.

    Lido com `ast` (sem importar): e o mesmo catalogo que o robo usa, sem
    rodar o codigo dele so para conta-lo.
    """
    try:
        arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return []
    achados = []
    for no in ast.walk(arvore):
        if not (isinstance(no, ast.Call) and getattr(no.func, "id", "") == classe):
            continue
        campos = {k.arg: _strings_de(k.value) for k in no.keywords if k.arg}
        if campos.get("nome"):
            achados.append((campos["nome"], " ".join(campos.get("descricao", "").split())))
    return achados


def _comportamentos(arquivo: Path) -> list[tuple[str, int]]:
    """[(nome, prioridade)] das classes do maestro (atributos `nome` e `prioridade`)."""
    try:
        arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return []
    achados = []
    for classe in (n for n in arvore.body if isinstance(n, ast.ClassDef)):
        valores = {}
        for item in classe.body:
            if isinstance(item, ast.Assign) and len(item.targets) == 1:
                alvo = getattr(item.targets[0], "id", "")
                if alvo in ("nome", "prioridade") and isinstance(item.value, ast.Constant):
                    valores[alvo] = item.value.value
        if "nome" in valores:
            achados.append((str(valores["nome"]), int(valores.get("prioridade", 0))))
    return achados


def capacidades(raiz: Path) -> dict[str, list]:
    raiz = Path(raiz)
    return {
        "faladas": _chamadas_com(raiz / "src/orion/mission/acoes_faladas.py", "AcaoFalada"),
        "da_ia": _chamadas_com(raiz / "motion_core/behavior/contrato.py", "Acao"),
        "comportamentos": sorted(
            _comportamentos(raiz / "motion_core/behavior/comportamentos.py"), key=lambda c: -c[1]
        ),
    }


def texto_capacidades(caps: dict[str, list], completo: bool = False) -> str:
    """Em portugues, para a IA e para ele dizer em voz alta."""
    faladas = caps.get("faladas") or []
    da_ia = caps.get("da_ia") or []
    comportamentos = caps.get("comportamentos") or []
    if not completo:
        nomes = ", ".join(n.replace("_", " ") for n, _ in faladas)
        return (
            f"Sei fazer {len(faladas)} coisas quando me pedem: {nomes}. "
            f"Sozinho, escolho entre {len(da_ia)} acoes, e tenho {len(comportamentos)} "
            "comportamentos que se revezam no comando."
        )
    linhas = ["O QUE EU SEI FAZER QUANDO ME PEDEM:"]
    linhas += [f"- {n}: {d}" for n, d in faladas]
    linhas.append("O QUE EU ESCOLHO FAZER SOZINHO:")
    linhas += [f"- {n}: {d}" for n, d in da_ia]
    linhas.append("MEUS COMPORTAMENTOS (prioridade):")
    linhas += [f"- {n} ({p})" for n, p in comportamentos]
    return "\n".join(linhas)


def texto_modulos(mods: list[Modulo], limite: int | None = None) -> str:
    """O mapa do codigo, uma linha por modulo (para o medico)."""
    linhas = [f"MEU CODIGO ({len(mods)} modulos, {sum(m.linhas for m in mods)} linhas):"]
    for modulo in mods[:limite]:
        linhas.append(f"- {modulo.caminho} ({modulo.linhas}): {modulo.resumo}")
    return "\n".join(linhas)


def onde_aparece(raiz: Path, termo: str, limite: int = 3) -> list[str]:
    """Os arquivos do robo que citam `termo` - para achar o codigo de uma
    situacao que falha ("avancar", "seguir_pessoa"). Os mais citados primeiro."""
    contagem = []
    for pasta in PASTAS_DE_CODIGO:
        for arquivo in (Path(raiz) / pasta).rglob("*.py"):
            try:
                vezes = arquivo.read_text(encoding="utf-8", errors="replace").count(termo)
            except OSError:
                continue
            if vezes:
                contagem.append((vezes, arquivo.relative_to(raiz).as_posix()))
    return [caminho for _, caminho in sorted(contagem, reverse=True)[:limite]]
