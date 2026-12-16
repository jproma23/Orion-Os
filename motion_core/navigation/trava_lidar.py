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

import asyncio
import logging
import math
import time
from typing import Any

from motion_core.navigation.desvio_local import FRACAO_CEGA_MAXIMA, fracao_sem_eco
from orion.kernel.event_bus import EventBus, Evento

logger = logging.getLogger("motion_core.navigation.trava_lidar")

FRENTE = "frente"
TRAS = "tras"
GIRO = "giro"

#: Angulo (convencao do projeto: 0 esquerda, 90 frente, 180 direita, 270 tras) para
#: onde aponta cada sentido de movimento.
ANGULO_DO_SENTIDO = {FRENTE: 90.0, TRAS: 270.0}

#: Abaixo disto a velocidade linear do CMD_VEL conta como parado (giro puro).
VELOCIDADE_PARADO_M_S = 0.01

#: Comandos que giram no lugar.
COMANDOS_DE_GIRO = frozenset({"TURN_LEFT", "TURN_RIGHT"})
#: Telemetria "parado" so encerra o movimento depois deste tempo do comando -
#: logo apos o envio o corpo ainda nao comecou a andar.
TELEMETRIA_PARADO_APOS_S = 1.0
#: Intervalo do laco do watchdog.
INTERVALO_WATCHDOG_S = 0.1

