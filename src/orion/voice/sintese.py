"""Sintese de voz com Piper (Cap 9 secao 3, passos 8-9).

Cancelamento de eco simples (Cap 9 s.7): quem orquestra o Voice Core deve
parar de escutar/transcrever enquanto `falar()` esta rodando (o estado
SPEAKING cobre isso) - este modulo so cuida de sintetizar e reproduzir.

`indice_dispositivo_saida`: nesta montagem o alto-falante interno e o P2
ainda nao aparecem no audio do Linux (falta driver/quirk do codec HDA) -
o padrao usa o dispositivo de audio USB confirmado funcionando
(config/orion.yaml: voice.saida_audio_indice). None deixa o
sounddevice escolher o dispositivo padrao do sistema.
"""
from __future__ import annotations

import asyncio
import io
import logging
import threading
import time
import wave

import numpy as np
import sounddevice as sd
from piper import PiperVoice

from orion.voice import timbre as _timbre
from orion.voice.audio_utils import PASSO_ENVELOPE_S, envelope_da_fala
from orion.voice.audio_utils import reamostrar as _reamostrar
from orion.voice.pronuncia import acentuar

logger = logging.getLogger("orion.voice.sintese")

#: Serializa a ABERTURA do stream de cada fala (C6-03 em 2026-11-10;
#: reescrita em 2026-11-21, D12/D13). Global e nao por instancia porque o
#: PortAudio e um so no processo. Desde 21/11 so a propria thread da fala
#: toca no stream dela - ver `_tocar_cancelavel`.
_trava_sd = threading.Lock()

#: Pedaco de audio escrito por vez no stream da fala (2026-11-21, D12/D13).
#: E de quanto em quanto a thread confere se cancelaram: 50 ms e curto o
#: bastante para o "para" calar na hora e longo o bastante para nao picotar.
BLOCO_REPRODUCAO_S = 0.05


def _tocar_cancelavel(audio, taxa: int, dispositivo, cancelada: threading.Event, ao_comecar=None) -> None:
    """Toca `audio` num stream SO DESTA FALA, aberto e fechado nesta thread.

    POR QUE NAO `sd.play`/`sd.wait`/`sd.stop` (2026-11-21, D12 e D13): os tres
    agem sobre o stream GLOBAL do sounddevice. Cancelar chamava `sd.stop()` do
    laco asyncio - que faz `stream.stop()` + `stream.close()` - enquanto a
    thread da fala, acordada justamente por essa parada, fechava o MESMO
    stream no `finally` do `sd.wait()`. Dois `Pa_CloseStream` ao mesmo tempo:
    `double free or corruption` (D12, aula nova por cima de outra) ou todas as
    threads em futex (D13, "para" pelo chat no meio de uma fala). A
    `_trava_sd` nao cobria, porque o `sd.wait()` fica fora dela.

    Aqui quem cancela so levanta `cancelada`; o stream nunca sai desta thread.
    """
    with _trava_sd:
        if cancelada.is_set():
            return  # cancelaram durante a sintese: nem comeca a tocar
        canais = 1 if audio.ndim == 1 else audio.shape[1]
        stream = sd.OutputStream(
            samplerate=taxa, channels=canais, dtype=audio.dtype.name, device=dispositivo
        )
    try:
        stream.start()
        if ao_comecar is not None:
            ao_comecar()
        bloco = max(1, int(taxa * BLOCO_REPRODUCAO_S))
        for inicio in range(0, len(audio), bloco):
            if cancelada.is_set():
                stream.abort()  # descarta o que esta no buffer: cala ja
                return
            stream.write(audio[inicio : inicio + bloco])
        stream.stop()  # espera o fim do buffer tocar
    finally:
        stream.close()


def _recarregar_portaudio() -> None:
    """Refaz a lista de dispositivos do PortAudio.

    O PortAudio lista as placas de som UMA vez, quando o `sounddevice` e
    importado. No boot do Notebook o alto-falante USB aparece alguns segundos
    DEPOIS do processo subir; sem refazer a lista ele nunca e encontrado e a
    primeira fala levantava ValueError, derrubando conversa, camera e chat
    juntos (01/11 e 08/11). E o caminho que o proprio sounddevice indica para
    reler os dispositivos. Seguro aqui porque o unico stream do processo e o
    stream de `_tocar_cancelavel`, que roda sob `_trava_fala`.
    """
    sd._terminate()
    sd._initialize()

