"""GerenteNav2: 'pronto' quer dizer bt_navigator ATIVO, nao so porta HTTP (N2-3).

Antes: a sonda dizia pronto assim que a porta da ponte respondia. Num ensaio
real (13/12, 08:07:24) a meta chegou 1 s depois do 'pronto' e voltou 503. O
bt_navigator so aceita metas no estado ACTIVE. O gerente agora confere isso com
`ros2 lifecycle get /bt_navigator` dentro do container.
"""

import asyncio  # noqa: F401 - usado pelo pytest-asyncio

import pytest

from motion_core.navigation import gerente_nav2 as modulo
from motion_core.navigation.gerente_nav2 import GerenteNav2


class BusFalso:
    def __init__(self):
        self.publicados = []

    async def publish(self, topico, dados=None, prioridade=None):
        self.publicados.append((topico, dados))

    def subscribe(self, topico, handler):
        pass


def _docker_falso(comandos):
    async def docker(*args, timeout_s=0):
        comandos.append(args)
        return 0, "active [3]" if args[0] == "exec" else ""

    return docker


def _rapido(monkeypatch):
    monkeypatch.setattr(modulo, "INTERVALO_SONDA_S", 0.001)


@pytest.mark.asyncio
async def test_subir_so_diz_pronto_quando_o_bt_navigator_esta_ativo(monkeypatch):
    # ANTES DA CORRECAO (N2-3): a porta ja dizia pronto no primeiro ciclo.
    _rapido(monkeypatch)
    g = GerenteNav2(BusFalso())
    chamadas = []
    respostas = iter([False, False, True])

    async def navegador():
        chamadas.append(1)
        return next(respostas)

    async def bridge():
        return True

    monkeypatch.setattr(g, "_docker", _docker_falso([]))
    monkeypatch.setattr(g, "_bridge_pronto", bridge)
    monkeypatch.setattr(g, "_navegador_ativo", navegador, raising=False)

    assert await g._subir() is True
    assert len(chamadas) == 3


@pytest.mark.asyncio
async def test_subir_desiste_se_o_bt_navigator_nunca_ativa(monkeypatch):
    _rapido(monkeypatch)
    monkeypatch.setattr(modulo, "TIMEOUT_SUBIDA_S", 0.05)
    g = GerenteNav2(BusFalso())

    async def bridge():
        return True

    async def navegador():
        return False

    monkeypatch.setattr(g, "_docker", _docker_falso([]))
    monkeypatch.setattr(g, "_bridge_pronto", bridge)
    monkeypatch.setattr(g, "_navegador_ativo", navegador, raising=False)

    assert await g._subir() is False


@pytest.mark.asyncio
async def test_garantir_no_ar_nao_confia_so_na_porta_do_bridge(monkeypatch):
    # ANTES DA CORRECAO (N2-3): container e porta de pe bastavam para liberar a meta.
    _rapido(monkeypatch)
    g = GerenteNav2(BusFalso())
    chamadas = []
    respostas = iter([False, False, True])

    async def navegador():
        chamadas.append(1)
        return next(respostas)

    async def bridge():
        return True

    monkeypatch.setattr(g, "_docker", _docker_falso([]))
    monkeypatch.setattr(g, "_bridge_pronto", bridge)
    monkeypatch.setattr(g, "_navegador_ativo", navegador, raising=False)

    assert await g.garantir_no_ar() is True
    assert len(chamadas) == 3


@pytest.mark.asyncio
async def test_nav2_ja_pronto_nao_sobe_de_novo(monkeypatch):
    # Regressao: com o Nav2 pronto, nao ha docker start.
    _rapido(monkeypatch)
    g = GerenteNav2(BusFalso())
    comandos = []

    async def bridge():
        return True

    async def navegador():
        return True

    monkeypatch.setattr(g, "_docker", _docker_falso(comandos))
    monkeypatch.setattr(g, "_bridge_pronto", bridge)
    monkeypatch.setattr(g, "_navegador_ativo", navegador, raising=False)

    assert await g.garantir_no_ar() is True
    assert not any(c[0] == "start" for c in comandos)


@pytest.mark.asyncio
async def test_depois_de_ativo_nao_confere_o_bt_navigator_de_novo(monkeypatch):
    # ANTES DA CORRECAO (N2-3): nao havia conferencia nenhuma para cachear.
    _rapido(monkeypatch)
    g = GerenteNav2(BusFalso())
    chamadas = []

    async def navegador():
        chamadas.append(1)
        return True

    async def bridge():
        return True

    monkeypatch.setattr(g, "_docker", _docker_falso([]))
    monkeypatch.setattr(g, "_bridge_pronto", bridge)
    monkeypatch.setattr(g, "_navegador_ativo", navegador, raising=False)

    assert await g.garantir_no_ar() is True
    assert await g.garantir_no_ar() is True
    assert len(chamadas) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "codigo, saida, esperado",
    [
        (0, "active [3]", True),
        (0, "inactive [2]", False),
        (0, "activating [2]", False),
        (1, "timeout de 15s", False),
    ],
)
async def test_navegador_ativo_le_o_estado_do_lifecycle(monkeypatch, codigo, saida, esperado):
    # ANTES DA CORRECAO (N2-3): o metodo nem existia.
    g = GerenteNav2(BusFalso())

    async def docker(*args, timeout_s=0):
        return codigo, saida

    monkeypatch.setattr(g, "_docker", docker)
    assert await g._navegador_ativo() is esperado
