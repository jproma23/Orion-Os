"""O guarda da autocura: desfaz o conserto que nao deixou o robo bem.

SO BIBLIOTECA PADRAO E NENHUM IMPORT DO ROBO (revisao 17/11, A2). Antes a
logica morava em `src/orion/autocura/guarda.py` e este arquivo a importava: um
conserto que quebrasse `src/orion/__init__.py` (ou movesse o guarda) levava o
guarda junto, e o servico reiniciava para sempre sem voltar. Agora tudo esta
AQUI, e o servico da autocura carrega este arquivo pelo caminho.

Tres portas de volta:
- `antes` (ExecStartPre do orion-motion): cada partida conta uma tentativa;
  passou de MAX_TENTATIVAS sem confirmar = volta. Cobre o codigo que nem sobe.
- `vigiar` (timer do systemd, a cada 5 min - revisao 17/11, A3): em observacao
  ha mais de PRAZO_OBSERVACAO_S sem confirmar = volta e reinicia. Cobre o
  processo que sobe e TRAVA, que nunca chega a se observar.
- o servico, de dentro, chama `reverter` se aparecer erro no codigo mexido.

Volta com `git reset --keep`, NUNCA `--hard`: o trabalho do dono sem commit
fica. Se alguem mexeu no codigo depois do conserto, nao volta nada.

Instalar no Pi: ver deploy/systemd/ e a EDR-0039.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from pathlib import Path

logger = logging.getLogger("guarda_autocura")

MAX_TENTATIVAS = 3
#: Observacao sem confirmar ha mais que isto = algo travou: volta (s).
PRAZO_OBSERVACAO_S = 15 * 60
SERVICO_PADRAO = "orion-motion"

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "data" / "autocura"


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
    dados.mkdir(parents=True, exist_ok=True)
    texto = json.dumps(pendente, ensure_ascii=False)
    (dados / "pendente.json").write_text(texto, encoding="utf-8")


def avisar(dados: Path, texto: str) -> None:
    """Deixa um recado para o robo FALAR quando subir (avisos.jsonl)."""
    dados.mkdir(parents=True, exist_ok=True)
    linha = {"quando": time.strftime("%Y-%m-%d %H:%M:%S"), "texto": texto}
    with (dados / "avisos.jsonl").open("a", encoding="utf-8") as arquivo:
        arquivo.write(json.dumps(linha, ensure_ascii=False) + "\n")


def registrar_aplicacao(
    dados: Path, proposta: str, anterior: str, novo: str, servico: str, arquivos: list[str]
) -> None:
    """Chamado ANTES do merge: o conserto entra em observacao."""
    _gravar(
        dados,
        {
            "proposta": proposta,
            "anterior": anterior,
            "novo": novo,
            "servico": servico,
            "arquivos": list(arquivos),
            "tentativas": 0,
            "confirmado": False,
            "aplicado_em": time.time(),
        },
    )


def em_observacao(dados: Path) -> dict | None:
    """O conserto aplicado que ainda nao provou que deixou o robo bem."""
    pendente = _ler(dados)
    if not pendente or pendente.get("confirmado") or pendente.get("revertido"):
        return None
    return pendente


def antes_de_subir(raiz: Path = RAIZ, dados: Path = DADOS, git=_git) -> str | None:
    """Uma partida a mais. Passou do limite = volta. Devolve o que fez, ou None."""
    pendente = em_observacao(dados)
    if pendente is None:
        return None
    pendente["tentativas"] = int(pendente.get("tentativas") or 0) + 1
    _gravar(dados, pendente)
    if pendente["tentativas"] <= MAX_TENTATIVAS:
        return None
    motivo = f"nao consegui subir {MAX_TENTATIVAS} vezes depois dele"
    return reverter(raiz, dados, motivo, git=git)


def vigiar(raiz: Path = RAIZ, dados: Path = DADOS, git=_git, reiniciar=None, agora=time.time):
    """O prazo de FORA (timer): observacao velha demais = volta e reinicia."""
    pendente = em_observacao(dados)
    if pendente is None:
        return None
    if agora() - float(pendente.get("aplicado_em") or 0) < PRAZO_OBSERVACAO_S:
        return None
    motivo = f"passei {PRAZO_OBSERVACAO_S // 60} min sem confirmar que estou bem"
    feito = reverter(raiz, dados, motivo, git=git)
    (reiniciar or _reiniciar)(str(pendente.get("servico") or SERVICO_PADRAO))
    return feito


def _reiniciar(servico: str) -> None:
    try:
        resultado = subprocess.run(
            ["systemctl", "--user", "--no-block", "restart", servico], timeout=10
        )
    except Exception as exc:  # noqa: BLE001 - sem systemd, quem reinicia e a pessoa
        logger.warning("guarda: nao consegui pedir o restart de %s (%s) - reinicie a mao",
                       servico, exc)
        return
    if resultado.returncode != 0:
        logger.warning("guarda: systemctl saiu com codigo %s ao pedir o restart de %s",
                       resultado.returncode, servico)


#: As unidades do systemd do usuario (deploy/systemd/ e copiado para ca).
UNIDADES = Path.home() / ".config" / "systemd" / "user"


def falta_instalar(unidades: Path | None = None) -> str | None:
    """O que falta do guarda no systemd, ou None (revisao 18/11, B3).

    O arquivo deste guarda carregar nao prova nada: quem o roda ANTES de cada
    partida e o ExecStartPre, e quem o roda com o servico em laco de falha e
    o timer. Os dois sao copia manual - e sem eles um conserto que impede o
    robo de subir nunca e desfeito.
    """
    unidades = Path(unidades) if unidades is not None else UNIDADES
    if not (unidades / "orion-motion.service.d" / "autocura.conf").is_file():
        return "o guarda antes de cada partida (orion-motion.service.d/autocura.conf)"
    if not (unidades / "timers.target.wants" / "orion-autocura-guarda.timer").exists():
        return "o timer do guarda (systemctl --user enable --now orion-autocura-guarda.timer)"
    return None


def reverter(raiz: Path, dados: Path, motivo: str, git=_git) -> str:
    pendente = _ler(dados) or {}
    anterior, novo, qual = pendente.get("anterior"), pendente.get("novo"), pendente.get("proposta")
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
        if codigo != 0:
            # NAO marca revertido (revisao 18/11, B4): marcado, o guarda nunca
            # mais tentava e o codigo ruim ficava. Tenta de novo na proxima
            # partida e na proxima volta do timer; avisa so na primeira.
            pendente["falhas_ao_voltar"] = int(pendente.get("falhas_ao_voltar") or 0) + 1
            _gravar(dados, pendente)
            texto = (
                f"O conserto {qual} deu problema e NAO consegui voltar "
                f"(tento de novo): {saida[-200:]}"
            )
            if pendente["falhas_ao_voltar"] == 1:
                avisar(dados, texto)
            return texto
        texto = f"Voltei para a versao anterior: o conserto {qual} nao me deixou bem ({motivo})."
    pendente["revertido"] = True
    _gravar(dados, pendente)
    avisar(dados, texto)
    return texto


def confirmar(dados: Path = DADOS) -> bool:
    pendente = em_observacao(dados)
    if pendente is None:
        return False
    pendente["confirmado"] = True
    _gravar(dados, pendente)
    avisar(dados, f"O conserto {pendente.get('proposta')} passou na observacao: estou bem com ele.")
    return True


def main(argv: list[str]) -> int:
    """`guarda_autocura.py [antes|vigiar] [--raiz R] [--dados D]` - nunca falha."""
    raiz, dados, acao = RAIZ, DADOS, "antes"
    args = list(argv)
    while args:
        item = args.pop(0)
        if item == "--raiz" and args:
            raiz = Path(args.pop(0))
        elif item == "--dados" and args:
            dados = Path(args.pop(0))
        elif item in ("antes", "vigiar"):
            acao = item
    try:
        feito = antes_de_subir(raiz, dados) if acao == "antes" else vigiar(raiz, dados)
    except Exception as erro:  # noqa: BLE001 - o guarda nunca impede o robo de ligar
        print(f"guarda_autocura: falhou ({erro})")
        return 0
    if feito:
        print(f"guarda_autocura: {feito}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
