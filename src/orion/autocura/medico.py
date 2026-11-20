"""Degrau 3 (parte 3): o medico - le os proprios erros e pede um conserto.

Do log ele tira os TRACEBACKS (o Python diz o arquivo, a linha e o erro), so
os que acontecem no codigo DELE (nao em biblioteca), e monta para a IA o erro
mais o trecho do codigo onde ele nasce. A IA devolve um diff, e quem decide se
o diff presta e a oficina (testes) e o dono (aprovacao) - nunca a IA.

Cada erro (pela assinatura: arquivo, linha e tipo) ganha UMA tentativa:
pedir de novo o mesmo conserto que ja falhou gastaria a cota (500/dia) e
provavelmente traria o mesmo diff.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("orion.autocura.medico")

_INICIO = "Traceback (most recent call last):"
_QUADRO = re.compile(r'^\s*File "([^"]+)", line (\d+)')
#: quantas linhas de codigo em volta da linha do erro vao para a IA
CONTEXTO_LINHAS = 30
MAX_QUADROS = 3


@dataclass
class Erro:
    #: "Tipo: mensagem" - a ultima linha do traceback
    final: str
    #: (arquivo relativo a raiz, linha), do mais externo ao do erro
    quadros: list[tuple[str, int]] = field(default_factory=list)
    texto: str = ""

    @property
    def assinatura(self) -> str:
        tipo = self.final.split(":", 1)[0].strip()
        if self.quadros:
            arquivo, linha = self.quadros[-1]
            return f"{arquivo}:{linha}:{tipo}"
        return tipo


def erros_no_log(texto: str, raiz: Path) -> list[Erro]:
    """Os tracebacks do log que passam pelo codigo do robo, sem repetidos."""
    raiz = Path(raiz).resolve()
    erros: dict[str, Erro] = {}
    linhas = texto.splitlines()
    i = 0
    while i < len(linhas):
        if _INICIO not in linhas[i]:
            i += 1
            continue
        bloco = [linhas[i]]
        quadros: list[tuple[str, int]] = []
        i += 1
        while i < len(linhas):
            linha = linhas[i]
            bloco.append(linha)
            if achado := _QUADRO.match(linha):
                caminho = Path(achado.group(1))
                try:
                    relativo = caminho.resolve().relative_to(raiz).as_posix()
                except ValueError:
                    relativo = ""  # biblioteca: nao e codigo dele
                if relativo and not relativo.startswith(".venv"):
                    quadros.append((relativo, int(achado.group(2))))
            elif linha and not linha.startswith((" ", "\t")):
                break  # a linha final: "Tipo: mensagem"
            i += 1
        i += 1
        if not quadros:
            continue
        erro = Erro(
            final=bloco[-1].strip(), quadros=quadros[-MAX_QUADROS:], texto="\n".join(bloco[-40:])
        )
        erros[erro.assinatura] = erro  # o mais recente de cada assinatura
    return list(erros.values())


def _trecho(raiz: Path, arquivo: str, linha: int) -> str:
    try:
        todas = (Path(raiz) / arquivo).read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    de = max(0, linha - 1 - CONTEXTO_LINHAS)
    ate = min(len(todas), linha + CONTEXTO_LINHAS)
    numeradas = [f"{n + 1:5d}{'>' if n + 1 == linha else ' '} {todas[n]}" for n in range(de, ate)]
    return f"### {arquivo} (linhas {de + 1}-{ate}; '>' marca a do erro)\n" + "\n".join(numeradas)


_REGRAS = (
    "Responda SÓ com um diff unificado (formato `git diff`, com --- a/ e +++ b/ e "
    "caminhos relativos a raiz), dentro de um bloco ```diff, com a menor mudanca "
    "possível. Regras: não apague nem renomeie arquivos; não mexa em testes (pode "
    "ACRESCENTAR um teste novo que prove a mudanca); não mexa em src/orion/autocura/, "
    "tools/guarda_autocura.py, tools/autocura.py, firmware/, config/, deploy/ nem "
    "data/; mantenha o estilo do arquivo (português sem acento nos comentarios, "
    "comentario dizendo o PORQUE com a data); não engula erro com try/except vazio. "
    "Se não der para mudar com seguranca, responda exatamente: SEM CONSERTO."
)

PROMPT_SISTEMA = (
    "Você e o médico do código de um robo (Python 3.13, asyncio). Recebe um erro "
    "real do log dele, o código onde o erro nasce e o mapa do código dele. "
    "Conserte a CAUSA do erro. " + _REGRAS
)

#: "Se melhorar" (dono, 17/11: "ele precisa se melhorar"): nao e erro no log,
#: e uma coisa que ele TENTA e falha muitas vezes. Melhoria nunca e aplicada
#: sozinha - so com o dono (`tools/autocura.py aprovar`).
PROMPT_MELHORIA = (
    "Você e o engenheiro de um robo (Python 3.13, asyncio) e ajuda o robo a se "
    "MELHORAR. Recebe uma coisa que ele tenta e falha muitas vezes (contado no "
    "banco dele, com o motivo das falhas), o código onde isso e decidido e o mapa "
    "do código. Proponha UMA melhoria pequena e concreta que ataque o motivo das "
    "falhas - não reescreva o modulo. " + _REGRAS
)

#: Quantos modulos do mapa vao no pedido (o mapa inteiro estoura o prompt).
MAPA_NO_PEDIDO = 60


def pedido(erro: Erro, raiz: Path, mapa: str = "") -> str:
    """O texto que vai a IA: o erro, o codigo de cada quadro e o mapa."""
    trechos = [t for arquivo, linha in erro.quadros if (t := _trecho(raiz, arquivo, linha))]
    partes = ["O ERRO (do log):\n" + erro.texto, "O CODIGO:\n" + "\n\n".join(trechos)]
    if mapa:
        partes.append(mapa)
    return "\n\n".join(partes)


def pedido_melhoria(experiencia: dict, arquivos: list[str], raiz: Path, mapa: str = "") -> str:
    """O texto da melhoria: a experiencia que falha e o codigo que a decide."""
    situacao = experiencia.get("situacao", "?")
    linhas = [
        f"O QUE FALHA: '{situacao}' falhou {experiencia.get('falhas', 0)} de "
        f"{experiencia.get('total', 0)} vezes.",
    ]
    if experiencia.get("ultimo_falhou"):
        linhas.append(f"O motivo da última falha: {experiencia['ultimo_falhou']}")
    if experiencia.get("ultimo_funcionou"):
        linhas.append(f"Quando funcionou: {experiencia['ultimo_funcionou']}")
    codigo = []
    for arquivo in arquivos:
        try:
            texto = (Path(raiz) / arquivo).read_text(encoding="utf-8")
        except OSError:
            continue
        # onde o nome da situacao aparece, com o codigo em volta
        for numero, linha in enumerate(texto.splitlines(), start=1):
            if situacao in linha:
                codigo.append(_trecho(raiz, arquivo, numero))
                break
    partes = ["\n".join(linhas), "O CODIGO:\n" + "\n\n".join(codigo)]
    if mapa:
        partes.append(mapa)
    return "\n\n".join(partes)


def extrair_diff(resposta: str) -> str | None:
    """O diff da resposta, ou None (SEM CONSERTO, ou nada que pareca diff)."""
    if not resposta or "SEM CONSERTO" in resposta:
        return None
    if bloco := re.search(r"```(?:diff|patch)?\s*\n(.*?)```", resposta, re.S):
        resposta = bloco.group(1)
    inicio = resposta.find("--- ")
    if inicio == -1 or "+++ " not in resposta[inicio:]:
        return None
    return resposta[inicio:].rstrip() + "\n"


class Tentados:
    """As assinaturas que ja ganharam a sua tentativa (sobrevive a reinicio)."""

    def __init__(self, arquivo: Path) -> None:
        self._arquivo = Path(arquivo)
        try:
            self._feitos = set(json.loads(self._arquivo.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            self._feitos = set()

    def ja(self, assinatura: str) -> bool:
        return assinatura in self._feitos

    def marcar(self, assinatura: str) -> None:
        self._feitos.add(assinatura)
        try:
            self._arquivo.parent.mkdir(parents=True, exist_ok=True)
            self._arquivo.write_text(json.dumps(sorted(self._feitos)), encoding="utf-8")
        except OSError:
            logger.warning("medico: nao consegui guardar os erros tentados", exc_info=True)
