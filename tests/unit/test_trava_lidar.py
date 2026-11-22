"""Trava do LiDAR (2026-11-01): nenhum comando de roda anda para cima de
obstaculo, venha de quem vier. Caso real que a originou: a acao falada do
Notebook mandou MOVE_FORWARD pelo roteamento transparente do Pi, sem olhar o
LiDAR, e o robo bateu.
"""
import asyncio

import pytest
from conftest import FakeTransporte

from motion_core.navigation.trava_lidar import FRENTE, GIRO, TRAS, TravaLidar, sentido_do_comando
from orion.communication.protocol import Mensagem, TipoMensagem
from orion.communication.service import ComunicacaoService, ErroComunicacao
from orion.kernel.event_bus import EventBus, Evento


class Relogio:
    def __init__(self) -> None:
        self.agora = 100.0

    def __call__(self) -> float:
        return self.agora


def _raios(fundo: float | None = 300.0, **pontos: float) -> list:
    """360 raios a `fundo` cm (uma sala a 3 m), menos os graus dados (g90=30
    -> 30 cm a frente). Fundo medido, e nao "sem eco": desde 01/11 frente cega
    e obstaculo, e uma varredura com um raio so seria frente cega."""
    raios = [fundo] * 360
    for nome, distancia in pontos.items():
        raios[int(nome[1:])] = distancia
    return raios


async def _trava_com_scan(raios, relogio=None) -> TravaLidar:
    trava = TravaLidar(EventBus(), relogio=relogio or Relogio(), bloquear=True)
    await trava._ao_receber_scan(Evento(topico="lidar.scan", dados={"raios_cm": raios}))
    return trava


def test_sentido_de_cada_comando():
    assert sentido_do_comando({"comando": "MOVE_FORWARD"}) == FRENTE
    assert sentido_do_comando({"comando": "MOVE_CONTINUOUS"}) == FRENTE
    assert sentido_do_comando({"comando": "MOVE_DISTANCE", "distancia_cm": -20}) == TRAS
    assert sentido_do_comando({"comando": "CMD_VEL", "v_m_s": 0.1, "w_rad_s": 0}) == FRENTE
    assert sentido_do_comando({"comando": "CMD_VEL", "v_m_s": -0.1, "w_rad_s": 0}) == TRAS
    assert sentido_do_comando({"comando": "CMD_VEL", "v_m_s": 0.0, "w_rad_s": 0.5}) == GIRO
    assert sentido_do_comando({"comando": "CMD_VEL", "v_m_s": 0.0, "w_rad_s": 0.0}) is None
    assert sentido_do_comando({"comando": "TURN_LEFT"}) == GIRO
    assert sentido_do_comando({"comando": "TURN_RIGHT"}) == GIRO
    assert sentido_do_comando({"comando": "STOP"}) is None


@pytest.mark.asyncio
async def test_obstaculo_a_frente_recusa_andar_para_frente():
    trava = await _trava_com_scan(_raios(g90=30.0))
    assert "obstaculo a 30 cm" in trava.motivo_recusa({"comando": "MOVE_FORWARD"})


@pytest.mark.asyncio
async def test_obstaculo_a_frente_nao_impede_re_nem_giro():
    # Obstaculo a 49 cm a frente (39 cm do eixo > 37.5 cm): bloqueia avanco (limite 50 cm),
    # mas nao impede a re nem o giro no lugar (fora do raio de giro de 37.5 cm).
    trava = await _trava_com_scan(_raios(g90=49.0))
    assert "obstaculo a 49 cm" in trava.motivo_recusa({"comando": "MOVE_FORWARD"})
    assert trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -20}) is None
    assert trava.motivo_recusa({"comando": "TURN_LEFT"}) is None
    assert trava.motivo_recusa({"comando": "STOP"}) is None


@pytest.mark.asyncio
async def test_obstaculo_atras_recusa_a_re():
    # Obstaculo a 30 cm atras (8 cm da carcaca traseira de 22 cm, dentro do limite de 50 cm):
    trava = await _trava_com_scan(_raios(g270=30.0))
    assert trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -20}) is not None
    assert trava.motivo_recusa({"comando": "MOVE_FORWARD"}) is None


