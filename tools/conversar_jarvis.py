"""Atalho historico: a montagem unica mora em orion.montagem."""
import asyncio
import sys
from pathlib import Path

_RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_RAIZ / "src"))
sys.path.insert(0, str(_RAIZ))

from orion.montagem import principal  # noqa: E402

if __name__ == "__main__":
    try:
        asyncio.run(principal())
    except KeyboardInterrupt:
        pass
