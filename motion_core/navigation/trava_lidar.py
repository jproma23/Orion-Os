"""Trava do LiDAR: nenhum comando de roda anda para cima de obstaculo (2026-11-01).

POR QUE EXISTE. A checagem de obstaculo morava no NavigationCore - e so
valia para o que passasse por ele. A acao falada do Notebook ia direto ao
Hardware Core pelo roteamento transparente do Pi (`_encaminhar`), sem olhar
o LiDAR. Medido em 01/11: o robo conversou com o proprio eco, a IA escolheu
`andar_para_frente`, o MOVE_FORWARD chegou nas rodas com o LiDAR lendo 312
de 360 raios - ele via, so que quem mandou andar nao olhou - e bateu.

Decisao do dono no mesmo dia (opcao "a"): trava de verdade, venha de quem
vier. Por isso ela e o PORTEIRO do enlace `hardware_core` no
ComunicacaoService - o unico ponto por onde passam TODOS os comandos de
roda: os nascidos no Pi (webui, maestro, Nav2) e os repassados do Notebook.

O QUE ELA CONFERE: o CORREDOR que o robo vai ocupar, nao um cone. Um ponto
do LiDAR so bloqueia se estiver na direcao do movimento, dentro da largura
do robo (mais folga) e mais perto que `distancia_cm`. Parede ao lado num
corredor nao trava; caixa na frente, sim. Giro no lugar confere o raio de
varredura do canto traseiro em volta do eixo dianteiro de tracao (37,5 cm,
decisao de 10/11); obstaculo dentro desse circulo bloqueia o giro.

"NAO SEI" NAO E CAMINHO LIVRE: sem varredura recente, comando que anda e
recusado. E se o obstaculo aparece DURANTE um movimento continuo (CMD_VEL,
MOVE_CONTINUOUS), recusar o proximo comando nao basta - ela manda STOP.

BLOQUEIA POR PADRAO (EDR-0037, 01/11 a tarde). De manha ela foi posta em
"so informa" (a IA desvia). A tarde, com ela assim, o robo bateu na comoda e
na parede: o LiDAR mediu 34 e 25 cm, ela avisou no log e deixou passar.
Decisao do dono: 50 cm na frente e atras no autonomo, e no MANUAL um piso
de 25 cm nos dois sentidos a partir do centro do LiDAR (atualizado em 10/11:
o piso de 15 cm ficava dentro da carcaca traseira de 22 cm e nunca travava
a re manual; com 25 cm a re volta a travar com seguranca). Desviar e
trabalho do desvio local do EXPLORE; esta trava e a rede por baixo dele.

WATCHDOG: andando e sem varredura nova ha mais de `idade_max_s`, manda STOP
(`checar_watchdog`, chamado em laco por `vigiar`). Antes so o `lidar.error`
(3 s de silencio) parava um movimento em curso.

O MOVIMENTO EM CURSO ACABA quando chega um giro, um STOP, um CMD_VEL sem
avanco, ou quando a telemetria diz que o corpo parou (depois de um tempo do
comando, para nao confundir "ainda nao comecou" com "ja acabou"). Antes so
STOP/CMD_VEL o encerravam: depois de um MOVE_DISTANCE para a frente, um giro
perto da parede seria parado pela trava.

O PROPRIO CORPO NAO E OBSTACULO (2026-11-08). O LiDAR fica 8 cm atras da
ponta da frente (`chassi.lidar_recuo_m`) e 22 cm a frente da traseira. Um
ponto com avanco menor que isso, dentro do corredor, esta DENTRO da carcaca
ou ao lado dela - nunca a frente. Medido em 08/11: 75 paradas em uma semana
por "obstaculo a 1 cm para frente", o robo so girava no lugar. `corpo_*_cm`
descarta esses pontos.

FRENTE CEGA NO MEIO DO AVANCO pede `cegas_para_parar` varreduras seguidas
(2 = ~0,4 s, ~3 cm a 30%). Uma varredura cega solta no arranque parava o
robo (13 paradas em 08/11). Para SAIR andando continua valendo uma so.

LIMITE FISICO QUE ELA NAO RESOLVE: o LiDAR varre um plano a
`lidar_altura_m` do chao. O que for mais baixo (pe de cama, caixa,
brinquedo) ele nao ve, e esta trava tambem nao.
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any

from orion.kernel.event_bus import EventBus, Evento

logger = logging.getLogger("motion_core.navigation.trava_lidar")

FRENTE = "frente"
TRAS = "tras"
GIRO = "giro"


#: Abaixo disto a velocidade linear do CMD_VEL conta como parado (giro puro).
VELOCIDADE_PARADO_M_S = 0.01

#: Comandos que giram no lugar.
COMANDOS_DE_GIRO = frozenset({"TURN_LEFT", "TURN_RIGHT"})
#: Telemetria "parado" so encerra o movimento depois deste tempo do comando -
#: logo apos o envio o corpo ainda nao comecou a andar.
TELEMETRIA_PARADO_APOS_S = 1.0

#: FOLGA DE FRENTE: onde a MANOBRA começa (dono, 22/11: "frente e traseira 30
#: cm", "tira tudo que for trava referente a andar", "o objetivo é medir e
#: usar as manobras"). Nenhum comando é recusado nem encurtado antes de sair
#: (de 15/11 a 22/11 era: a folga recusava/encurtava o passo e o robô
#: "tinha medo"). Em MOVIMENTO, com a frente a esta distância da ponta do
#: corpo, o avanço para - e é a partir daí que a manobra decide (desvio local).
FOLGA_FRENTE_CM = 15.0  # da PONTA do corpo: 5 cm + 10 de afastamento (dono 22/11 18:46: encostava com 5)


def sentido_do_comando(payload: dict[str, Any]) -> str | None:
    """Para onde o comando leva o robo: FRENTE, TRAS, GIRO ou None (nao anda)."""
    comando = payload.get("comando")
    if comando in ("MOVE_FORWARD", "MOVE_CONTINUOUS"):
        return FRENTE
    if comando == "MOVE_DISTANCE":
        distancia = float(payload.get("distancia_cm", 0.0) or 0.0)
        return FRENTE if distancia > 0 else TRAS if distancia < 0 else None
    if comando in COMANDOS_DE_GIRO:
        return GIRO
    # MEXEM AS RODAS POR FORA DA LISTA (auditoria 12/11): passavam pela trava
    # sem checagem nenhuma. CALIBRATE_COMPASS com `girar` gira o robo no lugar
    # e pode vir da IA, de um instinto ou da voz; TEST_WHEEL e de bancada, mas
    # no chao anda ate 1,2 s (duas rodas = frente/re; uma = pivota).
    if comando == "CALIBRATE_COMPASS":
        return GIRO if payload.get("girar") else None
    if comando == "TEST_WHEEL":
        if payload.get("lado") == "ambos":
            return FRENTE if float(payload.get("sentido", 1) or 1) >= 0 else TRAS
        return GIRO
    if comando == "CMD_VEL":
        v = float(payload.get("v_m_s", 0.0) or 0.0)
        w = float(payload.get("w_rad_s", 0.0) or 0.0)
        if v > VELOCIDADE_PARADO_M_S:
            return FRENTE
        if v < -VELOCIDADE_PARADO_M_S:
            return TRAS
        if abs(w) > 0.01:
            return GIRO
    return None


class TravaLidar:
    def __init__(
        self,
        event_bus: EventBus,
        distancia_cm: float = 50.0,
        meia_largura_cm: float = 25.0,
        idade_max_s: float = 0.6,
        relogio=time.monotonic,
        piso_manual_cm: float = 25.0,
        corpo_frente_cm: float = 8.0,
        corpo_tras_cm: float = 22.0,
        meia_largura_corpo_cm: float = 19.5,
        eixo_dist_cm: float = 10.0,
        raio_giro_cm: float = 37.5,
        cegas_para_parar: int = 2,
        velocidade_max_percent: float = 70.0,
        distancia_max_cm: float = 300.0,
        giro_max_graus: float = 720.0,
        cmd_vel_max_m_s: float = 0.5,
        cmd_vel_max_rad_s: float = 1.5,
    ) -> None:
        #: TETOS (auditoria geral 2026-12-15): cortam comando absurdo, venha de
        #: onde vier. Nao olham obstaculo - a trava por obstaculo saiu em 12/12.
        #: Numeros em motion.tetos e motion.max_speed_percent.
        self._velocidade_max = float(velocidade_max_percent)
        self._distancia_max = float(distancia_max_cm)
        self._giro_max = float(giro_max_graus)
        self._cmd_vel_max = float(cmd_vel_max_m_s)
        self._cmd_vel_w_max = float(cmd_vel_max_rad_s)
        #: Do LiDAR ate a ponta do corpo em cada sentido: ponto com avanco
        #: menor que isto e o proprio robo (ou esta ao lado dele).
        self._corpo_cm = {FRENTE: corpo_frente_cm, TRAS: corpo_tras_cm}
        self._meia_largura_corpo_cm = meia_largura_corpo_cm
        self._eixo_dist_cm = eixo_dist_cm
        self._raio_giro_cm = raio_giro_cm
        self._cegas_para_parar = max(1, int(cegas_para_parar))
        self._cegas_seguidas = 0
        self._distancia_cm = distancia_cm
        self._piso_manual_cm = piso_manual_cm
        #: Modo de controle do maestro ("autonomo" / "manual"). No manual vale
        #: o piso, nao o limite cheio.
        self._modo_controle = "autonomo"
        self._comando_em_curso_em: float | None = None
        self._meia_largura_cm = meia_largura_cm
        self._idade_max_s = idade_max_s
        self._relogio = relogio
        self._raios_cm: list[float | None] | None = None
        self._recebido_em: float | None = None
        #: Sentido do ultimo comando que anda/gira e passou. Serve para parar um
        #: movimento continuo quando o obstaculo aparece no meio dele.
        self._sentido_em_curso: str | None = None
        event_bus.subscribe("lidar.scan", self._ao_receber_scan)
        event_bus.subscribe("lidar.error", self._ao_falhar)
        event_bus.subscribe("behavior.modo_controle", self._ao_mudar_modo)
        event_bus.subscribe("comm.mensagem.telemetry", self._ao_receber_telemetria)

    def observar_comando(self, payload: dict[str, Any]) -> str | None:
        """Registra o movimento em curso. Nao olha obstaculo (passo 4, contrato v2).

        Antes a trava recusava ou parava o movimento; agora so guarda o que o robo
        esta fazendo, para a varredura ao andar saber quando olhar o chao.

        Os tetos podem CORTAR valores do `payload` (o ComunicacaoService envia o
        mesmo dict). So numero invalido (nan/inf/texto) e recusado: devolve o motivo.
        """
        if payload.get("comando") == "STOP":
            self._sentido_em_curso = None
            return None  # STOP nunca e recusado, nem por teto (auditoria ECC)
        motivo_teto = self._aplicar_tetos(payload)
        if motivo_teto is not None:
            return motivo_teto
        sentido = sentido_do_comando(payload)
        if sentido is None:
            if payload.get("comando") in ("STOP", "CMD_VEL"):
                # STOP ou CMD_VEL parado (v=0, w=0): o movimento acabou.
                self._sentido_em_curso = None
            return None
        self._marcar_em_curso(sentido)
        return None

    @property
    def sentido_em_curso(self) -> str | None:
        """FRENTE, TRAS, GIRO ou None - o movimento que a trava ve em curso.

        Lido pela varredura ao andar (2026-11-14): esta classe ja ve todo
        comando de roda e encerra o movimento por STOP, CMD_VEL zerado ou
        telemetria parada - um segundo rastreador so serviria para divergir.
        """
        return self._sentido_em_curso

    def _marcar_em_curso(self, sentido: str) -> None:
        self._sentido_em_curso = sentido
        self._comando_em_curso_em = self._relogio()
        self._cegas_seguidas = 0

    def _aplicar_tetos(self, payload: dict[str, Any]) -> str | None:
        """Corta velocidade/distancia/giro/CMD_VEL nos tetos; recusa nao-finito."""
        def numero(chave: str) -> float | None:
            valor = payload.get(chave)
            if valor is None:
                return None
            try:
                valor = float(valor)
            except (TypeError, ValueError):
                return math.nan
            return valor

        for chave, teto in (
            ("velocidade_percent", self._velocidade_max),
            ("distancia_cm", self._distancia_max),
            ("graus", self._giro_max),
            ("v_m_s", self._cmd_vel_max),
            ("w_rad_s", self._cmd_vel_w_max),
        ):
            valor = numero(chave)
            if valor is None:
                continue
            if not math.isfinite(valor):
                return f"{chave} nao finito ({payload.get(chave)!r}) - comando recusado"
            limitado = max(-teto, min(teto, valor))
            if chave == "velocidade_percent":
                limitado = max(0.0, limitado)
                if payload.get("comando") == "CALIBRATE_COMPASS":
                    continue  # 70% medidos: a bussola precisa ver todos os lados
            if limitado != valor:
                logger.warning("teto de movimento: %s %s -> %s", chave, valor, limitado)
                payload[chave] = limitado
        return None

    async def _ao_receber_scan(self, evento: Evento) -> None:
        """Guarda a leitura do LiDAR. Nao para nada: quem decide e a IA, com a camera."""
        raios = evento.dados.get("raios_cm")
        if not raios or len(raios) != 360:
            return
        self._raios_cm = list(raios)
        self._recebido_em = self._relogio()

    async def _ao_mudar_modo(self, evento: Evento) -> None:
        modo = evento.dados.get("modo")
        if modo:
            self._modo_controle = str(modo)

    async def _ao_receber_telemetria(self, evento: Evento) -> None:
        """Corpo parado (depois de dar tempo ao comando) = avanco acabou."""
        if self._sentido_em_curso is None or self._comando_em_curso_em is None:
            return
        payload = evento.dados.get("payload") or evento.dados
        if payload.get("em_movimento") is not False:
            return
        if self._relogio() - self._comando_em_curso_em < TELEMETRIA_PARADO_APOS_S:
            return
        self._sentido_em_curso = None

    async def _ao_falhar(self, evento: Evento) -> None:
        self._raios_cm = None
        self._recebido_em = None
        if self._sentido_em_curso is not None:
            logger.warning("LiDAR falhou: o movimento em curso segue sem medida (a IA decide)")
            self._sentido_em_curso = None