#: A VOZ DO FOFAO (2026-08-03) - pedido do dono: "caloroso e presente".
#:
#: O modelo continua o `pt_BR-faber-medium`, que e a voz padrao de portugues do
#: Brasil no Piper. O que muda o carater nao e o modelo, sao estes tres numeros
#: mais o tratamento em `orion.voice.timbre`.
#:
#: `length_scale` levemente acima de 1 deixa a fala menos apressada - quem fala
#: com calma soa mais acolhedor. Nao muito acima: pausado demais vira solene, e
#: solene e frio, o oposto do pedido.
#:
#: `noise_scale` um pouco acima do padrao (0,667) devolve variacao a entoacao.
#: Voz sem variacao soa robotica; variacao demais soa insegura.
#:
#: Nada disso custa latencia da PRIMEIRA frase: o streaming por frases ja
#: garante que o robo comeca a falar antes de terminar de gerar.
#: 1.05 -> 1.18 em 2026-09-17, a pedido do dono ouvindo o robo falar pela tela:
#: *"ele esta falando rapido demais, precisamos que ele fale mais lento"*. O
#: limite descrito abaixo continua valendo - pausado demais vira solene, e
#: solene e frio -, entao subiu com margem, nao ate onde daria.
#: 1.18 -> 1.40 em 2026-09-27, o dono de novo, ouvindo pela tela com o volume
#: mais alto: *"ta falando tao rapido que embola"*. Conferido antes que nao
#: era a tela pulando pedacos: frase de 5,4s tocada inteira, zero descarte no
#: log do firmware. Era ritmo mesmo.
VOZ_LENGTH_SCALE = 1.40
VOZ_NOISE_SCALE = 0.70
VOZ_NOISE_W_SCALE = 0.80


