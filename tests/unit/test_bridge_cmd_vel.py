"""Ponte /cmd_vel do Nav2 (C1-07) - sem ROS: rclpy e Twist sao falsos aqui.

O achado de 09/11: a ponte pegava o volante UMA vez na vida; depois de um
AUTONOMO todo cmd_vel era recusado (409) em silencio e o Nav2 achava que
dirigia. Consertado em 10/11 (episodios), mas a ponte nao tinha teste nenhum.

N2-1 (13/12/2026): quando a webui fica fora do ar, a ponte gravava um aviso
a cada ciclo (10 por segundo). Agora avisa a queda uma vez e a volta uma vez.
"""
import sys
import types

import pytest


class _Log:
    def __init__(self) -> None:
        self.avisos: list[str] = []

    def info(self, *_):
        pass

    def warning(self, m):
        self.avisos.append(m)

    def error(self, *_):
        pass


class _Node:
    def __init__(self, nome):
        self._log = _Log()

    def create_subscription(self, *a, **k):
        return None

    def create_timer(self, *a, **k):
        return None

    def get_logger(self):
        return self._log


@pytest.fixture
def ponte(monkeypatch):
    rclpy = types.ModuleType("rclpy")
    rclpy_node = types.ModuleType("rclpy.node")
    rclpy_node.Node = _Node
    rclpy.node = rclpy_node
    geometry = types.ModuleType("geometry_msgs")
    geometry_msg = types.ModuleType("geometry_msgs.msg")
    geometry_msg.Twist = object
    geometry.msg = geometry_msg
    for nome, modulo in {
        "rclpy": rclpy,
        "rclpy.node": rclpy_node,
        "geometry_msgs": geometry,
        "geometry_msgs.msg": geometry_msg,
    }.items():
        monkeypatch.setitem(sys.modules, nome, modulo)
    monkeypatch.syspath_prepend("nav2/src/orion_nav2")
    sys.modules.pop("orion_nav2.bridge_cmd_vel", None)
    from orion_nav2 import bridge_cmd_vel as modulo

    chamadas = []
    respostas = {"/controle": (200, {"ok": True}), "/velocidade": (200, {"ok": True})}

    def post(caminho, payload, base=modulo.URL):
        chamadas.append(caminho)
        return respostas.get(caminho, (200, {"ok": True}))

    post_real = modulo._post
    monkeypatch.setattr(modulo, "_post", post)
    relogio = {"t": 100.0}
    monkeypatch.setattr(modulo.time, "monotonic", lambda: relogio["t"])
    no = modulo.PonteCmdVel()

    def twist(v):
        return types.SimpleNamespace(
            linear=types.SimpleNamespace(x=v), angular=types.SimpleNamespace(z=0.0)
        )

    def chega(v):
        no._ao_cmd_vel(twist(v))
        no._ciclo()

    def pausa(s):
        relogio["t"] += s
        no._ciclo()

    return types.SimpleNamespace(
        no=no,
        chamadas=chamadas,
        respostas=respostas,
        chega=chega,
        pausa=pausa,
        avisos=no.get_logger().avisos,
        modulo=modulo,
        post_real=post_real,
    )


def test_pede_o_volante_uma_vez_por_episodio(ponte):
    ponte.chega(0.1)
    ponte.chega(0.1)
    assert ponte.chamadas.count("/controle") == 1
    assert ponte.chamadas.count("/velocidade") == 2


def test_409_cancela_o_goal_e_nao_toma_o_volante_de_volta(ponte):
    ponte.chega(0.1)
    ponte.respostas["/velocidade"] = (409, {"erro": "volante com a IA"})
    ponte.chega(0.1)
    assert "/cancelar" in ponte.chamadas
    antes = len(ponte.chamadas)
    ponte.chega(0.1)  # o Nav2 ainda manda: a ponte fica quieta
    assert len(ponte.chamadas) == antes


def test_goal_novo_depois_do_409_pede_o_volante_de_novo(ponte):
    # O bug de 09/11: depois de um AUTONOMO, nunca mais andava.
    ponte.chega(0.1)
    ponte.respostas["/velocidade"] = (409, {})
    ponte.chega(0.1)
    ponte.pausa(1.0)  # cmd_vel sumiu: fim do episodio
    ponte.respostas["/velocidade"] = (200, {"ok": True})
    ponte.chega(0.1)  # goal novo
    assert ponte.chamadas.count("/controle") == 2
    assert ponte.chamadas[-1] == "/velocidade"


def test_webui_fora_avisa_uma_vez_so(ponte):
    # ANTES DA CORRECAO (N2-1): cada ciclo gravava "nao consegui entregar".
    ponte.respostas["/controle"] = (None, None)
    ponte.respostas["/velocidade"] = (None, None)
    for _ in range(50):
        ponte.chega(0.1)
    assert len(ponte.avisos) == 1


def test_post_sem_rede_imprime_uma_vez_so(ponte, monkeypatch, capsys):
    # ANTES DA CORRECAO (N2-1): cada tentativa imprimia uma linha de erro.
    def fora(*args, **kwargs):
        raise OSError("Connection refused")

    monkeypatch.setattr(ponte.modulo.urllib.request, "urlopen", fora)
    for _ in range(50):
        ponte.post_real("/velocidade", {"v_m_s": 0.0, "w_rad_s": 0.0})
    linhas = capsys.readouterr().out.splitlines()
    assert len(linhas) == 1
