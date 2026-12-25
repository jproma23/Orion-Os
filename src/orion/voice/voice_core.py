"""Maquina de estados e orquestrador do Voice Core (Cap 9 secao 3-5).

IDLE -> LISTENING -> WAKE_DETECTED -> TRANSCRIBING -> THINKING -> SPEAKING -> IDLE

Cada transicao publica `voice.status` (estado atual) e, nos pontos certos,
os eventos nomeados do Cap 9 s.5. `processar_comando` e injetado - quem
liga o Voice Core ao AI Manager/Mission Planner (Cap 7) passa o callback,
sem o Voice Core precisar conhecer Ollama/memoria diretamente.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
import unicodedata
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import Any

from orion.kernel.event_bus import EventBus, Prioridade
from orion.voice.captura_audio import ErroAudio, gravar_trecho
from orion.voice.sintese import Sintetizador
from orion.voice.transcricao import Transcritor
from orion.voice.vad import DetectorAtividadeSonora
from orion.voice.wake_word import DetectorPalavraAtivacao

#: Taxa do audio que chega ao Whisper (amostras/s). E a do ESP32 e a que o
#: Whisper espera; serve para saber a DURACAO de uma gravacao de tamanho livre.
TAXA_AUDIO = 16000

logger = logging.getLogger("orion.voice.voice_core")

CallbackProcessarComando = Callable[[str], Awaitable[str]]
CallbackGravarAudio = Callable[[float], Awaitable[Any]]


def _normalizar(texto: str) -> str:
    """"Me siga." e "me siga" sao o mesmo comando: minusculas, sem acento e
    sem pontuacao, espacos colapsados."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    limpo = "".join(c if c.isalnum() else " " for c in sem_acento.lower())
    return " ".join(limpo.split())


