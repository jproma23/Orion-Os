"""O DESVIAR que andava para a FRENTE (2026-11-26, pacote "desviar").

Medido no robo em 22/11 (18:44): depois de parar diante da parede, a camera do
chao pediu DESVIAR 400 mm e saiu `segmento: MOVE_DISTANCE 40 cm` PARA A FRENTE
- ate com o dono no MANUAL, depois de varios PARAR. Logo depois de cada desvio,
RODA TRAVADA.

A cadeia, lida no codigo:

1. O desvio e girar 90 -> andar -> girar 90 de volta. O `girar` so ENVIA o giro.
2. Quem esperava o giro acabar era o `_aguardar_ocioso`, que so espera enquanto
   o estado for EXECUTING_MISSION. Com obstaculo na frente o firmware NAO poe o
   TURN em EXECUTING_MISSION (command_executor.h: o estado fica
   OBSTACLE_DETECTED de proposito) - e o desvio so existe com obstaculo na
   frente. A espera voltava na hora, o MOVE_DISTANCE saia por cima do giro e o
   firmware trocava o giro pelo avanco: 40 cm contra o que ele desviava.
3. Giro que falhou (roda travada) seguia para o trecho reto do mesmo jeito.
4. A camera do chao manda o DESVIAR direto a navegacao, por fora do botao
   AUTONOMO/MANUAL - e o PARAR humano poe o maestro em MANUAL.

Os testes imitam o firmware no ponto exato em que ele age: o TURN liga
`em_movimento` e deixa o estado em OBSTACLE_DETECTED.
"""
import asyncio

import pytest
import pytest_asyncio
from test_navigation_core import Cenario, _telemetria

GIRO_DURA_S = 0.4


class CorpoQueGira:
    """Imita o firmware: TURN com obstaculo na frente gira SEM EXECUTING_MISSION."""

    def __init__(
        self, cenario, roda_trava_no_giro: bool = False, estado_girando: str = "OBSTACLE_DETECTED",
        atraso_status_s: float = 0.0,
    ) -> None:
        self.cenario = cenario
        self.estado_girando = estado_girando
        self.atraso_status_s = atraso_status_s
        self.girando = False
        self.roda_trava = roda_trava_no_giro
        #: (comando, girando_naquele_instante) de cada comando de movimento
        self.linha_do_tempo: list[tuple[str, bool]] = []
        self._tarefas: list[asyncio.Task] = []
        nav = cenario.nav
        self._send_original = nav._comm.send
        nav._comm.send = self._send

    async def _send(self, destino, payload, *args, **kwargs):
        comando = payload.get("comando")
        if comando in ("TURN_LEFT", "TURN_RIGHT", "MOVE_DISTANCE"):
            self.linha_do_tempo.append((comando, self.girando))
        resultado = await self._send_original(destino, payload, *args, **kwargs)
        if comando in ("TURN_LEFT", "TURN_RIGHT"):
            self._tarefas.append(asyncio.create_task(self._girar()))
        return resultado

    async def _girar(self) -> None:
        self.girando = True
        # o aviso do corpo chega DEPOIS do ACK: ate la o Pi tem o estado velho
        await asyncio.sleep(self.atraso_status_s)
        await _telemetria(self.cenario, estado=self.estado_girando, em_movimento=True)
        await asyncio.sleep(GIRO_DURA_S - self.atraso_status_s)
        self.girando = False
        parado = "IDLE" if self.estado_girando == "EXECUTING_MISSION" else self.estado_girando
        await _telemetria(
            self.cenario,
            estado=parado,
            em_movimento=False,
            roda_travada=self.roda_trava,
        )


@pytest_asyncio.fixture
async def cenario():
    c = Cenario()
    await c.iniciar()
    # frente com obstaculo (o motivo do desvio), lados livres na varredura
    await _telemetria(c, estado="OBSTACLE_DETECTED", em_movimento=False)
    c.definir_leituras_scan(
        [{"angulo": a, "distancia_cm": 200.0, "valida": True} for a in (30, 60, 90, 120, 150)]
    )
    c.desvios = []

    async def _gravar(evento):
        c.desvios.append(evento.dados)

    c.bus.subscribe("navigation.desvio", _gravar)
    yield c
    await c.encerrar()