@pytest.mark.asyncio
async def test_parede_ao_lado_fora_do_corredor_nao_trava():
    # 30 cm na lateral pura (0 = esquerda): fora da meia largura de 25 cm a
    # frente - corredor estreito nao pode imobilizar o robo.
    trava = await _trava_com_scan(_raios(g0=30.0, g180=30.0))
    assert trava.motivo_recusa({"comando": "MOVE_FORWARD"}) is None


@pytest.mark.asyncio
async def test_obstaculo_longe_deixa_andar():
    trava = await _trava_com_scan(_raios(g90=120.0))
    assert trava.motivo_recusa({"comando": "MOVE_FORWARD"}) is None


def test_sem_lidar_nao_anda_as_cegas():
    trava = TravaLidar(EventBus(), bloquear=True)
    assert "sem leitura" in trava.motivo_recusa({"comando": "MOVE_FORWARD"})
    assert trava.motivo_recusa({"comando": "STOP"}) is None


@pytest.mark.asyncio
async def test_leitura_velha_nao_anda_as_cegas():
    relogio = Relogio()
    trava = await _trava_com_scan(_raios(g90=120.0), relogio)
    relogio.agora += 5.0
    assert "velha" in trava.motivo_recusa({"comando": "MOVE_FORWARD"})


@pytest.mark.asyncio
async def test_obstaculo_que_aparece_no_meio_do_movimento_manda_stop():
    trava = await _trava_com_scan(_raios(g90=150.0))
    paradas = []

    async def parar():
        paradas.append(True)

    trava.ligar_parada(parar)
    assert trava.motivo_recusa({"comando": "CMD_VEL", "v_m_s": 0.1, "w_rad_s": 0}) is None
    await trava._ao_receber_scan(Evento(topico="lidar.scan", dados={"raios_cm": _raios(g90=25.0)}))
    assert paradas == [True]


@pytest.mark.asyncio
async def test_porteiro_recusa_no_send_local():
    bus = EventBus()
    servico = ComunicacaoService("motion_core", bus)
    servico.adicionar_link("hardware_core", FakeTransporte())
    servico.definir_porteiro("hardware_core", lambda payload: "obstaculo")
    with pytest.raises(ErroComunicacao, match="recusado"):
        await servico.send("hardware_core", {"comando": "MOVE_FORWARD"})
    await servico.encerrar()


@pytest.mark.asyncio
async def test_porteiro_barra_o_comando_repassado_do_notebook_e_devolve_nack():
    """O caso de 01/11: MOVE_FORWARD do Notebook atravessava o Pi sem olhar."""
    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    servico = ComunicacaoService("motion_core", bus)
    link_notebook = FakeTransporte()
    link_esp32 = FakeTransporte()
    servico.adicionar_link("mission_core", link_notebook)
    servico.adicionar_link("hardware_core", link_esp32)
    servico.definir_porteiro("hardware_core", lambda payload: "obstaculo a 30 cm")

    pedido = Mensagem.nova(
        TipoMensagem.COMMAND, "mission_core", "hardware_core", {"comando": "MOVE_FORWARD"}
    )
    await link_notebook.injetar(pedido.to_bytes())
    await asyncio.sleep(0.05)

    assert link_esp32.enviados == []  # nao chegou nas rodas
    nack = Mensagem.from_bytes(link_notebook.enviados[0])
    assert nack.tipo is TipoMensagem.NACK
    assert nack.payload["motivo"] == "obstaculo a 30 cm"

    await servico.encerrar()
    bus.parar()
    await tarefa


