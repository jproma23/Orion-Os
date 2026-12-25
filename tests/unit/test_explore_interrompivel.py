"""O trecho do explore e interrompivel (revisao de 2026-07-30) e desvia
sozinho pelo LiDAR (2026-11-01, EDR-0037)."""

import math
import time

import pytest

from motion_core.navigation import navigation_core as nav


def _raios(frente_cm: float, resto_cm: float = 300.0) -> list:
    """Parede reta a `frente_cm` a frente (raio = d / cos), resto a `resto_cm`."""
    raios = [resto_cm] * 360
    for delta in range(-60, 61):
        raios[90 + delta] = min(resto_cm, frente_cm / math.cos(math.radians(delta)))
    return raios


class NavFalsa:
    """So o que o `executar_explore` usa - sem bus, sem hardware."""

    def __init__(self, raios) -> None:
        self._comando_pendente = None
        self._modo = None
        self._raios_lidar = raios
        self._raios_recebido_em = time.monotonic()
        self._limite_desvio_cm = 50.0
        self._meia_largura_desvio_cm = 25.0
        self._recuperacao_tentativas_max = 3
        self._recuperacao_recuo_max_cm = 20.0
        self._recuperacao_recuo_min_cm = 10.0
        self._recuperacao_piso_tras_cm = 35.0
        self._patrulha_observar_a_cada = 10
        self._patrulha_observar_permanencia_s = 0.0
        self._patrulha_observar_pan_graus = 45.0
        self._patrulha_observar_tilt_graus = 15.0
        self._estado_patrulha = nav.EstadoPatrulha.ENCERRADA
        self.olhares: list[tuple[float, float]] = []
        self.avancos: list[float] = []
        self.recuos: list[float] = []
        #: O recuo abre a frente (saiu do vao) ou o cenario continua igual.
        self.recuo_abre_frente = True
        self.giros: list[tuple[float, str]] = []
        self.obstaculos: list[str] = []
        self.parar_no_avanco = None
        #: (o que aconteceu, valor) na ordem: "olhar" pan, "girar" graus.
        self.ordem: list[tuple[str, float]] = []
        self._event_bus = _BusFalso()

    async def _olhar_para(self, graus, tilt=0.0):
        self.ordem.append(("olhar", graus))
        self.olhares.append((graus, tilt))

    async def _mudar_modo(self, modo):
        self._modo = modo

    async def _publicar_obstaculo(self, contexto, motivo="obstaculo_frontal", distancia_cm=None):
        self.obstaculos.append(motivo)

    async def _avancar_explore(self, distancia_cm):
        self.avancos.append(distancia_cm)
        if self.parar_no_avanco == len(self.avancos):
            self._comando_pendente = {"acao": "MANUAL", "comando": "STOP"}
        return True

    async def _recuar_explore(self, distancia_cm):
        self.recuos.append(distancia_cm)
        self.ordem.append(("recuar", distancia_cm))
        if self.recuo_abre_frente:
            self._raios_lidar = _raios(300.0)
            self._raios_recebido_em = time.monotonic()
        return True

    async def girar(self, graus, sentido):
        self.giros.append((graus, sentido))
        self.ordem.append(("girar", graus if sentido == "DIREITA" else -graus))
        # depois do giro, a frente fica aberta
        self._raios_lidar = _raios(300.0)
        self._raios_recebido_em = time.monotonic()

    async def _aguardar_ocioso(self):
        pass

    async def _aguardar_movimento_terminar(self):
        pass

    executar_explore = nav.NavigationCore.executar_explore
    _girar_explore = nav.NavigationCore._girar_explore
    _recuperar_explore = nav.NavigationCore._recuperar_explore
    _olhar_lados_recuperacao = nav.NavigationCore._olhar_lados_recuperacao
    _mudar_estado_patrulha = nav.NavigationCore._mudar_estado_patrulha
    _observar_patrulha = nav.NavigationCore._observar_patrulha


class _BusFalso:
    def __init__(self) -> None:
        self.publicados: list[tuple[str, dict]] = []

    async def publish(self, topico, dados, **kwargs):
        self.publicados.append((topico, dados))


@pytest.fixture(autouse=True)
def _sem_espera(monkeypatch):
    monkeypatch.setattr(nav, "ESPERA_VARREDURA_APOS_GIRO_S", 0.0)
    monkeypatch.setattr(nav, "PERMANENCIA_OLHAR_LADO_S", 0.0)
    monkeypatch.setattr(nav, "ESPERA_VARREDURA_SUSPENDER_S", 0.0)