@pytest.mark.asyncio
async def test_desvio_so_anda_depois_que_o_giro_terminou(cenario):
    corpo = CorpoQueGira(cenario)

    await asyncio.wait_for(cenario.nav.desviar(lado="DIREITA", mm=400.0), timeout=15.0)

    avancos = [girando for comando, girando in corpo.linha_do_tempo if comando == "MOVE_DISTANCE"]
    assert avancos, "o desvio nem andou de lado"
    assert avancos == [False], (
        "MOVE_DISTANCE saiu com o robo AINDA GIRANDO - o firmware troca o giro pelo "
        f"avanco e ele anda para a frente: {corpo.linha_do_tempo}"
    )


@pytest.mark.asyncio
async def test_giro_que_falhou_nao_vira_avanco(cenario):
    corpo = CorpoQueGira(cenario, roda_trava_no_giro=True)

    completou = await asyncio.wait_for(
        cenario.nav.desviar(lado="ESQUERDA", mm=400.0), timeout=15.0
    )
    await cenario.bus.aguardar_fila_vazia()

    assert completou is False
    assert "MOVE_DISTANCE" not in [c for c, _ in corpo.linha_do_tempo], (
        f"a roda travou no giro e ele andou reto mesmo assim: {corpo.linha_do_tempo}"
    )
    assert cenario.desvios and cenario.desvios[-1]["completou"] is False
    assert "giro" in cenario.desvios[-1].get("motivo", "")


@pytest.mark.asyncio
async def test_desvio_nao_roda_com_o_operador_no_volante(cenario):
    """O PARAR humano poe o maestro em MANUAL (behavior_core); a camera do chao
    continua vendo o obstaculo e pede outro DESVIAR - ele nao pode sair."""
    corpo = CorpoQueGira(cenario)
    await cenario.bus.publish("behavior.modo_controle", {"modo": "manual", "anterior": "autonomo"})
    await cenario.bus.aguardar_fila_vazia()

    await cenario.bus.publish(
        "navigation.comando",
        {"acao": "DESVIAR", "lado": "DIREITA", "mm": 400.0, "origem": "visao_chao"},
    )
    await cenario.bus.aguardar_fila_vazia()
    await asyncio.sleep(0.3)

    assert corpo.linha_do_tempo == [], f"o desvio mexeu as rodas no MANUAL: {corpo.linha_do_tempo}"
    assert cenario.desvios and cenario.desvios[-1]["completou"] is False
    assert "manual" in cenario.desvios[-1].get("motivo", "")


@pytest.mark.asyncio
async def test_de_volta_ao_autonomo_o_desvio_funciona(cenario):
    """A recusa e do MANUAL, nao do desvio: voltou ao AUTONOMO, ele desvia."""
    corpo = CorpoQueGira(cenario)
    for modo, anterior in (("manual", "autonomo"), ("autonomo", "manual")):
        await cenario.bus.publish("behavior.modo_controle", {"modo": modo, "anterior": anterior})
    await cenario.bus.aguardar_fila_vazia()

    completou = await asyncio.wait_for(
        cenario.nav.desviar(lado="DIREITA", mm=400.0), timeout=15.0
    )

    assert completou is True
    assert [c for c, _ in corpo.linha_do_tempo] == ["TURN_RIGHT", "MOVE_DISTANCE", "TURN_LEFT"]


@pytest.mark.asyncio
async def test_desvio_espera_o_giro_mesmo_com_o_aviso_do_corpo_atrasado(cenario):
    """O CAMINHO DO FIRMWARE DE HOJE (corrigido em 26/11, depois de ler o
    safety_manager.h): ele nao para mais por obstaculo, entao o giro PASSA a
    EXECUTING_MISSION - mas o aviso chega DEPOIS do ACK. Ate la o Pi tem o
    IDLE velho e a espera pelo estado voltava na hora (o caso de 01/11 17:31,
    "dois giros no mesmo segundo")."""
    await _telemetria(cenario, estado="IDLE", em_movimento=False)
    corpo = CorpoQueGira(cenario, estado_girando="EXECUTING_MISSION", atraso_status_s=0.05)

    await asyncio.wait_for(cenario.nav.desviar(lado="DIREITA", mm=400.0), timeout=15.0)

    avancos = [girando for comando, girando in corpo.linha_do_tempo if comando == "MOVE_DISTANCE"]
    assert avancos == [False], f"andou com o robo ainda girando: {corpo.linha_do_tempo}"