@pytest.mark.asyncio
async def test_com_bloquear_false_so_informa_e_nao_bloqueia():
    """O modo "so informa" (01/11 de manha) continua existindo, mas so com
    `bloquear=False` explicito - o padrao passou a bloquear (EDR-0037).
    Desde 15/11 ele so informa FORA da folga de frente (15 cm da ponta, ver
    os testes da FOLGA DE FRENTE abaixo): aqui o obstaculo fica alem dela."""
    trava = TravaLidar(EventBus(), relogio=Relogio(), bloquear=False)
    await trava._ao_receber_scan(Evento(topico="lidar.scan", dados={"raios_cm": _raios(g90=40.0)}))
    paradas = []

    async def parar():
        paradas.append(True)

    trava.ligar_parada(parar)
    assert trava.motivo_recusa({"comando": "MOVE_FORWARD"}) is None
    await trava._ao_receber_scan(Evento(topico="lidar.scan", dados={"raios_cm": _raios(g90=30.0)}))
    assert paradas == []


# ---------------------------------------------------------------------------
# EDR-0037 (01/11 tarde): freio de avanco continuo. Com a trava em "so avisa"
# o robo bateu na comoda e na parede. Agora ela bloqueia por padrao, para no
# meio do movimento, tem watchdog e piso de 15 cm no manual.
# ---------------------------------------------------------------------------


class _Paradas:
    def __init__(self) -> None:
        self.vezes = 0

    async def __call__(self) -> None:
        self.vezes += 1


async def _scan(trava, raios) -> None:
    await trava._ao_receber_scan(Evento(topico="lidar.scan", dados={"raios_cm": raios}))


def _trava_padrao(relogio):
    trava = TravaLidar(EventBus(), relogio=relogio)
    paradas = _Paradas()
    trava.ligar_parada(paradas)
    return trava, paradas


@pytest.mark.asyncio
async def test_padrao_bloqueia_a_50_cm():
    """yaml sem a chave tem de ficar no lado seguro."""
    relogio = Relogio()
    trava, _ = _trava_padrao(relogio)
    await _scan(trava, _raios(g90=45.0))
    assert "limite 50 cm" in trava.motivo_recusa({"comando": "MOVE_FORWARD"})


@pytest.mark.asyncio
async def test_obstaculo_a_20_cm_durante_avanco_continuo_manda_stop():
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, _raios(g90=200.0))
    assert trava.motivo_recusa({"comando": "MOVE_CONTINUOUS"}) is None
    await _scan(trava, _raios(g90=20.0))
    assert paradas.vezes == 1


@pytest.mark.asyncio
async def test_obstaculo_fora_do_raio_de_giro_nao_para():
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, _raios(g90=200.0))
    assert trava.motivo_recusa({"comando": "TURN_LEFT", "graus": 90}) is None
    await _scan(trava, _raios(g90=50.0))  # 50 cm do LiDAR = 40 cm do eixo > 37.5 cm
    assert paradas.vezes == 0


@pytest.mark.asyncio
async def test_obstaculo_no_raio_de_giro_durante_giro_manda_stop():
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, _raios(g90=200.0))
    assert trava.motivo_recusa({"comando": "TURN_LEFT", "graus": 90}) is None
    await _scan(trava, _raios(g0=25.0))  # parede a 25 cm na lateral (26.9 cm do eixo < 37.5 cm)
    assert paradas.vezes == 1


@pytest.mark.asyncio
async def test_giro_depois_de_um_avanco_nao_e_parado():
    """O avanco em curso e encerrado pelo giro seguinte.
    Com o avanco em curso, um obstaculo a 50 cm a frente nao para o giro
    porque 50 cm do LiDAR = 40 cm do eixo > 37.5 cm."""
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, _raios(g90=200.0))
    trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": 30})
    trava.motivo_recusa({"comando": "TURN_RIGHT", "graus": 60})
    await _scan(trava, _raios(g90=50.0))
    assert paradas.vezes == 0


@pytest.mark.asyncio
async def test_corpo_parado_encerra_o_avanco_depois_de_um_tempo():
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, _raios(g90=200.0))
    trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": 30})
    telemetria = Evento(
        topico="comm.mensagem.telemetry", dados={"payload": {"em_movimento": False}}
    )
    await trava._ao_receber_telemetria(telemetria)  # logo apos o envio: ainda vale
    assert trava._sentido_em_curso == FRENTE
    relogio.agora += 2.0
    await trava._ao_receber_telemetria(telemetria)
    assert trava._sentido_em_curso is None
    await _scan(trava, _raios(g90=20.0))
    assert paradas.vezes == 0


