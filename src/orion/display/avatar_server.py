"""Servidor local do avatar (Cap 13 secao 3, 7).

Serve os arquivos estaticos do avatar e empurra eventos do Event Bus para
o navegador via Server-Sent Events. O avatar e um consumidor puro do Event
Bus (Cap 13 s.2) - nenhuma logica de decisao mora aqui, so retransmissao.
"""
from __future__ import annotations

import asyncio
import json
import logging
import pathlib
import time
from pathlib import Path

from aiohttp import web

from orion.display import versao as _versao
from orion.display.tela import ControleTela
from orion.kernel.event_bus import EventBus, Evento

logger = logging.getLogger("orion.display.avatar_server")

DIRETORIO_ESTATICO = Path(__file__).parent / "static"

#: topicos do Event Bus repassados ao avatar (Cap 13 s.7: consome
#: system.*, motion.*, vision.*, voice.*, navigation.*, diagnostic.*)
TOPICOS_REPASSADOS = (
    "voice.status",
    # Legenda do que o FOFAO esta falando (2026-07-27). Os dois eventos ja
    # carregavam o texto da resposta ({"texto": ...}, voice_core.py) desde
    # sempre - so ninguem consumia. Nao confundir com mostrar o que o
    # Whisper ouviu do usuario, que e outra ideia.
    "voice.response_started",
    "voice.response_finished",
    # A SAUDACAO ESPONTANEA nunca chegou aqui (achado da varredura de
    # 2026-08-04). `saudacao.py` publica `voice.saudacao` ANTES de falar, e o
    # comentario de la diz, com todas as letras, "o avatar reage ao evento" -
    # so que o topico nunca esteve nesta lista. A legenda do cumprimento
    # jamais apareceu na tela, e publicar nao falha: nada denunciava.
    # Quarta vez que este projeto paga pelo mesmo defeito.
    "voice.saudacao",
    # Orfao com dono (costura 2026-12-15): o que ele ouviu aparece na
    # tela como legenda, para a pessoa conferir se entendeu certo.
    "voice.transcription_ready",
    # O ROSTO LEVE (tools/rosto.py, 2026-11-12) le este mesmo SSE: o volume
    # da fala para a boca, e onde esta a pessoa para os olhos olharem.
    "voice.fala_envelope",
    "vision.person_detected",
    "vision.person_recognized",
    "motion.pan_tilt",
    "motion.status",
    # `motion.obstacle_front` saiu daqui (2026-11-15): ninguem o publica. O
    # obstaculo chega em `motion.status`, que ja esta acima.
    # O HUMOR (orion/mission/humor.py): a expressao de fundo do rosto.
    "display.humor",
    # MUSICA E DESENHO (2026-11-17): quem toca e o rosto (display/tocador.py).
    "display.midia",
    "display.karaoke",
    # EMOCOES E GESTOS NO ROSTO (2026-11-17, dono: "interagir com emocoes a
    # tudo, gesto, conversa", "uma exclamacao ou uma interrogacao"): o "!"
    # do gesto, o "?" da pergunta esperando resposta, e a cara pedida.
    "gesto.detectado",
    "voice.falando",
    "voice.command_received",
    "voice.session_ended",
    "display.expressao",
    "diagnostic.error",
    "system.ready",
    # O QUADRO (2026-08-07). E por aqui que o robo escreve na tela para
    # ensinar - ver `orion/display/quadro.py`, que define o que pode ser
    # escrito. Nao ha transporte novo: e o mesmo SSE que ja levava a
    # legenda da fala.
    "display.quadro",
    # Comeco/fim da aula (2026-11-12): o rosto leve abre o Firefox do quadro
    # so durante a aula (dono: "abre o firefox so durante a aula").
    "display.aula",
    "display.karaoke",
)

#: Teto de blocos do quadro guardados para quem conecta depois (uma aula tem
#: dezenas; o teto so impede crescer sem fim se ninguem limpar).
MAXIMO_QUADRO_GUARDADO = 200

_INTERVALO_PING_S = 15.0


