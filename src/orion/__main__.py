"""Ponto de entrada: sobe a montagem unica de producao.

`--sim` mantem a cerimonia de boot simulada do kernel para testes.
Sem flag, e o robo de verdade (orion.montagem) - o mesmo que o
servico systemd e o atalho tools/conversar_jarvis.py rodam.
"""
import asyncio
import sys

VERSAO = "0.1.0"


def main() -> int:
    if "--sim" in sys.argv:
        from orion.kernel.boot import BootManager

        async def _sim() -> int:
            sistema = await BootManager(simulado=True).iniciar()
            await sistema.encerrar()
            return 0

        return asyncio.run(_sim())
    from orion.montagem import principal

    try:
        asyncio.run(principal())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