@pytest.mark.asyncio
async def test_watchdog_para_quem_anda_sem_varredura():
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, _raios(g90=200.0))
    trava.motivo_recusa({"comando": "MOVE_CONTINUOUS"})
    relogio.agora += 0.5
    await trava.checar_watchdog()
    assert paradas.vezes == 0
    relogio.agora += 0.2  # 0,7 s sem varredura
    await trava.checar_watchdog()
    assert paradas.vezes == 1


@pytest.mark.asyncio
async def test_watchdog_parado_nao_faz_nada():
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, _raios(g90=200.0))
    relogio.agora += 10.0
    await trava.checar_watchdog()
    assert paradas.vezes == 0


@pytest.mark.asyncio
async def test_manual_obedece_ate_o_piso_de_25_cm_nos_dois_sentidos():
    relogio = Relogio()
    trava, _ = _trava_padrao(relogio)
    await trava._ao_mudar_modo(Evento(topico="behavior.modo_controle", dados={"modo": "manual"}))
    await _scan(trava, _raios(g90=30.0, g270=30.0))
    assert trava.motivo_recusa({"comando": "MOVE_FORWARD"}) is None
    assert trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -10}) is None
    # 20 cm a frente (fora da carcaca de 8 cm, dentro do piso 25 cm): recusa
    # 24 cm atras (fora da carcaca de 22 cm, dentro do piso 25 cm): recusa
    await _scan(trava, _raios(g90=20.0, g270=24.0))
    assert "limite 25 cm" in trava.motivo_recusa({"comando": "MOVE_FORWARD"})
    assert "limite 25 cm" in trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -10})


@pytest.mark.asyncio
async def test_re_tambem_freia_a_50_cm_no_autonomo():
    relogio = Relogio()
    trava, _ = _trava_padrao(relogio)
    await _scan(trava, _raios(g270=40.0))
    assert "para tras" in trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -20})


@pytest.mark.asyncio
async def test_frente_cega_e_obstaculo_para_avancar_mas_nao_para_re_nem_giro():
    """Medido em 01/11: parede a 30 cm de frente some em 3 de 4 varreduras."""
    raios = [200.0] * 360
    for angulo in range(65, 116):
        raios[angulo] = None  # frente cega
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, raios)
    assert "frente cega" in trava.motivo_recusa({"comando": "MOVE_FORWARD"})
    assert trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -10}) is None
    assert trava.motivo_recusa({"comando": "TURN_LEFT", "graus": 30}) is None


@pytest.mark.asyncio
async def test_frente_fica_cega_no_meio_do_avanco_para():
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, [200.0] * 360)
    assert trava.motivo_recusa({"comando": "MOVE_CONTINUOUS"}) is None
    cega = [200.0] * 360
    for angulo in range(65, 116):
        cega[angulo] = None
    # Com cegas_para_parar=2 (padrao seguro), 1 varredura solta nao para...
    await _scan(trava, cega)
    assert paradas.vezes == 0
    # ...mas 2 consecutivas mandam STOP:
    await _scan(trava, cega)
    assert paradas.vezes == 1


# --- 08/11: o proprio corpo nao e obstaculo; frente cega solta nao para ---


@pytest.mark.asyncio
async def test_ponto_dentro_da_carcaca_nao_trava():
    """Medido em 08/11: 75 paradas por 'obstaculo a 1 cm para frente' - um
    ponto a 20 cm quase de lado (88 graus do eixo) tem 0,7 cm de avanco. Com o
    LiDAR 8 cm atras da ponta, ele esta dentro/ao lado da carcaca."""
    raios = _raios(g2=20.0)  # 88 graus do eixo da frente (90)
    trava = TravaLidar(EventBus(), relogio=Relogio(), corpo_frente_cm=8.0)
    await _scan(trava, raios)
    assert trava.motivo_recusa({"comando": "MOVE_FORWARD"}) is None


