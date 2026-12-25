"""Motion Core / Navegação (Cap 12) — roda no Raspberry Pi.

Principio (Cap 12 s.2): o Notebook decide (missao), o Raspberry navega
(este modulo), o Arduino so executa comandos simples e devolve telemetria.
Este modulo nunca fala com o Arduino direto por transporte - so por meio
do ComunicacaoService (comm.send/request), igual qualquer outro modulo
(Cap 14 s.7).

Sem hardware fisico montado ainda (motores/sensores - ver docs/journal.md)
- toda a logica daqui e validada em nivel de protocolo, contra
`tools/sim_hardware_core.py` ou um FakeTransporte de teste, nunca com movimento
real. Mesmo padrao ja usado nas Fases 4 e 5.

Escopo desta primeira versao: HOLD, MANUAL, GOTO e PATROL estao completos
(maquina de estados, seguranca tatica de obstaculo, eventos do Cap 12 s.11).
FOLLOW e EXPLORE estao numa versao minima deliberada - ver os comentarios
nas funcoes correspondentes - porque dependem de dados que so existem com
o Vision Core rodando de verdade (FOLLOW) ou de um algoritmo de exploracao
mais elaborado que fica para uma proxima iteracao (EXPLORE).
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from enum import Enum
from typing import Any

from orion.communication.service import ComunicacaoService, ErroComunicacao
from orion.kernel.event_bus import EventBus, Evento, Prioridade
from orion.kernel.tarefas import disparar

from motion_core.navigation.desvio_local import (
    AVANCAR,
    GIRAR,
    RECUAR,
    ajuste_de_rumo,
    escolher_lado_desvio_chao,
    escolher_passo,
    escolher_recuperacao,
    livre_na_direcao,
)

from motion_core.navigation.plano_chao import executar_plano, validar_plano

logger = logging.getLogger("motion_core.navigation.navigation_core")

DESTINO_HARDWARE = "hardware_core"

#: intervalo de checagem e tempo maximo esperando o Hardware Core voltar a
#: IDLE antes de enviar o proximo comando de movimento de um segmento.
#: Achado real testando com o Mega fisico: o ACK de um COMMAND so confirma
#: que ele foi *recebido*, nao que o movimento anterior terminou (o
#: firmware ACKa na hora e executa MOVE_DISTANCE/TURN_* de forma
#: assincrona) - encadear comandos de movimento sem esperar Estado::IDLE
#: fez o Mega as vezes nao ACKar o comando seguinte.
INTERVALO_CHECAGEM_OCIOSO_S = 0.1
TIMEOUT_AGUARDAR_OCIOSO_S = 10.0

#: tempo maximo de espera pelo motion.scan_complete apos SCAN_FRONT (Cap 12
#: s.7: varredura 0-180 graus). Achado real testando com o Mega fisico: a
#: varredura leva ~2.1s (7 angulos x 300ms de assentamento do servo,
#: radar_manager.h) - mandar o proximo comando logo apos o ACK do SCAN_FRONT
#: (que so confirma que a varredura *comecou*) colide com esse periodo e o
#: Mega as vezes nao ACKa o comando seguinte. Esperar o evento de verdade
#: resolve os dois problemas de uma vez: usa a leitura real (como a spec
#: pede) e nao sobrepoe comandos com a varredura em andamento.
TIMEOUT_SCAN_S = 3.0
#: folga extra apos o motion.scan_complete - ver comentario em
#: _escanear_a_frente().
PAUSA_APOS_SCAN_S = 0.3
#: faixa de angulos considerada "a frente" nas leituras do radar (Cap 12 s.7
#: varre 0-180; graus 90 = centro/frente do robo)
ANGULOS_FRONTAIS = (60, 90, 120)
#: Desvio do obstaculo (decisao do dono, 13/12/2026): so para um lado com 35 cm livres,
#: e o deslocamento lateral e de 35 cm.
DESVIO_LATERAL_LIVRE_CM = 35.0
#: Trecho lateral menor que isto nao tira o robo da frente de nada.
DESVIO_LATERAL_MINIMO_CM = 10.0
DESVIO_LATERAL_MM = 350.0
#: A varredura vem do LiDAR (ver `_leituras_do_lidar`): cada angulo do radar
#: antigo e o menor raio nesta janela, e so vale com varredura desta idade.
JANELA_LEITURA_LIDAR_GRAUS = 15
IDADE_MAX_LIDAR_PARA_VARREDURA_S = 1.0

#: Quanto o robo anda entre duas varreduras, ao explorar.
#:
#: Fica CURTO de proposito, e nao deve crescer: e a distancia que o robo percorre
#: as cegas entre duas medidas da frente. Andar mais por passo nao e "explorar
#: mais", e olhar menos.
DISTANCIA_SEGMENTO_EXPLORE_CM = 30.0

#: Quantos passos o robo da por DECISAO de explorar (2026-07-30).
#:
#: Ate hoje era 1, e o dono viu o resultado na bancada: *"vi o rele acionar,
#: indica q o robo resolveu andar porem pouco"*. O numero explica o sintoma - a
#: IA decide a cada `intervalo_s: 30` do orion.yaml e cada decisao rendia UM
#: segmento de 30 cm, ou seja **1 cm/s de media**. Para atravessar uma sala de 4
#: metros o robo precisaria de mais de 6 minutos, decidindo 13 vezes.
#:
#: O ganho vem de andar um TRECHO por decisao, nao de andar mais por passo: cada
#: passo continua sendo precedido de varredura, e o primeiro sinal de obstaculo
#: encerra o trecho na hora. A malha fechada e a mesma; o que muda e nao ficar
#: 30 s parado esperando a proxima consulta para dar o passo seguinte.
#:
#: 4 x 30 cm = 1,2 m por decisao. Teto conservador de propósito enquanto o
#: deslocamento real nao e medido (nao ha encoder de roda - ver
#: `fusao_sensores.py`): sem odometria confiavel, quem sabe onde o robo esta e o
#: radar a cada 30 cm, e nao a conta de passos.
SEGMENTOS_POR_EXPLORE = 40
#: (2026-11-01 noite) Eram 6 e o trecho acabava em ~30 s; depois o robo ficava
#: parado ate a proxima consulta da IA (5 min). A IA escolhe EXPLORAR uma vez -
#: intencao - e o corpo segue andando e desviando ate ficar sem saida, chegar
#: um comando ou completar os 40 passos.
#: (2026-11-01) Eram 4 avancos; agora cada passo pode ser um AVANCO ou um GIRO
#: de desvio (ver desvio_local.py), entao 6 passos cobrem ~4 avancos com dois
#: desvios no meio.

#: Depois de um giro de desvio, quanto esperar para a varredura do LiDAR ja
#: refletir a nova direcao. A janela do gerenciador guarda ~3 voltas (~350 ms)
#: e o minimo-vence faz o obstaculo de antes do giro "assombrar" o angulo
#: errado ate sair dela.
ESPERA_VARREDURA_APOS_GIRO_S = 0.6
#: ME SIGA (2026-11-08) - ver `iniciar_follow`.
FOLLOW_DISTANCIA_CM = 80.0          # default de navigation.follow_distance_m (C6-07)
FOLLOW_V_MAX_M_S = 0.11             # roda de 60 mm a 35 rpm
FOLLOW_W_MAX_RAD_S = 0.6
FOLLOW_KP_W = 1.5                   # rad/s por rad de desvio
FOLLOW_ZONA_MORTA_GRAUS = 8.0       # nao gira por menos que isto
FOLLOW_ANDA_ATE_GRAUS = 25.0        # com a pessoa mais de lado, primeiro gira
FOLLOW_PERIODO_S = 0.2              # CMD_VEL a 5 Hz (o firmware para em 0,5 s sem)
FOLLOW_IDADE_MAX_ALVO_S = 1.5       # sem ver a pessoa ha isto: para e espera
FOLLOW_JANELA_LIDAR_GRAUS = 5
MESMO_QUADRO_S = 0.3
FOLLOW_TILT_GRAUS = 25.0           # cabeca para cima: ver o tronco, nao os pes
FOLLOW_JANELA_RASTRO_GRAUS = 15     # LiDAR procura a pessoa ate isto da ultima direcao
FOLLOW_SALTO_MAX_CM = 40.0          # entre duas varreduras ela nao anda mais que isto
FOLLOW_GRUPO_CM = 15.0              # raios a ate isto do achado sao a mesma pessoa
FOLLOW_IDADE_MAX_LIDAR_S = 0.6      # rastro do LiDAR mais velho que isto nao guia
FOLLOW_SO_LIDAR_MAX_S = 6.0         # sem a camera confirmar ha isto, o LiDAR para de seguir
FOLLOW_W_PROCURA_RAD_S = 0.35       # giro lento procurando quem sumiu
FOLLOW_PROCURA_MAX_S = 20.0         # antes de achar a primeira vez: ~uma volta devagar
FOLLOW_CONFIRMAR_DETECCOES = 2      # so anda depois de a camera ver a pessoa 2 vezes

# CHEGAR PERTO (2026-11-17, dono: "buscar estar proximo das pessoas e
# conversar", "pode fazer o chegar perto das pessoas"). E o mesmo andar do
# FOLLOW - a mesma mira (camera + LiDAR), os mesmos freios - com um FIM:
# chegou a ~1 m, para e avisa; nao achou ou perdeu, desiste EM SILENCIO (sem
# perguntar a IA para onde procurar, como o "me siga" faz).
CHEGAR_DISTANCIA_CM = 100.0         # mais longe que o "me siga" (80): conversa, nao escolta
CHEGAR_MARGEM_CM = 15.0             # ate 115 cm conta como "cheguei"
CHEGAR_FICAR_S = 1.0                # perto por isto seguido = chegou (nao um quadro so)
CHEGAR_ACHAR_S = 6.0                # nao viu a pessoa em 6 s: desiste
CHEGAR_PERDER_S = 4.0               # viu e perdeu por 4 s: desiste
CHEGAR_PRAZO_S = 40.0               # nunca mais que isto andando atras de alguem
# DEPOIS DE QUALQUER FIM ele espera antes de ir de novo (revisao 17/11, C2):
# antes so o "chegou" contava, e depois de um "para" ou de desistir a IA o
# mandava de novo no ciclo seguinte - o Kamal no tapete recebia o robo de novo
# 3 min depois de o pai dizer "para".
CHEGAR_INTERVALO_S = 300.0          # chegou: a IA pede a cada ciclo enquanto ninguem conversa
CHEGAR_ESPERA_DESISTIU_S = 120.0    # nao achou / perdeu: tenta de novo so depois disto
CHEGAR_ESPERA_PARADO_S = 600.0      # gente mandou parar: respeita por 10 min
FOLLOW_FREIO_CM = 50.0              # freio proprio, em QUALQUER modo (no MANUAL a trava e 15)
FOLLOW_FOLGA_FREIO_CM = 10.0
FOLLOW_GIRO_LIVRE_CM = 30.0         # cantos do corpo passam a ~21-29 cm do LiDAR no giro
#: Sem a pessoa, quem decide e a IA (08/11, dono: "em vez de regrar, contexto
#: para a IA aprender"). Estas sao as opcoes que ela tem; os tetos acima
#: (FOLLOW_PROCURA_MAX_S, follow_lost_timeout_s) ficam so como seguranca.
OPCOES_FOLLOW = ("procurar_esquerda", "procurar_direita", "esperar", "desistir")
FOLLOW_REDECIDIR_S = 6.0            # decisao sem achar ninguem vence e ele pergunta de novo
FOLLOW_TIMEOUT_IA_S = 8.0
LARGURA_QUADRO_PX = 640.0
#: Campo de visao da DV20 - o MESMO valor da ponte camera->LiDAR do estado do
#: mundo (motion_core/behavior/estado_do_mundo.py). NAO MEDIDO.
FOV_CAMERA_GRAUS = 60.0
#: Quanto a cabeca vira para olhar o lado do giro (o pan vai ate 80).
PAN_MAX_NAVEGACAO_GRAUS = 60.0
#: Varredura mais velha que isto nao serve para decidir um passo.
IDADE_MAXIMA_VARREDURA_S = 1.5
#: RECUPERACAO DO EXPLORE (EDR-0039): bloqueado, a cabeca olha os dois lados
#: antes de manobrar - a camera confirma o que o LiDAR mediu. 45 graus para
#: cada lado e 0,8 s por posicao: o servo anda ~60 graus/s, entao 0,8 s e o
#: tempo de chegar e a visao pegar um quadro parado.
PAN_OLHAR_LADO_RECUPERACAO_GRAUS = 45.0
PERMANENCIA_OLHAR_LADO_S = 0.8
#: Quanto esperar a varredura ao andar soltar a cabeca ao entrar no estado
#: OBSERVAR (o laco dela roda a cada 0,1 s; 0,3 s e folga, nao chute).
ESPERA_VARREDURA_SUSPENDER_S = 0.3
#: Quanto esperar o corpo COMECAR um movimento recem-mandado. Logo apos o
#: envio o estado ainda e IDLE, e `_aguardar_ocioso` passava direto - medido
#: em 01/11 17:31: dois giros de 120 graus e dois avancos sairam no mesmo
#: segundo, cada um atropelando o anterior.
ESPERA_INICIO_MOVIMENTO_S = 1.5

#: comandos manuais que o modo MANUAL repassa direto ao Hardware Core
#: (Cap 10 s.5) - qualquer outro nome e rejeitado com navigation.error.
#: MOVE_CONTINUOUS, MOVE_DISTANCE, FAN_ON e FAN_OFF entraram em 2026-07-27
#: para bater com o vocabulario que a webui ja aceitava (COMANDOS_PERMITIDOS
#: em motion_core/webui/server.py) - antes o joystick e o /comando falavam
#: com o Hardware Core direto, sem passar por aqui, entao a lista nunca
#: precisou cobrir esses comandos.
COMANDOS_MANUAIS = frozenset(
    {
        "MOVE_FORWARD",
        "MOVE_CONTINUOUS",
        "MOVE_DISTANCE",
        "TURN_LEFT",
        "TURN_RIGHT",
        "STOP",
        "LIGHT_ON",
        "LIGHT_OFF",
        "FAN_ON",
        "FAN_OFF",
        "DOCK",
        # Auto-ajuste (2026-07-28, pedido do usuario: calibracao ele tem que
        # fazer, se auto ajustar). O CALIBRATE_IMU saiu em 2026-08-18 junto
        # com a MPU6050. ATENCAO (auditoria 12/11): com `girar: true` o
        # CALIBRATE_COMPASS GIRA o robo no lugar - a trava o trata como giro.
        "CALIBRATE_COMPASS",
    }
)
#: destes, quais avancam o robo para frente - sao os unicos sujeitos a
#: checagem de obstaculo antes de serem enviados (Cap 12 s.6, camada tatica).
#: MOVE_DISTANCE fica de fora de proposito: e o comando da re do joystick
#: (distancia negativa) - checar obstaculo A FRENTE antes de andar PARA TRAS
#: nao faria sentido. A re e protegida pela trava do LiDAR (porteiro do
#: ComunicacaoService: corredor traseiro, piso de 25 cm e traseira cega desde
#: 12/11), nao por esta lista.
COMANDOS_QUE_AVANCAM = frozenset({"MOVE_FORWARD", "MOVE_CONTINUOUS"})
#: comandos manuais que movimentam o robo (giram rodas) - esperam o Hardware
#: Core ficar ocioso antes de seguir, para nao empilhar sobre um movimento em
#: andamento (mesmo motivo do GOTO/PATROL, ver INTERVALO_CHECAGEM_OCIOSO_S).
COMANDOS_DE_MOVIMENTO = COMANDOS_QUE_AVANCAM | frozenset(
    {"MOVE_DISTANCE", "TURN_LEFT", "TURN_RIGHT"}
)

#: sentidos aceitos pela acao GIRAR (ver NavigationCore.girar). Nomes em
#: portugues de proposito: quem publica isto e o maestro, nao o firmware.
SENTIDOS_DE_GIRO = {"ESQUERDA": "TURN_LEFT", "DIREITA": "TURN_RIGHT"}

#: Quem pede parada sendo GENTE (2026-11-10, decisao do dono: "STOP em
#: AUTONOMO passa para MANUAL"). "operador" = STOP da webui/joystick
#: (`acao: MANUAL, comando: STOP` so nasce no /comando); "notebook" = o STOP
#: falado ("Jarvis, para") que o Pi so repassa. O HOLD dos comportamentos
#: (atender o dono, joystick solto, a acao "parar" da IA) NAO e gente pedindo
#: para parar o robo: e o proprio robo pausando, e nao tira o volante da IA.
ORIGENS_HUMANAS_DE_PARADA = frozenset({"operador", "notebook"})


class ModoNavegacao(str, Enum):
    HOLD = "HOLD"
    MANUAL = "MANUAL"
    GOTO = "GOTO"
    PATROL = "PATROL"
    FOLLOW = "FOLLOW"
    EXPLORE = "EXPLORE"


class EstadoPatrulha(str, Enum):
    """Estados da missao de patrulha (EDR-0039, fatia 3).

    Um dono so da missao e da cabeca em cada estado: andando, a cabeca e
    do chao (varredura); observando, e das pessoas; desviando/recuperando,
    e da manobra. Sair de um estado leva a outro da missao - nunca a
    "acabou, decide ai" - exceto operador, risco real ou fim do trecho.
    """

    ANDAR_VARRER = "andar_varrer"
    OBSERVAR = "observar"
    DESVIAR = "desviar"
    RECUPERAR = "recuperar"
    PARAR_SEGURO = "parar_seguro"
    CONCLUIDA = "concluida"
    ENCERRADA = "encerrada"


class ErroNavegacao(Exception):
    """Comando/missao invalida ou navegacao bloqueada por seguranca."""


class NavigationCore:
    def __init__(
        self,
        event_bus: EventBus,
        comm: ComunicacaoService,
        config_motion: dict[str, Any],
        config_navigation: dict[str, Any],
        consultar_repeticoes=None,
    ) -> None:
        self._event_bus = event_bus
        self._comm = comm
        # a INICIAL (dono 22/11: 50%), não mais o teto - ver orion.yaml
        self._velocidade_padrao = config_motion.get(
            "velocidade_inicial_percent", config_motion["max_speed_percent"]
        )
        # O DESVIO DO EXPLORE USA OS MESMOS NUMEROS DA TRAVA (2026-11-01): o
        # limite (50 cm, dono) e a meia-largura do corredor. Se fossem
        # diferentes, o desvio escolheria um passo que a trava recusa.
        conf_trava = config_motion.get("trava_lidar", {}) or {}
        self._limite_desvio_cm = float(conf_trava.get("distancia_cm", 50.0))
        self._meia_largura_desvio_cm = float(conf_trava.get("meia_largura_cm", 25.0))
        # RECUPERACAO DO EXPLORE (EDR-0039): numeros em
        # `navigation.recuperacao_explore` do orion.yaml, com os mesmos
        # padroes de `desvio_local.escolher_recuperacao` se a chave faltar.
        conf_recuperacao = config_navigation.get("recuperacao_explore", {}) or {}
        self._recuperacao_tentativas_max = int(conf_recuperacao.get("tentativas_max", 3))
        self._recuperacao_recuo_max_cm = float(conf_recuperacao.get("recuo_max_cm", 20.0))
        self._recuperacao_recuo_min_cm = float(conf_recuperacao.get("recuo_min_cm", 10.0))
        self._recuperacao_piso_tras_cm = float(conf_recuperacao.get("piso_tras_cm", 35.0))
        # DESVIO DE CHAO (EDR-0039, fatia 2): numeros em
        # `navigation.desvio_chao` do orion.yaml.
        conf_chao = config_navigation.get("desvio_chao", {}) or {}
        self._chao_deslocamento_cm = float(conf_chao.get("deslocamento_cm", 40.0))
        self._chao_deslocamento_min_cm = float(conf_chao.get("deslocamento_min_cm", 15.0))
        self._chao_tentativas_max = int(conf_chao.get("tentativas_max", 3))
        self._chao_janela_s = float(conf_chao.get("janela_s", 120.0))
        #: Instantes dos desvios de chao recentes, para nao manobrar em laco
        #: diante do mesmo obstaculo.
        self._desvios_chao_em: list[float] = []
        # ESTADOS DE PATRULHA (EDR-0039, fatia 3): numeros em
        # `navigation.patrulha` do orion.yaml.
        conf_patrulha = config_navigation.get("patrulha", {}) or {}
        self._patrulha_observar_a_cada = int(conf_patrulha.get("observar_a_cada_avancos", 10))
        self._patrulha_observar_permanencia_s = float(
            conf_patrulha.get("observar_permanencia_s", 1.2)
        )
        self._patrulha_observar_pan_graus = float(conf_patrulha.get("observar_pan_graus", 45.0))
        self._patrulha_observar_tilt_graus = float(
            conf_patrulha.get("observar_tilt_graus", 15.0)
        )
        self._estado_patrulha = EstadoPatrulha.ENCERRADA
        #: Os 360 raios da ultima varredura (cm ou None), para o desvio local.
        self._raios_lidar: list | None = None
        self._raios_recebido_em: float | None = None
        self._distancia_seguranca_frontal_cm = config_motion["min_front_distance_cm"]
        #: Mapeamento em curso: so o Nav2 comanda o movimento (decisao do dono, 13/12/2026).
        self._mapeando = False
        #: Desvio em curso: evita desvio dentro de desvio.
        self._desviando = False
        self._timeout_comando_s = config_motion["mission_timeout_s"]
        self._scan_antes_de_segmento = config_navigation["patrol_scan_before_segment"]
        self._tentativas_obstaculo_max = config_navigation["obstacle_retry_max"]
        self._follow_lost_timeout_s = config_navigation["follow_lost_timeout_s"]
        # A distancia do "me siga" vinha FIXA em FOLLOW_DISTANCIA_CM (80) e o
        # `navigation.follow_distance_m: 1.2` do yaml era config morta
        # (auditoria C6-07). Agora o yaml manda; o default e o que rodou no
        # teste do dono em 08/11.
        self._follow_distancia_cm = (
            float(config_navigation.get("follow_distance_m", FOLLOW_DISTANCIA_CM / 100.0)) * 100.0
        )
        #: A do "me siga" guardada: o "chegar perto" usa outra e o FOLLOW volta
        #: a esta toda vez que comeca (ver `iniciar_follow`).
        self._follow_distancia_padrao_cm = self._follow_distancia_cm
        self._chegar_distancia_cm = (
            float(config_navigation.get("chegar_perto_distancia_m", CHEGAR_DISTANCIA_CM / 100.0))
            * 100.0
        )
        #: Chegar perto em curso: {"inicio", "perto_desde", "origem"} ou None.
        self._chegar: dict | None = None
        #: Ate quando ele nao vai de novo (monotonic) - ver CHEGAR_INTERVALO_S.
        self._chegar_espera_ate = float("-inf")
        #: Origem do "chegar perto" que um PARAR cortou, para avisar - ver
        #: `_segurar_tudo` (sincrono) e `_anunciar_e_parar` (que publica).
        self._chegar_interrompido: str | None = None
        #: Alvo do FOLLOW: (desvio em graus no robo, + = direita; largura da
        #: caixa em px; instante). Ver `_ao_ver_pessoa_follow`.
        self._alvo_follow: tuple[float, float, float] | None = None
        #: O MESMO alvo no LiDAR: (desvio em graus, distancia cm, instante).
        #: A camera ACHA (2 quadros/s, falha); o LiDAR ACOMPANHA (~5-10/s) o
        #: ponto mais perto daquele lugar - as pernas - entre um quadro e outro.
        self._alvo_lidar: tuple[float, float, float] | None = None
        #: Quando a camera confirmou a pessoa pela ultima vez.
        self._camera_viu_em: float | None = None
        #: Deteccoes da camera desde o "me siga" - so anda depois de confirmar.
        self._deteccoes_follow = 0
        #: Decisao da IA para quando ele nao acha a pessoa: (opcao, motivo,
        #: instante). None = ainda nao perguntou neste sumico.
        self._decisao_follow: tuple[str, str, float] | None = None
        self._perguntando_follow = False
        self._consultar_experiencias = None
        #: O que aconteceu nesta tentativa - vira experiencia no fim.
        self._resumo_follow: dict = {}
        #: Ultimo pan da cabeca (graus, + = direita): a pessoa no centro da
        #: imagem com a cabeca virada esta para o lado, nao a frente.
        self._pan_follow_graus = 0.0
        self._velocidade_reduzida_perto_pessoa = config_navigation[
            "reduced_speed_near_person_percent"
        ]
        #: Ciclo fechado de experiencias (Camada 6): consulta injetada que
        #: conta quantas vezes a situacao ja falhou na janela. None = o degrau
        #: fica desligado e o robô repete como antes (comportamento padrao).
        #: Assinatura: `await consultar_repeticoes(situacao, janela_s) -> int`.
        self._consultar_repeticoes = consultar_repeticoes
        self._recorrente_janela_s = config_navigation.get("obstacle_recorrente_janela_s", 300.0)
        self._recorrente_limite = config_navigation.get("obstacle_recorrente_limite", 2)

        # LiDAR LD06 (Motion Core, USB serial - decisao do dono 2026-08-17).
        # `lidar_frontal_angulos_graus` e a janela em torno da frente (90° na
        # convencao da web): [-60, 60] = os 120° a frente. A checagem tatica
        # ganha um sensor continuo de 360° que vê obstaculos laterais antes de
        # eles entrarem no ultrassom.
        angulos = config_navigation.get("lidar_frontal_angulos_graus", [-60, 60])
        self._lidar_frontal_limite_graus = (float(angulos[0]), float(angulos[1]))
        self._lidar_min_obstaculo_cm = float(
            config_navigation.get("lidar_min_obstaculo_cm", 25.0)
        )
        self._setores_lidar: list[dict[str, Any]] | None = None

        self._modo = ModoNavegacao.HOLD
        self._distancia_frontal_atual_cm: float | None = None
        #: O sensor frontal deu sinal de vida? None = nunca chegou telemetria.
        #:
        #: Separa dois "nao sei" que o projeto tratava como um so, e que pedem
        #: respostas opostas (`frontal_sensor_ok` no telemetry_manager.h):
        #:
        #:   False -> o modulo nao respondeu ao trigger: ausente, fio solto,
        #:            sem 5V. Exigir medida aqui deixaria o robo parado para
        #:            sempre em qualquer bancada sem ultrassom montado, e o
        #:            projeto inteiro tolera hardware ausente (Cap 6 s.8).
        #:   True  -> o sensor esta vivo e ainda assim nao mediu. ESTE e o caso
        #:            perigoso e medido: o eco de um obstaculo a 40 cm dura
        #:            ~2,3 ms e cabe inteiro na cegueira de ate 124 ms do loop
        #:            do Mega. Quanto mais PERTO, maior a chance de virar
        #:            "nao medi" - e com o EDR-0027 nao ha mais freio embaixo.
        self._frontal_sensor_ok: bool | None = None
        self._tarefa_follow: asyncio.Task | None = None
        self._ultima_deteccao_follow_s: float = 0.0
        self._scan_pendente: asyncio.Future[list[dict[str, Any]]] | None = None
        self._estado_hardware = "IDLE"
        #: OS MOTORES ESTAO GIRANDO? (`em_movimento` da telemetria, 2026-11-26).
        #: None = o corpo nunca disse. E o sinal que o proprio firmware usa para
        #: voltar a IDLE. O `estado` NAO serve para "o giro acabou": o aviso
        #: de EXECUTING_MISSION chega DEPOIS do ACK, e ate la o Pi tem o IDLE
        #: velho - a espera voltava na hora (ver `desviar`).
        self._em_movimento: bool | None = None
        #: Quem esta no volante (`behavior.modo_controle` do maestro). Em
        #: "manual" a manobra autonoma (DESVIAR) nao roda - ver `desviar`.
        self._modo_controle = "autonomo"
        #: Aviso do firmware de que a protecao de RODA TRAVADA cortou o ultimo
        #: movimento (encoder sem pulso por TEMPO_RODA_TRAVADA_MS). Zerado a
        #: cada MOVE_DISTANCE mandado; so a telemetria posterior o liga.
        self._roda_travada = False
        #: Comando aguardando execucao. E UM SO, de proposito: o ULTIMO VENCE.
        #: Ver _ao_receber_comando para o porque.
        self._comando_pendente: dict[str, Any] | None = None
        self._tarefa_comando: asyncio.Task | None = None
        #: STOP TRAVA O NAV2 (2026-11-10, auditoria C1-01). Depois de um STOP,
        #: a VELOCIDADE (o /cmd_vel do Nav2 pela ponte) e recusada ate um
        #: `navigation.goal` NOVO. Sem isto, o bridge_cmd_vel voltava a mandar
        #: CMD_VEL em <=100 ms e o robo saia andando de novo - o STOP nao
        #: cancelava o goal. So o goal novo solta: e o unico pedido explicito
        #: de "Nav2, dirija". Joystick, EXPLORE, FOLLOW e GOTO nao passam por
        #: VELOCIDADE e nao sao afetados. Comeca solta: antes do primeiro STOP
        #: o comportamento e o de sempre.
        self._velocidade_travada = False
        self._avisou_velocidade_travada = False
        #: Ultimo `navigation.goal_resultado` do Nav2 (auditoria A5): o
        #: evento era publicado no vazio. Ver `_ao_resultado_goal`.
        self._ultimo_goal_resultado: dict[str, Any] | None = None

        event_bus.subscribe("navigation.comando", self._ao_receber_comando)
        event_bus.subscribe("navigation.goal", self._ao_receber_goal)
        event_bus.subscribe("navigation.goal_resultado", self._ao_resultado_goal)
        event_bus.subscribe("navigation.mapeamento_terminado", self._ao_terminar_mapeamento)
        event_bus.subscribe("comm.mensagem.telemetry", self._ao_atualizar_telemetria)
        event_bus.subscribe("vision.person_detected", self._ao_ver_pessoa_follow)
        # O FATO (cabeca movida de verdade), nao o PEDIDO (motion.pan_tilt):
        # pedido descartado (MANUAL, operador, taxa) nao move nada, e o
        # comando da visao do Notebook so aparece aqui (auditoria C6-01/02).
        event_bus.subscribe("motion.cabeca_posicao", self._ao_mover_cabeca_follow)
        event_bus.subscribe("motion.scan_complete", self._ao_completar_scan)
        event_bus.subscribe("motion.status", self._ao_atualizar_estado_hardware)
        event_bus.subscribe("behavior.modo_controle", self._ao_mudar_modo_controle)
        event_bus.subscribe("lidar.scan", self._ao_atualizar_lidar)
        event_bus.subscribe("lidar.error", self._ao_falhar_lidar)

    @property
    def modo(self) -> ModoNavegacao:
        return self._modo

    @property
    def estado_patrulha(self) -> EstadoPatrulha:
        """Estado atual da missao de patrulha (EDR-0039).

        Lido pela varredura ao andar: no OBSERVAR ela solta a cabeca e
        desliga o detector de chao do Notebook, para a visao olhar pessoas.
        """
        return self._estado_patrulha

    @property
    def velocidade_travada(self) -> bool:
        """True = a VELOCIDADE do Nav2 esta recusada desde o ultimo STOP."""
        return self._velocidade_travada

    @property
    def ultimo_goal_resultado(self) -> dict[str, Any] | None:
        """O ultimo resultado do Nav2 (resultado, x_m, y_m..., `instante`)."""
        return self._ultimo_goal_resultado

    async def _ao_receber_goal(self, evento: Evento) -> None:
        """Goal novo = pedido explicito para o Nav2 dirigir: solta a trava."""
        if self._velocidade_travada:
            logger.info("navegacao: goal novo do Nav2 - velocidade destravada")
        self._velocidade_travada = False

    async def _ao_terminar_mapeamento(self, evento: Evento) -> None:
        self._mapeando = False

    async def iniciar_mapeamento(self) -> None:
        """Mapear a casa inteira (2026-11-14): pede ao `Mapeamento`.

        Quem dirige e o Nav2, guiado pelo explorador de fronteiras - ver
        `motion_core/navigation/mapeamento.py`. Aqui so se solta a trava da
        VELOCIDADE (mesma regra do goal novo: pedido explicito de "Nav2,
        dirija") e se publica `navigation.mapear`, que o Mapeamento e a webui
        assinam. Sem soltar, um STOP de antes deixaria o explorador mandando
        alvos com as rodas recusando todo /cmd_vel.
        """
        if self._velocidade_travada:
            logger.info("navegacao: mapeamento pedido - velocidade destravada")
        self._velocidade_travada = False
        self._mapeando = True
        await self._event_bus.publish("navigation.mapear", {}, prioridade=Prioridade.ALTA)

    async def _ao_resultado_goal(self, evento: Evento) -> None:
        """Guarda o fim do goal (2026-11-10, auditoria A5).

        O Nav2Goal publicava `navigation.goal_resultado` e ninguem assinava:
        "cheguei", "falhou" ou "cancelado" sumiam. Aqui fica o ultimo, com o
        instante, para quem precisar saber se o robo chegou (retrato do mundo,
        webui). Nao fala e nao decide nada - so deixa de jogar fora.
        """
        dados = dict(evento.dados)
        dados["instante"] = time.monotonic()
        self._ultimo_goal_resultado = dados
        # O log de cada resultado ja sai no Nav2Goal._publicar; aqui so guarda.

    def registrar_consulta_repeticoes(self, consulta) -> None:
        """Liga o degrau do ciclo fechado apos a memoria existir.

        A navegacao nasce antes do banco de producao (o SSD so aparece no
        passo 4 do __main__), entao a consulta e registrada aqui quando a
        MemoryAPI esta no ar. Assinatura da consulta:
        `await consulta(situacao, janela_s) -> int` (contagem de falhas).
        """
        self._consultar_repeticoes = consulta

    def registrar_consulta_experiencias(self, consulta) -> None:
        """`await consulta(situacao, limite) -> list[dict]` (memoria do Pi)."""
        self._consultar_experiencias = consulta

    # ---------- telemetria / seguranca tatica ----------

    async def _ao_atualizar_telemetria(self, evento: Evento) -> None:
        # mensagens TELEMETRY nao passam pela normalizacao de topico que as
        # EVENT tem (Cap 14 s.7) - chegam com o envelope completo, o dado
        # real fica aninhado em "payload" (Mensagem.to_dict()).
        payload = evento.dados.get("payload", {})

        # O ESTADO DO MEGA VEM DA TELEMETRIA, NAO SO DA BORDA (2026-07-29).
        #
        # `motion.status` so e publicado pelo firmware QUANDO O ESTADO MUDA
        # (main.cpp, notificarTransicaoDeEstado). Isso deixava dois buracos:
        # se aquele unico evento se perdesse na serial, o valor velho valia
        # para sempre; e depois de um restart do Motion Core o Pi assumia o
        # `"IDLE"` inicial abaixo - um valor INVENTADO - ate o Mega mudar de
        # estado por conta propria. Com o Mega parado em OBSTACLE_DETECTED nao
        # ha transicao nenhuma para anunciar, entao o Pi acreditava em IDLE
        # indefinidamente enquanto o dado certo chegava na telemetria a cada
        # segundo, sem ninguem escutar.
        #
        # A telemetria carrega `estado` em TODO pacote. Ela vira o lastro que
        # corrige deriva; o `motion.status` continua servindo para reagir na
        # hora, sem esperar o proximo pacote.
        estado = payload.get("estado")
        if estado:
            self._estado_hardware = estado
        if "em_movimento" in payload:
            self._em_movimento = bool(payload["em_movimento"])

        # RODA TRAVADA CHEGAVA E NINGUEM LIA (2026-11-21, D14). O firmware
        # publica `roda_travada` em todo pacote desde a protecao de 1,5 s, e o
        # Pi tratava o movimento cortado como "trecho concluido": com o
        # encoder esquerdo mudo, o robo nao saia do lugar e gravava "mover -
        # funcionou". O mesmo "publicar no vazio" que ja mordeu outras vezes.
        if "roda_travada" in payload:
            travada = bool(payload["roda_travada"])
            if travada and not self._roda_travada:
                lado = {"esq": "ESQUERDA", "dir": "DIREITA"}.get(str(payload.get("roda_travada_lado") or ""), "?")
                logger.warning(
                    "corpo: RODA TRAVADA (%s) - o firmware cortou o movimento (encoder sem "
                    "pulso por 1,5 s mesmo com o arranque)", lado,
                )
            self._roda_travada = travada

        # A DISTANCIA FRONTAL NAO VEM MAIS DAQUI (2026-09-19).
        #
        # Os ultrassons foram retirados do robo fisicamente, e quem mede a
        # frente agora e o LiDAR STL-50B2 - ver `_ao_atualizar_lidar`, que
        # preenche `_distancia_frontal_atual_cm`. A telemetria do corpo segue
        # trazendo estado, bateria e sinal de vida; distancia, nao.
        #
        # O bloco que existia aqui lia `distancia_frontal_cm`,
        # `distancia_frontal_valida` e `frontal_sem_eco`. Ele foi embora junto
        # com o sensor - deixar o codigo lendo chaves que o firmware nao manda
        # mais faria a distancia congelar no ultimo valor lido e envelhecer em
        # silencio, que e pior que nao ter sensor.
        #
        # A LICAO QUE NAO SE PERDE: "nao medi" nunca pode virar "esta livre".
        # O ultrassom errava justamente para o lado perigoso (obstaculo perto
        # demais reportado como caminho aberto, medido em 29/07) e foi por isso
        # que `frente_desconhecida()` existe, separado de `_obstaculo_a_frente`.
        # O LiDAR tem a MESMA armadilha por outro caminho: ponto abaixo de
        # `min_distancia_mm` e descartado, entao perto demais tambem vira setor
        # sem eco. Os dois sensores mudam; o contrato do "nao sei", nao.
        if "frontal_sensor_ok" in payload:
            self._frontal_sensor_ok = bool(payload.get("frontal_sensor_ok"))

    def frente_desconhecida(self) -> bool:
        """True quando nao ha medida frontal confiavel agora.

        Existe separado de `_obstaculo_a_frente` de proposito: "nao sei" e
        "esta livre" eram a mesma resposta ate 2026-07-29, e essa confusao e o
        que fazia o robo tratar o proprio ponto cego como caminho aberto.
        """
        return self._distancia_frontal_atual_cm is None

    def _obstaculo_a_frente(self) -> bool:
        if self._distancia_frontal_atual_cm is None:
            # Sem medida confiavel. NAO responde "livre": ate 2026-07-29 este
            # `False` se apoiava na camada reativa do Arduino como rede de
            # seguranca ("o Mega para se eu errar"), e essa rede deixou de
            # existir no EDR-0027 - o Mega agora informa e nao freia. Quem
            # pergunta deve consultar `frente_desconhecida()` antes de
            # concluir qualquer coisa a partir deste False.
            return False
        return self._distancia_frontal_atual_cm < self._distancia_seguranca_frontal_cm

    # ---------- LiDAR LD06 (sensor do Pi, decisao do dono 2026-08-17) ----------

    async def _ao_atualizar_lidar(self, evento: Evento) -> None:
        """Guarda a varredura E alimenta a distancia frontal.

        O LIDAR VIROU A FONTE DA DISTANCIA FRONTAL (2026-09-19), no lugar do
        ultrassom, que foi retirado do robo fisicamente. Nao ha sensor novo a
        acomodar aqui: `_distancia_frontal_atual_cm` sempre foi a UNICA
        variavel de distancia frontal desta classe, e tudo que decide sobre
        andar - `frente_desconhecida`, `_obstaculo_a_frente`, o risco
        declarado - le dela. Trocar quem a preenche troca o sensor do robo
        inteiro sem mexer em nenhuma dessas decisoes.

        `None` continua significando "nao sei", nunca "esta livre": quando
        nenhum setor frontal tem medida, `_menor_distancia_lidar_frontal`
        devolve None e `frente_desconhecida()` passa a valer - exatamente o
        mesmo contrato que o `frontal_sem_eco` do ultrassom tinha.
        """
        raios = evento.dados.get("raios_cm")
        if raios and len(raios) == 360:
            self._raios_lidar = list(raios)
            self._raios_recebido_em = time.monotonic()
            if self._modo == ModoNavegacao.FOLLOW:
                self._rastrear_alvo_lidar()
        setores = evento.dados.get("setores")
        if setores is not None:
            self._setores_lidar = setores
            self._distancia_frontal_atual_cm = self._menor_distancia_lidar_frontal()
            # SENSOR VIVO, ainda que a frente esteja sem eco. Esta linha e o
            # que separa os dois "nao sei" (ver `_avancar_e_seguro`): sensor
            # calado = anda e avisa no log; sensor FALANDO mas sem medida =
            # estudo de risco, com varredura e `navigation.risco_assumido`.
            # Vinha do `frontal_sensor_ok` do ultrassom; sem ela, depois que
            # o sensor saiu do robo, o sinal ficaria None para sempre e o
            # estudo de risco nunca mais aconteceria - silenciosamente.
            self._frontal_sensor_ok = True

    async def _ao_falhar_lidar(self, evento: Evento) -> None:
        """`lidar.error`: o sensor parou de responder.

        Derruba a medida junto: manter os ultimos setores faria o robo andar
        apoiado numa varredura de quando o sensor ainda funcionava. `False`
        (e nao None) diz "ja falou comigo e parou", que e o caso em que o log
        precisa gritar mais alto.

        Este topico era ORFAO ate 2026-09-19 - publicado pelo gerenciador do
        LiDAR e escutado por ninguem, o defeito que mais se repete neste
        projeto. Agora que o LiDAR e o unico sensor de distancia, ignorar o
        aviso de falha dele deixou de ser barato.
        """
        self._frontal_sensor_ok = False
        self._raios_lidar = None  # raio velho nao guia FOLLOW nem desvio (ECC)
        self._setores_lidar = None
        self._distancia_frontal_atual_cm = None
        logger.warning(
            "LiDAR falhou (%s) - o robo esta sem medida de distancia",
            evento.dados.get("motivo", "sem motivo"),
        )

    def _angulo_na_frente(self, angulo_graus: float) -> bool:
        """O angulo cai dentro da janela frontal configurada?

        Convencao igual a da web (mapa.js): 0° = esquerda, 90° = frente,
        180° = direita. A janela e relativa a frente, entao o limite nao
        muda quando o robo gira. Diferenca circular lida com o salto 0/360.
        """
        delta = (angulo_graus - 90.0) % 360.0
        if delta > 180.0:
            delta = 360.0 - delta
        minimo, maximo = self._lidar_frontal_limite_graus
        return minimo <= delta <= maximo

    def _menor_distancia_lidar_frontal(self) -> float | None:
        """Menor distancia medida nos setores frontais, ou None.

        Setor sem medida (`distancia_cm: null`) NAO e obstaculo: o LiDAR
        nao enxergou nada ali, e afirmar parede onde nao ha medida seria o
        mesmo fail-closed que este projeto combate.

        Mas tambem NAO e caminho livre: setor pulado nao entra no minimo, e
        se NENHUM setor frontal tiver medida o retorno e None - que
        `frente_desconhecida()` traduz em "nao sei". Ate 2026-09-19 a duvida
        era resolvida pelo ultrassom; ele saiu do robo, e agora quem resolve e
        a varredura (`SCAN_FRONT`) e a camera.
        """
        if self._setores_lidar is None:
            return None
        menor: float | None = None
        for setor in self._setores_lidar:
            distancia_cm = setor.get("distancia_cm")
            if distancia_cm is None:
                continue
            centro = (
                float(setor.get("inicio_graus", 0.0)) + float(setor.get("fim_graus", 0.0))
            ) / 2.0
            if not self._angulo_na_frente(centro):
                continue
            if menor is None or distancia_cm < menor:
                menor = distancia_cm
        return menor

    def _obstaculo_no_lidar(self) -> bool:
        """True quando algum setor frontal mediu mais perto que o limite.

        Sem LiDAR (varredura nunca publicada) responde False - tolerancia a
        ausencia (Cap 6 s.8). ATENCAO ao que esse False significa desde
        2026-09-19: o ultrassom saiu do robo, entao nao ha mais um segundo
        sensor tatico por tras. Quem pergunta tem que consultar
        `frente_desconhecida()` para separar "medi e esta livre" de "nao tenho
        sensor nenhum" - as duas respostas saem False aqui.
        """
        menor = self._menor_distancia_lidar_frontal()
        return menor is not None and menor < self._lidar_min_obstaculo_cm

    async def _ao_completar_scan(self, evento: Evento) -> None:
        if self._scan_pendente is not None and not self._scan_pendente.done():
            self._scan_pendente.set_result(evento.dados.get("leituras", []))

    def _leituras_do_lidar(self) -> list[dict[str, Any]] | None:
        """A varredura da frente tirada do LiDAR, no formato do radar antigo.

        O RADAR NAO EXISTE MAIS (2026-11-08). `SCAN_FRONT` pedia ao firmware a
        varredura de servo+ultrassom, que saiu do robo em agosto: cada pedido
        esperava 3 s por um `motion.scan_complete` que nunca vinha. No banco de
        experiencias, SCAN_FRONT tinha 251 falhas e 0 sucessos; a IA escolhia
        "observar_ambiente", nada acontecia, a situacao ficava igual e ela
        escolhia de novo. O LiDAR ja mede os 360 graus o tempo todo - quem
        varre agora e ele, na hora.

        Cada angulo do radar (60/90/120, 90 = frente) vira o menor raio numa
        janela de +-JANELA_LEITURA_LIDAR_GRAUS. Janela sem nenhum eco sai
        `valida: False` - "nao sei", nunca "livre". None quando nao ha
        varredura recente: ai vale o caminho antigo.
        """
        if self._raios_lidar is None or self._raios_recebido_em is None:
            return None
        if time.monotonic() - self._raios_recebido_em > IDADE_MAX_LIDAR_PARA_VARREDURA_S:
            return None
        leituras: list[dict[str, Any]] = []
        for angulo in ANGULOS_FRONTAIS:
            medidas = [
                self._raios_lidar[(angulo + delta) % 360]
                for delta in range(-JANELA_LEITURA_LIDAR_GRAUS, JANELA_LEITURA_LIDAR_GRAUS + 1)
            ]
            medidas = [m for m in medidas if m is not None]
            leituras.append(
                {
                    "angulo": angulo,
                    "distancia_cm": min(medidas) if medidas else None,
                    "valida": bool(medidas),
                }
            )
        return leituras

    async def _escanear_a_frente(self) -> list[dict[str, Any]]:
        """Manda SCAN_FRONT e espera o motion.scan_complete de verdade (nao
        so o ACK, que so confirma que a varredura comecou - ver TIMEOUT_SCAN_S).
        Em timeout, segue com lista vazia (a checagem por telemetria continua
        valendo como rede de seguranca)."""
        # OLHAR COM O CORPO PARADO (varredura de 2026-08-04).
        #
        # `_executar_segmento` ja esperava o corpo ficar ocioso antes de
        # varrer, mas os outros dois caminhos ate aqui nao: o EXPLORE chama
        # este metodo direto no inicio de cada passo, e o `SCAN_FRONT` avulso
        # (voz/Ronda) tambem. O passo anterior do EXPLORE termina mandando
        # MOVE_DISTANCE e publicando `segment_completed` NA HORA - o ACK so diz
        # que o comando chegou, nao que o robo parou. Resultado: a varredura
        # do passo seguinte saia com o robo ainda andando.
        #
        # Duas consequencias, as duas ja conhecidas deste projeto: as leituras
        # descrevem um lugar por onde o robo ja passou, e comando sobreposto a
        # movimento e exatamente o caso em que o firmware as vezes nao ACKa o
        # seguinte (ver INTERVALO_CHECAGEM_OCIOSO_S).
        #
        # Dentro de `_escanear_a_frente` de proposito, e nao em cada chamador:
        # quem varre quer o dado bom, sempre. Onde a espera ja acontecia antes,
        # esta chamada nao custa nada.
        await self._aguardar_ocioso()
        leituras_lidar = self._leituras_do_lidar()
        if leituras_lidar is not None:
            await self._event_bus.publish("motion.scan_complete", {"leituras": leituras_lidar})
            return leituras_lidar
        loop = asyncio.get_running_loop()
        self._scan_pendente = loop.create_future()
        await self._comm.send(DESTINO_HARDWARE, {"comando": "SCAN_FRONT"})
        try:
            leituras = await asyncio.wait_for(self._scan_pendente, timeout=TIMEOUT_SCAN_S)
        except TimeoutError:
            logger.warning("motion.scan_complete nao chegou em %.1fs apos SCAN_FRONT", TIMEOUT_SCAN_S)
            leituras = []
        finally:
            self._scan_pendente = None
        # achado real testando com o Mega fisico: mesmo apos o evento
        # motion.scan_complete, o comando seguinte as vezes nao era ACKado -
        # o servo do radar provavelmente ainda esta assentando de volta.
        # pequena folga extra aqui e mais barata que investigar o firmware
        # agora; revisitar se continuar acontecendo.
        await asyncio.sleep(PAUSA_APOS_SCAN_S)
        return leituras

    async def _ao_atualizar_estado_hardware(self, evento: Evento) -> None:
        estado = evento.dados.get("estado")
        if estado:
            self._estado_hardware = estado

    async def _ao_mudar_modo_controle(self, evento: Evento) -> None:
        modo = (evento.dados or {}).get("modo")
        if modo:
            self._modo_controle = str(modo)

    async def _aguardar_movimento_terminar(self) -> bool:
        """Espera o movimento recem-mandado COMECAR e depois TERMINAR.

        `_aguardar_ocioso` sozinho nao basta logo apos um envio: o corpo ainda
        nao saiu de IDLE e a espera volta na hora. Aqui primeiro se espera o
        estado sair de IDLE (ate ESPERA_INICIO_MOVIMENTO_S - um giro ou avanco
        muito curto pode acabar antes de ser visto, e tudo bem), depois que
        ele volte.

        PELOS MOTORES QUANDO O CORPO DIZ (2026-11-26). O aviso de
        EXECUTING_MISSION chega depois do ACK, e um estado que nao e
        EXECUTING_MISSION (o command_executor.h deixa o TURN fora dele quando
        ha parada ativa) faz a espera voltar na hora. No desvio, o
        MOVE_DISTANCE seguinte saia por cima do giro e virava 40 cm PARA A
        FRENTE (22/11).
        `em_movimento` e o que o firmware usa para voltar a IDLE; sem ele
        (corpo que nunca o mandou) vale a espera antiga, pelo estado.
        """
        if self._em_movimento is None:
            esperado = 0.0
            while (
                self._estado_hardware != "EXECUTING_MISSION"
                and esperado < ESPERA_INICIO_MOVIMENTO_S
            ):
                await asyncio.sleep(INTERVALO_CHECAGEM_OCIOSO_S)
                esperado += INTERVALO_CHECAGEM_OCIOSO_S
            return await self._aguardar_ocioso()

        esperado = 0.0
        while not self._em_movimento and esperado < ESPERA_INICIO_MOVIMENTO_S:
            await asyncio.sleep(INTERVALO_CHECAGEM_OCIOSO_S)
            esperado += INTERVALO_CHECAGEM_OCIOSO_S
        esperado = 0.0
        while self._em_movimento and esperado < TIMEOUT_AGUARDAR_OCIOSO_S:
            await asyncio.sleep(INTERVALO_CHECAGEM_OCIOSO_S)
            esperado += INTERVALO_CHECAGEM_OCIOSO_S
        if self._em_movimento:
            logger.warning(
                "corpo ainda em movimento apos %.1fs - prosseguindo mesmo assim",
                TIMEOUT_AGUARDAR_OCIOSO_S,
            )
            return False
        return True

    async def _aguardar_ocioso(self) -> bool:
        """Espera o Hardware Core sair de EXECUTING_MISSION antes de mandar
        o proximo comando de movimento (ver INTERVALO_CHECAGEM_OCIOSO_S).

        Devolve False se o prazo acabou com o corpo ainda executando."""
        tempo_esperado_s = 0.0
        while self._estado_hardware == "EXECUTING_MISSION" and tempo_esperado_s < TIMEOUT_AGUARDAR_OCIOSO_S:
            await asyncio.sleep(INTERVALO_CHECAGEM_OCIOSO_S)
            tempo_esperado_s += INTERVALO_CHECAGEM_OCIOSO_S
        if self._estado_hardware == "EXECUTING_MISSION":
            logger.warning(
                "Hardware Core continua EXECUTING_MISSION apos %.1fs - prosseguindo mesmo assim",
                TIMEOUT_AGUARDAR_OCIOSO_S,
            )
            return False
        return True

    def _desfecho_movimento(self, terminou: bool) -> dict[str, str]:
        """O que o corpo disse do MOVE_DISTANCE que acabou de esperar.

        "funcionou" so quando ele voltou a ocioso SEM o aviso de roda travada.
        Nao diz que andou a distancia pedida (isso e o encoder/LiDAR); diz que
        o corpo nao confessou falha."""
        if self._roda_travada:
            return {"resultado": "falhou", "motivo": "roda travada (encoder sem pulso)"}
        if not terminou:
            return {"resultado": "falhou", "motivo": "o corpo nao terminou o movimento no prazo"}
        return {"resultado": "funcionou", "motivo": ""}

    def _obstaculo_na_varredura(self, leituras: list[dict[str, Any]]) -> bool:
        distancias_validas = [
            leitura["distancia_cm"]
            for leitura in leituras
            if leitura.get("angulo") in ANGULOS_FRONTAIS and leitura.get("valida")
        ]
        if not distancias_validas:
            return False  # sem leitura valida (ex.: sensor nao montado) - nao bloqueia sozinho
        return min(distancias_validas) < self._distancia_seguranca_frontal_cm

    async def _publicar_obstaculo(
        self, contexto: str, motivo: str = "obstaculo_frontal", distancia_cm: float | None = None
    ) -> None:
        """`motivo` separa "tem coisa na frente" de "nao sei o que tem".

        Os dois impedem avancar, e sao fatos diferentes. O proprio firmware ja
        faz essa distincao desde 28/07 (`safety_manager.h`: "obstaculo_frontal"
        contra "frente_desconhecida") justamente porque relatar duvida como
        obstaculo faz o diagnostico mentir - afirma um obstaculo que os
        sensores desmentem. Vai no payload do evento que ja existe, em vez de
        um topico novo: topico sem assinante e o defeito que mais se repete
        neste projeto.

        `distancia_cm` explicita o valor que bloqueou quando ele nao vem do
        ultrassom (ex.: setor do LiDAR LD06, que nao e a `distancia_frontal_cm`
        da telemetria).
        """
        payload: dict[str, Any] = {
            "contexto": contexto,
            "motivo": motivo,
            "distancia_frontal_cm": self._distancia_frontal_atual_cm,
        }
        if distancia_cm is not None:
            payload["distancia_frontal_cm"] = distancia_cm
        await self._event_bus.publish(
            "navigation.obstacle_avoided",
            payload,
            prioridade=Prioridade.ALTA,
        )

    def _varredura_confirma_frente_livre(self, leituras: list[dict[str, Any]]) -> bool:
        """True SO quando a varredura mediu de verdade e mediu espaco.

        Note a diferenca para `_obstaculo_na_varredura`, que responde a
        pergunta oposta e devolve False quando nao ha leitura nenhuma - ali
        isso e correto ("nao bloqueia sozinho"), aqui seria o mesmo fail-open
        que este bloco existe para fechar. Varredura sem uma unica leitura
        valida nao confirma coisa alguma.
        """
        # CENTRO CEGO NAO CONFIRMA NADA (2026-11-08). Com o centro (90) sem
        # eco e os lados medindo longe, isto devolvia True - "frente livre" -
        # e uma parede a 30 cm de frente some do LiDAR em 3 de 4 varreduras
        # (medido em 01/11). Os lados medidos nao dizem nada sobre o centro.
        if any(
            leitura.get("angulo") == 90 and not leitura.get("valida")
            for leitura in leituras
        ):
            return False
        distancias = [
            leitura["distancia_cm"]
            for leitura in leituras
            if leitura.get("angulo") in ANGULOS_FRONTAIS and leitura.get("valida")
        ]
        if not distancias:
            return False
        return min(distancias) >= self._distancia_seguranca_frontal_cm

    async def _pode_avancar(self, contexto: str) -> bool:
        """Decide se da para andar para a frente AGORA - olhando, se preciso.

        POR QUE ISTO PRECISOU EXISTIR (2026-07-30). O EDR-0027 tirou o freio
        do Mega ("o mega nao pode vetar, o mega tem informar"), e a decisao
        passou inteira para ca. So que `_obstaculo_a_frente()` responde False
        quando a distancia e None - ou seja, "nao sei" saia daqui como "pode
        andar". O comentario daquele metodo ja mandava consultar
        `frente_desconhecida()` antes de concluir qualquer coisa do False, e
        NENHUM chamador consultava: o metodo existia sem um unico uso no
        projeto inteiro.

        O encadeamento medido: obstaculo PERTO -> eco de ~2,3 ms cabe inteiro
        na cegueira de ate 124 ms do loop do Mega -> `frontal_sem_eco` ->
        distancia None -> "livre" -> avanca. A falha apontava para o lado
        errado exatamente na hora que importa.

        NAO E UM FREIO, E UMA MANOBRA - regra do dono, e o que o
        `grounding.py` ja promete a IA em voz alta: *"Se eu nao sei o que ha a
        minha frente, a resposta e OLHAR, e nao desistir de me mover."* Entao
        duvida nao vira recusa: vira varredura. Só depois de olhar e continuar
        sem saber e que o avanco e negado - e com o motivo dito, nunca em
        silencio.
        """
        if self._obstaculo_a_frente():
            await self._comm.send(DESTINO_HARDWARE, {"comando": "STOP"})
            await self._publicar_obstaculo(contexto)
            return False

        # LiDAR NAO BLOQUEIA MAIS (decisao do dono, 2026-08-20): "nada de
        # sistema bloqueante" - o lidar alimenta o costmap do Nav2, e e o Nav2
        # quem replaneja a rota. O STOP por lidar foi removido; o lidar vira
        # evento de informacao (quem consumir - dashboard, IA - segue sabendo
        # do obstaculo) sem frear o avanca. O piso continua sendo o ultrassom
        # frontal acima (colisao iminente) e a parada reativa do Mega.
        if self._obstaculo_no_lidar():
            await self._publicar_obstaculo(
                contexto,
                motivo="lidar_frontal",
                distancia_cm=self._menor_distancia_lidar_frontal(),
            )

        if not self.frente_desconhecida():
            return True  # medida de verdade, e ela mostra espaco

        # Sensor mudo ou ausente: nao ha o que olhar. Anda, e o log diz que
        # esta sem medida - nunca em silencio (foi um `logger.debug` que
        # escondeu a falha do SET_PAN_TILT nesta mesma montagem, e o sintoma
        # foi "nao funciona, e o log esta limpo").
        if self._frontal_sensor_ok is not True:
            logger.warning(
                "avancando em '%s' SEM medida frontal: o sensor %s",
                contexto,
                "nunca reportou nada" if self._frontal_sensor_ok is None else "nao respondeu",
            )
            return True

        # DUVIDA VIRA ESTUDO, NUNCA RECUSA (decisao do dono, 2026-07-30):
        # *"o robo precisa ter mais iniciativa e coragem, travas de seguranca
        # so impedem o robo de andar - retira as travas, temos os sensores
        # para realizar estudos de risco"*. Mesma linha do EDR-0027, agora
        # aplicada ao Pi: quem tem sensor MEDE e INFORMA; decidir e da camada
        # de cima, com o dado na mao.
        #
        # A varredura continua acontecendo, e e ela o "estudo de risco": olhar
        # antes de andar rende informacao real (7 angulos) onde antes havia
        # so um None. O que mudou e o destino dessa informacao - ela vira
        # evento e log, e nao um freio.
        logger.info("frente desconhecida em '%s' - olhando antes de avancar", contexto)
        leituras = await self._escanear_a_frente()

        if self._varredura_confirma_frente_livre(leituras):
            return True

        # A varredura devolve o servo a 90 graus, entao a telemetria seguinte
        # pode ter trazido uma medida boa entre o fim do scan e este ponto.
        if not self.frente_desconhecida() and not self._obstaculo_a_frente():
            return True

        # Olhou e continua sem saber. AVANCA MESMO ASSIM, declarando o risco.
        # O evento carrega `medida_confiavel: False` para que quem consome -
        # diario, IA, interface - saiba que este trecho foi andado as cegas.
        # Um robo que anda sem saber e uma escolha do dono; um robo que anda
        # sem saber E sem registrar seria um problema de engenharia.
        await self._event_bus.publish(
            "navigation.risco_assumido",
            {
                "contexto": contexto,
                "motivo": "frente_desconhecida",
                "medida_confiavel": False,
                "angulos_varridos": len(leituras),
            },
            prioridade=Prioridade.ALTA,
        )
        logger.warning(
            "avancando em '%s' sem medida confiavel: olhei (%d angulos) e nada refletiu",
            contexto,
            len(leituras),
        )
        return True

    # ---------- entrada de missao (Cap 12 s.1: recebe missoes do Notebook) ----------

    async def _ao_receber_comando(self, evento: Evento) -> None:
        """Aceita o comando e VOLTA NA HORA - a execucao roda fora do bus.

        BUG REAL corrigido em 2026-07-28 (relato: "fica numa fila e isso e
        ruim"). Antes, este handler executava o comando inteiro aqui dentro, e
        `executar_manual` chama `_aguardar_ocioso()`, que espera
        `self._estado_hardware` sair de EXECUTING_MISSION.

        O laco de despacho do Event Bus e SERIAL: ele faz `await` no handler.
        Mas quem atualiza `_estado_hardware` e o handler de `motion.status`, do
        MESMO bus. Ou seja, a espera bloqueava a entrega do unico evento capaz
        de encerra-la: a condicao de saida era impossivel e `_aguardar_ocioso`
        SEMPRE queimava o timeout inteiro de 10s. Havia 86 dessas no log.

        Nesses 10s o barramento inteiro parava - nenhum evento de nenhum modulo
        era entregue - e os comandos de joystick se acumulavam para executar
        atrasados depois, que e o pior comportamento possivel num controle
        manual.

        O ULTIMO VENCE, e nao ha fila: comando de joystick velho nao deve ser
        executado atrasado, deve ser DESCARTADO. Soltar o joystick manda STOP,
        que esvazia a vaga e cancela o movimento em curso (`parar_tudo`). Uma
        fila faria o robo continuar andando depois de solto - exatamente o que
        a re, sem seguranca reativa, nao pode fazer (Cap 18).
        """
        # O DESCARTE DEIXA DE SER MUDO (2026-07-30).
        #
        # "O ultimo vence" continua valendo, e sem fila: comando velho
        # executado atrasado e o pior comportamento possivel num controle
        # manual (ver a docstring acima). O defeito nunca foi DESCARTAR - foi
        # descartar SEM DIZER.
        #
        # Custou um dia de diagnostico. A IA escolheu `explorar` 15 vezes e o
        # robo nao saiu do lugar: cada EXPLORE ficava nesta vaga e era
        # sobrescrito pelo GIRAR da `VigilanciaObstaculo` - que vive em
        # prioridade 100 e preempta a IA em 40 - antes de
        # `_executar_pendentes` chegar nele. Nenhuma linha em nenhuma das duas
        # pontas: a decisao da IA simplesmente evaporava.
        #
        # PARAR NAO ENTRA NA VAGA (2026-11-10, auditoria C1-03). HOLD e o STOP
        # do operador iam para a mesma vaga que o resto e esperavam o passo em
        # andamento acabar (medido: STOP apertado em 1,03 s chegou ao corpo em
        # 4,53 s, no meio de um EXPLORE); pior, a VELOCIDADE do Nav2 que vinha
        # logo depois APAGAVA o STOP da vaga (20 publicados, 0 entregues). Parar
        # agora e na hora, aqui mesmo, antes de qualquer outra coisa - e por
        # isso nenhum STOP fica pendente para ser sobrescrito.
        dados = evento.dados
        acao = dados.get("acao")
        if acao == "PARADA_REFLEXO":
            # Parada de reflexo (contrato v2, passo 3): entra pela porta da fila, como o
            # HOLD, mas NAO trava o modo: o plano que a IA calcular roda depois.
            self.parada_reflexo_ja(str(dados.get("origem") or "visao_chao"))
            return
        if acao == "HOLD":
            self.parar_ja(str(dados.get("origem") or "hold"))
            return
        if acao == "DESVIO_CHAO":
            # OBSTACULO NO CHAO (EDR-0039, fatia 2): para NA HORA, igual ao
            # HOLD - a IA ja disse que a roda nao passa - mas nao morre em
            # HOLD. A manobra (desviar pelo lado oposto e retomar) roda na
            # vaga de comando, serializada com o resto: comando novo que
            # chegar durante a manobra espera na vaga e o EXPLORE retomado
            # o ve no primeiro passo. HOLD/STOP de gente cancelam a manobra
            # pelo caminho de sempre (`_segurar_tudo` cancela a tarefa).
            modo_anterior = self._modo
            tarefa_parada = self.parar_ja(str(dados.get("origem") or "visao_chao"))
            self._tarefa_comando = disparar(
                self._executar_desvio_chao(tarefa_parada, dict(dados), modo_anterior),
                "desvio_chao",
            )
            return
        if acao == "MANUAL" and dados.get("comando") == "STOP":
            self.parar_ja(str(dados.get("origem") or "operador"))
            return
        if acao == "VELOCIDADE" and self._velocidade_travada:
            # Recusa NA ENTRADA, sem tocar na vaga: com o goal que nao
            # cancelou, o Nav2 segue mandando 10 por segundo, e cada um
            # apagaria o comando que o operador acabou de dar no joystick.
            self._recusar_velocidade()
            return
        anterior = self._comando_pendente
        if anterior is not None:
            # QUAL descarte merece alarme (ajustado em 2026-07-30, medido).
            #
            # A primeira versao gritava em WARNING para TODO descarte, e o log
            # juntou 223 em minutos. Quase todos eram MANUAL apagando MANUAL - o
            # joystick reenvia a cada 300 ms (dashboard.js) e o "ultimo vence" e
            # exatamente o que deve acontecer ali. Alarme no caso normal nao
            # informa: ele afoga o caso raro que importa.
            #
            # O que importa e uma decisao AUTONOMA (EXPLORE, GOTO, PATROL) sendo
            # apagada antes de rodar - foi assim que 5444 decisoes da IA
            # evaporaram sem deixar rastro. Esse continua em WARNING; a rotina
            # do joystick desce para DEBUG, onde da para ler quando se procura.
            acao_anterior = anterior.get("acao")
            # MANUAL (joystick) e VELOCIDADE (Nav2, 10 Hz) sao fluxos: o novo
            # sempre substitui o velho, e avisar cada um so encheria o log.
            registrar = (
                logger.debug if acao_anterior in ("MANUAL", "VELOCIDADE") else logger.warning
            )
            registrar(
                "navegacao: comando %r DESCARTADO sem executar - %r chegou antes "
                "(o ultimo vence, nao ha fila)",
                acao_anterior,
                evento.dados.get("acao"),
            )
        self._comando_pendente = dict(evento.dados)
        if self._tarefa_comando is None or self._tarefa_comando.done():
            self._tarefa_comando = asyncio.create_task(self._executar_pendentes())

    async def _executar_pendentes(self) -> None:
        """Executa o comando pendente ate nao sobrar nenhum. Fora do bus."""
        while self._comando_pendente is not None:
            dados = self._comando_pendente
            self._comando_pendente = None
            await self._despachar_comando(dados)

    async def _despachar_comando(self, dados: dict[str, Any]) -> None:
        acao = dados.get("acao")
        try:
            # HOLD e o STOP do operador nao chegam aqui: param na entrada
            # (`_ao_receber_comando` -> `parar_ja`).
            if acao == "MANUAL":
                await self.executar_manual(
                    dados["comando"],
                    dados.get("velocidade_percent"),
                    dados.get("distancia_cm"),
                    dados.get("graus"),
                )
            elif acao == "VELOCIDADE":
                await self.definir_velocidade(dados["v_m_s"], dados["w_rad_s"])
            elif acao == "GIRAR":
                await self.girar(
                    graus=dados["graus"],
                    sentido=dados["sentido"],
                    velocidade_percent=dados.get("velocidade_percent"),
                )
            elif acao == "DESVIAR":
                await self.desviar(lado=dados["lado"], mm=float(dados["mm"]))
            elif acao == "GOTO":
                await self.executar_goto(
                    graus=dados.get("graus", 0.0),
                    distancia_cm=dados.get("distancia_cm", 0.0),
                    velocidade_percent=dados.get("velocidade_percent"),
                )
            elif acao == "PATROL":
                await self.executar_patrol(dados["rota"])
            elif acao == "FOLLOW":
                await self.iniciar_follow()
            elif acao == "CHEGAR_PERTO":
                await self.iniciar_chegar_perto(origem=str(dados.get("origem") or ""))
            elif acao == "PLANO_CHAO":
                await self.executar_plano_chao(dados.get("passos"))
            elif acao == "EXPLORE":
                await self.executar_explore()
            elif acao == "MAPEAR":
                await self.iniciar_mapeamento()
            elif acao == "SEGMENTO":
                # DECISAO DO DONO (13/12/2026): andar pedido pela IA passa pela trava
                # de 25 cm (a distancia FINAL), no mesmo caminho do explorador.
                distancia_cm = float(dados["distancia_cm"])
                andou = await self._executar_segmento(
                    float(dados.get("graus", 0.0)),
                    distancia_cm,
                    dados.get("velocidade_percent"),
                )
                # O dono pediu e a voz ja disse "indo para frente": se nao
                # foi, ele precisa saber por que (25/12/2026).
                if not andou:
                    await self._event_bus.publish(
                        "navigation.segmento_nao_feito",
                        {"motivo": "mapeando" if self._mapeando else "obstaculo_frontal",
                         "distancia_frente_cm": self._distancia_frontal_atual_cm,
                         "distancia_pedida_cm": distancia_cm},
                    )
            elif acao == "SCAN_FRONT":
                # Varredura avulsa (sem andar): a Ronda e o comando de voz
                # "varredura" pedem isto. O motion.scan_complete resultante
                # alimenta o mapa da web. Antes caia no else e virava erro.
                await self._escanear_a_frente()
            else:
                raise ErroNavegacao(f"acao de navegacao desconhecida: {acao!r}")
        except (ErroNavegacao, ErroComunicacao, KeyError) as erro:
            logger.warning("Falha ao processar navigation.comando %r: %s", dados, erro)
            await self._event_bus.publish(
                "navigation.error", {"acao": acao, "motivo": str(erro)}, prioridade=Prioridade.ALTA
            )

    async def _mudar_modo(self, novo_modo: ModoNavegacao) -> None:
        if novo_modo == self._modo:
            return
        if self._chegar is not None and novo_modo != ModoNavegacao.FOLLOW:
            # Alguem interrompeu o "chegar perto" (um "para", o joystick): o
            # FOLLOW volta a sua distancia e quem esperava o fim (o gesto
            # "vem") nao fica pendurado ate o prazo.
            origem = self._chegar.get("origem", "")
            self._chegar = None
            self._chegar_espera_ate = time.monotonic() + CHEGAR_ESPERA_PARADO_S
            self._follow_distancia_cm = self._follow_distancia_padrao_cm
            await self._event_bus.publish(
                "navigation.chegou_perto",
                {
                    "resultado": "interrompido",
                    "motivo": f"modo {novo_modo.value}",
                    "origem": origem,
                },
            )
        # Sair de FOLLOW tem que MATAR o vigia de perda de alvo por QUALQUER
        # caminho, nao so pelo HOLD. Ate 2026-07-28 so o definir_modo_hold
        # cancelava, e isso passava despercebido porque nenhum outro modo era
        # alcancavel pela interface. Com o seletor de modo o vazamento fica a
        # um toque: quem esta em FOLLOW e pega o joystick vira MANUAL, mas o
        # vigia continua vivo e, passado o follow_lost_timeout_s sem deteccao,
        # manda STOP e forca HOLD - o robo morre na mao do operador, e nada na
        # tela explica por que.
        #
        # O `is not tarefa_atual` existe porque o proprio vigia chama isto ao
        # perder o alvo: cancelar a si mesmo levantaria CancelledError dentro
        # do publish abaixo e o navigation.mode_changed nunca sairia.
        if self._modo == ModoNavegacao.FOLLOW and self._tarefa_follow is not None:
            if self._tarefa_follow is not asyncio.current_task():
                self._tarefa_follow.cancel()
                self._tarefa_follow = None
        self._modo = novo_modo
        await self._event_bus.publish("navigation.mode_changed", {"modo": novo_modo.value})

    # ---------- HOLD ----------

    async def definir_modo_hold(self, origem: str = "hold") -> None:
        """Para o robo e mantem so os sensores ativos (Cap 12 s.3)."""
        await self.parar_tudo(origem)

    # ---------- PARAR: o ponto unico (2026-11-10, auditoria C1-01/02/03) ----------
    #
    # Ate esta data havia tres jeitos de "parar" e nenhum parava tudo: o HOLD
    # esperava na vaga o passo acabar; o STOP falado ia direto ao corpo e a
    # navegacao nem sabia (FOLLOW/EXPLORE voltavam a andar em <=200 ms); e
    # nenhum cancelava o goal do Nav2. Agora todo STOP que conta passa por aqui.

    def _segurar_tudo(self) -> tuple[ModoNavegacao, EstadoPatrulha]:
        """A parte SINCRONA da parada: roda inteira antes de qualquer `await`.

        Sincrona de proposito: entre dois `await` nenhum outro handler roda,
        entao nada que chegue depois (uma VELOCIDADE, o proximo passo do
        EXPLORE) consegue passar na frente. Devolve o modo e o estado de
        patrulha anteriores.
        """
        atual = asyncio.current_task()
        self._comando_pendente = None
        for nome in ("_tarefa_comando", "_tarefa_follow"):
            tarefa = getattr(self, nome)
            # Nao cancela a si mesma: quem chama de dentro da tarefa (o
            # definir_modo_hold de uma chamada direta) morreria no meio.
            if tarefa is not None and tarefa is not atual and not tarefa.done():
                tarefa.cancel()
            if tarefa is not atual:
                setattr(self, nome, None)
        if self._chegar is not None:
            # o "chegar perto" acaba aqui tambem; o aviso sai em _anunciar_e_parar
            self._chegar_interrompido = self._chegar.get("origem", "")
            self._chegar = None
            self._chegar_espera_ate = time.monotonic() + CHEGAR_ESPERA_PARADO_S
            self._follow_distancia_cm = self._follow_distancia_padrao_cm
        anterior = self._modo
        # O modo muda ANTES do envio: o estado interno da navegacao nao pode
        # depender de o corpo estar plugado. Antes, se o send falhasse, o
        # operador mandava PARAR, nao via erro nenhum, e o robo continuava
        # registrado em FOLLOW/PATROL.
        self._modo = ModoNavegacao.HOLD
        self._velocidade_travada = True
        self._avisou_velocidade_travada = False
        # A missao acabou junto: estado velho (ex.: OBSERVAR) deixava a
        # varredura do chao suspensa para sempre e a cabeca sem dono
        # depois de um STOP no meio da pausa (auditoria 2026-12-15).
        estado_anterior = self._estado_patrulha
        self._estado_patrulha = EstadoPatrulha.ENCERRADA
        return anterior, estado_anterior

    async def _anunciar_e_parar(
        self, origem: str, anterior: ModoNavegacao, estado_anterior: EstadoPatrulha
    ) -> None:
        """STOP ao corpo PRIMEIRO; anunciar depois (auditoria geral
        2026-12-15: publish travado atrasava ou engolia o STOP)."""
        humana = origem in ORIGENS_HUMANAS_DE_PARADA
        logger.info("navegacao: PARAR (origem=%s, era %s)", origem, anterior.value)
        erro_stop = None
        try:
            await self._comm.send(DESTINO_HARDWARE, {"comando": "STOP"})
        except ErroComunicacao as erro:
            erro_stop = erro
            logger.warning("navegacao: STOP nao chegou ao corpo (origem=%s): %s", origem, erro)
        if estado_anterior is not EstadoPatrulha.ENCERRADA:
            await self._event_bus.publish(
                "navigation.patrulha_estado",
                {
                    "estado": EstadoPatrulha.ENCERRADA.value,
                    "anterior": estado_anterior.value,
                    "motivo": f"parada ({origem})",
                },
            )
        if (quem_pediu := self._chegar_interrompido) is not None:
            self._chegar_interrompido = None
            await self._event_bus.publish(
                "navigation.chegou_perto",
                {
                    "resultado": "interrompido",
                    "motivo": f"parado por {origem}",
                    "origem": quem_pediu,
                },
            )
        if anterior is not ModoNavegacao.HOLD:
            await self._event_bus.publish(
                "navigation.mode_changed", {"modo": ModoNavegacao.HOLD.value}
            )
        await self._event_bus.publish(
            "navigation.parar", {"origem": origem, "humana": humana}, prioridade=Prioridade.ALTA
        )
        if erro_stop is not None:
            await self._event_bus.publish(
                "navigation.error",
                {"acao": "STOP", "motivo": str(erro_stop)},
                prioridade=Prioridade.ALTA,
            )

    async def parar_tudo(self, origem: str) -> None:
        """Para TUDO: vaga, tarefa em curso, FOLLOW, Nav2 e o corpo.

        Antes de qualquer `await`: zera o comando pendente, cancela a tarefa de
        comando e o FOLLOW, poe em HOLD e trava a VELOCIDADE do Nav2. Depois
        publica `navigation.parar` {origem, humana} e manda STOP ao corpo.
        """
        anterior, estado_anterior = self._segurar_tudo()
        await self._anunciar_e_parar(origem, anterior, estado_anterior)

    def parar_ja(self, origem: str) -> asyncio.Task:
        """O mesmo `parar_tudo`, para quem NAO pode esperar o ACK do corpo.

        O handler do bus e o gancho do repasse (`ComunicacaoService`) chamam
        isto: a parte que segura tudo roda AQUI, na hora; o aviso e o STOP vao
        numa tarefa, para o bus e a recepcao do Notebook nao ficarem presos
        ate 1,5 s esperando o ACK de um corpo que talvez esteja fora.
        """
        anterior, estado_anterior = self._segurar_tudo()
        return disparar(
            self._anunciar_e_parar(origem, anterior, estado_anterior), "parar_tudo"
        )

    # ---------- MANUAL ----------

    async def executar_manual(
        self,
        comando: str,
        velocidade_percent: float | None = None,
        distancia_cm: float | None = None,
        graus: float | None = None,
    ) -> None:
        """Repassa um comando direto do usuario ao Hardware Core (Cap 12 s.3).

        MANUAL OBEDECE 100% (decisao do dono, 2026-08-18): comando do operador
        nunca e vetado por sensor. Ate 18/08 a checagem tatica (`_pode_avancar`)
        engolia o avanco com um STOP quando havia obstaculo frontal; agora o
        obstaculo vira evento de informacao e aviso no log - o comando passa.
        O piso continua sendo a parada reativa do Mega (EDR-0027).
        """
        if comando not in COMANDOS_MANUAIS:
            raise ErroNavegacao(f"comando manual desconhecido: {comando!r}")
        if comando == "STOP":
            # O STOP do operador e o ponto unico de parada, venha por onde
            # vier (2026-11-10) - nao um comando a mais repassado ao corpo.
            await self.parar_tudo("operador")
            return

        await self._mudar_modo(ModoNavegacao.MANUAL)

        if comando in COMANDOS_QUE_AVANCAM:
            if self._obstaculo_a_frente():
                # Informa sem vetar: o evento de obstaculo continua indo para
                # o dashboard e a IA, e o operador segue dirigindo.
                await self._publicar_obstaculo(f"manual:{comando}")
                logger.warning(
                    "manual:%s OBEDECIDO apesar de obstaculo frontal a %.0f cm "
                    "(seguranca em %.0f cm)",
                    comando,
                    self._distancia_frontal_atual_cm,
                    self._distancia_seguranca_frontal_cm,
                )
            elif self._obstaculo_no_lidar():
                await self._publicar_obstaculo(
                    f"manual:{comando}",
                    motivo="lidar_frontal",
                    distancia_cm=self._menor_distancia_lidar_frontal(),
                )
                logger.warning(
                    "manual:%s OBEDECIDO apesar de obstaculo no lidar frontal",
                    comando,
                )

        payload: dict[str, Any] = {"comando": comando}
        comando_de_movimento = comando in COMANDOS_DE_MOVIMENTO
        if comando_de_movimento:
            payload["velocidade_percent"] = velocidade_percent or self._velocidade_padrao
            await self._aguardar_ocioso()  # nao empilha comando de movimento sobre outro em andamento
        if comando == "MOVE_DISTANCE" and distancia_cm is not None:
            payload["distancia_cm"] = distancia_cm
        if comando in ("TURN_LEFT", "TURN_RIGHT") and graus is not None:
            payload["graus"] = max(0.0, min(float(graus), 360.0))
        await self._comm.send(DESTINO_HARDWARE, payload)

    # ---------- GIRAR (primitiva de manobra) ----------

    async def definir_velocidade(self, v_m_s: float, w_rad_s: float) -> None:
        """Velocidade continua do Nav2 -> CMD_VEL no firmware (2026-10-31).

        NAO espera o robo ficar ocioso, ao contrario do `executar_manual`: a
        10 Hz cada mensagem e a continuacao da anterior, e esperar faria o
        robo parar entre elas. Quem para e o proprio firmware, se as
        mensagens pararem de chegar por 0,5 s.

        RECUSADA DEPOIS DE UM STOP ate o proximo `navigation.goal` (2026-11-10,
        auditoria C1-01): ver `_velocidade_travada`.
        """
        if self._velocidade_travada:
            self._recusar_velocidade()
            return
        await self._mudar_modo(ModoNavegacao.MANUAL)
        await self._comm.send(
            DESTINO_HARDWARE,
            {"comando": "CMD_VEL", "v_m_s": float(v_m_s), "w_rad_s": float(w_rad_s)},
        )

    def _recusar_velocidade(self) -> None:
        """Registra a recusa: WARNING na primeira desde o STOP, DEBUG depois.

        O Nav2 manda 10 por segundo; avisar cada uma afogaria o log (o mesmo
        motivo do descarte silencioso do joystick em `_ao_receber_comando`).
        """
        registrar = logger.debug if self._avisou_velocidade_travada else logger.warning
        self._avisou_velocidade_travada = True
        registrar(
            "navegacao: VELOCIDADE recusada - houve STOP e nenhum navigation.goal novo desde entao"
        )

    async def girar(
        self, graus: float, sentido: str, velocidade_percent: float | None = None
    ) -> None:
        """Gira o robo no proprio eixo, um angulo finito.

        POR QUE ISTO NAO E `MANUAL` COM TURN_LEFT/TURN_RIGHT, que ja existe:
        `ControleManual` (prioridade 95) assina `navigation.comando` e assume
        o controle do maestro em QUALQUER comando com `acao: "MANUAL"` - foi
        feito assim para o joystick do dashboard. Se o desvio de obstaculo
        usasse esse verbo, o maestro concluiria que um operador humano pegou o
        joystick: ao liberar a vigilancia, o `ControleManual` seguraria o robo
        por mais 1,5s achando que alguem esta dirigindo, e a autonomia ficaria
        presa atras de um operador que nao existe.

        `GIRAR` e uma manobra da NAVEGACAO, nao do operador. Tambem nao mexe
        no modo (`self._modo`) de proposito: desviar de um obstaculo acontece
        DENTRO do modo que estiver valendo (PATROL, EXPLORE...), e nao deve
        derrubar a missao em andamento.

        Nao ha checagem de obstaculo frontal aqui, e isso e correto: girar no
        proprio eixo nao aproxima o robo de nada. A camada reativa do Mega
        continua sendo o piso - ela permite o giro apenas quando o unico
        motivo da parada e a frente (safety_manager.h, `giroPermitido`).
        """
        comando = SENTIDOS_DE_GIRO.get(str(sentido).upper())
        if comando is None:
            raise ErroNavegacao(
                f"sentido de giro desconhecido: {sentido!r} "
                f"(esperado um de {sorted(SENTIDOS_DE_GIRO)})"
            )
        await self._aguardar_ocioso()
        await self._comm.send(
            DESTINO_HARDWARE,
            {
                "comando": comando,
                "graus": abs(float(graus)),
                "velocidade_percent": velocidade_percent or self._velocidade_padrao,
            },
        )

    # ---------- GOTO / segmentos (base tambem usada pelo PATROL) ----------

    def parada_reflexo_ja(self, origem: str) -> None:
        """Parada de reflexo (contrato v2, passo 3): para o que anda AGORA.

        Diferente do HOLD: nao muda o modo, entao o plano que a IA calcular depois
        roda em seguida. Sincrono, como `_segurar_tudo`: apaga o proximo comando da
        fila e cancela o movimento em curso antes de qualquer outro.
        """
        if origem == "visao_chao" and not self.frente_desconhecida() and not self._obstaculo_a_frente():
            # DECISAO DO DONO (13/12/2026, 17:03): obstaculo so no chao e LiDAR com a
            # frente confirmada livre -> desviar devagar, sem parar. O movimento segue.
            logger.info("navegacao: chao com frente livre (LiDAR) - sem parada, segue o movimento")
            return
        self._comando_pendente = None
        for nome in ("_tarefa_comando", "_tarefa_follow"):
            tarefa = getattr(self, nome)
            if tarefa is not None and not tarefa.done():
                tarefa.cancel()
            setattr(self, nome, None)
        logger.warning("navegacao: PARADA DE REFLEXO (origem=%s) - movimento cancelado, modo mantido", origem)
        asyncio.create_task(self._anunciar_parada_reflexo(origem))

    async def _anunciar_parada_reflexo(self, origem: str) -> None:
        """A parte que espera: avisa o Nav2 para cancelar o goal e manda STOP ao corpo."""
        await self._event_bus.publish(
            "navigation.parar", {"origem": origem, "humana": False}, prioridade=Prioridade.ALTA
        )
        try:
            await self._comm.send(DESTINO_HARDWARE, {"comando": "STOP"})
        except ErroComunicacao as erro:
            logger.warning("navegacao: STOP do reflexo nao chegou ao corpo (origem=%s): %s", origem, erro)

    async def executar_plano_chao(self, passos) -> bool:
        """Plano de saida do obstaculo no chao (contrato v2): confere e executa.

        O Notebook ja conferiu; o Pi confere de novo, porque nao confia em quem
        manda. O giro usa `girar` (manobra da navegacao) e o andar usa
        `executar_goto` (segmento autonomo, com checagem de frente antes).
        Nao roda com o robo em HOLD: parado de proposito, por alguem.
        """
        plano = validar_plano(passos)
        if plano is None:
            logger.warning("navegacao: plano do chao RECUSADO (fora dos limites): %r", passos)
            return False

        async def andar(cm: int) -> bool:
            return await self.executar_goto(graus=0.0, distancia_cm=float(cm))

        concluido = await executar_plano(
            plano,
            girar=lambda graus, sentido: self.girar(graus, sentido),
            andar=andar,
            parado=lambda: self._modo is ModoNavegacao.HOLD,
        )
        logger.info("navegacao: plano do chao %s", "concluido" if concluido else "interrompido")
        return concluido

    async def desviar(self, lado: str, mm: float) -> bool:
        """Desloca o robo `mm` milimetros para o lado e volta ao rumo (2026-11-01).

        Robo diferencial nao anda de lado: gira 90 graus para o lado, anda o
        deslocamento e gira 90 de volta. A IA escolhe o lado e o quanto (o
        retrato da o desvio minimo em mm); aqui so se cumpre. O trecho reto e
        um GOTO, entao obstaculo no meio encerra o trecho e devolve a decisao.
        """
        lado = str(lado).upper()
        if lado not in SENTIDOS_DE_GIRO:
            raise ErroNavegacao(f"lado de desvio desconhecido: {lado!r}")
        volta = "DIREITA" if lado == "ESQUERDA" else "ESQUERDA"

        # O VOLANTE E DO OPERADOR NO MANUAL (2026-11-26). A camera do chao
        # pede o desvio direto aqui, por fora do maestro - e o PARAR humano
        # poe o maestro em MANUAL. Em 22/11 18:44 o desvio saiu assim,
        # depois de varios PARAR do dono.
        if self._modo_controle == "manual":
            logger.warning(
                "desvio pela %s NAO feito: modo manual, o volante e do operador", lado.lower()
            )
            return await self._fim_do_desvio(lado, mm, False, "modo manual")

        # CADA PASSO CONFERE O ANTERIOR (2026-11-26). O trecho reto so faz
        # sentido DEPOIS do giro: mandado com o robo ainda girando (a espera
        # antiga, pelo estado, voltava antes do aviso do corpo chegar), o
        # firmware troca o giro pelo avanco, e giro que falhou (roda travada) deixa o
        # robo de frente para o que ele desviava. Nos dois casos os 40 cm
        # saiam PARA A FRENTE (22/11).
        self._roda_travada = False
        await self.girar(90.0, lado)
        desfecho = self._desfecho_movimento(await self._aguardar_movimento_terminar())
        if desfecho["resultado"] != "funcionou":
            logger.warning(
                "desvio pela %s: o giro nao se completou (%s) - nao ando o trecho reto",
                lado.lower(), desfecho["motivo"],
            )
            await self._comm.send(DESTINO_HARDWARE, {"comando": "STOP"})
            return await self._fim_do_desvio(lado, mm, False, f"giro: {desfecho['motivo']}")

        # O TRECHO CABE NO ESPACO QUE EXISTE (25/12/2026, 19:05). O lado era
        # aceito com 35 cm livres, mas 35 cm de trecho pedem 35 + a folga da
        # frente: ele girava, era recusado e desgirava no mesmo lugar.
        await asyncio.sleep(ESPERA_VARREDURA_APOS_GIRO_S)
        trecho_cm = abs(mm) / 10.0
        if not self.frente_desconhecida():
            trecho_cm = min(
                trecho_cm,
                self._distancia_frontal_atual_cm - self._distancia_seguranca_frontal_cm,
            )
        completou = False
        if trecho_cm >= DESVIO_LATERAL_MINIMO_CM:
            # Recusa aqui dentro nao pode abrir OUTRO desvio no meio deste.
            ja_desviando, self._desviando = self._desviando, True
            try:
                completou = await self.executar_goto(graus=0.0, distancia_cm=trecho_cm)
            finally:
                self._desviando = ja_desviando
        else:
            logger.info("desvio pela %s: sem espaco para o trecho lateral", lado.lower())
        await self.girar(90.0, volta)
        await self._aguardar_movimento_terminar()
        return await self._fim_do_desvio(lado, mm, completou, "" if completou else "trecho reto")

    async def _fim_do_desvio(self, lado: str, mm: float, completou: bool, motivo: str) -> bool:
        await self._event_bus.publish(
            "navigation.desvio",
            {"lado": lado, "mm": abs(mm), "completou": completou, "motivo": motivo},
        )
        return completou

    async def executar_goto(
        self, graus: float, distancia_cm: float, velocidade_percent: float | None = None
    ) -> bool:
        """Um unico segmento planejado: opcionalmente gira, escaneia a frente
        (Cap 12 s.4: "antes de cada segmento: SCAN_FRONT") e anda a distancia
        pedida - abortando se houver obstaculo. Retorna True se completou."""
        await self._mudar_modo(ModoNavegacao.GOTO)
        await self._event_bus.publish(
            "navigation.plan_created", {"graus": graus, "distancia_cm": distancia_cm}
        )
        return await self._executar_segmento(graus, distancia_cm, velocidade_percent)

    def _lado_mais_livre(self) -> str | None:
        """Lado com mais espaco livre para desviar (>= 35 cm), ou None."""
        if not self._setores_lidar:
            return None

        def medida(centro_alvo: float) -> float | None:
            medidas = []
            for setor in self._setores_lidar:
                distancia = setor.get("distancia_cm")
                if distancia is None:
                    continue
                centro = (float(setor.get("inicio_graus", 0.0))
                          + float(setor.get("fim_graus", 0.0))) / 2.0
                if abs(centro - centro_alvo) <= 45.0:
                    medidas.append(float(distancia))
            return min(medidas) if medidas else None

        livres = {}
        esquerda = medida(0.0)
        direita = medida(180.0)
        if esquerda is not None and esquerda >= DESVIO_LATERAL_LIVRE_CM:
            livres["ESQUERDA"] = esquerda
        if direita is not None and direita >= DESVIO_LATERAL_LIVRE_CM:
            livres["DIREITA"] = direita
        if not livres:
            return None
        return max(livres, key=livres.get)

    def _frente_apos_segmento_bloqueada(self, distancia_cm: float) -> bool:
        """True se andar `distancia_cm` deixaria a parada final abaixo do limite.

        DECISAO DO DONO (13/12/2026): a trava vale para a parada FINAL, nao so para a
        distancia de agora (o caso de 17:34: 35,7 cm com segmento de 15 cm)."""
        return (self._distancia_frontal_atual_cm - distancia_cm) < self._distancia_seguranca_frontal_cm

    async def _executar_segmento(
        self, graus: float, distancia_cm: float, velocidade_percent: float | None
    ) -> bool:
        # DECISOES DO DONO (13/12/2026): durante o mapeamento so o Nav2 comanda o
        # movimento, e nunca avancar com obstaculo a menos de min_front_distance_cm.
        if self._mapeando:
            logger.info("segmento: recusado - mapeamento em curso (so o Nav2 anda)")
            return False
        if distancia_cm > 0 and not self.frente_desconhecida() and self._frente_apos_segmento_bloqueada(distancia_cm):
            logger.warning("segmento: recusado - obstaculo a %.0f cm na frente",
                           self._distancia_frontal_atual_cm)
            await self._comm.send(DESTINO_HARDWARE, {"comando": "STOP"})
            await self._publicar_obstaculo(
                contexto="segmento", motivo="obstaculo_frontal",
                distancia_cm=self._distancia_frontal_atual_cm,
            )
            await self._event_bus.publish(
                "navigation.movimento_recusado",
                {"motivo": "obstaculo_frontal",
                 "distancia_frente_cm": self._distancia_frontal_atual_cm,
                 "distancia_pedida_cm": distancia_cm},
                prioridade=Prioridade.ALTA,
            )
            # DECISAO DO DONO (13/12/2026): desviar, nao so parar. Vai para o lado
            # mais livre (>= 35 cm); sem lado livre, a IA decide.
            lado = self._lado_mais_livre()
            if lado is not None and not self._desviando:
                self._desviando = True
                try:
                    # Contornou: agora sim o "em frente" que foi pedido, uma
                    # vez so (regra de ouro 4: desvia E SEGUE).
                    if await self.desviar(lado=lado, mm=DESVIO_LATERAL_MM):
                        await asyncio.sleep(ESPERA_VARREDURA_APOS_GIRO_S)
                        return await self._executar_segmento(
                            graus, distancia_cm, velocidade_percent
                        )
                finally:
                    self._desviando = False
            return False
        velocidade = velocidade_percent or self._velocidade_padrao
        await self._event_bus.publish(
            "navigation.segment_started", {"graus": graus, "distancia_cm": distancia_cm}
        )

        # `_aguardar_ocioso` ja queimou o timeout inteiro de 10s em producao
        # antes (86 vezes num log so, pelo impasse do bus corrigido em 28/07).
        # Medir aqui o que ele custou impede que isso volte sem ninguem ver.
        _inicio_espera = time.monotonic()
        await self._aguardar_ocioso()  # segmento anterior (ou giro) pode ainda estar em execucao
        _espera_s = time.monotonic() - _inicio_espera
        if _espera_s > 1.0:
            logger.warning(
                "segmento: esperei %.1fs o Mega ficar ocioso (estado=%s)",
                _espera_s,
                self._estado_hardware,
            )

        if graus:
            comando_giro = "TURN_RIGHT" if graus > 0 else "TURN_LEFT"
            await self._comm.send(
                DESTINO_HARDWARE,
                {"comando": comando_giro, "graus": abs(graus), "velocidade_percent": velocidade},
            )
            await self._aguardar_ocioso()  # so escaneia/anda depois do giro terminar de verdade

        confirmado_pela_varredura = False
        if self._scan_antes_de_segmento:
            leituras = await self._escanear_a_frente()
            if self._obstaculo_na_varredura(leituras):
                distancias_validas = [
                    leitura["distancia_cm"]
                    for leitura in leituras
                    if leitura.get("angulo") in ANGULOS_FRONTAIS and leitura.get("valida")
                ]
                await self._comm.send(DESTINO_HARDWARE, {"comando": "STOP"})
                await self._publicar_obstaculo(
                    contexto="segmento",
                    motivo="obstaculo_frontal",
                    distancia_cm=min(distancias_validas),
                )
                return False
            confirmado_pela_varredura = self._varredura_confirma_frente_livre(leituras)

        # Varredura que MEDIU espaco ja e a olhada que `_pode_avancar` faria -
        # nao se paga 2,1s de scan duas vezes seguidas. Caso contrario (nada
        # medido, ou `patrol_scan_before_segment` desligado na config) vale a
        # checagem completa, que trata o "nao sei" em vez de o tomar por
        # "livre".
        if not confirmado_pela_varredura and not await self._pode_avancar("segmento"):
            return False

        logger.info(
            "segmento: mandando MOVE_DISTANCE %.0f cm a %s%%", distancia_cm, velocidade
        )
        self._roda_travada = False
        await self._comm.send(
            DESTINO_HARDWARE,
            {"comando": "MOVE_DISTANCE", "distancia_cm": distancia_cm, "velocidade_percent": velocidade},
        )
        # "COMPLETADO" PASSA A SIGNIFICAR COMPLETADO (2026-08-04).
        #
        # Este evento saia logo apos o `send`, e o `send` so garante o ACK - que
        # diz que o comando CHEGOU, nao que o robo andou. O firmware executa
        # MOVE_DISTANCE de forma assincrona (ver INTERVALO_CHECAGEM_OCIOSO_S),
        # entao `segment_completed` era publicado com o robo ainda parado, no
        # instante em que o movimento MAL COMECOU.
        #
        # Quem consome pela palavra - diario, interface, quem for medir trecho
        # percorrido - lia um segmento pronto que ainda nao existia. Um evento
        # que mente e pior que um evento que falta: o segundo se percebe.
        #
        # Nao custa tempo novo: o proximo passo do EXPLORE ja esperava aqui de
        # qualquer jeito (`_escanear_a_frente` espera ficar ocioso desde hoje),
        # e o PATROL ja esperava no inicio do segmento seguinte. A espera so
        # mudou de lugar - e agora o evento sai na hora certa.
        terminou = await self._aguardar_ocioso()
        await self._event_bus.publish(
            "navigation.segment_completed",
            {"graus": graus, "distancia_cm": distancia_cm, **self._desfecho_movimento(terminou)},
        )
        return True

    # ---------- PATROL ----------

    async def executar_patrol(self, rota: list[dict[str, Any]]) -> None:
        """Percorre uma rota (lista de segmentos), com nova tentativa
        limitada por segmento quando um obstaculo interrompe (Cap 12 s.4).

        Ciclo fechado (Camada 6): depois de UMA falha de avanco, o degrau
        pergunta "a mesma situacao ja falhou varias vezes na janela?" - e se
        sim, NAO repete o erro: aborta a rota e publica
        `navigation.obstacle_recorrente` (o relato para o dono) em vez de
        continuar batendo de frente. O limite por segmento (`obstacle_retry_max`)
        continua cuidando da rajada de tentativas em segundos; este degrau
        cuida do episodio que se repete ao longo dos minutos.
        """
        await self._mudar_modo(ModoNavegacao.PATROL)
        for segmento in rota:
            tentativas = 0
            concluido = False
            repeticoes = 0
            while not concluido and tentativas < self._tentativas_obstaculo_max:
                concluido = await self._executar_segmento(
                    segmento.get("graus", 0.0),
                    segmento.get("distancia_cm", 0.0),
                    segmento.get("velocidade_percent"),
                )
                tentativas += 1
                if not concluido:
                    repeticoes = await self._avancar_repetidamente_bloqueado()
                if not concluido and repeticoes >= self._recorrente_limite:
                    logger.warning(
                        "patrulha abortada: avancar ja falhou %d vezes na janela de %.0fs - nao vou repetir o erro",
                        repeticoes,
                        self._recorrente_janela_s,
                    )
                    await self._event_bus.publish(
                        "navigation.obstacle_recorrente",
                        {
                            "situacao": "avancar",
                            "repeticoes": repeticoes,
                            "janela_s": self._recorrente_janela_s,
                            "limite": self._recorrente_limite,
                        },
                    )
                    return
            if not concluido:
                logger.warning(
                    "Segmento de patrulha abortado apos %d tentativas: %s", tentativas, segmento
                )
                return
        await self._mudar_modo(ModoNavegacao.HOLD)

    async def _avancar_repetidamente_bloqueado(self) -> int:
        """Quantas vezes a situacao de avancar ja falhou na janela.

        O degrau do ciclo fechado: em vez de repetir o erro de frente, o robo
        para e reporta. Falha da consulta (memoria fora, banco travado) devolve
        0 - o comportamento segue o padrao (repetir), porque preferir avancar
        com duvida de memoria e melhor do que parar por um banco ausente.
        Consulta nao injetada = degrau desligado (0).
        """
        if self._consultar_repeticoes is None:
            return 0
        try:
            return int(await self._consultar_repeticoes("avancar", self._recorrente_janela_s) or 0)
        except Exception:
            logger.exception(
                "falha ao consultar repeticoes de avanco - seguindo o comportamento padrao"
            )
            return 0

    # ---------- FOLLOW (versao minima - ver docstring do modulo) ----------

    async def iniciar_follow(self) -> None:
        """ME SIGA (2026-11-08): anda atras da pessoa mantendo ~80 cm.

        O FOLLOW anterior estava morto em tres pontos: esperava um `centro_x`
        que a visao nunca mandou (nunca girava), so mandava TURN (nunca andava)
        e, ao perder o alvo, chamava o SCAN_FRONT do radar que saiu do robo.

        Agora, a cada `FOLLOW_PERIODO_S`: a DIRECAO da pessoa vem da camera
        (centro da caixa + pan da cabeca, a mesma conta da ponte camera->LiDAR
        do estado do mundo) e a DISTANCIA vem do LiDAR nessa direcao. Sai um
        CMD_VEL: gira para centralizar e anda se ela estiver alem de
        `FOLLOW_DISTANCIA_CM`. A trava do LiDAR continua no enlace - pessoa ou
        movel a menos de 50 cm, o avanco e recusado.

        SEGUE QUALQUER PESSOA, A MAIS PERTO (a maior caixa). Em 28/07 ficou
        decidido seguir so quem ele reconhece - mas quem anda na frente do
        robo esta de COSTAS, sem rosto, e ele nunca andaria. Pedido do dono
        (08/11): "me siga".
        """
        await self._mudar_modo(ModoNavegacao.FOLLOW)
        #: Sessao do siga-me: resposta da IA de sessao velha nao vale.
        self._sessao_follow = getattr(self, "_sessao_follow", 0) + 1
        if self._chegar is not None:
            # um "me siga" (ou outro "chegar perto") tomou o lugar: quem
            # esperava o fim deste (o gesto "vem") nao fica preso ate o prazo
            await self._event_bus.publish(
                "navigation.chegou_perto",
                {
                    "resultado": "substituido",
                    "motivo": "outro pedido de seguir",
                    "origem": self._chegar.get("origem", ""),
                },
            )
        self._follow_distancia_cm = self._follow_distancia_padrao_cm
        self._chegar = None
        self._ultima_deteccao_follow_s = time.monotonic()
        self._alvo_follow = None
        self._alvo_lidar = None
        self._camera_viu_em = None
        self._deteccoes_follow = 0
        self._decisao_follow = None
        self._perguntando_follow = False
        self._resumo_follow = {
            "inicio": time.monotonic(),
            "achou_em": None,
            "perdas": 0,
            "freios": 0,
            "decisoes": [],  # [(opcao, motivo, achou_depois)]
        }
        if self._tarefa_follow is not None and not self._tarefa_follow.done():
            self._tarefa_follow.cancel()
            try:
                await self._tarefa_follow
            except asyncio.CancelledError:
                pass
        self._tarefa_follow = disparar(self._laco_follow(), "follow")
        # CABECA PARA CIMA (teste de 08/11 16:38): com a camera a 45 cm do chao
        # e a cabeca nivelada, quem esta em pe perto do robo e so canela e pe -
        # o YOLO nao achou pessoa nenhuma em 10 s e ele desistiu. O tronco de
        # alguem a 1-2 m fica uns 20-30 graus acima.
        # O PAN FICA ONDE ESTA (2026-11-22 19:38): com a visao olhando a
        # pessoa, o pan 0 daqui a tirava do quadro - "cabeca: 'navegacao'
        # assume (antes: 'visao')" e 20 s procurando. So o tilt muda.
        await self._event_bus.publish(
            "motion.pan_tilt",
            {"pan": self._pan_follow_graus, "tilt": FOLLOW_TILT_GRAUS, "origem": "navegacao"},
        )
        logger.info("follow: comecando - sigo a pessoa mais perto a %.0f cm", self._follow_distancia_cm)

    async def iniciar_chegar_perto(self, origem: str = "") -> None:
        """Vai ate a pessoa que esta vendo e para a ~1 m (2026-11-17).

        Pedido do dono: "buscar estar proximo das pessoas e conversar". Quem
        pede: a IA ou a vontade de companhia (`impulsos.py`), e o gesto "vem
        ca" (`AtenderGesto`), que ate aqui andava 8 s as cegas para frente.
        """
        agora = time.monotonic()
        de_gente = origem == "gesto"
        if not de_gente and self._modo == ModoNavegacao.FOLLOW and self._chegar is None:
            # UM "ME SIGA" PEDIDO POR GENTE NAO E ATROPELADO pela IA (revisao
            # 17/11, C3): virar "chegar perto" o faria parar a 1 m e ir a HOLD.
            logger.info("chegar perto: estou seguindo alguem (me siga) - nao troco")
            await self._event_bus.publish(
                "navigation.chegou_perto",
                {"resultado": "ocupado", "motivo": "estou seguindo alguem", "origem": origem},
            )
            return
        if not de_gente and agora < self._chegar_espera_ate:
            # A IA decide a cada ciclo e a vontade continua alta ate alguem
            # conversar: sem isto ele iria de novo a cada decisao.
            logger.info(
                "chegar perto: espero mais %.0f s antes de ir de novo",
                self._chegar_espera_ate - agora,
            )
            await self._event_bus.publish(
                "navigation.chegou_perto",
                {"resultado": "recente", "motivo": "fui ha pouco", "origem": origem},
            )
            return
        await self.iniciar_follow()
        self._follow_distancia_cm = self._chegar_distancia_cm
        self._chegar = {"inicio": agora, "perto_desde": None, "origem": origem}
        logger.info(
            "chegar perto: indo ate a pessoa (para a %.0f cm; pedido por %s)",
            self._chegar_distancia_cm, origem or "?",
        )

    def _avaliar_chegar(self) -> tuple[str, str] | None:
        """(resultado, motivo) se o "chegar perto" acabou agora; senao None."""
        chegar = self._chegar
        if chegar is None:
            return None
        agora = time.monotonic()
        if agora - chegar["inicio"] > CHEGAR_PRAZO_S:
            return "desistiu", "demorei demais para chegar"
        if self._camera_viu_em is None:
            if agora - chegar["inicio"] > CHEGAR_ACHAR_S:
                return "desistiu", "nao achei a pessoa"
            return None
        alvo = self._direcao_follow()
        if alvo is None:
            if agora - self._camera_viu_em > CHEGAR_PERDER_S:
                return "desistiu", "perdi a pessoa de vista"
            return None
        distancia = alvo[1]
        if distancia is not None and distancia <= self._chegar_distancia_cm + CHEGAR_MARGEM_CM:
            chegar["perto_desde"] = chegar["perto_desde"] or agora
            if agora - chegar["perto_desde"] >= CHEGAR_FICAR_S:
                return "chegou", f"estou a {distancia:.0f} cm"
        else:
            chegar["perto_desde"] = None
        return None

    async def _encerrar_chegar(self, resultado: str, motivo: str) -> None:
        chegar = self._chegar or {}
        alvo = self._direcao_follow()
        self._chegar = None
        self._follow_distancia_cm = self._follow_distancia_padrao_cm
        self._chegar_espera_ate = time.monotonic() + (
            CHEGAR_INTERVALO_S if resultado == "chegou" else CHEGAR_ESPERA_DESISTIU_S
        )
        logger.info("chegar perto: %s (%s)", resultado, motivo)
        try:
            await self._comm.send(DESTINO_HARDWARE, {"comando": "STOP"})
        except Exception:
            logger.exception("chegar perto: STOP nao chegou ao corpo - saindo do modo mesmo assim")
        finally:
            await self._event_bus.publish(
                "navigation.chegou_perto",
                {
                    "resultado": resultado,
                    "motivo": motivo,
                    "origem": chegar.get("origem", ""),
                    "distancia_cm": None if alvo is None or alvo[1] is None else round(alvo[1]),
                    "segundos": round(time.monotonic() - chegar.get("inicio", time.monotonic()), 1),
                },
            )
            await self._mudar_modo(ModoNavegacao.HOLD)

    async def _ao_mover_cabeca_follow(self, evento: Evento) -> None:
        try:
            self._pan_follow_graus = float(evento.dados.get("pan", self._pan_follow_graus))
        except (TypeError, ValueError):
            pass

    async def _ao_ver_pessoa_follow(self, evento: Evento) -> None:
        if self._modo != ModoNavegacao.FOLLOW:
            return
        caixa = evento.dados.get("caixa") or ()
        if len(caixa) != 4:
            return
        agora = time.monotonic()
        largura = float(caixa[2]) - float(caixa[0])
        centro = (float(caixa[0]) + float(caixa[2])) / 2.0
        desvio = self._pan_follow_graus + (centro / LARGURA_QUADRO_PX - 0.5) * FOV_CAMERA_GRAUS
        anterior = self._alvo_follow
        # Varias pessoas no mesmo quadro: fica a maior caixa (a mais perto).
        if anterior is not None and agora - anterior[2] < MESMO_QUADRO_S and largura < anterior[1]:
            return
        self._alvo_follow = (desvio, largura, agora)
        self._ultima_deteccao_follow_s = agora
        sumida = self._camera_viu_em is None or agora - self._camera_viu_em > FOLLOW_IDADE_MAX_ALVO_S
        self._camera_viu_em = agora
        # Confirmacao nao atravessa perda (auditoria geral 2026-12-15):
        # depois de sumir, precisa ver 2 vezes de novo para avancar.
        self._deteccoes_follow = 1 if sumida else self._deteccoes_follow + 1
        resumo = self._resumo_follow
        if resumo and resumo.get("achou_em") is None:
            resumo["achou_em"] = agora - resumo["inicio"]
        if sumida and self._decisao_follow is not None and resumo.get("decisoes"):
            opcao, motivo, _ = resumo["decisoes"][-1]
            resumo["decisoes"][-1] = (opcao, motivo, True)
        if sumida:
            self._decisao_follow = None  # achou: a proxima perda pergunta de novo
        # A camera reancora o alvo do LiDAR: a distancia e a do LiDAR naquela
        # direcao, e dai em diante ele acompanha esse ponto.
        distancia = self._distancia_lidar_em(desvio)
        if distancia is not None:
            self._alvo_lidar = (desvio, distancia, agora)

    def _distancia_lidar_em(self, desvio_graus: float) -> float | None:
        """Menor raio do LiDAR em volta da direcao (graus no robo, + = direita)."""
        if self._raios_lidar is None or self._raios_recebido_em is None:
            return None
        if time.monotonic() - self._raios_recebido_em > IDADE_MAXIMA_VARREDURA_S:
            return None
        eixo = int(round(90.0 + desvio_graus))
        medidas = [
            self._raios_lidar[(eixo + d) % 360]
            for d in range(-FOLLOW_JANELA_LIDAR_GRAUS, FOLLOW_JANELA_LIDAR_GRAUS + 1)
        ]
        medidas = [m for m in medidas if m is not None]
        return min(medidas) if medidas else None

    def _rastrear_alvo_lidar(self) -> None:
        """Acompanha no LiDAR o ponto que a camera disse ser a pessoa.

        Procura, perto da ultima direcao e distancia, o raio mais parecido; o
        alvo passa a ser o centro do grupo de raios ali (as duas pernas viram
        um ponto so). Salto grande demais ou nada perto = nao e ela: o alvo do
        LiDAR fica parado e envelhece, e o laco passa a procurar.
        So vale com a camera tendo confirmado ha pouco - o LiDAR nao sabe o
        que e pessoa, so segue o que a camera apontou.
        """
        alvo = self._alvo_lidar
        raios = self._raios_lidar
        agora = time.monotonic()
        if alvo is None or raios is None or self._camera_viu_em is None:
            return
        if agora - self._camera_viu_em > FOLLOW_SO_LIDAR_MAX_S:
            return
        desvio0, distancia0, _ = alvo
        eixo0 = 90.0 + desvio0
        melhor: tuple[float, int, float] | None = None  # (custo, angulo, distancia)
        for delta in range(-FOLLOW_JANELA_RASTRO_GRAUS, FOLLOW_JANELA_RASTRO_GRAUS + 1):
            angulo = int(round(eixo0 + delta)) % 360
            r = raios[angulo]
            if r is None or abs(r - distancia0) > FOLLOW_SALTO_MAX_CM:
                continue
            custo = abs(r - distancia0) / 10.0 + abs(delta) / 5.0
            if melhor is None or custo < melhor[0]:
                melhor = (custo, angulo, r)
        if melhor is None:
            return
        _, angulo_achado, r_achado = melhor
        grupo = []
        for delta in range(-FOLLOW_JANELA_RASTRO_GRAUS, FOLLOW_JANELA_RASTRO_GRAUS + 1):
            angulo = int(round(eixo0 + delta)) % 360
            r = raios[angulo]
            if r is not None and abs(r - r_achado) <= FOLLOW_GRUPO_CM:
                grupo.append((eixo0 + delta, r))
        centro = sum(a for a, _ in grupo) / len(grupo)
        distancia = min(r for _, r in grupo)
        self._alvo_lidar = (centro - 90.0, distancia, agora)
        self._ultima_deteccao_follow_s = agora

    def _direcao_follow(self) -> tuple[float, float | None] | None:
        """(desvio, distancia) do alvo agora: LiDAR fresco, senao camera."""
        agora = time.monotonic()
        lidar = self._alvo_lidar
        if lidar is not None and agora - lidar[2] <= FOLLOW_IDADE_MAX_LIDAR_S:
            return lidar[0], lidar[1]
        camera = self._alvo_follow
        if camera is not None and agora - camera[2] <= FOLLOW_IDADE_MAX_ALVO_S:
            return camera[0], self._distancia_lidar_em(camera[0])
        return None

    def _pode_girar_follow(self) -> bool:
        """Girar no lugar e seguro: nada a menos de FOLLOW_GIRO_LIVRE_CM do LiDAR.

        Os cantos do corpo (39 x 30 cm, LiDAR 8 cm atras da frente) passam a
        ~21-29 cm dele no giro - movel mais perto que isso e raspado.
        """
        raios = self._raios_lidar
        if not raios:
            return False
        medidos = [r for r in raios if r is not None]
        return bool(medidos) and min(medidos) > FOLLOW_GIRO_LIVRE_CM

    def _velocidade_follow(self) -> tuple[float, float]:
        """(v m/s, w rad/s) para agora. w > 0 gira para a ESQUERDA (firmware).

        PRIMEIRO ACHAR, DEPOIS SEGUIR (dono, 08/11) - e sem bater:
        - so AVANCA com a camera vendo a pessoa AGORA e confirmada (duas
          deteccoes). O LiDAR sozinho so faz girar: ele nao sabe o que e
          pessoa e ja grudou num movel;
        - freio PROPRIO de FOLLOW_FREIO_CM no corredor a frente, que vale em
          qualquer modo - no MANUAL a trava do enlace cai para 15 cm, e foi
          assim que ele bateu nos moveis seguindo;
        - nao gira com algo perto dos cantos do corpo.
        """
        agora = time.monotonic()
        alvo = self._direcao_follow()
        if alvo is None:
            # NAO ACHO A PESSOA: quem decide e a IA, com o contexto pronto
            # (`_perguntar_ia_follow`). Ate ela responder - ou se nao responder
            # - ele ESPERA parado. O giro so acontece se ela mandar procurar e
            # se nao houver nada encostado (reflexo).
            decisao = self._decisao_follow
            if decisao is None:
                return 0.0, 0.0
            opcao = decisao[0]
            if opcao in ("procurar_esquerda", "procurar_direita") and self._pode_girar_follow():
                w = FOLLOW_W_PROCURA_RAD_S
                return 0.0, (w if opcao == "procurar_esquerda" else -w)
            return 0.0, 0.0
        desvio, distancia = alvo
        w = 0.0
        if abs(desvio) > FOLLOW_ZONA_MORTA_GRAUS and self._pode_girar_follow():
            w = max(-FOLLOW_W_MAX_RAD_S, min(FOLLOW_W_MAX_RAD_S, -FOLLOW_KP_W * math.radians(desvio)))
        v = 0.0
        camera_agora = (
            self._camera_viu_em is not None and agora - self._camera_viu_em <= FOLLOW_IDADE_MAX_ALVO_S
        )
        confirmada = self._deteccoes_follow >= FOLLOW_CONFIRMAR_DETECCOES
        if (
            camera_agora
            and confirmada
            and distancia is not None
            and abs(desvio) <= FOLLOW_ANDA_ATE_GRAUS
            and distancia > self._follow_distancia_cm
        ):
            livre = livre_na_direcao(self._raios_lidar, 90.0, self._meia_largura_desvio_cm)
            if livre is None:
                # SEM ECO NAO E PAREDE (dono, 2026-12-15: "simplesmente nao
                # funciona"): em sala aberta a janela da frente volta sem
                # eco, livre_na_direcao diz "nao sei" e o avanco nunca
                # saia. A pessoa foi MEDIDA pelo LiDAR a `distancia`: ela
                # e o limite do avanco, com o freio por cima.
                livre = distancia
            if livre <= FOLLOW_FREIO_CM + FOLLOW_FOLGA_FREIO_CM and self._resumo_follow:
                self._resumo_follow["freios"] = self._resumo_follow.get("freios", 0) + 1
            if livre > FOLLOW_FREIO_CM + FOLLOW_FOLGA_FREIO_CM:
                v = min(
                    FOLLOW_V_MAX_M_S,
                    (distancia - self._follow_distancia_cm) / 100.0 * FOLLOW_V_MAX_M_S,
                    (livre - FOLLOW_FREIO_CM) / 100.0 * FOLLOW_V_MAX_M_S,
                )
        return round(v, 3), round(w, 3)

    async def _laco_follow(self) -> None:
        try:
            while self._modo == ModoNavegacao.FOLLOW:
                if (fim := self._avaliar_chegar()) is not None:
                    await self._encerrar_chegar(*fim)
                    return
                # Ainda procurando a primeira vez: mais paciencia (uma volta
                # devagar); depois de achada, o timeout normal de perda.
                limite = (
                    FOLLOW_PROCURA_MAX_S if self._camera_viu_em is None else self._follow_lost_timeout_s
                )
                if time.monotonic() - self._ultima_deteccao_follow_s > limite:
                    await self._perdi_o_alvo_follow()
                    return
                if self._direcao_follow() is None and self._chegar is None:
                    agora = time.monotonic()
                    decisao = self._decisao_follow
                    if decisao is not None and decisao[0] == "desistir":
                        await self._perdi_o_alvo_follow()
                        return
                    vencida = decisao is not None and agora - decisao[2] > FOLLOW_REDECIDIR_S
                    if (decisao is None or vencida) and not self._perguntando_follow:
                        if decisao is None and self._camera_viu_em is not None:
                            self._resumo_follow["perdas"] = self._resumo_follow.get("perdas", 0) + 1
                        self._perguntando_follow = True
                        disparar(self._perguntar_ia_follow(self._sessao_follow), "follow_pergunta_ia")
                v, w = self._velocidade_follow()
                ciclo = getattr(self, "_ciclo_follow", 0) + 1
                self._ciclo_follow = ciclo
                if ciclo % 5 == 0:  # 1x por segundo: onde acho que a pessoa esta
                    alvo = self._direcao_follow()
                    fonte = (
                        "procurando" if alvo is None
                        else "lidar" if self._alvo_lidar and time.monotonic() - self._alvo_lidar[2] <= FOLLOW_IDADE_MAX_LIDAR_S
                        else "camera"
                    )
                    logger.info(
                        "follow: %s %s -> v=%.2f m/s w=%.2f rad/s",
                        fonte,
                        "" if alvo is None else f"{alvo[0]:+.0f} graus a {alvo[1] or 0:.0f} cm",
                        v, w,
                    )
                try:
                    await self._comm.send(
                        DESTINO_HARDWARE, {"comando": "CMD_VEL", "v_m_s": v, "w_rad_s": w}
                    )
                except ErroComunicacao as erro:
                    # A trava recusou o avanco (pessoa/movel perto): so gira.
                    logger.debug("follow: avanco recusado (%s) - so girando", erro)
                    try:
                        await self._comm.send(
                            DESTINO_HARDWARE, {"comando": "CMD_VEL", "v_m_s": 0.0, "w_rad_s": w}
                        )
                    except ErroComunicacao as erro_giro:
                        # Sem este aviso o robo segue com o ultimo comando e ninguem sabe.
                        logger.warning("follow: giro/parada NAO chegou ao corpo (%s)", erro_giro)
                await asyncio.sleep(FOLLOW_PERIODO_S)
        except asyncio.CancelledError:
            pass

    async def _perdi_o_alvo_follow(self) -> None:
        if self._chegar is not None:
            # "chegar perto" que perdeu a pessoa desiste calado - sem o
            # target_lost do "me siga" (que vira experiencia de seguir)
            await self._encerrar_chegar("desistiu", "perdi a pessoa de vista")
            return
        logger.info("follow: perdi a pessoa ha %.0f s - parando", self._follow_lost_timeout_s)
        try:
            await self._comm.send(DESTINO_HARDWARE, {"comando": "STOP"})
        except Exception:
            # Sair de FOLLOW importa mais que o aviso ao corpo (o firmware para
            # sozinho sem CMD_VEL em 0,5 s).
            logger.exception("follow: STOP nao chegou ao perder o alvo - saindo do modo mesmo assim")
        finally:
            # Perder a pessoa e o FIM do "me siga": o desfecho e falha, mesmo que
            # ela tenha sido vista antes (2026-12-12 21:29:41 saiu "funcionou").
            # A regra de `funcionou` do resumo vale so para a escolha da IA.
            resumo = self._resumo_para_experiencia()
            if resumo:
                resumo["funcionou"] = False
            await self._event_bus.publish("navigation.target_lost", resumo)
            await self._mudar_modo(ModoNavegacao.HOLD)

    def _contexto_follow(self, experiencias: list[dict]) -> str:
        """O que a IA precisa para decidir, PRONTO - ela nao consulta nada."""
        agora = time.monotonic()
        linhas = ["ESTOU SEGUINDO UMA PESSOA (ela me pediu: 'me siga') E NAO A ESTOU VENDO AGORA."]
        ultimo = self._alvo_lidar or self._alvo_follow
        if self._camera_viu_em is None:
            linhas.append("- ainda nao achei a pessoa desde que ela pediu.")
        elif ultimo is not None:
            lado = "a frente" if abs(ultimo[0]) < 10 else (
                f"{abs(ultimo[0]):.0f} graus a {'direita' if ultimo[0] > 0 else 'esquerda'}"
            )
            dist = self._distancia_lidar_em(ultimo[0]) if len(ultimo) < 2 else ultimo[1]
            linhas.append(
                f"- vi a pessoa pela ultima vez ha {agora - self._camera_viu_em:.0f} s, {lado}"
                + (f", a uns {dist:.0f} cm" if isinstance(dist, (int, float)) and dist > 0 else "")
                + "."
            )
        livres = []
        for nome, eixo in (("frente", 90.0), ("esquerda", 0.0), ("direita", 180.0), ("tras", 270.0)):
            livre = livre_na_direcao(self._raios_lidar, eixo, self._meia_largura_desvio_cm)
            livres.append(f"{nome} {'sem medida' if livre is None else f'{livre:.0f} cm'}")
        linhas.append("- espaco livre em volta (LiDAR): " + ", ".join(livres) + ".")
        linhas.append(
            "- posso girar no lugar agora: " + ("sim" if self._pode_girar_follow() else "NAO, tem algo encostado") + "."
        )
        r = self._resumo_follow or {}
        if r:
            partes = [f"estou nisto ha {agora - r.get('inicio', agora):.0f} s"]
            if r.get("achou_em") is not None:
                partes.append(f"achei a pessoa em {r['achou_em']:.0f} s")
            partes.append(f"perdi {r.get('perdas', 0)} vez(es)")
            for opcao, _motivo, achou in r.get("decisoes", [])[-3:]:
                partes.append(f"decidi '{opcao}' e {'achei' if achou else 'nao achei'}")
            linhas.append("- nesta tentativa: " + "; ".join(partes) + ".")
        if experiencias:
            linhas.append("- como foram as ultimas vezes que segui alguem:")
            for e in experiencias[:5]:
                linhas.append(
                    f"  * [{e.get('resultado', '?')}] {e.get('o_que_aconteceu', '')}"
                    + (f" | funcionou: {e['o_que_funcionou']}" if e.get("o_que_funcionou") else "")
                    + (f" | falhou: {e['o_que_falhou']}" if e.get("o_que_falhou") else "")
                )
        linhas.append(
            "Escolha: procurar_esquerda ou procurar_direita (giro devagar no lugar), "
            "esperar (fico parado olhando) ou desistir (paro de seguir)."
        )
        return "\n".join(linhas)

    async def _perguntar_ia_follow(self, sessao: int | None = None) -> None:
        """Pergunta a IA o que fazer sem a pessoa a vista. Sem resposta: espera."""
        try:
            experiencias: list[dict] = []
            if self._consultar_experiencias is not None:
                try:
                    experiencias = await self._consultar_experiencias("seguir_pessoa", 5)
                except Exception:
                    logger.debug("follow: experiencias indisponiveis", exc_info=True)
            contexto = self._contexto_follow(experiencias)
            opcao, motivo = "esperar", "IA sem resposta"
            try:
                resposta = await self._comm.request(
                    "mission_core",
                    {
                        "comando": "behavior.aconselhar",
                        "contexto": contexto,
                        "opcoes": list(OPCOES_FOLLOW),
                        "seguranca_ativa": False,
                    },
                    timeout_s=FOLLOW_TIMEOUT_IA_S,
                )
                escolha = resposta.payload.get("comportamento") if resposta.payload.get("ok") else None
                if escolha in OPCOES_FOLLOW:
                    opcao, motivo = escolha, str(resposta.payload.get("motivo", ""))
            except Exception:
                logger.debug("follow: IA indisponivel - espero", exc_info=True)
            if self._modo != ModoNavegacao.FOLLOW or (
                sessao is not None and sessao != getattr(self, "_sessao_follow", 0)
            ):
                return
            self._decisao_follow = (opcao, motivo, time.monotonic())
            if self._resumo_follow is not None:
                self._resumo_follow.setdefault("decisoes", []).append((opcao, motivo, False))
            logger.info("follow: IA decidiu '%s' (%s)", opcao, motivo)
        finally:
            self._perguntando_follow = False

    def _resumo_para_experiencia(self) -> dict:
        """O que aconteceu nesta tentativa, para a tabela de experiencias."""
        r = self._resumo_follow or {}
        if not r:
            return {}
        duracao = time.monotonic() - r.get("inicio", time.monotonic())
        achou = r.get("achou_em")
        aconteceu = (
            f"segui por {duracao:.0f} s; "
            + (f"achei a pessoa em {achou:.0f} s" if achou is not None else "nao achei a pessoa")
            + f"; perdi {r.get('perdas', 0)} vez(es); freei por obstaculo {r.get('freios', 0)} vez(es)"
        )
        boas = [f"'{o}' ({m})" for o, m, ok in r.get("decisoes", []) if ok]
        ruins = [f"'{o}' ({m})" for o, m, ok in r.get("decisoes", []) if not ok]
        return {
            "o_que_aconteceu": aconteceu,
            "o_que_funcionou": ("decidi " + ", ".join(boas) + " e achei de novo") if boas else "",
            "o_que_falhou": ("decidi " + ", ".join(ruins) + " e nao achei") if ruins else (
                "" if achou is not None else "nao achei a pessoa"
            ),
            "funcionou": achou is not None and r.get("perdas", 0) <= len(boas),
        }

    async def executar_explore(self) -> None:
        """Explora um trecho DESVIANDO sozinho (2026-11-01).

        Cada passo olha o LiDAR que ja esta na memoria e decide (ver
        `desvio_local.escolher_passo`): avanca o que cabe, gira para a
        direcao mais aberta, ou - quando nenhuma direcao tem espaco -
        RECUPERA (EDR-0039): olha os lados, recua se a re estiver livre,
        gira para a direcao mais aberta e tenta de novo. So encerra e
        avisa a IA depois de esgotar as tentativas de recuperacao sem
        avancar. A IA escolhe EXPLORAR; o desvio e a recuperacao sao daqui.

        Ate esta data o trecho andava reto 30 cm por passo sem conferir se
        cabiam 30 cm, e chamava o radar de servo que saiu do robo
        (`SCAN_FRONT`): cada passo esperava 3 s por uma resposta que nunca
        vinha. Com 25,7 cm livres ele mandou 30 e bateu na comoda (log de
        01/11 16:20); a IA mandou explorar de novo e ele bateu na parede.
        """
        logger.info("explore: comecando - desvio local pelo LiDAR")
        await self._mudar_modo(ModoNavegacao.EXPLORE)
        await self._mudar_estado_patrulha(EstadoPatrulha.ANDAR_VARRER, "trecho comecou")
        #: Avancos desde a ultima pausa de observacao (EDR-0039, fatia 3).
        avancos_desde_observar = 0
        #: Ja alinhou desde o ultimo avanco? Alinha no maximo UMA vez entre dois
        #: avancos - senao o ruido da parede vira um vai-e-vem sem sair do lugar.
        alinhou = False
        #: Recuperacoes seguidas sem avancar (EDR-0039). Avancar zera: o que
        #: conta e ficar preso, nao o total de manobras do trecho.
        recuperacoes_sem_avanco = 0

        for passo in range(1, SEGMENTOS_POR_EXPLORE + 1):
            # O TRECHO E INTERROMPIVEL A CADA PASSO (2026-07-30): joystick ou
            # comando novo que chegou na vaga encerra o trecho aqui. STOP e
            # HOLD nem esperam o passo: cancelam esta tarefa na hora
            # (`parar_tudo`, 2026-11-10).
            if self._comando_pendente is not None:
                logger.info(
                    "explore: comando %r chegou - encerrando o trecho no passo %d",
                    self._comando_pendente.get("acao"),
                    passo,
                )
                await self._mudar_estado_patrulha(
                    EstadoPatrulha.ENCERRADA, "comando novo chegou"
                )
                return

            idade = (
                None
                if self._raios_recebido_em is None
                else time.monotonic() - self._raios_recebido_em
            )
            if idade is None or idade > IDADE_MAXIMA_VARREDURA_S:
                logger.warning(
                    "explore: sem varredura recente do LiDAR (idade %s) - nao ando as cegas",
                    "nenhuma" if idade is None else f"{idade:.1f}s",
                )
                await self._publicar_obstaculo(contexto="explore", motivo="frente_desconhecida")
                await self._mudar_estado_patrulha(
                    EstadoPatrulha.PARAR_SEGURO, "LiDAR sem leitura recente"
                )
                return

            decisao = escolher_passo(
                self._raios_lidar,
                limite_cm=self._limite_desvio_cm,
                passo_max_cm=DISTANCIA_SEGMENTO_EXPLORE_CM,
                meia_largura_cm=self._meia_largura_desvio_cm,
            )
            logger.info(
                "explore: passo %d/%d - %s %s (%s)",
                passo,
                SEGMENTOS_POR_EXPLORE,
                decisao.acao,
                "" if decisao.valor is None else f"{decisao.valor:.0f}",
                decisao.motivo,
            )

            if decisao.acao == AVANCAR:
                # ALINHAR ANTES DE ANDAR (2026-11-08, dono: "auto alinhamento"):
                # paralelo a parede e, num corredor, para o meio. Ver
                # desvio_local.ajuste_de_rumo.
                ajuste = None if alinhou else ajuste_de_rumo(self._raios_lidar)
                if ajuste is not None:
                    giro, motivo = ajuste
                    logger.info("explore: alinhando %+.0f graus antes de avancar (%s)", giro, motivo)
                    await self._girar_explore(giro)
                    alinhou = True
                    continue
                alinhou = False
                await self._olhar_para(0.0)
                if not await self._avancar_explore(decisao.valor):
                    await self._mudar_estado_patrulha(
                        EstadoPatrulha.PARAR_SEGURO, "avanco recusado"
                    )
                    return
                recuperacoes_sem_avanco = 0
                avancos_desde_observar += 1
                if (
                    self._patrulha_observar_a_cada > 0
                    and avancos_desde_observar >= self._patrulha_observar_a_cada
                    and passo < SEGMENTOS_POR_EXPLORE
                ):
                    avancos_desde_observar = 0
                    await self._observar_patrulha()
            elif decisao.acao == GIRAR:
                await self._mudar_estado_patrulha(EstadoPatrulha.DESVIAR, decisao.motivo)
                await self._girar_explore(decisao.valor)
                await self._mudar_estado_patrulha(
                    EstadoPatrulha.ANDAR_VARRER, "desvio feito"
                )
            else:
                # BLOQUEADO nao encerra a missao (EDR-0039): recupera e
                # tenta de novo no proximo passo, com varredura nova. So
                # depois das tentativas sem avancar e que avisa e encerra -
                # uma vez, com o motivo, sem laco infinito de giro.
                recuperacoes_sem_avanco += 1
                await self._mudar_estado_patrulha(EstadoPatrulha.RECUPERAR, decisao.motivo)
                if recuperacoes_sem_avanco > self._recuperacao_tentativas_max:
                    logger.warning(
                        "explore: bloqueado apos %d recuperacoes sem avancar - "
                        "parando e avisando (%s)",
                        self._recuperacao_tentativas_max,
                        decisao.motivo,
                    )
                    await self._publicar_obstaculo(
                        contexto="explore",
                        motivo="obstaculo_frontal",
                        distancia_cm=decisao.livre_cm,
                    )
                    await self._mudar_estado_patrulha(
                        EstadoPatrulha.PARAR_SEGURO, "recuperacao esgotada"
                    )
                    return
                if not await self._recuperar_explore(recuperacoes_sem_avanco):
                    await self._publicar_obstaculo(
                        contexto="explore",
                        motivo="obstaculo_frontal",
                        distancia_cm=decisao.livre_cm,
                    )
                    await self._mudar_estado_patrulha(
                        EstadoPatrulha.PARAR_SEGURO, "sem manobra de recuperacao"
                    )
                    return
                await self._mudar_estado_patrulha(
                    EstadoPatrulha.ANDAR_VARRER, "recuperou, tentando de novo"
                )

        logger.info("explore: trecho concluido - devolvendo a decisao a IA")
        await self._mudar_estado_patrulha(EstadoPatrulha.CONCLUIDA, "trecho concluido")
        # NO MOMENTO CERTO (2026-11-08): o trecho acabou, a IA decide o proximo
        # agora - e nao no fim do ciclo de 5 min, com o robo parado esperando.
        await self._event_bus.publish(
            "behavior.reconsiderar", {"origem": "explore", "motivo": "trecho concluido"}
        )

    async def _girar_explore(self, graus: float) -> None:
        """Gira no explore com a cabeca olhando ANTES para onde ele vai virar."""
        await self._olhar_para(graus)
        await self.girar(abs(graus), "DIREITA" if graus > 0 else "ESQUERDA")
        await self._aguardar_movimento_terminar()
        await self._olhar_para(0.0)
        await asyncio.sleep(ESPERA_VARREDURA_APOS_GIRO_S)

    async def _recuperar_explore(self, tentativa: int) -> bool:
        """Uma tentativa de sair do bloqueio (EDR-0039). True = manobrou.

        Olha os dois lados com a camera, decide pelo LiDAR
        (`desvio_local.escolher_recuperacao`) e executa: recuar para criar
        espaco, ou girar para a direcao mais aberta. False = nao ha manobra
        segura (cercado, ou a trava recusou a re) e quem chamou encerra
        avisando. O evento vai para a webui: recuperacao invisivel e o robo
        "maluco" andando para tras sem explicacao na tela.
        """
        await self._olhar_lados_recuperacao()
        decisao = escolher_recuperacao(
            self._raios_lidar,
            limite_cm=self._limite_desvio_cm,
            recuo_max_cm=self._recuperacao_recuo_max_cm,
            recuo_min_cm=self._recuperacao_recuo_min_cm,
            piso_tras_cm=self._recuperacao_piso_tras_cm,
            meia_largura_cm=self._meia_largura_desvio_cm,
        )
        logger.info(
            "explore: recuperacao %d/%d - %s %s (%s)",
            tentativa,
            self._recuperacao_tentativas_max,
            decisao.acao,
            "" if decisao.valor is None else f"{decisao.valor:.0f}",
            decisao.motivo,
        )
        await self._event_bus.publish(
            "navigation.recuperacao",
            {
                "tentativa": tentativa,
                "tentativas_max": self._recuperacao_tentativas_max,
                "acao": decisao.acao,
                "valor": decisao.valor,
                "motivo": decisao.motivo,
            },
        )
        if decisao.acao == RECUAR:
            return await self._recuar_explore(decisao.valor)
        if decisao.acao == GIRAR:
            await self._girar_explore(decisao.valor)
            return True
        return False

    async def _olhar_lados_recuperacao(self) -> None:
        """Cabeca para a esquerda, direita e centro, tilt nivelado.

        E o "olhar para os lados" do EDR-0039 antes de manobrar: a visao
        ve o que ha ao lado (pessoa, movel baixo) enquanto o LiDAR mede.
        Quem decide a manobra continua sendo a conta local do Pi.
        """
        for pan in (
            -PAN_OLHAR_LADO_RECUPERACAO_GRAUS,
            PAN_OLHAR_LADO_RECUPERACAO_GRAUS,
            0.0,
        ):
            await self._olhar_para(pan)
            await asyncio.sleep(PERMANENCIA_OLHAR_LADO_S)

    async def _recuar_explore(self, distancia_cm: float) -> bool:
        """Recuo curto da recuperacao: MOVE_DISTANCE negativo, medido.

        A distancia ja saiu da conta da re livre (`escolher_recuperacao`);
        a trava do LiDAR no enlace confere de novo e pode recusar - nesse
        caso devolve False e o explore encerra avisando, sem insistir na
        re, que e o movimento menos protegido do robo.
        """
        await self._aguardar_ocioso()
        await self._event_bus.publish(
            "navigation.segment_started", {"graus": 180.0, "distancia_cm": -distancia_cm}
        )
        logger.info(
            "explore: recuando %.0f cm a %s%% para criar espaco",
            distancia_cm,
            self._velocidade_padrao,
        )
        try:
            await self._comm.send(
                DESTINO_HARDWARE,
                {
                    "comando": "MOVE_DISTANCE",
                    "distancia_cm": -distancia_cm,
                    "velocidade_percent": self._velocidade_padrao,
                },
            )
        except ErroComunicacao as erro:
            logger.warning("explore: recuo recusado/nao entregue: %s", erro)
            return False
        await self._aguardar_movimento_terminar()
        await self._event_bus.publish(
            "navigation.segment_completed", {"graus": 180.0, "distancia_cm": -distancia_cm}
        )
        return True

    async def _executar_desvio_chao(
        self, tarefa_parada: asyncio.Task, dados: dict[str, Any], modo_anterior: ModoNavegacao
    ) -> None:
        """Espera o STOP chegar ao corpo, desvia e drena a vaga de comandos.

        Sem esperar a parada, o STOP assincrono podia chegar DEPOIS do
        primeiro giro da manobra e matar o desvio no meio.
        """
        try:
            await tarefa_parada
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("desvio de chao: a parada nao confirmou - manobrando mesmo assim")
        await self._desviar_chao_e_retomar(dados, modo_anterior)
        await self._executar_pendentes()

    async def _desviar_chao_e_retomar(
        self, dados: dict[str, Any], modo_anterior: ModoNavegacao
    ) -> None:
        """Desvia do obstaculo no chao pelo lado oposto e retoma (EDR-0039).

        A camera viu e a IA julgou (Notebook); a manobra e daqui, local,
        conferindo o espaco lateral no LiDAR antes de girar. So retoma
        sozinho o EXPLORE - era a patrulha andando. MANUAL e de gente (ou
        do Nav2): nao manobra por cima do operador, so para e avisa. Os
        outros modos devolvem a decisao a IA na hora (`behavior.reconsiderar`),
        em vez de esperar o ciclo dela com o robo parado.
        """
        descricao = str(dados.get("descricao") or "obstaculo no chao")
        lado_obstaculo = str(dados.get("lado_obstaculo") or "CENTRO").upper()

        async def _ficar_e_avisar(motivo: str) -> None:
            logger.warning(
                "desvio de chao: nao desviei (%s) - parado, devolvendo a decisao", motivo
            )
            await self._mudar_estado_patrulha(EstadoPatrulha.PARAR_SEGURO, motivo)
            await self._event_bus.publish(
                "navigation.desvio_chao",
                {
                    "descricao": descricao,
                    "lado_obstaculo": lado_obstaculo,
                    "desviou": False,
                    "motivo": motivo,
                },
            )
            await self._event_bus.publish(
                "behavior.reconsiderar",
                {"origem": "visao_chao", "motivo": f"obstaculo no chao: {descricao}"},
            )

        if modo_anterior in (ModoNavegacao.MANUAL, ModoNavegacao.FOLLOW):
            await _ficar_e_avisar(f"modo {modo_anterior.value} nao e patrulha")
            return

        agora = time.monotonic()
        self._desvios_chao_em = [
            t for t in self._desvios_chao_em if agora - t <= self._chao_janela_s
        ]
        if len(self._desvios_chao_em) >= self._chao_tentativas_max:
            await _ficar_e_avisar(
                f"{self._chao_tentativas_max} desvios em {self._chao_janela_s:.0f} s"
            )
            return

        escolha = escolher_lado_desvio_chao(
            self._raios_lidar,
            lado_obstaculo,
            limite_cm=self._limite_desvio_cm,
            deslocamento_max_cm=self._chao_deslocamento_cm,
            deslocamento_min_cm=self._chao_deslocamento_min_cm,
            meia_largura_cm=self._meia_largura_desvio_cm,
        )
        if escolha is None:
            await _ficar_e_avisar("sem espaco lateral confirmado pelo LiDAR")
            return
        lado, deslocamento_cm = escolha
        self._desvios_chao_em.append(agora)
        giro = 90.0 if lado == "DIREITA" else -90.0
        logger.info(
            "desvio de chao: %s a %s - deslocando %.0f cm para a %s",
            descricao, lado_obstaculo.lower(), deslocamento_cm, lado.lower(),
        )
        await self._mudar_estado_patrulha(
            EstadoPatrulha.DESVIAR, f"obstaculo no chao: {descricao}"
        )
        await self._girar_explore(giro)
        completou = await self._avancar_explore(deslocamento_cm)
        await self._girar_explore(-giro)
        retomou = bool(completou and modo_anterior is ModoNavegacao.EXPLORE)
        await self._event_bus.publish(
            "navigation.desvio_chao",
            {
                "descricao": descricao,
                "lado_obstaculo": lado_obstaculo,
                "desviou": bool(completou),
                "lado": lado,
                "deslocamento_cm": deslocamento_cm,
                "retomou": retomou,
            },
        )
        if retomou:
            logger.info("desvio de chao: desviado - retomando o EXPLORE")
            await self.executar_explore()
        else:
            # Estado terminal garantido (auditoria ECC): sem isto a patrulha
            # ficava presa em DESVIAR e a IA nunca voltava a decidir.
            await self._mudar_estado_patrulha(
                EstadoPatrulha.CONCLUIDA, f"desviou de: {descricao}"
            )
            await self._event_bus.publish(
                "behavior.reconsiderar",
                {"origem": "visao_chao", "motivo": f"desviou de: {descricao}"},
            )

    async def _olhar_para(self, graus: float, tilt: float = 0.0) -> None:
        """A camera olha para onde o robo vai (2026-11-08, dono: "auto alinhamento").

        Antes ela ficava onde o ultimo dono deixou - no teto, numa pessoa que
        ja saiu - e o YOLO nao via o caminho. Passa pelo mesmo `motion.pan_tilt`
        dos comportamentos: o operador no MANUAL continua mandando na cabeca.
        `tilt` positivo levanta a cabeca (observar pessoas, EDR-0039).
        """
        pan = max(-PAN_MAX_NAVEGACAO_GRAUS, min(PAN_MAX_NAVEGACAO_GRAUS, float(graus)))
        await self._event_bus.publish(
            "motion.pan_tilt", {"pan": pan, "tilt": float(tilt), "origem": "navegacao"}
        )

    async def _mudar_estado_patrulha(self, estado: EstadoPatrulha, motivo: str = "") -> None:
        """Transicao de estado da patrulha, publicada uma vez por mudanca.

        A webui mostra em que estado a missao esta; sem isto, a pausa do
        Observar e o robo "parado a toa" na tela.
        """
        if estado is self._estado_patrulha:
            return
        anterior = self._estado_patrulha
        self._estado_patrulha = estado
        logger.info("patrulha: %s -> %s (%s)", anterior.value, estado.value, motivo)
        await self._event_bus.publish(
            "navigation.patrulha_estado",
            {"estado": estado.value, "anterior": anterior.value, "motivo": motivo},
        )

    async def _observar_patrulha(self) -> None:
        """Pausa curta de observacao: cabeca levantada, olhando os lados.

        E o outro olhar da patrulha (EDR-0039): andando, a cabeca e do
        chao; aqui, das pessoas - rosto nao se reconhece com a cabeca a
        -25 graus. A varredura ao andar ve o estado OBSERVAR, solta a
        cabeca e desliga o detector de chao do Notebook; a espera inicial
        e para ela fazer isso antes do primeiro pan, senao o pedido da
        navegacao e ignorado como disputa de cabeca. Comando novo no meio
        encerra a pausa: quem chamou manda mais que a rotina.
        """
        await self._mudar_estado_patrulha(EstadoPatrulha.OBSERVAR, "pausa para observar pessoas")
        await asyncio.sleep(ESPERA_VARREDURA_SUSPENDER_S)
        pan = self._patrulha_observar_pan_graus
        tilt = self._patrulha_observar_tilt_graus
        for posicao in (-pan, 0.0, pan, 0.0):
            if self._comando_pendente is not None:
                break
            await self._olhar_para(posicao, tilt=tilt)
            await asyncio.sleep(self._patrulha_observar_permanencia_s)
        await self._olhar_para(0.0)
        await self._mudar_estado_patrulha(EstadoPatrulha.ANDAR_VARRER, "observacao terminada")

    async def _avancar_explore(self, distancia_cm: float) -> bool:
        """Um avanco do EXPLORE, ja medido pelo desvio local.

        Nao passa por `_executar_segmento` de proposito: aquele caminho chama
        o `SCAN_FRONT` (radar que nao existe mais, 3 s de espera por passo) e
        refaz a checagem de frente com outro limiar. A distancia aqui ja saiu
        do LiDAR, e a trava do LiDAR no enlace confere de novo e para no meio
        se algo aparecer.
        """
        await self._aguardar_ocioso()
        await self._event_bus.publish(
            "navigation.segment_started", {"graus": 0.0, "distancia_cm": distancia_cm}
        )
        logger.info(
            "explore: mandando MOVE_DISTANCE %.0f cm a %s%%", distancia_cm, self._velocidade_padrao
        )
        self._roda_travada = False
        try:
            await self._comm.send(
                DESTINO_HARDWARE,
                {
                    "comando": "MOVE_DISTANCE",
                    "distancia_cm": distancia_cm,
                    "velocidade_percent": self._velocidade_padrao,
                },
            )
        except ErroComunicacao as erro:
            # Inclui a recusa da trava do LiDAR: obstaculo surgiu entre a
            # decisao e o envio. Nao insiste - devolve a decisao.
            logger.warning("explore: avanco recusado/nao entregue: %s", erro)
            return False
        terminou = await self._aguardar_movimento_terminar()
        await self._event_bus.publish(
            "navigation.segment_completed",
            {"graus": 0.0, "distancia_cm": distancia_cm, **self._desfecho_movimento(terminou)},
        )
        return True
