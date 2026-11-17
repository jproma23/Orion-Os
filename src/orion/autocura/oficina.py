"""Degrau 3 (parte 1): a oficina - testar um conserto SEM tocar no que roda.

Um conserto chega como diff (escrito pela IA a partir de um erro do log, ver
`medico.py`). A oficina:

1. confere O QUE ele mexe (`examinar`): so `.py`, poucos arquivos e poucas
   linhas, nada na lista de PROTEGIDOS, e nenhuma linha de TESTE apagada;
2. aplica numa COPIA do codigo (`git worktree`, branch `autocura/<id>`) e roda
   os testes que falam dos arquivos mexidos (`preparar`). Sem teste que cubra
   o conserto, ele NAO fica pronto: conserto sem prova e palpite;
3. so com a APROVACAO do dono (`aplicar`) o branch entra no codigo que roda,
   e o servico reinicia. Antes, deixa o `pendente.json` para o guarda
   (`tools/guarda_autocura.py`) desfazer se ele nao voltar saudavel.

Dono, 17/11: *"quero lhe dar poderes sobre seus sistemas"*. O poder e real
(ele escreve e aplica codigo); a volta tambem precisa ser.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from orion.autocura.inventario import Executor, executar_de_verdade

logger = logging.getLogger("orion.autocura.oficina")

#: O que ele NUNCA mexe sozinho. O medico e o guarda (mexer neles seria tirar
#: a propria trava), segredos, firmware (gravar e fisico e ja derrubou o
#: ESP32), servicos e dados.
PROTEGIDOS = (
    "src/orion/autocura/",
    "tools/guarda_autocura.py",
    "config/secrets",
    "firmware/",
    "data/",
    ".git",
    "deploy/",
)
MAX_ARQUIVOS = 4
MAX_LINHAS = 120
#: Prazo dos testes (s). Com o robo no ar a suite inteira ja travou o
#: Notebook (08/11): so os arquivos que falam do que mudou, e com `nice`.
PRAZO_TESTES_S = 600.0

_ARQUIVO_NOVO = re.compile(r"^\+\+\+ (?:b/)?(\S+)")


@dataclass
class Proposta:
    id: str
    motivo: str
    diff: str
    #: testando, pronta, falhou, recusada, aplicada, descartada, revertida
    estado: str = "nova"
    arquivos: list[str] = field(default_factory=list)
    branch: str = ""
    base: str = ""
    commit: str = ""
    resultado: str = ""
    criada_em: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))

    def resumo(self) -> str:
        return f"conserto {self.id} ({self.estado}): {self.motivo}"


def examinar(diff: str) -> tuple[list[str], list[str]]:
    """(arquivos que o diff mexe, motivos para RECUSAR). Lista vazia = pode."""
    arquivos: list[str] = []
    problemas: list[str] = []
    linhas_mudadas = 0
    arquivo_atual = ""
    for linha in diff.splitlines():
        if linha.startswith("+++ "):
            achado = _ARQUIVO_NOVO.match(linha)
            arquivo_atual = achado.group(1) if achado else ""
            if arquivo_atual and arquivo_atual != "/dev/null":
                arquivos.append(arquivo_atual)
            continue
        if linha.startswith("--- "):
            continue
        if linha.startswith(("+", "-")):
            linhas_mudadas += 1
            if linha.startswith("-") and arquivo_atual.startswith("tests/"):
                problemas.append(f"apaga linha de teste em {arquivo_atual}")
    if not arquivos:
        problemas.append("o diff nao mexe em arquivo nenhum")
    for arquivo in arquivos:
        if ".." in Path(arquivo).parts or arquivo.startswith("/"):
            problemas.append(f"caminho fora do codigo: {arquivo}")
        elif arquivo.startswith(PROTEGIDOS):
            problemas.append(f"arquivo protegido: {arquivo}")
        elif not arquivo.endswith(".py"):
            problemas.append(f"so codigo Python, e nao {arquivo}")
    if len(arquivos) > MAX_ARQUIVOS:
        problemas.append(f"{len(arquivos)} arquivos (maximo {MAX_ARQUIVOS})")
    if linhas_mudadas > MAX_LINHAS:
        problemas.append(f"{linhas_mudadas} linhas mudadas (maximo {MAX_LINHAS})")
    # sem repetir o mesmo motivo
    return arquivos, list(dict.fromkeys(problemas))


def testes_que_cobrem(raiz: Path, arquivos: list[str]) -> list[str]:
    """Os arquivos de teste que falam (pelo nome do modulo) do que mudou."""
    nomes = {Path(a).stem for a in arquivos if a.endswith(".py")}
    achados = []
    for teste in sorted((raiz / "tests" / "unit").glob("test_*.py")):
        if teste.relative_to(raiz).as_posix() in arquivos:
            achados.append(teste)
            continue
        try:
            conteudo = teste.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(re.search(rf"\b{re.escape(nome)}\b", conteudo) for nome in nomes):
            achados.append(teste)
    return [t.relative_to(raiz).as_posix() for t in achados]


class Oficina:
    def __init__(
        self,
        raiz: Path,
        pasta_dados: Path,
        pasta_copias: Path = Path("/tmp/orion-oficina"),
        executar: Executor = executar_de_verdade,
        python: str = sys.executable,
    ) -> None:
        self._raiz = Path(raiz)
        self._dados = Path(pasta_dados)
        self._copias = Path(pasta_copias)
        self._executar = executar
        self._python = python

    # ------------------------------------------------------------ registro

    def _arquivo(self, id_: str) -> Path:
        return self._dados / "propostas" / f"{id_}.json"

    def guardar(self, proposta: Proposta) -> None:
        caminho = self._arquivo(proposta.id)
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(
            json.dumps(asdict(proposta), ensure_ascii=False, indent=1), encoding="utf-8"
        )

    def ler(self, id_: str) -> Proposta | None:
        try:
            return Proposta(**json.loads(self._arquivo(id_).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return None

    def pronta_mais_recente(self) -> Proposta | None:
        prontas = []
        for caminho in (self._dados / "propostas").glob("*.json"):
            proposta = self.ler(caminho.stem)
            if proposta is not None and proposta.estado == "pronta":
                prontas.append(proposta)
        return max(prontas, key=lambda p: p.criada_em, default=None)

    def _git(self, *args: str, onde: Path | None = None, prazo_s: float = 30.0) -> tuple[int, str]:
        return self._executar(["git", "-C", str(onde or self._raiz), *args], prazo_s)

    # ------------------------------------------------------------ preparar

    def preparar(self, proposta: Proposta) -> Proposta:
        """Examina, aplica numa copia e testa. Devolve a proposta com o estado."""
        proposta.arquivos, problemas = examinar(proposta.diff)
        if problemas:
            proposta.estado, proposta.resultado = "recusada", "; ".join(problemas)
            self.guardar(proposta)
            logger.warning("autocura: %s recusado - %s", proposta.id, proposta.resultado)
            return proposta

        _, base = self._git("rev-parse", "HEAD")
        proposta.base = base.strip()
        proposta.branch = f"autocura/{proposta.id}"
        copia = self._copias / proposta.id
        proposta.estado = "testando"
        self.guardar(proposta)

        codigo, saida = self._git("worktree", "add", "-b", proposta.branch, str(copia), "HEAD")
        if codigo != 0:
            return self._falhou(proposta, f"nao consegui separar uma copia: {saida[-300:]}")
        try:
            remendo = copia / ".autocura.diff"
            remendo.write_text(
                proposta.diff if proposta.diff.endswith("\n") else proposta.diff + "\n",
                encoding="utf-8",
            )
            codigo, saida = self._git("apply", "--whitespace=nowarn", str(remendo), onde=copia)
            remendo.unlink(missing_ok=True)
            if codigo != 0:
                return self._falhou(proposta, f"o conserto nao encaixa no codigo: {saida[-300:]}")

            testes = testes_que_cobrem(copia, proposta.arquivos)
            if not testes:
                return self._falhou(proposta, "nenhum teste cobre o que o conserto mexe")
            # baixa prioridade: o robo continua no ar enquanto o teste roda
            gentil = ["nice", "-n", "19"] if shutil.which("nice") else []
            codigo, saida = self._executar(
                [
                    *gentil,
                    self._python,
                    "-m",
                    "pytest",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    "--rootdir",
                    str(copia),
                    *[str(copia / t) for t in testes],
                ],
                PRAZO_TESTES_S,
            )
            resumo = (saida.strip().splitlines() or ["(sem saida)"])[-1]
            if codigo != 0:
                return self._falhou(proposta, f"os testes falharam: {resumo}")

            self._git("add", "-A", onde=copia)
            self._git(
                "-c",
                "user.name=Atom (autocura)",
                "-c",
                "user.email=autocura@orion.local",
                "commit",
                "-q",
                "-m",
                f"autocura: {proposta.motivo}",
                onde=copia,
            )
            _, commit = self._git("rev-parse", "HEAD", onde=copia)
            proposta.commit = commit.strip()
            proposta.estado, proposta.resultado = (
                "pronta",
                f"{len(testes)} arquivo(s) de teste: {resumo}",
            )
            self.guardar(proposta)
            logger.info("autocura: %s pronto (%s)", proposta.id, proposta.resultado)
            return proposta
        finally:
            # a copia sai; o BRANCH fica (e ele que vai ser aplicado)
            self._git("worktree", "remove", "--force", str(copia))

    def _falhou(self, proposta: Proposta, motivo: str) -> Proposta:
        proposta.estado, proposta.resultado = "falhou", motivo
        self.guardar(proposta)
        if proposta.branch:
            self._git("worktree", "remove", "--force", str(self._copias / proposta.id))
            self._git("branch", "-D", proposta.branch)
        logger.warning("autocura: %s falhou - %s", proposta.id, motivo)
        return proposta

    # ------------------------------------------------------------ aplicar

    def aplicar(self, proposta: Proposta, servico: str) -> str:
        """Leva o conserto APROVADO ao codigo que roda e reinicia o servico.

        Devolve o que dizer. So avanca se o codigo nao mudou desde que o
        conserto foi testado (fast-forward): testado em cima de outra base, o
        teste nao prova nada sobre a de agora.
        """
        if proposta.estado != "pronta":
            return f"Esse conserto nao esta pronto ({proposta.estado})."
        _, agora = self._git("rev-parse", "HEAD")
        if agora.strip() != proposta.base:
            return "O meu codigo mudou depois que testei esse conserto. Preciso testar de novo."
        pendente = {
            "proposta": proposta.id,
            "anterior": proposta.base,
            "novo": proposta.commit,
            "servico": servico,
            "tentativas": 0,
            "confirmado": False,
            "quando": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        caminho = self._dados / "pendente.json"
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(json.dumps(pendente, ensure_ascii=False), encoding="utf-8")
        codigo, saida = self._git("merge", "--ff-only", proposta.branch)
        if codigo != 0:
            caminho.unlink(missing_ok=True)
            return f"Nao consegui aplicar: {saida[-200:]}"
        proposta.estado = "aplicada"
        self.guardar(proposta)
        logger.warning("autocura: %s APLICADO - reiniciando %s", proposta.id, servico)
        # --no-block: o proprio servico vai ser parado por este comando
        self._executar(["systemctl", "--user", "--no-block", "restart", servico], 10.0)
        return "Apliquei o conserto. Vou reiniciar e conferir se fiquei bem."

    def descartar(self, proposta: Proposta) -> None:
        proposta.estado = "descartada"
        self.guardar(proposta)
        if proposta.branch:
            self._git("branch", "-D", proposta.branch)