@pytest.mark.asyncio
async def test_obstaculo_logo_alem_da_ponta_ainda_trava():
    trava = TravaLidar(EventBus(), relogio=Relogio(), corpo_frente_cm=8.0)
    await _scan(trava, _raios(g90=10.0))
    assert "obstaculo a 10 cm" in trava.motivo_recusa({"comando": "MOVE_FORWARD"})


@pytest.mark.asyncio
async def test_sem_corpo_configurado_mantem_o_comportamento_antigo():
    trava = TravaLidar(EventBus(), relogio=Relogio(), corpo_frente_cm=0.0, corpo_tras_cm=0.0)
    await _scan(trava, _raios(g2=20.0))
    assert trava.motivo_recusa({"comando": "MOVE_FORWARD"}) is not None


def _cega():
    cega = [200.0] * 360
    for angulo in range(65, 116):
        cega[angulo] = None
    return cega


@pytest.mark.asyncio
async def test_uma_varredura_cega_solta_no_avanco_nao_para():
    relogio = Relogio()
    trava = TravaLidar(EventBus(), relogio=relogio, cegas_para_parar=2)
    paradas = _Paradas()
    trava.ligar_parada(paradas)
    await _scan(trava, [200.0] * 360)
    assert trava.motivo_recusa({"comando": "MOVE_CONTINUOUS"}) is None
    await _scan(trava, _cega())
    await _scan(trava, [200.0] * 360)
    await _scan(trava, _cega())
    assert paradas.vezes == 0


@pytest.mark.asyncio
async def test_duas_varreduras_cegas_seguidas_param():
    relogio = Relogio()
    trava = TravaLidar(EventBus(), relogio=relogio, cegas_para_parar=2)
    paradas = _Paradas()
    trava.ligar_parada(paradas)
    await _scan(trava, [200.0] * 360)
    assert trava.motivo_recusa({"comando": "MOVE_CONTINUOUS"}) is None
    await _scan(trava, _cega())
    await _scan(trava, _cega())
    assert paradas.vezes == 1


@pytest.mark.asyncio
async def test_obstaculo_perto_para_na_hora_mesmo_contando_cegas():
    relogio = Relogio()
    trava = TravaLidar(EventBus(), relogio=relogio, cegas_para_parar=2)
    paradas = _Paradas()
    trava.ligar_parada(paradas)
    await _scan(trava, [200.0] * 360)
    assert trava.motivo_recusa({"comando": "MOVE_CONTINUOUS"}) is None
    await _scan(trava, _raios(g90=20.0))
    assert paradas.vezes == 1


@pytest.mark.asyncio
async def test_sair_andando_com_frente_cega_continua_recusado():
    trava = TravaLidar(EventBus(), relogio=Relogio(), cegas_para_parar=2)
    await _scan(trava, _cega())
    assert "frente cega" in trava.motivo_recusa({"comando": "MOVE_FORWARD"})


# ---------- Bloco 2 (Auditoria 10/11): Raio de Seguranca, Re Manual e Giro ----------


@pytest.mark.asyncio
async def test_re_manual_com_corpo_real_trava_obstaculo_atras():
    """Conserto de C1-04 / C2-10:
    Com o corpo real (traseira a 22 cm do LiDAR), o piso antigo de 15 cm nunca
    travava a re manual (24 cm > 22 cm, mas 24 cm > 15 cm). Com o piso manual
    em 25 cm (raio de seguranca), obstaculo a 24 cm (2 cm atras do para-choque)
    volta a travar. Ponto a 20 cm (dentro da carcaca) e ignorado.
    """
    relogio = Relogio()
    trava = TravaLidar(
        EventBus(),
        relogio=relogio,
        piso_manual_cm=25.0,
        corpo_frente_cm=8.0,
        corpo_tras_cm=22.0,
        distancia_cm=50.0,
    )
    await trava._ao_mudar_modo(Evento(topico="behavior.modo_controle", dados={"modo": "manual"}))

    # Obstaculo a 24 cm atras (2 cm da carcaca): trava no manual!
    await _scan(trava, _raios(g270=24.0))
    motivo = trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -10})
    assert motivo is not None
    assert "obstaculo a 24 cm para tras" in motivo
    assert "limite 25 cm" in motivo

    # Ponto a 20 cm atras (dentro da carcaca): eco do proprio corpo, passa
    await _scan(trava, _raios(g270=20.0))
    assert trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -10}) is None

    # Obstaculo a 30 cm atras:
    # No manual passa (30 >= 25 cm)
    await _scan(trava, _raios(g270=30.0))
    assert trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -10}) is None
    # No autonomo trava (30 < 50 cm)
    await trava._ao_mudar_modo(Evento(topico="behavior.modo_controle", dados={"modo": "autonomo"}))
    motivo_auto = trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -10})
    assert motivo_auto is not None
    assert "limite 50 cm" in motivo_auto