@pytest.mark.asyncio
async def test_explore_encerra_o_trecho_quando_chega_comando():
    """O PARAR nao pode esperar o trecho inteiro: anda no maximo UM passo a mais."""
    robo = NavFalsa(_raios(300.0))
    robo.parar_no_avanco = 1
    await robo.executar_explore()
    assert len(robo.avancos) == 1


@pytest.mark.asyncio
async def test_explore_com_a_comoda_a_25_cm_gira_e_nao_avanca_para_ela():
    """O caso de 01/11 16:20: com 25,7 cm livres ele mandou 30 cm e bateu."""
    robo = NavFalsa(_raios(25.7))
    robo.parar_no_avanco = 1
    await robo.executar_explore()
    assert robo.giros, "frente curta tem de virar giro"
    assert robo.avancos == [30.0], "so avanca depois do giro, com a frente aberta"


@pytest.mark.asyncio
async def test_explore_nunca_manda_mais_do_que_cabe():
    robo = NavFalsa(_raios(70.0))
    robo.parar_no_avanco = 1
    await robo.executar_explore()
    assert robo.avancos == [20.0]


@pytest.mark.asyncio
async def test_explore_cercado_avisa_a_ia_e_nao_mexe():
    robo = NavFalsa(_raios(30.0, resto_cm=30.0))
    await robo.executar_explore()
    assert robo.avancos == [] and robo.giros == [] and robo.recuos == []
    assert robo.obstaculos == ["obstaculo_frontal"]


@pytest.mark.asyncio
async def test_explore_sem_varredura_recente_nao_anda_as_cegas():
    robo = NavFalsa(_raios(300.0))
    robo._raios_recebido_em = time.monotonic() - 10.0
    await robo.executar_explore()
    assert robo.avancos == []
    assert robo.obstaculos == ["frente_desconhecida"]


@pytest.mark.asyncio
async def test_espera_o_movimento_comecar_antes_de_esperar_ocioso(monkeypatch):
    """O caso de 01/11 17:31: logo apos o envio o corpo ainda esta IDLE, e a
    espera antiga voltava na hora - dois giros sairam no mesmo segundo."""
    import asyncio

    monkeypatch.setattr(nav, "INTERVALO_CHECAGEM_OCIOSO_S", 0.01)
    estados = iter(["IDLE", "IDLE", "EXECUTING_MISSION", "EXECUTING_MISSION", "IDLE"])

    class Corpo:
        _estado_hardware = "IDLE"
        # corpo que nao manda `em_movimento`: vale a espera pelo estado (26/11)
        _em_movimento = None
        esperou_ocioso_com = None

        async def _aguardar_ocioso(self):
            self.esperou_ocioso_com = self._estado_hardware

        _aguardar_movimento_terminar = nav.NavigationCore._aguardar_movimento_terminar

    corpo = Corpo()

    async def mudar():
        for estado in estados:
            corpo._estado_hardware = estado
            await asyncio.sleep(0.02)

    tarefa = asyncio.create_task(mudar())
    await corpo._aguardar_movimento_terminar()
    tarefa.cancel()
    assert corpo.esperou_ocioso_com == "EXECUTING_MISSION", (
        "so pode esperar o fim depois de ver o movimento comecar"
    )


@pytest.mark.asyncio
async def test_explore_segue_andando_e_desviando_alem_de_6_passos():
    robo = NavFalsa(_raios(300.0))
    robo.parar_no_avanco = 10
    await robo.executar_explore()
    assert len(robo.avancos) == 10, "o trecho antigo parava no 6o passo"


@pytest.mark.asyncio
async def test_a_cabeca_olha_para_o_lado_do_giro_antes_de_girar_e_volta():
    """08/11 (dono: auto alinhamento): a camera olha para onde ele vai."""
    nav_falsa = NavFalsa(_raios(25.0))  # parede a 25 cm: tem que girar
    nav_falsa._comando_pendente = None
    await nav_falsa.executar_explore()
    giro = next(i for i, (o, _) in enumerate(nav_falsa.ordem) if o == "girar")
    lado = nav_falsa.ordem[giro][1]
    assert nav_falsa.ordem[giro - 1] == ("olhar", lado)
    assert nav_falsa.ordem[giro + 1] == ("olhar", 0.0)


