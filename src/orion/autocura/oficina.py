"""Degrau 3 (parte 1): a oficina - testar um conserto SEM tocar no que roda.

Um conserto chega como diff (escrito pela IA a partir de um erro do log ou de
uma experiencia que falha, ver `medico.py`). A oficina:

1. confere O QUE ele mexe PELO PROPRIO GIT (`git apply --numstat --summary`),
   e nao lendo o texto do diff (revisao 17/11, A1: lendo so as linhas `+++`,
   um diff que renomeava ou APAGAVA o guarda passava). Recusa: renomear,
   apagar ou mudar permissao; arquivo protegido; o que nao for `.py`; linha de
   TESTE removida; teste novo com "skip"; e conserto grande demais;
2. aplica numa COPIA do codigo (`git worktree`, branch `autocura/<id>`) e roda
   os testes que falam do que mudou ANTES e DEPOIS: passou menos ou pulou mais
   = recusado (um diff que desliga testes nao "passa"). Sem teste que cubra o
   conserto, ele nao fica pronto;
3. so com APROVACAO o branch entra no codigo que roda. Bug PEQUENO (`pequeno`)
   o dono deixou aplicar sozinho (17/11: "auto atualizacao de pequenos bugs");
   o resto espera `tools/autocura.py aprovar <id>`, no Pi, por SSH.

O codigo da IA RODA durante os testes (revisao 17/11, A5): por isso roda sem
rede quando o Linux deixa (`unshare -rn`), sem as chaves no ambiente e com HOME
numa pasta temporaria. O que sobra de risco esta escrito na EDR-0039.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from orion.autocura.inventario import executar_de_verdade

logger = logging.getLogger("orion.autocura.oficina")

#: O que ele NUNCA mexe sozinho. O medico, o guarda e a ferramenta de aprovar
#: (mexer neles seria tirar a propria trava), o pacote raiz (o guarda antigo
#: morria junto - A2), o `conftest` (decide o que os testes fazem), segredos,
#: firmware (gravar e fisico), servicos e dados.
PROTEGIDOS = (
    "src/orion/autocura/",
    "src/orion/__init__.py",
    "tools/guarda_autocura.py",
    "tools/autocura.py",
    "config/",
    "firmware/",
    "data/",
    "deploy/",
    ".git",
)
MAX_ARQUIVOS = 4
MAX_LINHAS = 120
#: Bug PEQUENO, que ele aplica sozinho: um arquivo, poucas linhas, sem teste.
MAX_LINHAS_PEQUENO = 15
#: ...e SO nestes lugares (revisao 18/11, B1). Ate ali era uma lista do que
#: NAO podia, e ela esqueceu o LiDAR, a webui (joystick, limites da cabeca) e
#: o desligamento, que vieram depois: um ValueError no leitor do LiDAR virava
#: conserto aplicado sozinho. Lista do que PODE nao envelhece assim - pasta
#: nova fica de fora ate gente decidir. Nada aqui move roda, freia, fala com
#: o corpo ou guarda dado da familia.
PEQUENO_SO_EM = (
    "src/orion/ensino/",
    "src/orion/display/",
    "src/orion/mission/",
)
#: ...e, mesmo dentro deles, nunca estes: o "para" de emergencia e as acoes
#: que mexem no corpo (planner, gatilhos, catalogo), o que a crianca pode ver
#: (midia, tocador) e a ponta da propria autocura.
NUNCA_SOZINHO = (
    "src/orion/mission/mission_planner.py",
    "src/orion/mission/comando_local.py",
    "src/orion/mission/acoes_faladas.py",
    "src/orion/mission/midia.py",
    "src/orion/mission/sistema.py",
    "src/orion/display/tocador.py",
)
#: Palavras que, num teste, desligam ou enganam a prova.
_TRAPACA_EM_TESTE = re.compile(r"\b(skip|skipif|xfail|importorskip|pytest\.exit|sys\.exit)\b")
#: Prazo dos testes (s). Com o robo no ar a suite inteira ja travou o
#: Notebook (08/11): so os arquivos que falam do que mudou, e com `nice`.
PRAZO_TESTES_S = 600.0
_RESUMO_PYTEST = re.compile(r"(\d+) (passed|skipped|failed|errors?)")
#: Variaveis de ambiente que NAO vao para o codigo da IA rodando nos testes.
_SEGREDO = re.compile(r"KEY|TOKEN|SENHA|PASSWORD|SECRET|PASS", re.I)


@dataclass
class Proposta:
    id: str
    motivo: str
    diff: str
    #: "conserto" (erro do log) ou "melhoria" (experiencia que falha)
    tipo: str = "conserto"
    #: testando, pronta, aprovada, falhou, recusada, aplicada, descartada
    estado: str = "nova"
    arquivos: list[str] = field(default_factory=list)
    linhas: int = 0
    branch: str = ""
    base: str = ""
    commit: str = ""
    resultado: str = ""
    aprovado_por: str = ""
    criada_em: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))

    def resumo(self) -> str:
        return f"{self.tipo} {self.id} ({self.estado}): {self.motivo}"


def _pela_raiz(caminho: str) -> str:
    """Normaliza um caminho que o git devolveu (sem aspas, com `/`)."""
    limpo = caminho.strip().strip('"')
    return Path(limpo).as_posix() if limpo else ""


def examinar_pelo_git(
    numstat: str, summary: str, adicionadas_em_testes: str
) -> tuple[list[str], int, list[str]]:
    """(arquivos, linhas mudadas, motivos para RECUSAR) a partir do que o GIT diz.

    `numstat`: `git apply --numstat` (adicionadas, removidas, caminho - com
    renome aparece "a => b"). `summary`: `git apply --summary` (rename, delete
    mode, create mode, mode change). `adicionadas_em_testes`: as linhas `+` que
    caem em tests/ (para procurar "skip").
    """
    problemas: list[str] = []
    arquivos: list[str] = []
    linhas = 0
    for linha in summary.splitlines():
        texto = linha.strip()
        if texto.startswith(("rename ", "copy ")):
            problemas.append(f"renomeia ou copia arquivo: {texto}")
        elif texto.startswith("delete mode"):
            problemas.append(f"apaga arquivo: {texto}")
        elif texto.startswith("mode change"):
            problemas.append(f"muda permissao: {texto}")
    for linha in numstat.splitlines():
        partes = linha.split("\t")
        if len(partes) < 3:
            continue
        mais, menos, caminho = partes[0], partes[1], "\t".join(partes[2:])
        if "=>" in caminho:
            problemas.append(f"renomeia arquivo: {caminho}")
            continue
        caminho = _pela_raiz(caminho)
        if mais == "-" or menos == "-":
            problemas.append(f"arquivo binario: {caminho}")
            continue
        arquivos.append(caminho)
        linhas += int(mais) + int(menos)
        if ".." in Path(caminho).parts or caminho.startswith("/"):
            problemas.append(f"caminho fora do codigo: {caminho}")
        elif caminho.startswith(PROTEGIDOS) or Path(caminho).name == "conftest.py":
            problemas.append(f"arquivo protegido: {caminho}")
        elif not caminho.endswith(".py"):
            problemas.append(f"so codigo Python, e nao {caminho}")
        elif caminho.startswith("tests/") and int(menos) > 0:
            problemas.append(f"remove linha de teste em {caminho}")
    if _TRAPACA_EM_TESTE.search(adicionadas_em_testes):
        problemas.append("o conserto poe skip/xfail num teste")
    if not arquivos and not problemas:
        problemas.append("o diff nao mexe em arquivo nenhum")
    if len(arquivos) > MAX_ARQUIVOS:
        problemas.append(f"{len(arquivos)} arquivos (maximo {MAX_ARQUIVOS})")
    if linhas > MAX_LINHAS:
        problemas.append(f"{linhas} linhas mudadas (maximo {MAX_LINHAS})")
    return arquivos, linhas, list(dict.fromkeys(problemas))


def linhas_adicionadas_em_testes(diff: str) -> str:
    """As linhas `+` do diff que caem em arquivos de tests/ (com qualquer prefixo)."""
    saida, em_teste = [], False
    for linha in diff.splitlines():
        if linha.startswith("+++ "):
            em_teste = "tests/" in linha[4:]
        elif em_teste and linha.startswith("+"):
            saida.append(linha[1:])
    return "\n".join(saida)


def pequeno(proposta: Proposta) -> bool:
    """Bug PEQUENO: ele aplica sozinho (regra do dono, 17/11). Ver o cabecalho."""
    return (
        proposta.tipo == "conserto"
        and len(proposta.arquivos) == 1
        and proposta.linhas <= MAX_LINHAS_PEQUENO
        and proposta.arquivos[0].startswith(PEQUENO_SO_EM)
        and proposta.arquivos[0] not in NUNCA_SOZINHO
    )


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


def contagem_pytest(saida: str) -> dict[str, int]:
    """{"passed": n, "skipped": n, "failed": n, "error": n} do RESUMO do pytest.

    O resumo e procurado de baixo para cima, e nao "a ultima linha": a saida
    junta stdout e stderr, e um aviso no stderr (o de versao do pytest-asyncio,
    por exemplo) virava a ultima linha - a contagem dava 0 antes e 0 depois, e
    a trava contra teste desligado nunca disparava (achado pelo proprio teste).
    """
    contagem = {"passed": 0, "skipped": 0, "failed": 0, "error": 0}
    for linha in reversed(saida.strip().splitlines()):
        achados = _RESUMO_PYTEST.findall(linha)
        if achados and re.search(r"\bin [\d.]+s\b", linha):
            for numero, tipo in achados:
                contagem["error" if tipo.startswith("error") else tipo] += int(numero)
            break
    return contagem


class Oficina:
    def __init__(
        self,
        raiz: Path,
        pasta_dados: Path,
        pasta_copias: Path = Path("/tmp/orion-oficina"),
        executar=executar_de_verdade,
        python: str = sys.executable,
        guarda=None,
        unidades_systemd: Path | None = None,
    ) -> None:
        self._raiz = Path(raiz)
        #: onde o systemd do usuario guarda as unidades (None = o padrao do guarda)
        self._unidades_systemd = unidades_systemd
        self._dados = Path(pasta_dados)
        self._copias = Path(pasta_copias)
        #: (comando, prazo_s, env=None) -> (codigo, saida)
        self._executar = executar
        self._python = python
        #: o modulo tools/guarda_autocura.py (carregado pelo servico)
        self._guarda = guarda
        self._isolar: list[str] | None = None

    # ------------------------------------------------------------ registro

    def _arquivo(self, id_: str) -> Path:
        return self._dados / "propostas" / f"{id_}.json"

    def guardar(self, proposta: Proposta) -> None:
        caminho = self._arquivo(proposta.id)
        caminho.parent.mkdir(parents=True, exist_ok=True)
        texto = json.dumps(asdict(proposta), ensure_ascii=False, indent=1)
        caminho.write_text(texto, encoding="utf-8")

    def ler(self, id_: str) -> Proposta | None:
        if not re.fullmatch(r"[\w-]+", id_ or ""):
            return None
        try:
            return Proposta(**json.loads(self._arquivo(id_).read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return None

    def todas(self) -> list[Proposta]:
        propostas = [self.ler(c.stem) for c in (self._dados / "propostas").glob("*.json")]
        return sorted((p for p in propostas if p is not None), key=lambda p: p.criada_em)

    def _git(self, *args: str, onde: Path | None = None, prazo_s: float = 30.0) -> tuple[int, str]:
        return self._executar(["git", "-C", str(onde or self._raiz), *args], prazo_s)

    # ------------------------------------------------------------ isolar

    def _prefixo_isolado(self) -> list[str]:
        """`unshare -rn` (sem rede) se o Linux deixar, e `nice` se houver."""
        if self._isolar is None:
            self._isolar = []
            if shutil.which("unshare"):
                codigo, _ = self._executar(["unshare", "-rn", "true"], 10.0)
                if codigo == 0:
                    self._isolar = ["unshare", "-rn"]
            if shutil.which("nice"):
                self._isolar = [*self._isolar, "nice", "-n", "19"]
        return self._isolar

    def _rodar_testes(self, copia: Path, testes: list[str]) -> tuple[int, str]:
        """O pytest da copia, sem rede, sem as chaves e com HOME temporario.

        O ambiente limpo vai SO para o processo do teste - mexer no os.environ
        aqui afetaria o resto do robo, que roda junto.
        """
        casa = tempfile.mkdtemp(prefix="orion-oficina-home-")
        ambiente = {k: v for k, v in os.environ.items() if not _SEGREDO.search(k)}
        ambiente.update({"HOME": casa, "PYTHONDONTWRITEBYTECODE": "1"})
        comando = [
            *self._prefixo_isolado(),
            self._python,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--rootdir",
            str(copia),
            *[str(copia / t) for t in testes],
        ]
        try:
            return self._executar(comando, PRAZO_TESTES_S, ambiente)
        finally:
            shutil.rmtree(casa, ignore_errors=True)

    # ------------------------------------------------------------ preparar

    def preparar(self, proposta: Proposta) -> Proposta:
        """Examina pelo git, testa antes e depois numa copia. Devolve com o estado."""
        _, base = self._git("rev-parse", "HEAD")
        proposta.base = base.strip()
        proposta.branch = f"autocura/{proposta.id}"
        copia = self._copias / proposta.id
        proposta.estado = "testando"
        self.guardar(proposta)

        codigo, saida = self._git("worktree", "add", "-b", proposta.branch, str(copia), "HEAD")
        if codigo != 0:
            return self._falhou(proposta, f"nao consegui separar uma copia: {saida[-300:]}")
        pasta_remendo = Path(tempfile.mkdtemp(prefix="orion-remendo-"))
        try:
            remendo = pasta_remendo / "conserto.diff"
            texto = proposta.diff if proposta.diff.endswith("\n") else proposta.diff + "\n"
            remendo.write_text(texto, encoding="utf-8")
            codigo, numstat = self._git("apply", "--numstat", str(remendo), onde=copia)
            if codigo != 0:
                return self._falhou(proposta, f"o conserto nao encaixa no codigo: {numstat[-300:]}")
            _, summary = self._git("apply", "--summary", str(remendo), onde=copia)
            proposta.arquivos, proposta.linhas, problemas = examinar_pelo_git(
                numstat, summary, linhas_adicionadas_em_testes(proposta.diff)
            )
            if problemas:
                proposta.estado, proposta.resultado = "recusada", "; ".join(problemas)
                self.guardar(proposta)
                self._git("worktree", "remove", "--force", str(copia))
                self._git("branch", "-D", proposta.branch)
                logger.warning("autocura: %s recusado - %s", proposta.id, proposta.resultado)
                return proposta

            testes = testes_que_cobrem(copia, proposta.arquivos)
            if not testes:
                return self._falhou(proposta, "nenhum teste cobre o que o conserto mexe")
            _, saida_antes = self._rodar_testes(copia, testes)
            antes = contagem_pytest(saida_antes)

            codigo, saida = self._git("apply", "--whitespace=nowarn", str(remendo), onde=copia)
            if codigo != 0:
                return self._falhou(proposta, f"o conserto nao encaixa no codigo: {saida[-300:]}")

            codigo, saida = self._rodar_testes(copia, testes)
            depois = contagem_pytest(saida)
            if codigo != 0 or depois["failed"] or depois["error"]:
                resumo = (saida.strip().splitlines() or ["(sem saida)"])[-1]
                return self._falhou(proposta, f"os testes falharam: {resumo}")
            if depois["passed"] < antes["passed"] or depois["skipped"] > antes["skipped"]:
                # o diff "passou" desligando testes (revisao 17/11, A1)
                return self._falhou(
                    proposta,
                    f"os testes que passam cairam de {antes['passed']} para "
                    f"{depois['passed']} (pulados: {antes['skipped']} -> {depois['skipped']})",
                )

            self._git("add", "-A", onde=copia)
            self._git(
                "-c",
                "user.name=Atom (autocura)",
                "-c",
                "user.email=autocura@orion.local",
                "commit",
                "-q",
                "-m",
                f"autocura ({proposta.tipo}): {proposta.motivo}",
                onde=copia,
            )
            _, commit = self._git("rev-parse", "HEAD", onde=copia)
            proposta.commit = commit.strip()
            proposta.estado = "pronta"
            proposta.resultado = f"{len(testes)} arquivo(s) de teste: {depois['passed']} passaram"
            self.guardar(proposta)
            logger.info("autocura: %s pronto (%s)", proposta.id, proposta.resultado)
            return proposta
        finally:
            shutil.rmtree(pasta_remendo, ignore_errors=True)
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

    # ------------------------------------------------------------ aprovar e aplicar

    def aprovar(self, id_: str, quem: str) -> str:
        """Marca a proposta COM ESTE ID como aprovada (A7: nao "a mais recente")."""
        proposta = self.ler(id_)
        if proposta is None:
            return f"Nao existe proposta {id_}."
        if proposta.estado != "pronta":
            return f"A proposta {id_} nao esta pronta ({proposta.estado})."
        proposta.estado, proposta.aprovado_por = "aprovada", quem
        self.guardar(proposta)
        return f"Proposta {id_} aprovada por {quem}; aplico assim que estiver parado."

    def aplicar(self, proposta: Proposta, servico: str) -> str:
        """Leva a proposta APROVADA ao codigo que roda e reinicia o servico.

        So avanca se o codigo nao mudou desde que ela foi testada
        (fast-forward): testada em cima de outra base, o teste nao prova nada
        sobre a de agora.
        """
        if proposta.estado != "aprovada":
            return f"Esse conserto nao foi aprovado ({proposta.estado})."
        if self._guarda is None:
            return "Sem o guarda carregado eu nao aplico nada."
        # Carregado nao e instalado (revisao 18/11, B3): sem o ExecStartPre e
        # o timer, um conserto que impede o robo de subir nunca e desfeito.
        if (falta := self._guarda.falta_instalar(self._unidades_systemd)) is not None:
            return f"Nao aplico: falta instalar {falta}."
        _, agora = self._git("rev-parse", "HEAD")
        if agora.strip() != proposta.base:
            proposta.estado = "falhou"
            proposta.resultado = "o codigo mudou depois do teste"
            self.guardar(proposta)
            return "O meu codigo mudou depois que testei esse conserto. Preciso testar de novo."
        self._guarda.registrar_aplicacao(
            self._dados, proposta.id, proposta.base, proposta.commit, servico, proposta.arquivos
        )
        codigo, saida = self._git("merge", "--ff-only", proposta.branch)
        if codigo != 0:
            (self._dados / "pendente.json").unlink(missing_ok=True)
            return f"Nao consegui aplicar: {saida[-200:]}"
        proposta.estado = "aplicada"
        self.guardar(proposta)
        logger.warning("autocura: %s APLICADO - reiniciando %s", proposta.id, servico)
        # --no-block: o proprio servico vai ser parado por este comando
        self._executar(["systemctl", "--user", "--no-block", "restart", servico], 10.0)
        return f"Apliquei o {proposta.tipo} {proposta.id}. Vou reiniciar e conferir se fiquei bem."

    def descartar(self, proposta: Proposta) -> None:
        proposta.estado = "descartada"
        self.guardar(proposta)
        if proposta.branch:
            self._git("branch", "-D", proposta.branch)