@pytest.mark.asyncio
async def test_giro_recusado_se_houver_obstaculo_no_raio_de_giro():
    """Giro no lugar confere 37.5 cm em volta do eixo dianteiro.
    LiDAR fica 10 cm atras do eixo. Obstaculo a 25 cm na lateral (g0=25.0)
    tem x_eixo=-10 cm, y_eixo=25 cm -> dist_eixo=26.9 cm (< 37.5 cm):
    TURN_LEFT, TURN_RIGHT e CMD_VEL(w!=0) sao recusados.
    Obstaculo a 50 cm (dist_eixo=51.0 cm > 37.5 cm) e permitido.
    """
    # Parede a 25 cm na lateral (esquerda)
    trava = await _trava_com_scan(_raios(g0=25.0))
    for cmd in (
        {"comando": "TURN_LEFT"},
        {"comando": "TURN_RIGHT"},
        {"comando": "CMD_VEL", "v_m_s": 0.0, "w_rad_s": 0.5},
    ):
        motivo = trava.motivo_recusa(cmd)
        assert motivo is not None, f"esperava recusa para {cmd}"
        assert "obstaculo no raio de giro" in motivo

    # Parede a 50 cm na lateral: livre para girar
    trava_longe = await _trava_com_scan(_raios(g0=50.0))
    assert trava_longe.motivo_recusa({"comando": "TURN_LEFT"}) is None
    assert trava_longe.motivo_recusa({"comando": "TURN_RIGHT"}) is None
    assert trava_longe.motivo_recusa({"comando": "CMD_VEL", "v_m_s": 0.0, "w_rad_s": 0.5}) is None


@pytest.mark.asyncio
async def test_ponto_dentro_da_carcaca_nao_bloqueia_giro():
    """Eco da carcaca a 15 cm na lateral (dentro de meia_largura 19.5 cm)
    nao impede o giro."""
    raios = _raios(g0=15.0)
    trava = TravaLidar(
        EventBus(),
        corpo_frente_cm=8.0,
        corpo_tras_cm=22.0,
        meia_largura_corpo_cm=19.5,
        eixo_dist_cm=10.0,
        raio_giro_cm=37.5,
    )
    await _scan(trava, raios)
    assert trava.motivo_recusa({"comando": "TURN_LEFT"}) is None



# ---- comandos que mexem as rodas por fora da lista (auditoria 12/11) ----


def test_calibrar_bussola_girando_e_giro_para_a_trava():
    """CALIBRATE_COMPASS com `girar: true` gira o robo no lugar - e a IA, um
    instinto e a voz podem pedi-lo. Passava pela trava sem checar o raio de
    giro. Sem `girar`, so coleta parado: nao e movimento."""
    assert sentido_do_comando({"comando": "CALIBRATE_COMPASS", "girar": True}) == GIRO
    assert sentido_do_comando({"comando": "CALIBRATE_COMPASS"}) is None


def test_teste_de_roda_e_movimento_para_a_trava():
    """TEST_WHEEL (bancada) gira roda por ate 1,2 s: no chao, anda. Com as
    duas rodas e frente ou re; com uma so, o robo pivota."""
    assert sentido_do_comando({"comando": "TEST_WHEEL", "lado": "ambos", "sentido": 1}) == FRENTE
    assert sentido_do_comando({"comando": "TEST_WHEEL", "lado": "ambos", "sentido": -1}) == TRAS
    assert sentido_do_comando({"comando": "TEST_WHEEL", "lado": "esquerdo"}) == GIRO


