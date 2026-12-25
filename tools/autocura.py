"""Aprovar (ou nao) as mudancas que o robo propos no proprio codigo.

So por aqui, no Pi, por SSH (revisao 17/11, A6): pela conversa qualquer um
aprovava - o Kamal falando, o chat da webui (sem senha), a propria IA ou um
joinha. Bug pequeno ele aplica sozinho; o resto espera isto:

    .venv/bin/python tools/autocura.py listar
    .venv/bin/python tools/autocura.py ver 20261117-201500
    .venv/bin/python tools/autocura.py aprovar 20261117-201500
    .venv/bin/python tools/autocura.py descartar 20261117-201500

Aprovar nao aplica na hora: marca, e o robo aplica sozinho na proxima vez que
estiver PARADO (navegacao em HOLD), com o guarda observando. Ver EDR-0039.
"""

from __future__ import annotations

import getpass
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

from orion.autocura.oficina import Oficina  # noqa: E402


def main(argv: list[str], raiz: Path = RAIZ, saida=print) -> int:
    oficina = Oficina(raiz, raiz / "data" / "autocura")
    if not argv or argv[0] == "listar":
        propostas = oficina.todas()
        if not propostas:
            saida("Nenhuma proposta.")
        for proposta in propostas:
            saida(f"{proposta.id}  {proposta.estado:<10} {proposta.tipo:<9} {proposta.motivo}")
        return 0
    if len(argv) < 2 or argv[0] not in ("ver", "aprovar", "descartar"):
        saida(__doc__)
        return 2
    acao, id_ = argv[0], argv[1]
    proposta = oficina.ler(id_)
    if proposta is None:
        saida(f"Nao existe proposta {id_}.")
        return 1
    if acao == "ver":
        saida(f"{proposta.tipo} {proposta.id} - {proposta.estado}")
        saida(f"motivo: {proposta.motivo}")
        saida(f"arquivos: {', '.join(proposta.arquivos)} ({proposta.linhas} linhas)")
        saida(f"testes: {proposta.resultado}")
        saida("")
        saida(proposta.diff)
        return 0
    if acao == "aprovar":
        saida(oficina.aprovar(id_, f"{getpass.getuser()} (SSH)"))
        return 0
    if proposta.estado in ("aplicada",):
        saida("Ja foi aplicada: para voltar, use o git.")
        return 1
    oficina.descartar(proposta)
    saida(f"Proposta {id_} descartada.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
