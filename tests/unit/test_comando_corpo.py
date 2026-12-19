"""Entrega de comandos ao corpo (Notebook).

DECISAO DO DONO (13/12/2026): andar pedido pela IA passa pela navegacao do Pi, onde a
trava de 25 cm vale. Comandos sem movimento continuam indo direto ao corpo.
"""
import pytest

from orion.mission.comando_corpo import enviar_ao_corpo


class CommFalso:
    def __init__(self) -> None:
        self.enviados = []

    async def send(self, destino, payload, *args, **kwargs):
        self.enviados.append((destino, payload))


class ConferirFalso:
    def __init__(self) -> None:
        self.chamadas = []

    def e_movimento(self, comando):
        return comando.startswith(("MOVE", "TURN"))

    async def conferir(self, comando, parametros, enviar):
        self.chamadas.append(comando)
        await enviar()


@pytest.mark.asyncio
async def test_andar_pela_ia_passa_pela_navegacao_do_pi():
    # ANTES DA CORRECAO: MOVE_DISTANCE ia direto ao corpo (hardware_core), sem passar
    # pela trava de 25 cm do Pi. O caso: 17:39 de 13/12, a IA mandou andar 15 cm
    # com a frente a 23 cm, e o robo andou.
    comm = CommFalso()
    navegacao = []

    async def comandar_navegacao(dados):
        navegacao.append(dados)

    await enviar_ao_corpo(
        comm,
        "MOVE_DISTANCE",
        {"distancia_cm": 15.0, "velocidade_percent": 50.0},
        ConferirFalso(),
        comandar_navegacao=comandar_navegacao,
    )

    assert not any(
        destino == "hardware_core" and payload.get("comando") == "MOVE_DISTANCE"
        for destino, payload in comm.enviados
    )
    assert len(navegacao) == 1
    assert navegacao[0]["acao"] == "SEGMENTO"
    assert navegacao[0]["distancia_cm"] == 15.0


@pytest.mark.asyncio
async def test_comando_sem_movimento_continua_indo_direto_ao_corpo():
    # Guarda: comando que nao anda (ex.: ventilador) segue direto ao corpo.
    comm = CommFalso()

    await enviar_ao_corpo(comm, "FAN_ON", {}, ConferirFalso(), comandar_navegacao=None)

    assert comm.enviados == [("hardware_core", {"comando": "FAN_ON"})]