@pytest.mark.asyncio
async def test_calibrar_bussola_com_parede_no_raio_de_giro_e_recusado():
    trava = await _trava_com_scan(_raios(g180=25.0))  # 27 cm do eixo < 37,5
    motivo = trava.motivo_recusa({"comando": "CALIBRATE_COMPASS", "girar": True})
    assert motivo is not None and "raio de giro" in motivo


@pytest.mark.asyncio
async def test_traseira_cega_e_obstaculo_para_a_re():
    """C1-08 (auditoria 12/11): atras, "sem eco" liberava a re. A parede perto
    e de frente some do sensor (medido 01/11) - atras tambem."""
    raios = [200.0] * 360
    for angulo in range(245, 296):
        raios[angulo] = None  # traseira cega
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, raios)
    assert "traseira cega" in trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -10})
    assert trava.motivo_recusa({"comando": "MOVE_FORWARD"}) is None


@pytest.mark.asyncio
async def test_traseira_fica_cega_no_meio_da_re_para_com_duas_varreduras():
    relogio = Relogio()
    trava, paradas = _trava_padrao(relogio)
    await _scan(trava, [200.0] * 360)
    assert trava.motivo_recusa({"comando": "CMD_VEL", "v_m_s": -0.1, "w_rad_s": 0.0}) is None
    cega = [200.0] * 360
    for angulo in range(245, 296):
        cega[angulo] = None
    await _scan(trava, cega)
    assert paradas.vezes == 0  # uma solta nao para
    await _scan(trava, cega)
    assert paradas.vezes == 1



# --- FOLGA DE FRENTE (2026-11-15): a batida de 14/11 18:15 ------------------
# O LiDAR fica 8 cm atras da ponta (corpo_frente_cm=8). "obstaculo a 8 cm"
# do log = 0 cm da ponta. Tudo aqui com bloquear=False, como em producao.

async def _trava_sem_bloquear(raios, relogio=None) -> TravaLidar:
    trava = TravaLidar(EventBus(), relogio=relogio or Relogio(), bloquear=False)
    await trava._ao_receber_scan(Evento(topico="lidar.scan", dados={"raios_cm": raios}))
    return trava


@pytest.mark.asyncio
async def test_parede_colada_nao_recusa_mais_o_avanco():
    """Dono, 22/11: "tira tudo que for trava referente a andar". De 15/11 a
    22/11 a folga RECUSAVA este passo (a batida de 14/11); agora ele sai, e
    quem reage é a parada em movimento a FOLGA_FRENTE_CM da ponta."""
    trava = await _trava_sem_bloquear(_raios(g90=8.4))
    payload = {"comando": "MOVE_DISTANCE", "distancia_cm": 50, "velocidade_percent": 50}
    assert trava.motivo_recusa(payload) is None
    assert payload["distancia_cm"] == 50


@pytest.mark.asyncio
async def test_passo_longo_nao_e_mais_encurtado():
    """22/11: medir e manobrar, não encurtar o passo antes de sair."""
    trava = await _trava_sem_bloquear(_raios(g90=8.0 + 40.0))  # 40 cm da ponta
    payload = {"comando": "MOVE_DISTANCE", "distancia_cm": 50}
    assert trava.motivo_recusa(payload) is None
    assert payload["distancia_cm"] == 50


@pytest.mark.asyncio
async def test_passo_curto_que_cabe_nao_muda():
    trava = await _trava_sem_bloquear(_raios(g90=8.0 + 40.0))
    payload = {"comando": "MOVE_DISTANCE", "distancia_cm": 10}
    assert trava.motivo_recusa(payload) is None
    assert payload["distancia_cm"] == 10


