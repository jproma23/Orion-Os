"""As medidas do corpo existem em DOIS lugares, e este teste os prende.

O firmware (C++, sem acesso ao YAML) e o Motion Core (Python) fazem a mesma
conta de odometria: pulsos por metro e bitola. Ja divergiram - 2546 passos/m
e 0,30 m de um lado, 0,200 m de roda e 0,45 m do outro, nenhum medido - e a
pose saia 24% maior que o andado sem ninguem perceber. Melhor repetido e
preso por teste do que derivado por um caminho que o C++ nao alcanca.
"""
from __future__ import annotations

import math

import pytest
import re
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[2]
MOTOR = (RAIZ / "firmware/hardware_core/include/motor_manager.h").read_text(encoding="utf-8")
CONF = yaml.safe_load((RAIZ / "config/orion.yaml").read_text(encoding="utf-8"))


def _constante(nome: str) -> float:
    casado = re.search(rf"constexpr float {nome} = ([0-9.]+)f;", MOTOR)
    assert casado, f"{nome} sumiu do motor_manager.h"
    return float(casado.group(1))


def test_diametro_da_roda_bate():
    assert _constante("RODA_DIAMETRO_M") == CONF["chassi"]["roda_diametro_m"]


def test_bitola_bate():
    assert _constante("BITOLA_M") == CONF["motion"]["wheel_base_m"]


def test_pulsos_por_metro_batem():
    por_volta = _constante("ENCODER_PPR_MOTOR") * 2 * _constante("REDUCAO_ENGRENAGEM")
    firmware = por_volta / (math.pi * _constante("RODA_DIAMETRO_M"))
    assert CONF["motion"]["steps_per_meter"] == round(firmware)


#: A margem que o dono escolheu em 22/11 ("5 cm ideal") sobre o CORPO.
MARGEM_CORPO_CM = 5.0
#: Na FRENTE, +10 cm (dono, 22/11 18:46, depois de ele encostar na parede com
#: os 5 cm: "vamos manter um afastamento de +10 cm"). Tras e lados seguem 5.
MARGEM_FRENTE_CM = MARGEM_CORPO_CM + 10.0


def test_limites_saem_do_corpo_e_nao_de_numero_solto():
    """Dono, 22/11: "o limite é seu corpo"; "não 30, que ele vai somar".
    Todo limite do LiDAR = a medida do corpo daquele lado + 5 cm. Se alguém
    mudar o corpo e não os limites (ou o contrário), este teste cai."""
    ch = CONF["chassi"]
    mo = CONF["motion"]
    frente = 100 * ch["lidar_recuo_m"] + MARGEM_FRENTE_CM                     # 8 + 15
    tras = 100 * (ch["profundidade_m"] - ch["lidar_recuo_m"]) + MARGEM_CORPO_CM  # 22 + 5
    lado = 100 * ch["largura_m"] / 2 + MARGEM_CORPO_CM                       # 19,5 + 5
    assert mo["min_front_distance_cm"] == pytest.approx(frente)
    assert CONF["navigation"]["lidar_min_obstaculo_cm"] == pytest.approx(frente)
    assert mo["trava_lidar"]["distancia_cm"] == pytest.approx(frente)
    assert mo["trava_lidar"]["piso_manual_cm"] == pytest.approx(frente)
    assert mo["min_rear_distance_cm"] == pytest.approx(tras)
    assert mo["trava_lidar"]["meia_largura_cm"] == pytest.approx(lado)
    assert CONF["chassi"]["lidar_ate_eixo_motriz_m"] == 0.10
    assert CONF["motion"]["trava_lidar"]["raio_giro_cm"] == 37.5


def test_limites_do_codigo_batem_com_o_corpo():
    from motion_core.behavior import goap
    from motion_core.navigation import trava_lidar
    from orion.mission import grounding

    frente = 100 * CONF["chassi"]["lidar_recuo_m"] + MARGEM_FRENTE_CM
    assert goap.FRENTE_LIVRE_CM == pytest.approx(frente)
    assert grounding.LIMIAR_OBSTACULO_CM == pytest.approx(frente)
    assert grounding.ESPACO_PARA_ANDAR_CM == pytest.approx(frente)
    tras = 100 * (CONF["chassi"]["profundidade_m"] - CONF["chassi"]["lidar_recuo_m"]) + MARGEM_CORPO_CM
    lado = 100 * CONF["chassi"]["largura_m"] / 2 + MARGEM_CORPO_CM
    assert grounding.LIMIAR_TRAS_CM == pytest.approx(tras)
    assert grounding.LIMIAR_LADO_CM == pytest.approx(lado)
    assert trava_lidar.FOLGA_FRENTE_CM == pytest.approx(MARGEM_FRENTE_CM)  # medida da PONTA