class Sintetizador:
    def __init__(
        self,
        caminho_modelo: str,
        indice_dispositivo_saida: int | None = None,
        length_scale: float = VOZ_LENGTH_SCALE,
        noise_scale: float = VOZ_NOISE_SCALE,
        noise_w_scale: float = VOZ_NOISE_W_SCALE,
        aplicar_timbre: bool = True,
    ) -> None:
        #: UMA FALA DE CADA VEZ - e isto e o que impede o robo de MORRER.
        #:
        #: Diagnosticado em 2026-08-05, depois de 10 quedas em 7 dias que
        #: ninguem tinha explicado. O servico nao levantava excecao: era morto
        #: pelo sistema com SIGSEGV (`code=killed, status=11/SEGV`), e o
        #: systemd o reerguia ~45 s depois. Do lado de fora parecia
        #: "o Fofao desconectou sozinho".
        #:
        #: Nas 4 quedas examinadas a ultima linha do log e sempre a mesma
        #: coisa: DUAS falas encostadas, uma saudacao espontanea junto de uma
        #: resposta da conversa. E ha dois caminhos independentes ate aqui -
        #: `voice_core.falar` (a conversa, disparada em `create_task`, sem
        #: ninguem esperando) e `sintetizador.falar` direto (a saudacao e a
        #: entrega de recado). Quando os dois se cruzam, `falar` roda duas
        #: vezes ao mesmo tempo, e o `asyncio.to_thread` poe as duas em
        #: THREADS de verdade em cima de dois recursos nativos que nao
        #: aguentam isso:
        #:
        #:   - `PiperVoice.synthesize_wav` - objeto C++/ONNX unico e
        #:     compartilhado, sem reentrancia;
        #:   - a saida de audio - ate 21/11 era o stream GLOBAL do
        #:     `sd.play()`/`sd.wait()`; a segunda `play` derrubava o stream com
        #:     a primeira thread ainda no `wait` (o segfault). Hoje cada fala
        #:     tem o seu (`_tocar_cancelavel`), mas duas ao mesmo tempo ainda
        #:     seriam duas vozes por cima uma da outra.
        #:
        #: A trava serializa: a segunda fala espera a primeira terminar.
        #: Ela ATRASA, nunca descarta - era exatamente a ressalva escrita em
        #: `voice_core.falar` ("uma fila mal feita esconderia a resposta em
        #: vez de atrasa-la"). As duas continuam sendo ditas, e um robo que
        #: fala 2 s depois e melhor que um robo que morre no meio da frase -
        #: foi assim que o primeiro recado entregue da historia do projeto se
        #: perdeu, com a pessoa na frente ouvindo.
        self._trava_fala = asyncio.Lock()
        #: SO O PIPER, sem a saida (2026-11-22, fala em esteira). A frase
        #: seguinte e gerada (`preparar`) enquanto a atual toca: sao dois
        #: recursos nativos diferentes, e cada um continua com UM usuario por
        #: vez - o PiperVoice por esta trava, o stream pela `_trava_fala`.
        #: threading, e nao asyncio: quem a segura e a thread da sintese.
        self._trava_sintese = threading.Lock()
        #: QUANDO ele falou, para a escuta descartar o proprio eco por TEMPO
        #: (2026-11-01). `falando` cobre a fala em curso; `fim_ultima_fala` e
        #: o instante (time.monotonic) em que a ultima terminou. Mora aqui
        #: porque TODA fala passa por `falar` - resposta, saudacao, recado.
        self.falando = False
        self.fim_ultima_fala = float("-inf")
        #: Quando o som da ultima fala comecou a tocar (monotonic) - ver `falar`.
        self.inicio_ultimo_som = float("-inf")
        #: Chamado (DA THREAD de audio) logo antes de tocar, com o envelope da
        #: fala e o passo (2026-11-12): e o que faz a boca do rosto abrir no
        #: ritmo real da voz. Quem liga decide como levar ao barramento.
        self.ao_comecar_a_tocar = None
        self._voz = PiperVoice.load(caminho_modelo)
        self._indice_dispositivo_saida = indice_dispositivo_saida
        self._aplicar_timbre = aplicar_timbre
        # Import tardio e tolerante: versoes antigas do piper nao tem
        # SynthesisConfig. Sem ele a voz sai no padrao, que e o que acontecia
        # ate hoje - nunca deixa de falar por causa de um ajuste de timbre.
        self._voz_base = (length_scale, noise_scale, noise_w_scale)
        self._config = self._montar_config(1.0)

    def _montar_config(self, ritmo: float):
        try:
            from piper.config import SynthesisConfig

            length_scale, noise_scale, noise_w_scale = self._voz_base
            return SynthesisConfig(
                length_scale=length_scale * ritmo,
                noise_scale=noise_scale,
                noise_w_scale=noise_w_scale,
            )
        except Exception:
            return None

    def ajustar_ritmo(self, ritmo: float) -> None:
        """O humor mexe no ritmo (2026-11-15): >1 fala mais devagar.

        Multiplica o `length_scale` BASE, nunca o atual - senao dez mudancas
        de humor seguidas acumulariam e a voz derivaria. Limitado a +-15%: a
        voz tem que continuar sendo a mesma pessoa.
        """
        self._config = self._montar_config(max(0.85, min(1.15, float(ritmo))))

    def _sintetizar(self, texto: str) -> tuple[np.ndarray, int]:
        """Texto -> PCM 16-bit na taxa nativa do Piper, ja com o timbre."""
        # Acento de volta (2026-11-14): "relacao" saia "relacão". Ver pronuncia.py.
        texto = acentuar(texto)
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav_out:
            if self._config is not None:
                self._voz.synthesize_wav(texto, wav_out, syn_config=self._config)
            else:
                self._voz.synthesize_wav(texto, wav_out)
        buffer.seek(0)
        with wave.open(buffer, "rb") as wav_in:
            dados = wav_in.readframes(wav_in.getnframes())
            taxa = wav_in.getframerate()
        audio = np.frombuffer(dados, dtype=np.int16)

        # O TIMBRE ANTES DA REAMOSTRAGEM, de proposito: a equalizacao e
        # feita em cima da taxa NATIVA do Piper, onde o espectro esta
        # intacto. Reamostrar primeiro e equalizar depois trabalharia sobre
        # um sinal que ja passou por interpolacao.
        if self._aplicar_timbre:
            audio = _timbre.aquecer(audio, taxa)
        return audio, taxa

    def calar(self) -> None:
        """Corta a fala que está saindo AGORA (2026-11-22, pedido do dono).

        O "para" parava as rodas e a aula, e o robô seguia falando até o fim:
        `interromper_fala` existia e ninguém a chamava. Só levanta a bandeira
        da fala atual; a própria thread dela aborta o stream em até
        BLOCO_REPRODUCAO_S (D12/D13). A fala seguinte na fila ("Parado.") sai
        normalmente. Sem fala em andamento, não faz nada.
        """
        atual = getattr(self, "_cancelar_fala_atual", None)
        if atual is not None:
            atual.set()

    def _preparar(self, texto: str) -> tuple[np.ndarray, int] | None:
        """Texto -> audio pronto para a saida (sintese + taxa do dispositivo).

        None = sem alto-falante: ele fica mudo nesta frase.
        """
        with self._trava_sintese:
            audio, taxa = self._sintetizar(texto)

        # o dispositivo de saida pode nao suportar a taxa nativa do
        # Piper (ex.: USB Audio Device so aceita 44100Hz) - reamostra
        # em vez de deixar o PortAudio recusar com "Invalid sample rate".
        try:
            info = sd.query_devices(self._indice_dispositivo_saida)
        except ValueError:
            _recarregar_portaudio()
            try:
                info = sd.query_devices(self._indice_dispositivo_saida)
            except ValueError:
                # Sem alto-falante ele fica mudo nesta frase, mas o resto
                # do robo continua de pe. A proxima fala tenta de novo.
                logger.warning(
                    "saida de audio %r nao encontrada - frase nao falada: %r",
                    self._indice_dispositivo_saida,
                    texto[:60],
                )
                return None
        taxa_dispositivo = int(info["default_samplerate"])
        if taxa_dispositivo != taxa:
            audio = _reamostrar(audio, taxa, taxa_dispositivo)
            taxa = taxa_dispositivo
        return audio, taxa

    async def preparar(self, texto: str) -> tuple[np.ndarray, int] | None:
        """Gera a frase SEM tocar (2026-11-22, fala em esteira).

        Quem fala por frases gera a proxima enquanto a atual toca e passa o
        resultado para `falar(texto, pronta=...)`. Nao pega a `_trava_fala`:
        pode correr junto de uma fala tocando, nunca junto de outra sintese.
        """
        return await asyncio.to_thread(self._preparar, texto)

    async def falar(self, texto: str, pronta: tuple[np.ndarray, int] | None = None) -> None:
        #: Pedido de cancelamento vindo do laco asyncio (2026-11-10, C6-03)
        #: ou do `calar()`. A thread olha antes de tocar e a cada
        #: BLOCO_REPRODUCAO_S tocando (`_tocar_cancelavel`); ninguem de fora
        #: mexe no stream.
        cancelada = threading.Event()

        def _sintetizar_e_reproduzir() -> None:
            preparada = pronta if pronta is not None else self._preparar(texto)
            if preparada is None:
                return
            audio, taxa = preparada

            ao_tocar = getattr(self, "ao_comecar_a_tocar", None)
            if ao_tocar is not None and not cancelada.is_set():
                try:
                    ao_tocar(envelope_da_fala(audio, taxa), PASSO_ENVELOPE_S)
                except Exception:  # noqa: BLE001
                    # rosto e enfeite: nunca impede a fala
                    logger.debug("envelope da fala falhou", exc_info=True)
            def _marcar_inicio() -> None:
                # Quando o SOM comeca (2026-11-17): a voz mede "fim da fala da
                # pessoa -> primeiro som" com isto, e a sintese do Piper fica
                # dentro da conta - que e o que quem fala com ele sente.
                self.inicio_ultimo_som = time.monotonic()

            _tocar_cancelavel(audio, taxa, self._indice_dispositivo_saida, cancelada, _marcar_inicio)

        # A trava cobre a sintese E a reproducao: soltar depois do
        # `synthesize_wav` deixaria duas falas tocando por cima uma da outra
        # nos recursos nativos. Ver `_trava_fala`. (A sintese de uma frase
        # PREPARADA ja aconteceu fora daqui, sob `_trava_sintese`.)
        async with self._trava_fala:
            self.falando = True
            # Só a fala que TEM a trava é a "atual" do `calar()`: as que
            # esperam na fila não são cortadas.
            self._cancelar_fala_atual = cancelada
            tarefa = asyncio.ensure_future(asyncio.to_thread(_sintetizar_e_reproduzir))
            try:
                # shield: cancelar `falar` NAO cancela a espera da thread.
                # Antes (ate 2026-11-10, C6-03) o cancelamento (Professor.parar,
                # o "para" falado) saia do `async with` na hora e soltava a
                # trava com a thread AINDA tocando - a fala seguinte entrava
                # num segundo `sd.play()` simultaneo, o SEGV de 05/08 - e
                # `falando` virava False com o audio no ar (a escuta religava
                # e ouvia a propria voz).
                await asyncio.shield(tarefa)
            except asyncio.CancelledError:
                # So a bandeira: quem para o audio e a propria thread, em ate
                # BLOCO_REPRODUCAO_S (D12/D13 - ver `_tocar_cancelavel`).
                cancelada.set()
                # So solta a trava (e o `falando`) depois que a thread acabou
                # de verdade. Outro cancel nesse meio-tempo nao encurta isso.
                # (`asyncio.wait` nao cancela nem relanca o erro da tarefa.)
                while not tarefa.done():
                    try:
                        await asyncio.wait({tarefa})
                    except asyncio.CancelledError:
                        continue
                if not tarefa.cancelled() and tarefa.exception() is not None:
                    logger.warning("fala cancelada terminou com erro: %r", tarefa.exception())
                raise
            finally:
                self._cancelar_fala_atual = None
                self.falando = False
                self.fim_ultima_fala = time.monotonic()

    def falou_desde(self, instante: float, rastro_s: float) -> bool:
        """True se ele estava falando a partir de `instante` (monotonic),
        contando `rastro_s` de audio ainda em transito depois de calar."""
        return self.falando or self.fim_ultima_fala + rastro_s > instante