@pytest.mark.asyncio
async def test_avanco_continuo_perto_da_parede_comeca():
    """22/11: nenhum avanço é recusado antes de sair."""
    trava = await _trava_sem_bloquear(_raios(g90=8.0 + 10.0))
    assert trava.motivo_recusa({"comando": "CMD_VEL", "v_m_s": 0.1, "w_rad_s": 0.0}) is None
    assert trava.motivo_recusa({"comando": "MOVE_FORWARD"}) is None


@pytest.mark.asyncio
async def test_giro_e_re_continuam_livres_colado_na_parede():
    """O que deixava o robo preso no vao de 1 m era recusar GIRO."""
    trava = await _trava_sem_bloquear(_raios(g90=8.0))
    assert trava.motivo_recusa({"comando": "TURN_LEFT", "graus": 90}) is None
    assert trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": -20}) is None


@pytest.mark.asyncio
async def test_avanco_em_curso_para_ao_chegar_na_folga():
    paradas = []

    async def parar():
        paradas.append(1)

    trava = await _trava_sem_bloquear(_raios(g90=200.0))
    trava.ligar_parada(parar)
    assert trava.motivo_recusa({"comando": "CMD_VEL", "v_m_s": 0.1, "w_rad_s": 0.0}) is None
    await trava._ao_receber_scan(Evento(topico="lidar.scan", dados={"raios_cm": _raios(g90=60.0)}))
    assert paradas == []
    # 22/11: a folga é 15 cm da PONTA do corpo (5 + os 10 de afastamento que o
    # dono pediu às 18:46, depois de ele encostar na parede com 5)
    ainda_longe = _raios(g90=8.0 + 20.0)
    await trava._ao_receber_scan(Evento(topico="lidar.scan", dados={"raios_cm": ainda_longe}))
    assert paradas == [], "20 cm da ponta: ainda não é a folga de 15 cm"
    perto = _raios(g90=8.0 + 14.0)
    await trava._ao_receber_scan(Evento(topico="lidar.scan", dados={"raios_cm": perto}))
    assert paradas == [1]
    assert trava.sentido_em_curso is None


# --- FRENTE CEGA ANDANDO, SEM BLOQUEAR (2026-11-22, a batida das 18:28) ----
# Log do Pi: "LiDAR avisa (sem bloquear) em MOVE_DISTANCE: frente cega (73% dos
# raios sem eco) - pode ser parede perto", e o robo seguiu ate bater. A parada
# de 5 cm da ponta so conta raios COM eco: parede colada some do STL-50B2
# (< 7 cm, ou de frente - medido em 01/11), a folga vira "nao sei" e nunca
# dispara. Sem eco a frente, andando, e perto: o avanco para e a manobra assume.

@pytest.mark.asyncio
async def test_frente_cega_andando_para_mesmo_sem_bloquear():
    trava = await _trava_sem_bloquear(_raios(g90=200.0))
    paradas = _Paradas()
    trava.ligar_parada(paradas)
    assert trava.motivo_recusa({"comando": "MOVE_DISTANCE", "distancia_cm": 30}) is None
    await _scan(trava, _cega())
    await _scan(trava, _cega())
    assert paradas.vezes == 1
    assert trava.sentido_em_curso is None


@pytest.mark.asyncio
async def test_uma_cega_solta_andando_sem_bloquear_nao_para():
    trava = await _trava_sem_bloquear(_raios(g90=200.0))
    paradas = _Paradas()
    trava.ligar_parada(paradas)
    assert trava.motivo_recusa({"comando": "CMD_VEL", "v_m_s": 0.1, "w_rad_s": 0.0}) is None
    await _scan(trava, _cega())
    await _scan(trava, _raios(g90=200.0))
    await _scan(trava, _cega())
    assert paradas.vezes == 0


@pytest.mark.asyncio
async def test_frente_cega_nao_para_o_giro_sem_bloquear():
    """Giro continua livre: e ele que tira o robo da parede."""
    trava = await _trava_sem_bloquear(_raios(g90=200.0))
    paradas = _Paradas()
    trava.ligar_parada(paradas)
    assert trava.motivo_recusa({"comando": "TURN_LEFT", "graus": 90}) is None
    await _scan(trava, _cega())
    await _scan(trava, _cega())
    assert paradas.vezes == 0
