"""A bussola instavel nao guia mais a reta no firmware (R2, 25/12/2026)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

FIRMWARE = Path(__file__).resolve().parents[2] / "firmware" / "hardware_core"


@pytest.mark.skipif(shutil.which("g++") is None, reason="sem g++ nesta maquina")
def test_filtro_com_as_leituras_reais_de_25_12(tmp_path):
    programa = tmp_path / "filtro"
    subprocess.run(
        ["g++", "-std=c++11", "-Wall", "-Werror", f"-I{FIRMWARE / 'include'}",
         str(FIRMWARE / "test_host" / "test_filtro_bussola.cpp"), "-o", str(programa)],
        check=True,
    )
    subprocess.run([str(programa)], check=True)


def test_a_malha_da_reta_so_recebe_a_bussola_filtrada():
    main = (FIRMWARE / "src" / "main.cpp").read_text(encoding="utf-8")
    chamadas = re.findall(r"motores\.informarRumo\((.*)\);", main)
    assert chamadas == ["filtroBussola.confiavel(), bussola.rumoGraus()"]
