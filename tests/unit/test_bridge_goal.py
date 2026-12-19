"""Ponte de goal do Nav2 (nav2/.../bridge_goal.py), sem ROS instalado.

N2-1 (13/12/2026). Tres bugs de identificador do goal, achados por leitura:

1. Um goal antigo que terminava (cancelado pelo goal novo) zerava o
   identificador do goal NOVO. Depois disso o /cancelar nao achava mais nada
   e o robo seguia para o destino.
2. Um /cancelar que chegava enquanto o Nav2 ainda estava aceitando o goal
   nao cancelava nada, e o goal aceito depois corria sem dono.
3. Um goal que nao era aceito a tempo (504) podia ser aceito depois e
   correr sozinho.

O rclpy e as mensagens sao stubs. Os callbacks do Nav2 sao disparados pelo
proprio teste, na hora que ele escolhe, para o caso ficar determinista.
"""

import importlib.util
import sys
import threading
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

RAIZ = Path(__file__).resolve().parents[2]
CAMINHO_BRIDGE = RAIZ / "nav2" / "src" / "orion_nav2" / "orion_nav2" / "bridge_goal.py"


class _Auto:
    """Mensagem ROS de mentira: qualquer atributo lido vira um _Auto novo."""

    def __getattr__(self, nome):
        if nome.startswith("__"):
            raise AttributeError(nome)
        valor = _Auto()
        object.__setattr__(self, nome, valor)
        return valor


class _Tempo:
    def to_msg(self):
        return 0


class _Relogio:
    def now(self):
        return _Tempo()


class _Log:
    def __init__(self) -> None:
        self.mensagens: list[tuple[str, str]] = []

    def info(self, m):
        self.mensagens.append(("info", m))

    def warning(self, m):
        self.mensagens.append(("warning", m))

    def error(self, m):
        self.mensagens.append(("error", m))


class _Node:
    def __init__(self, *a, **k) -> None:
        self._logger = _Log()

    def get_logger(self):
        return self._logger

    def get_clock(self):
        return _Relogio()


class _Executor:
    def add_node(self, node):
        pass

    def spin(self):
        pass  # o spinner real fica esperando; aqui ele nao precisa rodar


class Futuro:
    """Future de mentira: quem resolve e o teste, quando quiser."""

    def __init__(self) -> None:
        self._feito = False
        self._valor = None
        self._callbacks = []

    def done(self):
        return self._feito

    def result(self):
        return self._valor

    def add_done_callback(self, cb):
        if self._feito:
            cb(self)
        else:
            self._callbacks.append(cb)

    def resolver(self, valor):
        self._valor = valor
        self._feito = True
        for cb in self._callbacks:
            cb(self)


class Handle:
    """Goal aceito pelo Nav2. Cancelar nao resolve o resultado: o teste resolve."""

    def __init__(self) -> None:
        self.accepted = True
        self.cancelado = False
        self.resultado = Futuro()

    def get_result_async(self):
        return self.resultado

    def cancel_goal(self):
        self.cancelado = True


class Cliente:
    def __init__(self) -> None:
        self.futuros: list[Futuro] = []
        self.enviados = 0

    def wait_for_server(self, timeout_sec):
        return True

    def send_goal_async(self, goal):
        self.enviados += 1
        return self.futuros.pop(0)


class Resposta:
    """Faz o papel do handler HTTP: guarda o que a ponte responderia."""

    def __init__(self) -> None:
        self.respostas: list[tuple[int, dict]] = []

    def _responder(self, status, dados):
        self.respostas.append((status, dados))


def esperar(condicao, limite=3.0):
    fim = time.monotonic() + limite
    while not condicao():
        if time.monotonic() > fim:
            raise AssertionError("tempo esgotado esperando a condicao")
        time.sleep(0.01)


@pytest.fixture
def ponte(monkeypatch):
    cliente = Cliente()
    rclpy = types.ModuleType("rclpy")
    rclpy.init = lambda *a, **k: None
    rclpy.shutdown = lambda *a, **k: None
    rclpy_node = types.ModuleType("rclpy.node")
    rclpy_node.Node = _Node
    rclpy_action = types.ModuleType("rclpy.action")
    rclpy_action.ActionClient = lambda node, tipo, nome: cliente
    rclpy_exec = types.ModuleType("rclpy.executors")
    rclpy_exec.SingleThreadedExecutor = _Executor
    nav2 = types.ModuleType("nav2_msgs")
    nav2_action = types.ModuleType("nav2_msgs.action")
    nav2_action.NavigateToPose = types.SimpleNamespace(Goal=_Auto)
    stubs = {
        "rclpy": rclpy,
        "rclpy.node": rclpy_node,
        "rclpy.action": rclpy_action,
        "rclpy.executors": rclpy_exec,
        "nav2_msgs": nav2,
        "nav2_msgs.action": nav2_action,
    }
    for nome, modulo in stubs.items():
        monkeypatch.setitem(sys.modules, nome, modulo)
    spec = importlib.util.spec_from_file_location("bridge_goal_teste", CAMINHO_BRIDGE)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    no = modulo.PonteGoal()
    return SimpleNamespace(no=no, cliente=cliente, modulo=modulo)