class AvatarServer:
    def __init__(
        self,
        event_bus: EventBus,
        config_frontend: dict[str, object],
        host: str = "127.0.0.1",
        port: int = 8090,
        config_tela: dict | None = None,
    ) -> None:
        self._event_bus = event_bus
        self._config_frontend = config_frontend
        self._host = host
        self._port = port
        self._clientes: set[web.StreamResponse] = set()
        #: O QUADRO ATUAL, para quem conecta no meio (2026-11-12). Com o
        #: Firefox aberto so durante a aula, a pagina conecta segundos DEPOIS
        #: de o professor comecar a escrever - sem isto, abria em branco.
        #: Guarda as linhas SSE do `display.quadro` desde o ultimo `limpar`.
        self._quadro_atual: list[bytes] = []
        self._runner: web.AppRunner | None = None
        #: Contadores de diagnostico. Existem para responder "o avatar cai
        #: sozinho ou o navegador desiste?" olhando o log, sem precisar
        #: reproduzir na frente da camera.
        self._conectados_total = 0
        self._eventos_enviados = 0
        #: Identificacao da build para a marca d'agua da tela. Lida do git
        #: UMA VEZ aqui, e nao a cada pedido: e informacao de subida, e
        #: chamar o git por requisicao seria trabalho por nada.
        #:
        #: Fica no AvatarServer, e nao no ModuloDisplay, porque ha DOIS
        #: caminhos que sobem o avatar - `python -m orion` (kernel/boot) e
        #: `tools/conversar_jarvis.py`, que e o que roda em producao. Aqui os
        #: dois ganham sem fiacao nova.
        self._build = _versao.descobrir(
            pathlib.Path(__file__).resolve().parents[3],
            _versao.VERSAO_PRODUTO,
            _versao.AUTOR,
        )

        #: Descanso de tela (2026-08-07). Mora AQUI pelo mesmo motivo da marca
        #: d'agua: ha dois caminhos que sobem o avatar, e o servidor e o unico
        #: ponto por onde os dois passam. Alem disso e ele quem ja recebe
        #: todos os eventos - e evento e o unico jeito de saber que algo esta
        #: acontecendo numa tela sem teclado nem mouse.
        #:
        #: Onde nao ha X (o Pi, a suite), o controle se declara inativo e nao
        #: faz nada. Ver `tela.py`.
        conf_tela = config_tela or {}
        self.tela = ControleTela(
            minutos_ate_dormir=float(conf_tela.get("sleep_timeout_min", 3)),
            habilitado=bool(conf_tela.get("descanso_habilitado", True)),
            display=str(conf_tela.get("display_x", ":0.0")),
        )
        self.tela.ligar_no_bus(event_bus)

        self._app = web.Application()
        self._app.router.add_get("/eventos", self._handler_sse)
        self._app.router.add_get("/config", self._handler_config)
        self._app.router.add_get("/", self._handler_index)
        self._app.router.add_static("/", DIRETORIO_ESTATICO, show_index=False)

        for topico in TOPICOS_REPASSADOS:
            event_bus.subscribe(topico, self._fazer_repassador(topico))

    async def _handler_index(self, request: web.Request) -> web.FileResponse:
        # SEM CACHE, e nao e otimizacao: o kiosk ficava preso na pagina de
        # quando abriu. O `?v=` nos links so resolve JS e CSS - se o proprio
        # index.html vem do cache, o navegador nunca LE o `?v=` novo, e
        # nenhuma mudanca de tela aparece por mais que se suba a versao.
        # Mordeu em 07/08 com o ORION e a marca d'agua: servidor entregando
        # a pagina nova, tela mostrando a velha.
        return web.FileResponse(
            DIRETORIO_ESTATICO / "index.html",
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )

    async def _handler_config(self, request: web.Request) -> web.Response:
        # Repassa parametros de config/orion.yaml (Cap 17) que o avatar no
        # navegador precisa (limites de pan/tilt) - nenhum valor fisico
        # fica fixo no JS (regra arquitetural #6).
        return web.json_response({**self._config_frontend, "build": self._build.como_dict()})

    async def _handler_sse(self, request: web.Request) -> web.StreamResponse:
        resposta = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            },
        )
        await resposta.prepare(request)
        # Quem chega no meio da aula recebe o quadro como esta, antes do resto.
        for linha in list(self._quadro_atual):
            await resposta.write(linha)
        self._clientes.add(resposta)
        # Instrumentacao (2026-07-29). O dono relatou que a janela do kiosk
        # mostra "sem conexao" quando o Fofao termina de falar. Nao foi possivel
        # diagnosticar porque ESTE handler engolia o motivo: `except
        # (ConnectionResetError, CancelledError): pass`, sem uma linha de log.
        # De fora, "o navegador fechou a aba" e "a escrita falhou no meio de um
        # evento" eram indistinguiveis - e e a diferenca entre nao ter bug e
        # ter um.
        #
        # Mesma cegueira que ja custou tempo neste projeto (um `logger.debug`
        # escondeu a falha do SET_PAN_TILT). Aqui a saida NUNCA e silenciosa.
        self._conectados_total += 1
        inicio = time.monotonic()
        motivo = "cliente fechou"
        logger.info("avatar conectou (clientes agora: %d)", len(self._clientes))
        try:
            while True:
                await asyncio.sleep(_INTERVALO_PING_S)
                await resposta.write(b": ping\n\n")  # mantem a conexao viva
        except ConnectionResetError as erro:
            motivo = f"conexao resetada no ping ({erro})"
        except asyncio.CancelledError:
            # aiohttp cancela o handler quando o cliente vai embora - e o
            # caminho NORMAL de saida, nao um erro. Continua sendo engolido
            # (relancar derrubaria o desligamento do servidor), mas agora
            # aparece no log com quanto tempo durou.
            motivo = "handler cancelado (cliente saiu ou servidor parando)"
        except Exception as erro:  # noqa: BLE001
            # O caso que interessa: qualquer coisa que NAO estava previsto.
            # Antes, isto subia para o aiohttp, fechava a conexao e nao deixava
            # rastro nenhum.
            motivo = f"INESPERADO {type(erro).__name__}: {erro}"
            logger.warning("avatar caiu por excecao inesperada no ping", exc_info=True)
        finally:
            self._clientes.discard(resposta)
            logger.info(
                "avatar desconectou depois de %.1fs e %d eventos - %s "
                "(clientes restantes: %d)",
                time.monotonic() - inicio,
                self._eventos_enviados,
                motivo,
                len(self._clientes),
            )
        return resposta

    def _guardar_quadro(self, dados, linha: bytes) -> None:
        if isinstance(dados, dict) and dados.get("tipo") == "limpar":
            self._quadro_atual = [linha]
            return
        self._quadro_atual.append(linha)
        del self._quadro_atual[:-MAXIMO_QUADRO_GUARDADO]

    def _fazer_repassador(self, topico: str):
        async def _repassar(evento: Evento) -> None:
            linha = f"event: {topico}\ndata: {json.dumps(evento.dados)}\n\n".encode()
            if topico == "display.quadro":
                self._guardar_quadro(evento.dados, linha)
            # copia da lista de clientes: escrever e assincrono (cede o
            # loop), e um cliente pode conectar/desconectar entre uma
            # escrita e outra, mudando o set original durante a iteracao.
            for cliente in list(self._clientes):
                try:
                    await cliente.write(linha)
                    self._eventos_enviados += 1
                except (ConnectionResetError, RuntimeError) as erro:
                    self._clientes.discard(cliente)
                    logger.info(
                        "avatar descartado ao enviar '%s': %s: %s",
                        topico, type(erro).__name__, erro,
                    )
                except Exception:  # noqa: BLE001
                    # Sem esta clausula, um tipo de excecao fora da dupla acima
                    # subia para FORA do handler do Event Bus - e derrubava a
                    # entrega deste evento para os DEMAIS clientes, alem de nao
                    # deixar rastro. Um cliente ruim nao pode calar o avatar.
                    self._clientes.discard(cliente)
                    logger.warning(
                        "avatar descartado por excecao inesperada ao enviar '%s'",
                        topico, exc_info=True,
                    )

        return _repassar

    async def iniciar(self) -> None:
        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self._host, self._port)
        await site.start()
        logger.info("Avatar servido em http://%s:%d", self._host, self._port)
        await self.tela.iniciar()

    async def encerrar(self) -> None:
        await self.tela.encerrar()
        if self._runner is not None:
            await self._runner.cleanup()