#: FOLGA DE FRENTE (2026-11-15, escolha do dono depois da batida de 14/11
#: 18:15: "encurtar o passo"). Com `bloquear: false` a trava so avisava - e o
#: robo andou 50 cm para uma parede a 0 cm da ponta do corpo ("obstaculo a 8
#: cm" do LiDAR, que fica 8 cm atras da ponta). Isto NAO e a trava de antes:
#: ninguem e recusado por estar "perto demais" (50 cm), giro e re seguem 100%
#: livres (o que deixava o robo preso num vao de 1 m era recusar GIRO). So o
#: AVANCO para antes de encostar:
#: - passo com medida (MOVE_DISTANCE): encurtado para parar a esta distancia
#:   da ponta do corpo; sem nem MINIMO_PASSO_CM de espaco, nao anda e diz;
#: - avanco continuo (joystick, Nav2, MOVE_FORWARD): nao comeca, e para no
#:   meio, a esta distancia.
FOLGA_FRENTE_CM = 15.0
MINIMO_PASSO_CM = 3.0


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
        bloquear: bool = True,
        piso_manual_cm: float = 25.0,
        corpo_frente_cm: float = 8.0,
        corpo_tras_cm: float = 22.0,
        meia_largura_corpo_cm: float = 19.5,
        eixo_dist_cm: float = 10.0,
        raio_giro_cm: float = 37.5,
        cegas_para_parar: int = 2,
        velocidade_max_percent: float = 30.0,
        distancia_max_cm: float = 300.0,
        giro_max_graus: float = 720.0,
        cmd_vel_max_m_s: float = 0.5,
        cmd_vel_max_rad_s: float = 1.5,
    ) -> None:
        #: TETOS DUROS (auditoria geral 2026-12-15): este porteiro ve todo
        #: comando de roda; velocidade/distancia/giro acima do teto sao
        #: cortados aqui, venham de onde vierem. Numeros em motion.tetos.
        self._velocidade_max = float(velocidade_max_percent)
        self._distancia_max = float(distancia_max_cm)
        self._giro_max = float(giro_max_graus)
        self._cmd_vel_max = float(cmd_vel_max_m_s)
        self._cmd_vel_w_max = float(cmd_vel_max_rad_s)
        self._bloquear = bloquear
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
        #: Quem manda o STOP (injetado depois, porque o comm nasce antes).
        self._parar = None
        event_bus.subscribe("lidar.scan", self._ao_receber_scan)
        event_bus.subscribe("lidar.error", self._ao_falhar)
        event_bus.subscribe("behavior.modo_controle", self._ao_mudar_modo)
        event_bus.subscribe("comm.mensagem.telemetry", self._ao_receber_telemetria)

    def ligar_parada(self, parar) -> None:
        """`parar`: coroutine sem argumentos que manda STOP ao Hardware Core."""
        self._parar = parar

    # --- o porteiro -------------------------------------------------------

    def motivo_recusa(self, payload: dict[str, Any]) -> str | None:
        """None se o comando pode seguir; senao, o motivo da recusa.

        ATENCAO: pode ENCURTAR o `distancia_cm` de um MOVE_DISTANCE no proprio
        payload (folga de frente) - o ComunicacaoService envia o mesmo dict.
        """
        comando = payload.get("comando")
        if comando == "STOP":
            self._sentido_em_curso = None
            return None  # STOP nunca e recusado, nem por teto (auditoria ECC)
        motivo_teto = self._aplicar_tetos(payload)
        if motivo_teto is not None:
            return motivo_teto
        sentido = sentido_do_comando(payload)
        if sentido is None:
            if comando in ("STOP", "CMD_VEL"):
                # STOP ou CMD_VEL parado (v=0, w=0): o movimento acabou.
                self._sentido_em_curso = None
            return None
        if sentido == FRENTE and not self._bloquear:
            # Com `bloquear` a trava cheia (50/25 cm) ja e mais rigida.
            motivo_folga = self._garantir_folga_de_frente(payload)
            if motivo_folga is not None:
                logger.warning("folga de frente recusou %s: %s", comando, motivo_folga)
                return motivo_folga
        motivo = self._bloqueio(sentido)
        if motivo is None:
            self._marcar_em_curso(sentido)
            return None
        if not self._bloquear:
            logger.warning("LiDAR avisa (sem bloquear) em %s: %s", comando, motivo)
            self._marcar_em_curso(sentido)
            return None
        logger.warning("trava do LiDAR recusou %s: %s", comando, motivo)
        return motivo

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

    def _leitura_fresca(self) -> bool:
        return (
            self._raios_cm is not None
            and self._recebido_em is not None
            and self._relogio() - self._recebido_em <= self._idade_max_s
        )

    def _folga_de_frente_cm(self) -> float | None:
        """Espaco livre (cm) entre a PONTA do corpo e o obstaculo mais perto
        no corredor da frente. None = leitura velha/ausente ou corredor livre."""
        if self._raios_cm is None or self._recebido_em is None:
            return None
        if self._relogio() - self._recebido_em > self._idade_max_s:
            return None
        perto = self._mais_perto_no_corredor(FRENTE)
        if perto is None:
            return None
        return max(0.0, perto - self._corpo_cm[FRENTE])

    def _garantir_folga_de_frente(self, payload: dict[str, Any]) -> str | None:
        """Encurta o passo ou recusa o avanco que encostaria. Ver FOLGA_FRENTE_CM."""
        if not self._leitura_fresca():
            # FAIL-CLOSED (auditoria geral 2026-12-15): sem leitura fresca,
            # "corredor livre" e "LiDAR morto" eram o mesmo None e o avanco
            # autonomo seguia as cegas. No manual o operador esta olhando:
            # avisa e obedece. Giro e re nao passam por aqui.
            if self._modo_controle == "manual":
                logger.warning("folga de frente: sem leitura do LiDAR, manual obedece")
                return None
            return "sem leitura fresca do LiDAR - nao avanco as cegas"
        if self._raios_cm is not None:
            fracao = fracao_sem_eco(self._raios_cm, ANGULO_DO_SENTIDO[FRENTE])
            if fracao > FRACAO_CEGA_MAXIMA and self._modo_controle != "manual":
                return f"frente cega ({fracao:.0%} sem eco) - nao avanco"
        folga = self._folga_de_frente_cm()
        if folga is None:
            return None
        disponivel = folga - FOLGA_FRENTE_CM
        motivo = f"obstaculo a {folga:.0f} cm para frente (limite {FOLGA_FRENTE_CM:.0f} cm)"
        if payload.get("comando") == "MOVE_DISTANCE":
            pedido = float(payload.get("distancia_cm", 0.0) or 0.0)
            if disponivel < MINIMO_PASSO_CM:
                return motivo
            if disponivel < pedido:
                payload["distancia_cm"] = round(disponivel, 1)
                logger.warning(
                    "folga de frente: passo encurtado de %.0f para %.0f cm (parede a %.0f cm)",
                    pedido, disponivel, folga,
                )
            return None
        return motivo if disponivel <= 0 else None

    @property
    def limite_cm(self) -> float:
        """O limite que vale agora: o piso no manual, o cheio no autonomo."""
        return self._piso_manual_cm if self._modo_controle == "manual" else self._distancia_cm

    @property
    def raio_giro_cm(self) -> float:
        return self._raio_giro_cm

    def _bloqueio(self, sentido: str) -> str | None:
        if self._raios_cm is None or self._recebido_em is None:
            return "LiDAR sem leitura - nao ando as cegas"
        idade = self._relogio() - self._recebido_em
        if idade > self._idade_max_s:
            return f"leitura do LiDAR velha ({idade:.1f}s) - nao ando as cegas"
        if sentido == FRENTE:
            # Frente cega e obstaculo: o sensor perde a parede perto e de
            # frente (ver desvio_local.FRACAO_CEGA_MAXIMA). So o AVANCO; re e
            # giro seguem livres.
            fracao = fracao_sem_eco(self._raios_cm, ANGULO_DO_SENTIDO[FRENTE])
            if fracao > FRACAO_CEGA_MAXIMA:
                return f"frente cega ({fracao:.0%} dos raios sem eco) - pode ser parede perto"
            perto = self._mais_perto_no_corredor(sentido)
            limite = self.limite_cm
            if perto is not None and perto < limite:
                return f"obstaculo a {perto:.0f} cm para {sentido} (limite {limite:.0f} cm)"
        elif sentido == TRAS:
            # TRASEIRA CEGA TAMBEM E OBSTACULO (auditoria C1-08, 12/11). A
            # medicao de 01/11 (parede perto e de frente some do STL-50B2 em 3
            # de 4 varreduras) e fisica do sensor, vale para qualquer lado - e
            # a re e o movimento menos protegido do robo. Antes, so a frente
            # cega travava; atras, "sem eco" liberava a re.
            fracao = fracao_sem_eco(self._raios_cm, ANGULO_DO_SENTIDO[TRAS])
            if fracao > FRACAO_CEGA_MAXIMA:
                return f"traseira cega ({fracao:.0%} dos raios sem eco) - pode ser parede perto"
            perto = self._mais_perto_no_corredor(sentido)
            limite = self.limite_cm
            if perto is not None and perto < limite:
                return f"obstaculo a {perto:.0f} cm para {sentido} (limite {limite:.0f} cm)"
        elif sentido == GIRO:
            perto = self._mais_perto_no_giro()
            limite = self._raio_giro_cm
            if perto is not None and perto < limite:
                return f"obstaculo no raio de giro a {perto:.0f} cm do eixo (limite {limite:.0f} cm)"
        return None

    async def checar_watchdog(self) -> None:
        """Andando e o LiDAR calado alem de `idade_max_s`: STOP."""
        if self._sentido_em_curso is None or self._parar is None:
            return
        if not self._bloquear and self._sentido_em_curso != FRENTE:
            return  # sem a trava cheia, so o avanco as cegas para
        if self._recebido_em is None:
            idade = None
        else:
            idade = self._relogio() - self._recebido_em
        if idade is not None and idade <= self._idade_max_s:
            return
        logger.warning(
            "trava do LiDAR PAROU o movimento em curso: sem varredura ha %s",
            "tempo indeterminado" if idade is None else f"{idade:.1f}s",
        )
        self._sentido_em_curso = None
        await self._parar()

    async def vigiar(self) -> None:
        """Laco do watchdog - rodar como task durante a vida do Motion Core."""
        while True:
            try:
                await self.checar_watchdog()
            except Exception:
                logger.exception("trava do LiDAR: watchdog falhou - seguindo")
            await asyncio.sleep(INTERVALO_WATCHDOG_S)

    def _mais_perto_no_corredor(self, sentido: str) -> float | None:
        """Menor avanco (cm, ao longo do movimento) ate um ponto dentro do
        corredor do robo. None se o corredor esta livre ate onde ele mede."""
        eixo = ANGULO_DO_SENTIDO[sentido]
        corpo = self._corpo_cm[sentido]
        menor: float | None = None
        for angulo, distancia in enumerate(self._raios_cm or ()):
            if distancia is None:
                continue
            desvio = math.radians(angulo - eixo)
            avanco = distancia * math.cos(desvio)
            lateral = abs(distancia * math.sin(desvio))
            if avanco > corpo and lateral < self._meia_largura_cm:
                if menor is None or avanco < menor:
                    menor = avanco
        return menor

    def _mais_perto_no_giro(self) -> float | None:
        """Menor distancia ao eixo dianteiro (cm) de obstaculo fora da carcaca
        que cai dentro do raio de giro. None se a area de giro esta livre."""
        if not self._raios_cm:
            return None
        menor: float | None = None
        corpo_frente = self._corpo_cm[FRENTE]
        corpo_tras = self._corpo_cm[TRAS]
        meia_largura = self._meia_largura_corpo_cm

        for angulo, distancia in enumerate(self._raios_cm):
            if distancia is None:
                continue
            rad = math.radians(angulo)
            # Convencao do projeto: 0 esquerda (+y), 90 frente (+x), 180 direita (-y), 270 tras (-x)
            x_lidar = distancia * math.sin(rad)
            y_lidar = distancia * math.cos(rad)

            # Ponto dentro da carcaca do proprio robo e descartado
            if corpo_frente > 0 or corpo_tras > 0:
                if (-corpo_tras <= x_lidar <= corpo_frente) and (abs(y_lidar) <= meia_largura):
                    continue

            # Distancia em relacao ao eixo de rotacao (eixo dianteiro, eixo_dist_cm a frente do LiDAR)
            x_eixo = x_lidar - self._eixo_dist_cm
            y_eixo = y_lidar
            dist_eixo = math.hypot(x_eixo, y_eixo)

            if dist_eixo < self._raio_giro_cm:
                if menor is None or dist_eixo < menor:
                    menor = dist_eixo
        return menor

    # --- o que ela escuta -------------------------------------------------

    async def _ao_receber_scan(self, evento: Evento) -> None:
        raios = evento.dados.get("raios_cm")
        if not raios or len(raios) != 360:
            return
        self._raios_cm = list(raios)
        self._recebido_em = self._relogio()
        sentido = self._sentido_em_curso
        if sentido is None:
            return
        if sentido == FRENTE and self._parar is not None and not self._bloquear:
            folga = self._folga_de_frente_cm()
            if folga is not None and folga <= FOLGA_FRENTE_CM:
                # Vale com `bloquear: false` tambem - ver FOLGA_FRENTE_CM.
                logger.warning(
                    "folga de frente PAROU o avanco: obstaculo a %.0f cm da ponta", folga
                )
                self._sentido_em_curso = None
                await self._parar()
                return
        motivo = self._bloqueio(sentido)
        if motivo is not None and motivo.startswith(("frente cega", "traseira cega")):
            self._cegas_seguidas += 1
            if self._cegas_seguidas < self._cegas_para_parar:
                return
        else:
            self._cegas_seguidas = 0
        if motivo is not None and self._parar is not None and (
            self._bloquear or motivo.startswith(("frente cega", "traseira cega"))
        ):
            logger.warning("trava do LiDAR PAROU o movimento em curso: %s", motivo)
            self._sentido_em_curso = None
            await self._parar()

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
        if (
            self._sentido_em_curso is not None
            and self._parar is not None
            and (self._bloquear or self._sentido_em_curso == FRENTE)
        ):
            logger.warning("trava do LiDAR PAROU o movimento em curso: o LiDAR falhou")
            self._sentido_em_curso = None
            await self._parar()