def _iniciar_goal(ponte, x, y, futuro, resposta):
    ponte.cliente.futuros.append(futuro)
    t = threading.Thread(
        target=ponte.no.enviar_goal, args=({"x": x, "y": y}, resposta), daemon=True
    )
    t.start()
    return t


def test_goal_que_completa_limpa_o_identificador(ponte):
    # Caso normal: deve continuar passando depois da correcao.
    fC, hC, rC = Futuro(), Handle(), Resposta()
    t = _iniciar_goal(ponte, 4.0, 4.0, fC, rC)
    esperar(lambda: ponte.cliente.enviados == 1)
    fC.resolver(hC)
    esperar(lambda: ponte.no._goal_handle is hC)
    hC.resultado.resolver(SimpleNamespace(status=4))
    t.join(timeout=3)
    assert rC.respostas == [(200, {"resultado": "completado"})]
    assert ponte.no._goal_handle is None


def test_goal_antigo_que_termina_nao_apaga_o_goal_novo(ponte):
    # ANTES DA CORRECAO: o goal A, ao terminar, zerava o identificador do B.
    fA, fB = Futuro(), Futuro()
    hA, hB = Handle(), Handle()
    rA, rB = Resposta(), Resposta()
    tA = _iniciar_goal(ponte, 1.0, 1.0, fA, rA)
    esperar(lambda: ponte.cliente.enviados == 1)
    fA.resolver(hA)
    esperar(lambda: ponte.no._goal_handle is hA)

    tB = _iniciar_goal(ponte, 2.0, 2.0, fB, rB)
    esperar(lambda: ponte.cliente.enviados == 2)
    fB.resolver(hB)
    esperar(lambda: ponte.no._goal_handle is hB)
    assert hA.cancelado  # o goal novo cancelou o antigo

    # O Nav2 confirma o cancelamento de A depois; A termina agora.
    hA.resultado.resolver(SimpleNamespace(status=5))
    tA.join(timeout=3)
    assert not tA.is_alive()
    assert ponte.no._goal_handle is hB  # ANTES: virava None aqui

    # Um /cancelar agora precisa achar e cancelar o B.
    ponte.no.cancelar_goal({}, Resposta())
    assert hB.cancelado  # ANTES: nada era cancelado

    hB.resultado.resolver(SimpleNamespace(status=5))
    tB.join(timeout=3)


def test_cancelar_durante_o_aceite_cancela_o_goal_ao_ser_aceito(ponte):
    # ANTES DA CORRECAO: o goal aceito depois do /cancelar corria sem dono.
    fB, hB, rB = Futuro(), Handle(), Resposta()
    t = _iniciar_goal(ponte, 3.0, 0.0, fB, rB)
    esperar(lambda: ponte.cliente.enviados == 1)

    ponte.no.cancelar_goal({}, Resposta())  # chega antes de o Nav2 aceitar
    fB.resolver(hB)  # agora o Nav2 aceita o goal

    esperar(lambda: hB.cancelado)
    hB.resultado.resolver(SimpleNamespace(status=5))
    t.join(timeout=3)
    assert not t.is_alive()


def test_goal_nao_aceito_a_tempo_e_cancelado_se_aceito_depois(ponte, monkeypatch):
    # ANTES DA CORRECAO (N2-1): o 504 era respondido, mas o goal aceito depois
    # do prazo corria sem dono e nenhum /cancelar o alcancava.
    real_aguardar = ponte.modulo._aguardar
    primeira_vez = {"ainda": True}

    def sem_resposta_a_tempo(futuro, segundos):
        if primeira_vez["ainda"]:
            primeira_vez["ainda"] = False
            return False  # simula o Nav2 que nao aceita dentro do prazo
        return real_aguardar(futuro, segundos)

    monkeypatch.setattr(ponte.modulo, "_aguardar", sem_resposta_a_tempo)
    fA, hA, rA = Futuro(), Handle(), Resposta()
    t = _iniciar_goal(ponte, 5.0, 5.0, fA, rA)
    t.join(timeout=3)
    assert rA.respostas == [(504, {"resultado": "timeout", "motivo": "goal nao aceito a tempo"})]

    fA.resolver(hA)  # o Nav2 aceita depois do prazo
    esperar(lambda: hA.cancelado)


def test_cancelar_que_falha_responde_erro_e_nao_diz_cancelado(ponte):
    # ANTES DA CORRECAO: o /cancelar respondia 200 "cancelado" mesmo quando
    # handle.cancel_goal() falhava. Quem pediu a parada acreditava que o robo
    # tinha parado; o unico rastro era um aviso no log.
    fB, hB, rB = Futuro(), Handle(), Resposta()
    t = _iniciar_goal(ponte, 2.0, 2.0, fB, rB)
    esperar(lambda: ponte.cliente.enviados == 1)
    fB.resolver(hB)
    esperar(lambda: ponte.no._goal_handle is hB)

    def cancelar_quebrado():
        raise RuntimeError("servidor de acoes fora do ar")

    hB.cancel_goal = cancelar_quebrado
    rC = Resposta()
    ponte.no.cancelar_goal({}, rC)

    assert len(rC.respostas) == 1
    codigo, corpo = rC.respostas[0]
    assert codigo != 200
    assert corpo["resultado"] == "falhou"

    # Limpeza: o goal termina e a thread do teste acaba.
    hB.resultado.resolver(SimpleNamespace(status=5))
    t.join(timeout=3)
