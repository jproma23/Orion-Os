"""O guarda da autocura, para rodar ANTES de cada partida do servico.

Instalar (uma vez, no Pi), num drop-in do systemd --user:

    mkdir -p ~/.config/systemd/user/orion-motion.service.d
    cat > ~/.config/systemd/user/orion-motion.service.d/autocura.conf <<'EOF'
    [Service]
    ExecStartPre=-%h/orion-os/.venv/bin/python %h/orion-os/tools/guarda_autocura.py
    EOF
    systemctl --user daemon-reload

%h e a pasta do usuario (especificador do systemd). O "-" antes do
caminho: se o guarda falhar, o servico sobe assim mesmo - o
guarda nunca pode ser o motivo de o robo nao ligar. Ver
src/orion/autocura/guarda.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
# so o pacote do guarda, que nao importa nada do resto do robo
sys.path.insert(0, str(RAIZ / "src"))

from orion.autocura.guarda import antes_de_subir  # noqa: E402

if __name__ == "__main__":
    feito = antes_de_subir(RAIZ, RAIZ / "data" / "autocura")
    if feito:
        print(f"guarda_autocura: {feito}")
    sys.exit(0)