@pytest.mark.asyncio
async def test_fim_do_trecho_pede_a_ia_na_hora():
    nav_falsa = NavFalsa(_raios(300.0))
    await nav_falsa.executar_explore()
    assert ("behavior.reconsiderar", {"origem": "explore", "motivo": "trecho concluido"}) in nav_falsa._event_bus.publicados


def _vao_com_re_livre() -> list:
    """Sala apertada: frente a 30, lados a 40, parede de tras a 55 cm.

    Nenhuma direcao tem os 60 cm que o passo pede, entao o desvio normal
    diz BLOQUEADO - mas a re tem espaco para recuar e criar folga.
    """
    raios = []
    for angulo in range(360):
        a = math.radians(angulo)
        x, y = math.cos(a), math.sin(a)
        candidatos = []
        if y > 1e-9:
            candidatos.append(30.0 / y)
        if y < -1e-9:
            candidatos.append(55.0 / -y)
        if abs(x) > 1e-9:
            candidatos.append(40.0 / abs(x))
        raios.append(min(candidatos))
    return raios


@pytest.mark.asyncio
async def test_explore_bloqueado_recua_e_continua_em_vez_de_parar():
    """EDR-0039: bloqueado nao encerra a missao - recua, sai do vao e anda."""
    robo = NavFalsa(_vao_com_re_livre())
    robo.parar_no_avanco = 1
    await robo.executar_explore()
    assert robo.recuos == [20.0]
    assert robo.avancos == [30.0], "depois do recuo ele volta a andar"
    assert robo.obstaculos == [], "nao avisa obstaculo se a recuperacao resolveu"
    recuperacoes = [d for t, d in robo._event_bus.publicados if t == "navigation.recuperacao"]
    assert len(recuperacoes) == 1
    assert recuperacoes[0]["acao"] == "recuar"
    assert recuperacoes[0]["tentativa"] == 1


@pytest.mark.asyncio
async def test_explore_bloqueado_olha_os_lados_antes_de_recuar():
    robo = NavFalsa(_vao_com_re_livre())
    robo.parar_no_avanco = 1
    await robo.executar_explore()
    recuo = next(i for i, (o, _) in enumerate(robo.ordem) if o == "recuar")
    olhares = [v for o, v in robo.ordem[:recuo] if o == "olhar"]
    assert olhares == [-45.0, 45.0, 0.0]


@pytest.mark.asyncio
async def test_explore_desiste_depois_das_tentativas_e_avisa_uma_vez():
    """Recuar nao abre nada: 3 tentativas, para e avisa uma vez so."""
    robo = NavFalsa(_vao_com_re_livre())
    robo.recuo_abre_frente = False
    await robo.executar_explore()
    assert robo.recuos == [20.0, 20.0, 20.0]
    assert robo.avancos == []
    assert robo.obstaculos == ["obstaculo_frontal"]


# --- EDR-0039 fatia 2: desvio de obstaculo no chao e retomada ---


class NavChao:
    """So o que `_desviar_chao_e_retomar` usa - sem bus, sem hardware."""

    def __init__(self, raios) -> None:
        self._raios_lidar = raios
        self._limite_desvio_cm = 50.0
        self._meia_largura_desvio_cm = 25.0
        self._chao_deslocamento_cm = 40.0
        self._chao_deslocamento_min_cm = 15.0
        self._chao_tentativas_max = 3
        self._chao_janela_s = 120.0
        self._desvios_chao_em: list[float] = []
        self._estado_patrulha = nav.EstadoPatrulha.ANDAR_VARRER
        self.giros: list[float] = []
        self.avancos: list[float] = []
        self.retomou_explore = False
        self._event_bus = _BusFalso()

    async def _girar_explore(self, graus):
        self.giros.append(graus)

    async def _avancar_explore(self, distancia_cm):
        self.avancos.append(distancia_cm)
        return True

    async def executar_explore(self):
        self.retomou_explore = True

    _desviar_chao_e_retomar = nav.NavigationCore._desviar_chao_e_retomar
    _mudar_estado_patrulha = nav.NavigationCore._mudar_estado_patrulha


