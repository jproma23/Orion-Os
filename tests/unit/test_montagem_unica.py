"""Uma montagem de producao so (costura 2026-12-15)."""
import pathlib

RAIZ = pathlib.Path(__file__).resolve().parents[2]


def test_servico_e_script_rodam_a_mesma_montagem():
    main = (RAIZ / "src/orion/__main__.py").read_text()
    atalho = (RAIZ / "tools/conversar_jarvis.py").read_text()
    assert "orion.montagem" in main
    assert "orion.montagem" in atalho
    assert (RAIZ / "src/orion/montagem.py").exists()