class EstadoVoz(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    WAKE_DETECTED = "WAKE_DETECTED"
    TRANSCRIBING = "TRANSCRIBING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    ERROR = "ERROR"


#: Espera entre tentativas quando a entrada de audio esta fora (ver `executar`).
PAUSA_COM_AUDIO_EM_FALHA_S = 2.0

#: Janelas seguidas de fala MAL OUVIDA (descartada por confianca) que nao
#: contam como silencio na sessao (D18, 2026-11-21). Acima disso a sessao
#: volta a contar, para TV ou falatorio nao a segurarem aberta para sempre.
MAL_OUVIDAS_SEGUIDAS_MAX = 3
#: O MINIMO que uma janela sem fala soma nos 40 s da sessao (2026-11-26).
#: Uma janela real nunca e menor (o fim de frase espera 0,6 s de silencio),
#: mas uma fonte que devolve um pedaco minusculo - falha, reconexao - somava
#: quase nada: com 10 amostras eram ~64 mil voltas, cada uma chamando o
#: Whisper. Com 0,5 s a sessao fecha em no maximo 80.
SILENCIO_MINIMO_POR_JANELA_S = 0.5


class VoiceCore:
    def __init__(
        self,
        event_bus: EventBus,
        indice_microfone: int,
        transcritor: Transcritor,
        sintetizador: Sintetizador,
        processar_comando: CallbackProcessarComando,
        processar_comando_em_frases=None,
        detector_palavra_ativacao: DetectorPalavraAtivacao | None = None,
        duracao_janela_escuta_s: float = 3.0,
        duracao_comando_s: float = 5.0,
        gravar_audio: CallbackGravarAudio | None = None,
        continuar_audio: CallbackGravarAudio | None = None,
        frase_ativacao: str | None = None,
        transcritor_ativacao: Transcritor | None = None,
        detector_atividade: DetectorAtividadeSonora | None = None,
        assentamento_pos_fala_s: float = 0.9,
        silencio_para_fechar_s: float = 40.0,
        identificador_locutor=None,
        exigir_palavra_ativacao: bool = True,
        comandos_aceitos_apos_convite: tuple[str, ...] = (),
        gravar_frase=None,
        silencio_fim_frase_s: float = 0.7,
        maximo_frase_s: float = 12.0,
    ) -> None:
        self._event_bus = event_bus
        #: GRAVAR ATE O FIM DA FRASE (2026-11-17) - ver `_gravar_fala`. None =
        #: janelas de tempo fixo, como antes (o microfone local nao tem isto).
        self._gravar_frase = gravar_frase
        self._silencio_fim_frase_s = silencio_fim_frase_s
        self._maximo_frase_s = maximo_frase_s
        #: Ver `_resgatar_comando_do_convite`.
        self._comandos_apos_convite = {_normalizar(c) for c in comandos_aceitos_apos_convite}
        self._indice_microfone = indice_microfone
        self._transcritor = transcritor
        self._sintetizador = sintetizador
        self._processar_comando = processar_comando
        #: Caminho que entrega a resposta em FRASES (T5, 2026-07-30). Opcional:
        #: sem ele o ciclo usa `processar_comando` e fala de uma vez so, que e
        #: o comportamento anterior. Injetavel para os testes poderem exercitar
        #: os dois caminhos sem rede.
        self._processar_comando_em_frases = processar_comando_em_frases
        #: Levantado para DESCARTAR o que ainda nao foi falado.
        #:
        #: O precedente e do proprio projeto: o cliente do ESP32 precisou drenar
        #: o socket continuamente, senao o buffer entregava som de segundos
        #: atras. Falar por frases cria a mesma exposicao - se a conversa for
        #: interrompida no meio, as frases restantes JA ESTAO a caminho, e sem
        #: este sinal o robo responderia ao passado por um terceiro caminho.
        self._interromper_fala = asyncio.Event()
        self._detector = detector_palavra_ativacao or DetectorPalavraAtivacao()
        self._duracao_janela_escuta_s = duracao_janela_escuta_s
        self._duracao_comando_s = duracao_comando_s
        # Confirmacao audivel de que a palavra de ativacao foi ouvida (ex.:
        # "Oi?") - sem ela o usuario nao sabe QUANDO falar o comando e a
        # janela de gravacao captura silencio (visto ao vivo em 2026-07-18).
        self._frase_ativacao = frase_ativacao
        # Transcritor mais leve (ex.: Whisper "tiny") so para as janelas de
        # vigilancia da palavra de ativacao, que rodam sem parar - o
        # transcritor principal (mais preciso, mais lento) fica so para o
        # comando de verdade. None = usar o principal para tudo.
        self._transcritor_ativacao = transcritor_ativacao or transcritor
        # Portao barato na frente do Whisper de vigilancia (ver vad.py):
        # janela sem som acima do ruido de fundo nem chega a ser transcrita.
        # None = comportamento antigo (transcreve toda janela).
        self._detector_atividade = detector_atividade
        # injetavel para testar sem microfone/hardware real
        #: Quanto esperar depois de falar antes de voltar a gravar.
        #:
        #: 0,9 s cobre com folga o rastro de audio em transito do ESP32 pela
        #: WiFi (ver _falar_com_protecao). Custo: o robo demora isso a mais
        #: para voltar a escutar - imperceptivel numa conversa falada, e
        #: barato perto de ele responder a si mesmo. Se ainda escapar eco,
        #: SUBIR este numero antes de mexer em qualquer outra coisa.
        self._assentamento_pos_fala_s = assentamento_pos_fala_s
        #: Audio da propria fala ainda em transito (ESP32 -> WiFi) depois que
        #: o alto-falante cala. Ver `_gravar_sem_eco`.
        self._rastro_eco_s = 1.0
        #: Quantas janelas de silencio seguidas fecham a conversa.
        #:
        #: 2 janelas de comando (5 s cada) = ~10 s de silencio. Curto o
        #: bastante para o robo nao ficar escutando a casa inteira depois
        #: que a pessoa saiu, e longo o bastante para ela pensar antes de
        #: responder sem ser expulsa da conversa.
        #: CONVERSA ABERTA 40 s (2026-11-22, dono: "falou Atom, ele deve
        #: conversar ate 40 segundos+"). Antes eram 2 janelas sem fala (~10 s):
        #: as 19:07 a sessao fechou e "Me siga!" foi ignorado. Conta o SILENCIO
        #: em segundos de audio, nao em janelas (ver `_duracao_do_silencio`).
        self._silencio_para_fechar_s = silencio_para_fechar_s
        #: Identifica QUEM esta falando pela voz (identificador_locutor.py).
        #: None = recurso desligado (comportamento de sempre). Quando ativo,
        #: publica `voice.person_recognized` ao achar uma voz da familia na
        #: fala atual - o que o `quem_fala` passa a creditar, igualzinho ao
        #: rosto (`vision.person_recognized`).
        self._identificador_locutor = identificador_locutor
        self.ultimo_audio = None  # para cadastrar a voz de quem acabou de falar
        #: SEM PALAVRA DE ATIVACAO (2026-10-25, pedido do dono: "prefiro sem
        #: palavra de ativacao" / "eu falava e ele ja respondia"). Com False a
        #: sessao de conversa fica SEMPRE aberta: toda fala que passa pelos
        #: portoes (VAD, vazio, alucinacao, eco) vira comando, sem nome antes.
        #: E a mesma sessao que a palavra abria - nao e um segundo caminho.
        #:
        #: O custo e de cota, nao de codigo: cada fala aceita e uma chamada de
        #: IA, inclusive conversa entre outras pessoas e TV. Ver o comentario
        #: de `voice.exigir_palavra_ativacao` no orion.yaml.
        self._exigir_palavra_ativacao = exigir_palavra_ativacao
        #: Grava SEM descartar o que chegou desde a ultima janela - ver
        #: `OuvidosESP32.continuar`. None = fonte que nao guarda o passado.
        self._continuar_audio = continuar_audio
        self._gravar_audio = gravar_audio or (
            lambda duracao: gravar_trecho(self._indice_microfone, duracao)
        )
        self._estado = EstadoVoz.IDLE
        self._executando = False
        #: True enquanto a fonte de audio esta falhando. Guarda a BORDA para
        #: o log nao repetir a mesma linha a cada ciclo - ver
        #: `_publicar_erro_audio`.
        self._audio_em_falha = False
        #: A ultima coisa que ELE disse, para reconhecer a propria voz quando
        #: ela volta pelo microfone - ver `_eh_eco_da_propria_fala`.
        self._ultima_fala = ""
        #: Quando a ultima gravacao de fala ACABOU (monotonic), e se ela foi ate
        #: o fim da frase ou uma janela fixa - para medir o tempo da resposta
        #: (`_registrar_tempo_da_resposta`).
        self._fim_gravacao: float | None = None
        self._gravou_ate_o_fim_da_frase = False
        #: Pedido de sessao SEM palavra de ativacao - ver `abrir_sessao`.
        self._sessao_pedida = False

    @property
    def ultima_fala(self) -> str:
        """A ultima coisa que ele disse (2026-11-17): o gesto so responde a uma
        PERGUNTA dele - ver orion/mission/resposta_gesto.py."""
        return self._ultima_fala

    @property
    def estado(self) -> EstadoVoz:
        return self._estado

    async def _definir_estado(self, novo_estado: EstadoVoz) -> None:
        self._estado = novo_estado
        await self._event_bus.publish("voice.status", {"estado": novo_estado.value})

    async def _publicar_erro_audio(self, erro: ErroAudio) -> None:
        # Loga na BORDA (ficou surdo / voltou a ouvir), nao a cada ciclo: o
        # ciclo repete a cada ~7s e em 2026-08-14 a surdez durou 3h35, o que
        # seriam ~1800 linhas iguais num log que ainda nao tem rotacao. Mesmo
        # padrao do `_safe_mode_ativo` e do aviso de corpo mudo no Motion Core.
        #
        # Existe porque naquele dia o `journalctl` do avatar nao tinha UMA
        # linha sobre a surdez - o unico sinal era um evento que nem
        # atravessava o link. Quem for depurar isto de novo olha o log
        # primeiro; ele tem que contar.
        if not self._audio_em_falha:
            self._audio_em_falha = True
            logger.warning("audio de entrada FALHOU - o robo esta surdo: %s", erro)
        await self._definir_estado(EstadoVoz.ERROR)
        await self._event_bus.publish(
            "voice.audio_error", {"motivo": str(erro)}, prioridade=Prioridade.ALTA
        )

    def _marcar_audio_ok(self) -> None:
        """Fecha a borda aberta por `_publicar_erro_audio`. Chamado quando uma
        janela de escuta chega inteira - a unica prova de que a fonte voltou."""
        if self._audio_em_falha:
            self._audio_em_falha = False
            logger.info("audio de entrada voltou - o robo esta ouvindo de novo")

    async def falar(self, texto: str) -> None:
        """Fala um texto que NAO veio do ciclo de voz - hoje, a resposta do
        chat da webui (2026-08-03).

        Existe para haver UM caminho de fala, e nao dois. Chamar o
        sintetizador direto pularia o assentamento pos-fala abaixo, que e o
        que impede o robo de ouvir a propria voz pelos microfones do ESP32 e
        trata-la como pedido do dono (achado de 2026-08-02).

        RESOLVIDO EM 2026-08-05 - a nota antiga aqui dizia que nao havia
        trava contra falar por cima de outra resposta, e que a janela era
        estreita. A janela nao era estreita: ela derrubava o processo inteiro
        com SIGSEGV, 10 vezes em 7 dias, porque duas falas simultaneas usam o
        PiperVoice e o stream global do sounddevice ao mesmo tempo. A trava
        mora em `Sintetizador.falar` (uma so, no ponto por onde TODAS as falas
        passam - inclusive as que nao vem por aqui, como a saudacao e a
        entrega de recado). Ela atrasa a segunda fala, nunca a descarta.
        """
        await self._falar_com_protecao(texto)

    async def _falar_com_protecao(self, texto: str, pronta=None, assentar: bool = True) -> None:
        """Fala `texto`, tolerando falha da saida de audio - mesma classe
        de problema ja corrigida hoje do lado da entrada (microfone) e da
        camera: hardware real falha as vezes (PortAudio transitorio,
        dispositivo ocupado). Sem isso, um erro aqui derrubava o processo
        inteiro (voice_core, sentinela, avatar - tudo compartilha o mesmo
        `asyncio.run`), so porque o alto-falante falhou uma vez. Achado
        real da vistoria de codigo de 2026-07-24."""
        # INFO, e nao debug: o log contava so o lado da ENTRADA ("ouvi
        # (rms=...): 'Javis'") e ficava mudo sobre a SAIDA. Em 2026-09-19 o
        # robo foi chamado, a sessao abriu e encerrou por silencio, e nao
        # havia uma linha no log que respondesse "ele falou?". Aqui e o ponto
        # unico por onde TODAS as falas passam - resposta, saudacao, recado -,
        # entao uma linha so cobre todas.
        logger.info("falando: %.100s", texto)
        # O ROSTO SABE O QUE ELE DISSE (2026-11-17): terminou em "?" e o "?"
        # aparece no canto ate a resposta. Aqui e o ponto unico de toda fala
        # (resposta, saudacao, recado, iniciativa) - um evento so cobre todas.
        await self._event_bus.publish("voice.falando", {"texto": texto})
        # Guardado ANTES de falar: se a sintese falhar no meio, parte do audio
        # pode ter saido mesmo assim, e o eco desse pedaco tem que ser
        # reconhecido do mesmo jeito.
        self._ultima_fala = texto
        try:
            if pronta is not None:
                await self._sintetizador.falar(texto, pronta=pronta)
            else:
                await self._sintetizador.falar(texto)
        except Exception as erro:
            logger.exception("Falha ao falar (saida de audio)")
            await self._event_bus.publish(
                "voice.audio_error", {"motivo": str(erro)}, prioridade=Prioridade.ALTA
            )
        finally:
            # ASSENTAMENTO DEPOIS DE FALAR (2026-08-02) - o robo estava
            # ouvindo a PROPRIA VOZ e tratando como fala do usuario.
            #
            # Capturado no log ao vivo:
            #     22:50:06  ouvi: 'Fofao!'
            #     22:50:15  ouvi: 'Como e que voce esta hoje?'  <- ele mesmo
            #     22:50:15  diario: pedido_ouvido {...}         <- como pedido DO DONO
            #
            # Nao adianta limpar o buffer: OuvidosEsp32.gravar() JA faz
            # self._bruto.clear() antes de cada gravacao. O problema e o
            # audio EM TRANSITO. Os ouvidos sao um ESP32 mandando 62,8 KB/s
            # por WiFi: quando o alto-falante cala, ainda existe audio ja
            # capturado pelo microfone e ainda viajando pela rede. O clear()
            # limpa o que chegou; o que esta no ar aterrissa logo depois e e
            # gravado como se fosse 'agora'.
            #
            # Esperar aqui deixa esse rastro CHEGAR - e ai o clear() que ja
            # existe o descarta. Uma linha no lugar certo, em vez de uma API
            # nova de descarte.
            #
            # Isto piorou junto com a persona nova (b44d57e): antes o robo
            # terminava com ponto final, agora termina com PERGUNTA - e
            # pergunta e o que mais parece comando quando volta pelo microfone.
            #
            # `assentar=False` (2026-11-22, fala em esteira): no MEIO de uma
            # resposta por frases a espera virava um buraco de 0,9 s entre
            # todas as frases. Quem fala por frases assenta UMA vez, no fim.
            if assentar and self._assentamento_pos_fala_s > 0:
                await asyncio.sleep(self._assentamento_pos_fala_s)

    def _resgatar_comando_do_convite(self) -> str:
        """Comando conhecido que o portao de confianca derrubou, logo apos o
        "Pode falar" (2026-11-14, decisao do dono).

        "me siga" saiu com confianca -1,42 (corte -1,00) e foi descartado: o
        portao e certo contra ruido, mas comando curto e o que tem menos
        contexto para o Whisper ter certeza. SO aqui, e SO texto IGUAL a um da
        lista: o robo acabou de convidar a falar, entao o som nao e ruido
        qualquer. Risco aceito: o Whisper inventar exatamente esse comando
        neste instante - o efeito e o comando, nao uma frase qualquer.
        """
        if not self._comandos_apos_convite:
            return ""
        for texto in getattr(self._transcritor, "descartados_por_confianca", None) or []:
            if _normalizar(texto) in self._comandos_apos_convite:
                logger.info(
                    "comando aceito apesar da confianca baixa (logo apos o convite): %r", texto
                )
                return texto
        return ""

    async def _gravar_fala(self, espera_s: float, continuar: bool = False):
        """Grava a fala de quem conversa: ATE O FIM DA FRASE, quando da.

        RESPONDER MAIS RAPIDO (2026-11-17, dono). A janela fixa de 5 s fazia
        "que horas sao?" (1,5 s) esperar 3,5 s de silencio antes de o Whisper
        comecar, e cortava em duas a frase que caia na virada de duas janelas.
        Com a fonte que sabe (`OuvidosESP32.gravar_frase`) e o VAD ligado, a
        gravacao acaba `silencio_fim_frase_s` depois de a pessoa parar.

        `espera_s` e o tempo da janela antiga, e vira quanto se espera alguem
        COMECAR a falar: sem fala nesse tempo o resultado e silencio, e a
        sessao conta um silencio exatamente como antes. Sem fonte ou sem VAD,
        tudo continua em janela fixa.
        """
        if self._gravar_frase is None or self._detector_atividade is None:
            if continuar:
                audio = await self._continuar_audio(espera_s)
                self._fim_gravacao = time.monotonic()
                self._gravou_ate_o_fim_da_frase = False
                return audio
            return await self._gravar_sem_eco(espera_s)

        # O eco da propria voz (ainda chegando pelo WiFi) nao abre a frase.
        fim_fala = getattr(self._sintetizador, "fim_ultima_fala", None)
        ignorar_ate = (
            fim_fala + self._rastro_eco_s if isinstance(fim_fala, (int, float)) else 0.0
        )

        async def _gravar():
            return await self._gravar_frase(
                maximo_s=self._maximo_frase_s,
                e_fala=self._detector_atividade.e_fala,
                silencio_fim_s=self._silencio_fim_frase_s,
                esperar_inicio_s=espera_s,
                continuar=continuar,
                ignorar_ate=ignorar_ate,
            )

        if continuar:
            # mesmo caminho de antes: logo depois da ativacao, sem fala dele no meio
            audio = await _gravar()
            self._fim_gravacao = time.monotonic()
            self._gravou_ate_o_fim_da_frase = True
            return audio
        return await self._gravar_sem_eco(espera_s, gravar=_gravar)

    async def _gravar_sem_eco(self, duracao_s: float, gravar=None):
        """Grava, e devolve SILENCIO se ele falou durante a janela (2026-11-01).

        O portao de eco por TEXTO (`_eh_eco_da_propria_fala`) falha quando o
        eco volta mal transcrito - e volta: "Oi de novo. Tudo em ordem por
        ai?" virou "Onde o novo? Tudo em hora em por ai?", ele respondeu a si
        mesmo e, nessa conversa com o eco, mandou as rodas andarem. E a
        espera pos-fala so cobre as falas DESTE laco; a saudacao espontanea
        fala por outro caminho, no meio de uma gravacao.

        Aqui a pergunta e QUANDO, nao O QUE: se o sintetizador falou entre o
        inicio da janela (menos o rastro em transito do ESP32) e agora, o
        audio e dele. Zeros em vez de None para os chamadores nao mudarem: o
        VAD ve silencio, e sem VAD o Whisper devolve vazio.
        """
        inicio = time.monotonic()
        if gravar is None:
            audio = await self._gravar_audio(duracao_s)
        else:
            audio = await gravar()
            # gravacao ate o fim da frase: o tamanho e o que veio, nao o pedido
            duracao_s = len(audio) / TAXA_AUDIO
        self._fim_gravacao = time.monotonic()
        self._gravou_ate_o_fim_da_frase = gravar is not None
        falou_desde = getattr(self._sintetizador, "falou_desde", None)
        if falou_desde is None or not falou_desde(inicio, self._rastro_eco_s):
            return audio
        # SO O RASTRO, quando a fala acabou ANTES da janela (2026-11-14). A
        # janela do comando comeca logo depois do "Oi? Pode falar!" - sempre
        # dentro do rastro -, e descartar a janela inteira jogava fora a frase
        # do dono TODA vez: ele respondia a primeira frase e nunca a segunda.
        # O eco so pode estar no comeco: zera ate fim da fala + rastro e deixa
        # o resto. Fala DURANTE a janela (saudacao espontanea) segue
        # descartando tudo, que e o caso de 01/11.
        fim = getattr(self._sintetizador, "fim_ultima_fala", None)
        falando = getattr(self._sintetizador, "falando", False)
        if not falando and isinstance(fim, (int, float)) and fim <= inicio and duracao_s > 0:
            corte_s = fim + self._rastro_eco_s - inicio
            # para cima: no eco, uma amostra a mais zerada e o erro certo
            amostras = math.ceil(len(audio) * min(corte_s, duracao_s) / duracao_s)
            audio = audio.copy()
            audio[:amostras] = 0
            logger.info("rastro da propria fala zerado no comeco da janela (%.1f s)", corte_s)
            return audio
        logger.info("janela descartada: ele estava falando enquanto ela era gravada")
        return audio * 0

    def abrir_sessao(self) -> None:
        """Na proxima volta do ciclo, ESCUTA sem esperar o nome (2026-11-17).

        Quem chama e quem acabou de falar COM alguem por iniciativa propria
        (`mission/iniciativa.py`, "puxar conversa"): a pergunta dele termina
        com a vez da pessoa, e exigir "Atom" antes da resposta seria pedir a
        alguem que acabou de ser perguntado para chamar quem perguntou. A
        sessao e a mesma de sempre: fecha sozinha no silencio.

        So marca: a gravacao em curso (a vigilia do nome) termina e e
        descartada como eco da propria fala, e a volta seguinte abre a sessao.
        """
        self._sessao_pedida = True

    async def ciclo_uma_vez(self) -> bool:
        """Um ciclo: escuta uma janela curta, verifica a palavra de
        ativacao e, se detectada, processa um comando completo ate falar a
        resposta. Retorna True se um comando foi processado (util em
        testes/logs), False se a janela nao tinha a palavra de ativacao.

        Sem palavra de ativacao (`exigir_palavra_ativacao=False`), o ciclo e
        a propria sessao: escuta e responde ate o silencio, e o `executar()`
        abre outra em seguida. Retorna False, porque nao ha ativacao a contar."""
        if self._sessao_pedida:
            self._sessao_pedida = False
            logger.info("sessao aberta por iniciativa propria - escutando sem o nome")
            try:
                await self._conversar_ate_o_silencio()
                await self._definir_estado(EstadoVoz.IDLE)
            finally:
                # o mesmo fim de sempre: Atender, saudacao e iniciativa soltam
                await self._event_bus.publish("voice.session_ended", {})
            return False

        if not self._exigir_palavra_ativacao:
            await self._conversar_ate_o_silencio()
            await self._definir_estado(EstadoVoz.IDLE)
            return False

        await self._definir_estado(EstadoVoz.LISTENING)
        try:
            audio_janela = await self._gravar_sem_eco(self._duracao_janela_escuta_s)
        except ErroAudio as erro:
            await self._publicar_erro_audio(erro)
            return False
        self._marcar_audio_ok()

        if self._detector_atividade is not None and not self._detector_atividade.tem_som(
            audio_janela
        ):
            # Silencio: poupa a transcricao inteira (era o maior custo de
            # CPU do Notebook - Whisper rodando continuamente, 2026-07-19).
            await self._definir_estado(EstadoVoz.IDLE)
            return False

        texto_janela = await self._transcritor_ativacao.transcrever(audio_janela)
        if not self._detector.verificar(texto_janela):
            # COMANDO CURTO SEM O NOME (2026-11-22, dono: "para" e "me siga"
            # valem a qualquer hora). So a frase IGUAL a um da lista curta
            # (`comandos_aceitos_apos_convite`); qualquer outra continua
            # precisando do nome - e o que segura TV e conversa ao lado (08/11).
            if _normalizar(texto_janela) in self._comandos_apos_convite:
                logger.info("comando curto sem o nome: %r", texto_janela)
                await self._event_bus.publish("voice.command_received", {"texto": texto_janela})
                await self._event_bus.publish("voice.transcription_ready", {"texto": texto_janela})
                await self._responder(texto_janela)
                await self._definir_estado(EstadoVoz.IDLE)
                return True
            await self._definir_estado(EstadoVoz.IDLE)
            return False

        await self._definir_estado(EstadoVoz.WAKE_DETECTED)
        await self._event_bus.publish("voice.wake_detected", {"texto_janela": texto_janela})

        # O ATENDIMENTO SEMPRE FECHA (2026-11-14). O Atender do Pi segura o robo
        # parado do wake_detected ate o fim - e so `voice.response_finished`
        # o soltava. "Jarvis" sem comando, ou erro de audio no meio, nao
        # passa pelo `_responder`: o robo ficou "em espera" das 04:56 ate
        # alguem reiniciar, sem andar. O `finally` cobre todo caminho.
        try:
            # "Fofão, anda para frente" numa respirada so. Se a propria janela de
            # ativacao ja traz o comando, aproveita - em vez de responder "pode
            # falar" para um usuario que JA falou e gravar 3 segundos de silencio.
            #
            # Achado ao vivo em 2026-07-25: o usuario dizia a frase inteira, a
            # janela capturava "Fofão, anda para frente", o robo acordava, e a
            # janela seguinte (a do comando) pegava silencio porque ele ja tinha
            # terminado. Pedir para falar em dois tempos seria remendo - ninguem
            # fala com assistente assim.
            texto_comando = self._comando_na_janela(texto_janela)
            if texto_comando is None and self._continuar_audio is not None:
                # O COMANDO QUE VEIO LOGO DEPOIS (2026-11-08). Quem diz "Jarvis, me
                # siga" de uma vez tem o "me siga" chegando enquanto a janela de
                # ativacao e transcrita. Antes de responder qualquer coisa - a
                # resposta falada cobria a fala e a janela dela era descartada -
                # ouve o que chegou em seguida. So se vier silencio e que ele diz
                # "pode falar" e espera, como antes.
                try:
                    audio_seguinte = await self._gravar_fala(
                        self._duracao_janela_escuta_s, continuar=True
                    )
                except ErroAudio as erro:
                    await self._publicar_erro_audio(erro)
                    return False
                detector = self._detector_atividade
                if detector is None or detector.tem_som(audio_seguinte):
                    texto_seguinte = await self._transcritor.transcrever(audio_seguinte)
                    if self._motivo_para_descartar(texto_seguinte) is None:
                        logger.info("comando veio logo depois da ativacao: %r", texto_seguinte)
                        texto_comando = texto_seguinte
                        await self._identificar_falante(audio_seguinte)
            if texto_comando is None:
                if self._frase_ativacao:
                    await self._falar_com_protecao(self._frase_ativacao)

                await self._definir_estado(EstadoVoz.TRANSCRIBING)
                try:
                    audio_comando = await self._gravar_fala(self._duracao_comando_s)
                except ErroAudio as erro:
                    await self._publicar_erro_audio(erro)
                    return False

                # Transcreve e identifica o locutor em PARALELO: os dois sao
                # bloqueantes em thread e independentes, e o ECAPA e barato
                # perto do Whisper - correr os dois juntos esconde quase todo o
                # custo da identificacao dentro do tempo da transcricao.
                texto_comando, _ = await asyncio.gather(
                    self._transcritor.transcrever(audio_comando),
                    self._identificar_falante(audio_comando),
                )
                if not texto_comando:
                    texto_comando = self._resgatar_comando_do_convite()
            elif self._continuar_audio is None or texto_comando == self._comando_na_janela(
                texto_janela
            ):
                logger.info("comando veio junto com a ativacao: %r", texto_comando)
                # O comando inteiro (incluindo quem o disse) esta na janela da
                # ativacao: identifica ai mesmo, antes de responder - quem_fala
                # precisa ver o evento antes do planner processar a fala.
                await self._identificar_falante(audio_janela)

            # O MESMO portao da sessao, aqui tambem (2026-09-20). Ate hoje este
            # caminho nao olhava o que tinha transcrito, e "acordou mas nao falou
            # nada" virava uma chamada de IA com a fala do usuario em branco - que
            # o Gemini recusa com 400 (ver `_motivo_para_descartar`).
            #
            # E NAO SE VOLTA PARA O IDLE: quem disse a palavra de ativacao QUER
            # falar, so nao chegou a tempo na janela de 3 s. Cair fora aqui o
            # obrigaria a dizer "Oi javis" de novo, que e exatamente o "falar em
            # dois tempos" que o bloco acima evita. Entao pula-se so a resposta e
            # entra-se na sessao, que tem a paciencia certa para esperar a fala.
            motivo = self._motivo_para_descartar(texto_comando)
            if motivo is not None:
                logger.info(
                    "acordou mas nao veio comando aproveitavel (%s) - abrindo a sessao", motivo
                )
            else:
                await self._event_bus.publish("voice.command_received", {"texto": texto_comando})
                await self._event_bus.publish("voice.transcription_ready", {"texto": texto_comando})
                await self._responder(texto_comando)

            await self._conversar_ate_o_silencio()
            await self._definir_estado(EstadoVoz.IDLE)
            return True
        finally:
            await self._event_bus.publish("voice.session_ended", {})

    async def _responder(self, texto_comando: str) -> None:
        """Pensa e fala. Extraido de `ciclo_uma_vez` para a sessao poder
        repetir isto sem repetir a deteccao da palavra de ativacao."""
        await self._definir_estado(EstadoVoz.THINKING)
        _t_pensar = time.monotonic()
        self._pedido_pronto = time.monotonic()
        if self._processar_comando_em_frases is not None:
            await self._responder_falando_por_frases(texto_comando)
            logger.info("tempo: pensar+falar %.2fs", time.monotonic() - _t_pensar)
            return
        try:
            resposta = await self._processar_comando(texto_comando)
        except Exception:
            logger.exception("Falha ao processar comando de voz")
            resposta = "Desculpa, tive um problema para processar isso."

        logger.info("tempo: pensar %.2fs", time.monotonic() - _t_pensar)
        await self._definir_estado(EstadoVoz.SPEAKING)
        await self._event_bus.publish("voice.response_started", {"texto": resposta})
        await self._falar_com_protecao(resposta)
        self._registrar_tempo_da_resposta()
        await self._event_bus.publish("voice.response_finished", {"texto": resposta})

    def _registrar_tempo_da_resposta(self) -> None:
        """Uma linha por resposta: quanto custou cada etapa (2026-11-17).

        Dono: "responder mais rapido". Sem isto so dava para chutar onde o
        tempo ia - e o chute de 31/10 (trocar o Whisper) quase custou o acerto
        da transcricao. As etapas, a partir do fim da gravacao:

            transcrever  fim da gravacao -> pedido em texto (Whisper + portoes)
            1o som       pedido em texto -> primeiro som no alto-falante
                         (IA ate a 1a frase + Piper sintetizando)

        `fim de frase` e o silencio que a gravacao espera para saber que a
        pessoa acabou - ele tambem e sentido por quem fala, e e um numero de
        config, nao medido. Na janela fixa essa espera e desconhecida (ate a
        janela inteira), e o log diz isso.
        """
        fim = self._fim_gravacao
        pronto = getattr(self, "_pedido_pronto", None)
        som = getattr(self._sintetizador, "inicio_ultimo_som", None)
        self._fim_gravacao = None
        if fim is None or pronto is None or not isinstance(som, (int, float)) or som < pronto:
            return
        espera = (
            f"fim de frase {self._silencio_fim_frase_s:.1f} s"
            if self._gravou_ate_o_fim_da_frase
            else "janela fixa (espera desconhecida)"
        )
        logger.info(
            "tempo da resposta: transcrever %.1f s, 1o som %.1f s, total %.1f s (+ %s)",
            pronto - fim,
            som - pronto,
            som - fim,
            espera,
        )

    async def _identificar_falante(self, audio) -> None:
        """Publica `voice.person_recognized` se o audio pertencer a uma voz
        cadastrada da familia.

        Quem consome e o `quem_fala` (a atribuicao da conversa), o mesmo
        handler do rosto. Erros nao derrubam a conversa: identificacao e
        um extra, sem ela a conversa so volta a ser "da casa".
        """
        if self._identificador_locutor is None:
            return
        try:
            locutor = await self._identificador_locutor.identificar(audio)
        except Exception:
            logger.warning("falha ao identificar o locutor por voz", exc_info=True)
            return
        if locutor is None or locutor.nome is None:
            return
        await self._event_bus.publish(
            "voice.person_recognized",
            {"nome": locutor.nome, "confianca": locutor.confianca},
        )

    async def _conversar_ate_o_silencio(self) -> None:
        """A CONVERSA CONTINUA SEM PRECISAR CHAMAR DE NOVO (2026-08-02).

        Pedido do dono, depois de testar: *"ta horrivel"* - ele tinha que
        dizer "Fofao" antes de CADA frase.

        E o log mostrou que nao era o microfone. Numa das tentativas ele falou
        tres vezes seguidas e as tres foram transcritas LIMPAS:

            'Voce ja jogou bola?'
            'Voce ja jogou bola alguma vez?'
            'Voce gosta de jogar bola?'

        O robo ouviu perfeitamente as tres e DESCARTOU as tres, porque nenhuma
        tinha a palavra de ativacao. Ele repetiu e reformulou achando que nao
        tinha sido ouvido. Tinha.

        Aqui a palavra de ativacao passa a ABRIR uma sessao: enquanto a pessoa
        continuar falando, cada fala e um comando. O silencio e que encerra -
        e ai a palavra volta a ser exigida.

        Isto so e seguro por causa do assentamento pos-fala (ver
        `_falar_com_protecao`): sem ele, a sessao aberta faria o robo ouvir a
        propria resposta e conversar consigo mesmo em laco - que e exatamente
        o que aconteceu em 2026-08-02 antes daquele conserto.
        """
        # A SESSAO FECHAVA EM 2 s (2026-11-21, D18). Medido as 18:27:20: o
        # "Oi? Pode falar!" abriu a sessao e ela fechou 2 s depois, sem uma
        # transcricao no meio. Cada barulho curto abre a gravacao ate o fim da
        # frase, que acaba 0,7 s depois; o `tem_som` da janela inteira diz que
        # nao era fala e ela contava um silencio INTEIRO - dois barulhos
        # queimavam as duas janelas de 5 s. E frase de gente mal transcrita
        # (descartada por confianca) tambem contava como silencio.
        #   - janela de barulho curta (menos da metade da espera) vale meio
        #     silencio;
        #   - janela em que o Whisper descartou fala por confianca NAO conta:
        #     tem gente falando. No maximo MAL_OUVIDAS_SEGUIDAS_MAX seguidas,
        #     para TV ou falatorio nao segurarem a sessao aberta para sempre.
        silencio_s = 0.0
        mal_ouvidas_seguidas = 0
        while silencio_s < self._silencio_para_fechar_s:
            await self._definir_estado(EstadoVoz.LISTENING)
            try:
                audio = await self._gravar_fala(self._duracao_comando_s)
            except ErroAudio as erro:
                await self._publicar_erro_audio(erro)
                return

            if self._detector_atividade is not None and not self._detector_atividade.tem_som(
                audio
            ):
                silencio_s += self._duracao_do_silencio(audio)
                continue

            self.ultimo_audio = audio
            _t0 = time.monotonic()
            texto, _ = await asyncio.gather(
                self._transcritor.transcrever(audio),
                self._identificar_falante(audio),
            )
            motivo = self._motivo_para_descartar(texto)
            if motivo == "alucinacao":
                # Nao conta como silencio NEM como fala: o Whisper entrou em
                # laco, e nao ha informacao nenhuma ali - nem para responder,
                # nem para concluir que a pessoa foi embora.
                logger.info("descartando transcricao em laco (alucinacao): %.60s...", texto)
                continue
            if motivo is not None:
                # Vazio ou eco contam como SILENCIO. No eco, o motivo e menos
                # obvio: se o que voltou foi a voz dele, entao ninguem falou
                # com ele nessa janela - e a sessao tem que poder fechar.
                # Tratar como fala mantinha a sessao aberta para sempre,
                # alimentando o proprio laco.
                if motivo == "eco":
                    logger.info("descartando eco da propria fala: %.60s...", texto)
                elif (
                    motivo == "vazio"
                    and getattr(self._transcritor, "descartados_por_confianca", None)
                    and mal_ouvidas_seguidas < MAL_OUVIDAS_SEGUIDAS_MAX
                ):
                    mal_ouvidas_seguidas += 1
                    logger.info(
                        "sessao continua: alguem falou e eu nao entendi (%d/%d)",
                        mal_ouvidas_seguidas, MAL_OUVIDAS_SEGUIDAS_MAX,
                    )
                    continue
                silencio_s += self._duracao_do_silencio(audio)
                continue

            logger.info(
                "tempo: transcricao %.2fs (sessao) - %r",
                time.monotonic() - _t0, texto,
            )
            logger.info("sessao aberta - comando sem palavra de ativacao: %r", texto)
            await self._event_bus.publish("voice.command_received", {"texto": texto})
            await self._event_bus.publish("voice.transcription_ready", {"texto": texto})
            await self._responder(texto)
            silencio_s = 0.0
            mal_ouvidas_seguidas = 0

        if self._exigir_palavra_ativacao:
            # Sem palavra de ativacao este fim nao muda nada (a proxima sessao
            # abre na hora), e o aviso viraria uma linha a cada silencio.
            logger.info("sessao encerrada por silencio - a palavra de ativacao volta a ser exigida")

    def _duracao_do_silencio(self, audio) -> float:
        """Segundos que uma janela sem fala aceita somam para fechar a sessao.

        Substitui o "peso" do D18 (janela de barulho curta = meio silencio):
        contando o tempo de audio, a janela curta ja soma pouco sozinha. Audio
        sem tamanho (dubles, janela fixa antiga) vale a janela inteira.
        """
        try:
            return max(len(audio) / TAXA_AUDIO, SILENCIO_MINIMO_POR_JANELA_S)
        except TypeError:
            return self._duracao_comando_s

    #: Quantas repeticoes da MESMA frase curta denunciam laco do Whisper.
    _REPETICOES_PARA_ALUCINACAO = 5
    #: Uma so "palavra" com a mesma letra repetida tantas vezes nao e
    #: portugues - e o modelo travado num token ("FFFFFF...", 220 vezes).
    _LETRAS_REPETIDAS_PARA_ALUCINACAO = 8

    @classmethod
    def _parece_alucinacao(cls, texto: str) -> bool:
        """Whisper em laco, capturado ao vivo em 2026-08-02:

            'O que e o que e o que e o que e ...'   (~60 vezes)

        Ele faz isso com audio de pouco conteudo, e o robo respondia aquilo
        como se fosse pergunta - gastando um turno da conversa. Numa sessao
        aberta seria pior: viraria realimentacao.

        A assinatura e um trecho curto repetido muitas vezes seguidas. Fala
        humana nao faz isso; quando faz (alguem repetindo por enfase), sao
        duas ou tres vezes, nao cinco.

        POR QUE ELE DEIXAVA PASSAR (medido em 2026-08-05: 27 lacos no log do
        dia, 6 barrados). A versao anterior ancorava no COMECO da frase
        (`palavras[:tamanho]`), entao so via o laco que comecasse na primeira
        palavra. Escapavam tres formas, todas reais no log:

          'Voce nao sabe o que e o que e...'  laco comeca na 4a palavra
          'O que e o que e QUE E que e...'    o trecho encolhe no meio
          'FFFFFF...' (220 letras)            uma palavra so, nem era testado

        Agora a ancora desliza: qualquer posicao de partida serve.
        """
        # MINUSCULAS e sem pontuacao: o Whisper alterna a caixa entre as
        # repeticoes ("O que e o que e...") e um unico "O" contra "o" quebrava
        # a comparacao - o laco passava batido justamente no caso real que
        # motivou este codigo.
        palavras = [p.strip(".,!?;:").lower() for p in texto.split()]
        palavras = [p for p in palavras if p]
        # ANTES do piso de tamanho: o token travado e UMA palavra, e morria no
        # `len(palavras) < 5` sem nunca ser examinado.
        if any(cls._letra_travada(p) for p in palavras):
            return True
        # O piso e o proprio numero de repeticoes, nao o dobro: "sim sim sim
        # sim sim sim" tem 6 palavras e ja e claramente um laco.
        if len(palavras) < cls._REPETICOES_PARA_ALUCINACAO:
            return False
        for tamanho in range(1, 6):  # trechos de 1 a 5 palavras
            for partida in range(len(palavras) - tamanho + 1):
                trecho = palavras[partida : partida + tamanho]
                repeticoes = 0
                for inicio in range(partida, len(palavras) - tamanho + 1, tamanho):
                    if palavras[inicio : inicio + tamanho] != trecho:
                        break
                    repeticoes += 1
                if repeticoes >= cls._REPETICOES_PARA_ALUCINACAO:
                    return True
        return False

    #: Quantas palavras a transcricao precisa ter para ser testada como eco.
    #: Abaixo disso a coincidencia nao diz nada: "sim", "ta bom" ou "o que"
    #: batem com quase qualquer fala anterior por acaso.
    _PALAVRAS_MINIMAS_PARA_ECO = 4
    #: Que fracao das palavras ouvidas precisa estar na ultima fala dele.
    #: 0,7 e alto de proposito - ver o comentario sobre o erro barato.
    _FRACAO_PARA_ECO = 0.7

    def _eh_eco_da_propria_fala(self, texto: str) -> bool:
        """A transcricao e a voz DELE voltando pelo microfone?

        A trava de tempo (`falar()` so volta quando o som acabou) e a
        defesa principal; esta aqui e o cinto de seguranca, para o caso de o
        som escapar por uma fresta - um buffer de audio maior que o
        previsto, o alto-falante perto do microfone.

        NAO COMPARA TEXTO IGUAL: o Whisper devolve a fala dele mastigada, e
        exigir igualdade nao pegaria nada. Medido no laco de 2026-09-19:

            ele disse  "Duas coisas acontecerem juntas nao significa que..."
            voltou     "dois coisas acontecerem juntas now significa que..."

        Entao a conta e de SOBREPOSICAO: que fracao do que foi ouvido ja
        estava no que ele acabou de dizer. No exemplo acima, 8 das 9 palavras.

        O ERRO BARATO E PARA QUE LADO. Achar que a pessoa e eco custa uma fala
        perdida - ela repete, e a janela conta como silencio, entao a sessao
        ainda pode fechar. Achar que o eco e pessoa custa o robo conversando
        sozinho para sempre. Por isso o limiar e alto, mas existe.
        """
        if not self._ultima_fala:
            return False
        ouvidas = self._palavras(texto)
        if len(ouvidas) < self._PALAVRAS_MINIMAS_PARA_ECO:
            return False
        ditas = set(self._palavras(self._ultima_fala))
        em_comum = sum(1 for p in ouvidas if p in ditas)
        return (em_comum / len(ouvidas)) >= self._FRACAO_PARA_ECO

    def _motivo_para_descartar(self, texto: str) -> str | None:
        """Por que esta transcricao NAO deve virar um comando - ou None.

        POR QUE EXISTE (2026-09-20). Os tres testes abaixo ja eram feitos, mas
        so dentro de `_conversar_ate_o_silencio`. O caminho da palavra de
        ativacao (`ciclo_uma_vez`) mandava o texto para a IA sem olhar, e uma
        transcricao VAZIA chegava ate o modelo. Colhido no log:

            16:46:30  ouvi (rms=0.1486): 'Oi javis!'   -> acordou, respondeu
            16:46:39  ouvi (rms=0.0238): ''            -> foi para a IA assim
            16:46:39  400 Requests ending with a model turn are not supported

        O Gemini descarta a mensagem de usuario vazia, sobra o historico
        terminando na fala DELE, e a API recusa o pedido inteiro. Ou seja: uma
        janela de silencio virava uma chamada gasta e um erro no log - com a
        cota gratuita pagando a conta.

        Devolver o MOTIVO, e nao um booleano, e o que deixa os dois caminhos
        compartilharem o portao sem compartilhar a consequencia: so a sessao
        contabiliza silencio, e cada motivo pesa diferente ali (ver quem
        chama). O portao decide o que e aproveitavel; quem chama decide o que
        fazer com o descarte.
        """
        if not texto or not texto.strip():
            return "vazio"
        if self._parece_alucinacao(texto):
            return "alucinacao"
        if self._eh_eco_da_propria_fala(texto):
            return "eco"
        return None

    @staticmethod
    def _palavras(texto: str) -> list[str]:
        """So as palavras, minusculas, sem pontuacao nenhuma colada.

        Mesmo padrao de `_comando_na_janela`, e nao o `.strip(\".,!?;:\")` do
        `_parece_alucinacao`: aquele nao tira ASPAS, e a fala do robo tem. No
        primeiro teste contra o log real, ele disse `de outra \"oracao\"?` e o
        eco passou batido porque `\"oracao\"` nao casava com `oracao` - cinco
        das seis palavras batiam e a sexta morreu num par de aspas.
        """
        import re

        return re.findall(r"[\wÀ-ÿ]+", texto.lower())

    @classmethod
    def _letra_travada(cls, palavra: str) -> bool:
        """Mesma letra repetida seguidas vezes dentro de uma palavra so."""
        seguidas = 1
        for anterior, atual in zip(palavra, palavra[1:], strict=False):
            seguidas = seguidas + 1 if atual == anterior else 1
            if seguidas >= cls._LETRAS_REPETIDAS_PARA_ALUCINACAO:
                return True
        return False

    def interromper_fala(self) -> None:
        """Descarta o que ainda nao foi falado da resposta em andamento.

        Quem interrompe a conversa (o operador, um comportamento de seguranca,
        uma nova ativacao) chama isto. Sem ele, as frases ja geradas seguiriam
        saindo pela caixa depois de a conversa ter virado outra coisa.
        """
        self._interromper_fala.set()

    def calar(self) -> None:
        """O "para": descarta as frases que faltam E corta a que está saindo.

        Ligado ao "para" do planner em 2026-11-22. Até ali o robô parava as
        rodas e seguia falando a resposta inteira (`interromper_fala` existia
        e ninguém chamava).

        SÓ COM SOM NO AR. O "para" falado roda o planner DENTRO da geração da
        própria resposta ("Parado."): interromper ali descartaria o "Parado."
        e ele ficaria mudo. Pela voz ele está surdo enquanto fala, então o
        "para" falado chega com ele calado e aqui não faz nada; pelo chat, no
        meio de uma fala, há som no ar e ele corta.
        """
        if not getattr(self._sintetizador, "falando", False):
            return
        self.interromper_fala()
        calar_som = getattr(self._sintetizador, "calar", None)
        if calar_som is not None:
            calar_som()

    async def _responder_falando_por_frases(self, texto_comando: str) -> None:
        """Fala a resposta conforme ela e gerada (T5.a, 2026-07-30).

        O ganho nao vem de gerar mais rapido: vem de parar de esperar o que
        ainda nao e preciso. Enquanto o modelo escreve a segunda frase, o robo
        ja esta dizendo a primeira - que e o que uma pessoa faz. Medido
        pareado, com o prompt real: 3,33 s -> 1,84 s ate o primeiro som (-45%).

        `voice.response_started` sai com a PRIMEIRA frase e nao com o texto
        inteiro, porque nesse instante o texto inteiro ainda nao existe. Quem
        consome esse evento e a legenda do avatar (avatar_server.py): ela passa
        a acompanhar a fala em vez de aparecer pronta no fim.
        `voice.response_finished` fecha com o texto completo, como antes.

        EM ESTEIRA (2026-11-22, dono: "Piper gerando e ele ja falando"). Antes
        cada frase era gerada, tocada, seguida dos 0,9 s de assentamento, e so
        entao a proxima comecava a ser gerada: (0,9 s + sintese) de silencio
        entre TODAS as frases - 1,2 s no simulador do teste. Agora um produtor
        puxa as frases da IA e ja as gera (`Sintetizador.preparar`) enquanto a
        atual toca, e o assentamento acontece uma vez, no fim da resposta. O
        microfone segue fechado a resposta inteira, entao o eco nao muda.
        """
        self._interromper_fala.clear()
        partes: list[str] = []
        primeira = True
        preparar = getattr(self._sintetizador, "preparar", None)
        fila: asyncio.Queue = asyncio.Queue()
        fim = object()
        erro_da_ia: list[BaseException] = []

        async def _produzir() -> None:
            try:
                async for frase in self._processar_comando_em_frases(texto_comando):
                    pronta = None
                    if preparar is not None:
                        try:
                            pronta = await preparar(frase)
                        except Exception:
                            # Sem a frase pronta, `falar` gera do jeito antigo.
                            logger.warning("frase nao preparada: %.60s", frase, exc_info=True)
                    fila.put_nowait((frase, pronta))
            except Exception as erro:
                erro_da_ia.append(erro)
            finally:
                fila.put_nowait(fim)

        produtor = asyncio.ensure_future(_produzir())
        falou_sem_assentar = False
        try:
            while True:
                item = await fila.get()
                if item is fim:
                    break
                frase, pronta = item
                if self._interromper_fala.is_set():
                    logger.info(
                        "fala interrompida - descartando %d frase(s) nao ditas",
                        1 + fila.qsize(),
                    )
                    break
                if primeira:
                    await self._definir_estado(EstadoVoz.SPEAKING)
                    await self._event_bus.publish("voice.response_started", {"texto": frase})
                    primeira = False
                partes.append(frase)
                falou_sem_assentar = True
                await self._falar_com_protecao(frase, pronta=pronta, assentar=False)
                if len(partes) == 1:
                    self._registrar_tempo_da_resposta()
            if erro_da_ia:
                raise erro_da_ia[0]
        except Exception:
            logger.exception("Falha ao processar comando de voz (em frases)")
            if not partes:
                # Nada foi dito ainda: da para salvar o turno com uma frase de
                # desculpa. Se ja falamos algo, calar aqui e melhor que emendar
                # um pedido de desculpas no meio de uma resposta que fazia
                # sentido.
                desculpa = "Desculpa, tive um problema para processar isso."
                await self._definir_estado(EstadoVoz.SPEAKING)
                await self._event_bus.publish("voice.response_started", {"texto": desculpa})
                partes.append(desculpa)
                await self._falar_com_protecao(desculpa)
        finally:
            # Interrompida: a IA e o Piper param de produzir frases que nao
            # vao ser ditas.
            if not produtor.done():
                produtor.cancel()
                # gather devolve o CancelledError DO PRODUTOR como resultado,
                # mas deixa passar um cancelamento de quem chamou esta funcao.
                await asyncio.gather(produtor, return_exceptions=True)
            # O assentamento que saiu do meio da resposta, uma vez so.
            if falou_sem_assentar and self._assentamento_pos_fala_s > 0:
                await asyncio.sleep(self._assentamento_pos_fala_s)

        texto_completo = " ".join(partes)
        if primeira and not partes:
            # Nem uma frase saiu (resposta vazia): o estado precisa passar por
            # SPEAKING assim mesmo, senao quem escuta voice.status ve o robo
            # pular de THINKING direto para IDLE e conclui que ele ignorou.
            await self._definir_estado(EstadoVoz.SPEAKING)
        await self._event_bus.publish("voice.response_finished", {"texto": texto_completo})

    def _comando_na_janela(self, texto_janela: str) -> str | None:
        """O que sobrou depois da palavra de ativacao, se valer a pena.

        Devolve None quando a janela so tinha o chamado ("Jarvis!"), para o
        fluxo normal seguir e gravar o comando em seguida.
        """
        import re

        palavras = re.findall(r"[\wÀ-ÿ]+", texto_janela)
        for i, palavra in enumerate(palavras):
            if not self._detector.verificar(palavra):
                continue
            resto = " ".join(palavras[i + 1 :]).strip()
            # Curto demais quase sempre e ruido da propria ativacao ("Fofão,
            # ah") ou pedaco de palavra. Exigir algo substancial evita mandar
            # lixo para a IA - e, pior, para o Mission Planner, que poderia
            # casar por acidente com um comando de movimento.
            if len(resto) >= 6:
                return resto
            # O NOME NO FIM DA PERGUNTA (2026-11-21, D19): "O que é o Atom?"
            # nao deixava nada DEPOIS do nome e virava so um chamado - ele
            # respondia "Oi? Pode falar!" e a pergunta se perdia. Com assunto
            # ANTES do nome, a frase inteira e o pedido.
            antes = " ".join(palavras[:i]).strip()
            if len(antes) >= 6:
                return " ".join(palavras).strip()
            return None
        return None

    async def executar(self) -> None:
        self._executando = True
        while self._executando:
            try:
                await self.ciclo_uma_vez()
            except Exception:
                logger.exception("erro no laco da voz - sigo escutando")
                await asyncio.sleep(PAUSA_COM_AUDIO_EM_FALHA_S)
            if self._audio_em_falha:
                # Sem ouvidos o `gravar` falha NA HORA; sem esta pausa o laco
                # giraria a 100% de CPU publicando voice.audio_error sem parar
                # (o boot passou a seguir sem os ouvidos em 2026-11-08).
                await asyncio.sleep(PAUSA_COM_AUDIO_EM_FALHA_S)

    def parar(self) -> None:
        self._executando = False