@pytest.mark.asyncio
async def test_desvio_chao_desloca_para_o_oposto_e_retoma_o_explore():
    robo = NavChao([300.0] * 360)
    await robo._desviar_chao_e_retomar(
        {"lado_obstaculo": "ESQUERDA", "descricao": "tapete enrolado"},
        nav.ModoNavegacao.EXPLORE,
    )
    assert robo.giros == [90.0, -90.0], "gira para a direita, desloca e volta ao rumo"
    assert robo.avancos == [40.0]
    assert robo.retomou_explore, "a patrulha continua, nao morre em HOLD"
    eventos = [d for t, d in robo._event_bus.publicados if t == "navigation.desvio_chao"]
    assert eventos[0]["desviou"] is True and eventos[0]["lado"] == "DIREITA"


@pytest.mark.asyncio
async def test_desvio_chao_sem_espaco_lateral_para_e_devolve_a_decisao():
    robo = NavChao([40.0] * 360)
    await robo._desviar_chao_e_retomar(
        {"lado_obstaculo": "CENTRO", "descricao": "fio solto"},
        nav.ModoNavegacao.EXPLORE,
    )
    assert robo.giros == [] and robo.avancos == []
    assert not robo.retomou_explore
    topicos = [t for t, _ in robo._event_bus.publicados]
    assert "behavior.reconsiderar" in topicos


@pytest.mark.asyncio
async def test_desvio_chao_no_manual_nao_manobra_por_cima_do_operador():
    robo = NavChao([300.0] * 360)
    await robo._desviar_chao_e_retomar(
        {"lado_obstaculo": "DIREITA", "descricao": "sapato"},
        nav.ModoNavegacao.MANUAL,
    )
    assert robo.giros == [] and robo.avancos == []
    assert not robo.retomou_explore


@pytest.mark.asyncio
async def test_desvio_chao_repetido_vira_parada_com_aviso():
    robo = NavChao([300.0] * 360)
    for _ in range(4):
        robo.retomou_explore = False
        await robo._desviar_chao_e_retomar(
            {"lado_obstaculo": "CENTRO", "descricao": "pano"},
            nav.ModoNavegacao.EXPLORE,
        )
    assert robo.avancos == [40.0, 40.0, 40.0], "3 desvios; o 4o nao manobra em laco"
    assert not robo.retomou_explore


# --- EDR-0039 fatia 3: estados de patrulha e pausa Observar ---


def _estados(robo) -> list[str]:
    return [
        d["estado"] for t, d in robo._event_bus.publicados
        if t == "navigation.patrulha_estado"
    ]


@pytest.mark.asyncio
async def test_patrulha_para_para_observar_e_volta_a_andar_sozinha():
    """A cada N avancos: para, levanta a cabeca, olha os lados e continua
    sem esperar a IA mandar (teste 6 do EDR-0039)."""
    robo = NavFalsa(_raios(300.0))
    robo._patrulha_observar_a_cada = 2
    robo.parar_no_avanco = 3
    await robo.executar_explore()
    assert len(robo.avancos) == 3, "observou no meio e seguiu andando"
    assert _estados(robo)[:3] == ["andar_varrer", "observar", "andar_varrer"]
    olhares_observar = [o for o in robo.olhares if o[1] == 15.0]
    assert olhares_observar == [(-45.0, 15.0), (0.0, 15.0), (45.0, 15.0), (0.0, 15.0)]


@pytest.mark.asyncio
async def test_patrulha_sem_observar_quando_desligado():
    robo = NavFalsa(_raios(300.0))
    robo._patrulha_observar_a_cada = 0
    robo.parar_no_avanco = 3
    await robo.executar_explore()
    assert "observar" not in _estados(robo)


@pytest.mark.asyncio
async def test_patrulha_bloqueada_passa_por_recuperar_e_volta_a_andar():
    robo = NavFalsa(_vao_com_re_livre())
    robo.parar_no_avanco = 1
    await robo.executar_explore()
    estados = _estados(robo)
    assert estados[0] == "andar_varrer"
    assert "recuperar" in estados
    assert estados.index("recuperar") < len(estados) - 1
    assert estados[-1] == "encerrada", "comando de parada encerra a missao"


@pytest.mark.asyncio
async def test_patrulha_cercada_termina_em_parar_seguro():
    robo = NavFalsa(_raios(30.0, resto_cm=30.0))
    await robo.executar_explore()
    assert _estados(robo)[-1] == "parar_seguro"
    assert robo._estado_patrulha is nav.EstadoPatrulha.PARAR_SEGURO
