"""Musica e desenho: O QUE tocar, e quem pode pedir (2026-11-17).

Pedidos do dono: *"abrir o youtube"*, *"colocar uma musica"*, *"pular o
anuncio"*, *"bota um video desenho para o kamal"*, *"perguntar se o Kamal
quer ver o Optimus Prime"*, *"Peppa Pig"*.

Quem TOCA e o rosto (`orion/display/tocador.py`, que e dono da tela); aqui se
decide e se publica `display.midia`. Duas regras:

- **Desenho, so da lista do dono** (`midia.desenhos` no orion.yaml, com o link
  que ELE aprovou). O Kamal tem 3 anos: uma busca solta no YouTube pode cair
  em qualquer coisa, e quem escolhe o que uma crianca ve e o pai, nao a IA.
  Lista vazia = ele diz que ainda nao tem desenho liberado.
- **Musica, por busca** (`midia.musica_busca_livre`), com 5 resultados para o
  "pula" ter para onde ir.

Enquanto toca, "Atom" abaixa o volume (o microfone precisa ouvir a pessoa) e o
fim da conversa o devolve.
"""
from __future__ import annotations

import logging
import random
import time
import unicodedata
from collections.abc import Callable

from orion.kernel.event_bus import EventBus, Evento

logger = logging.getLogger("orion.mission.midia")

TOPICO = "display.midia"

#: Depois disto, "tocando" deixa de calar a iniciativa. O rosto nao avisa
#: quando a musica acaba sozinha (5 musicas ~ 20 min; um episodio ~ 10 min):
#: sem limite, uma musica esquecida deixaria o robo calado para sempre.
SOM_OCUPADO_MAX_S = 40 * 60


def _normalizar(texto: str) -> str:
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFD", (texto or "").lower())
        if unicodedata.category(c) != "Mn"
    )
    return " ".join("".join(c if c.isalnum() else " " for c in sem_acento).split())


class ControleMidia:
    """As acoes faladas de midia (`entrega="midia"`) caem em `executar`."""

    def __init__(
        self,
        event_bus: EventBus,
        desenhos: list[dict] | None = None,
        musica_busca_livre: bool = True,
        volume: int = 70,
        volume_ouvindo: int = 15,
        sorteio: random.Random | None = None,
        agora: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bus = event_bus
        self._agora = agora
        self._tocando_desde = float("-inf")
        #: [{nome, apelidos, url}] - so entra o que tem nome E url do YouTube
        self._desenhos = [
            d for d in desenhos or [] if str(d.get("nome") or "").strip() and d.get("url")
        ]
        self._musica_livre = musica_busca_livre
        self._volume = volume
        self._volume_ouvindo = volume_ouvindo
        self._sorteio = sorteio or random.Random()
        #: o que esta tocando ("" = nada). O rosto nao responde de volta: se a
        #: musica acabar sozinha, isto fica velho ate o proximo "para" -
        #: inofensivo, ele so diz "parei" de algo que ja tinha parado.
        self.tocando = ""
        event_bus.subscribe("voice.wake_detected", self._ao_chamarem)
        event_bus.subscribe("voice.session_ended", self._ao_fim_da_conversa)

    @property
    def ocupando_o_som(self) -> bool:
        """Tem musica ou desenho tocando (ate SOM_OCUPADO_MAX_S). Quem puxa
        conversa pergunta isto antes: falar por cima do desenho do Kamal e
        abrir o microfone com a musica alta e pior que ficar quieto."""
        return bool(self.tocando) and self._agora() - self._tocando_desde < SOM_OCUPADO_MAX_S

    @property
    def pode_tocar_musica(self) -> bool:
        return self._musica_livre

    @property
    def pode_mostrar_video(self) -> bool:
        return bool(self._desenhos)

    async def executar(self, acao: str, argumento: str = "") -> str:
        """Faz o que foi pedido e devolve o que ele FALA (a verdade do que fez)."""
        if acao == "tocar_musica":
            return await self._tocar_musica(argumento)
        if acao == "mostrar_desenho":
            return await self._mostrar_desenho(argumento)
        if acao == "pular":
            if not self.tocando:
                return "Nao tem nada tocando agora."
            await self._bus.publish(TOPICO, {"acao": "pular"})
            return "Pulando."
        if acao == "parar":
            tinha = bool(self.tocando)
            await self.parar()
            return "Pronto, parei." if tinha else "Nao tem nada tocando agora."
        raise ValueError(f"acao de midia desconhecida: {acao!r}")

    async def parar(self) -> None:
        """Tambem chamado pelo "para" de emergencia - ver mission_planner."""
        self.tocando = ""
        await self._bus.publish(TOPICO, {"acao": "parar"})

    async def _tocar_musica(self, busca: str) -> str:
        if not self._musica_livre:
            return "Ainda nao estou liberado para tocar musica."
        busca = " ".join((busca or "").split()) or "musicas animadas"
        await self._bus.publish(
            TOPICO,
            {
                "acao": "tocar",
                "tipo": "musica",
                # 5 resultados: o "pula" vai para o proximo
                "alvo": f"ytdl://ytsearch5:{busca}",
                "titulo": busca,
                "volume": self._volume,
            },
        )
        self.tocando = f"musica: {busca}"
        self._tocando_desde = self._agora()
        logger.info("midia: musica pedida - %r", busca)
        return f"Vou tocar {busca}, do YouTube."

    def _achar_desenho(self, pedido: str) -> dict | None:
        texto = _normalizar(pedido)
        if not texto:
            return None
        for desenho in self._desenhos:
            nomes = [desenho.get("nome"), *(desenho.get("apelidos") or [])]
            for nome in nomes:
                alvo = _normalizar(str(nome or ""))
                if alvo and (alvo in texto or texto in alvo):
                    return desenho
        return None

    async def _mostrar_desenho(self, pedido: str) -> str:
        if not self._desenhos:
            return (
                "Ainda nao tenho desenho liberado. O Joao Paulo precisa escolher "
                "quais eu posso mostrar."
            )
        desenho = self._achar_desenho(pedido)
        if desenho is None:
            if (pedido or "").strip():
                nomes = ", ".join(str(d["nome"]) for d in self._desenhos)
                return f"Esse eu ainda nao posso mostrar. Posso mostrar: {nomes}."
            desenho = self._sorteio.choice(self._desenhos)
        await self._bus.publish(
            TOPICO,
            {
                "acao": "tocar",
                "tipo": "video",
                "alvo": str(desenho["url"]),
                "titulo": str(desenho["nome"]),
                "volume": self._volume,
                # link de canal ou playlist: um episodio diferente a cada vez
                "aleatorio": True,
            },
        )
        self.tocando = f"desenho: {desenho['nome']}"
        self._tocando_desde = self._agora()
        logger.info("midia: desenho %r", desenho["nome"])
        return f"Vamos ver {desenho['nome']}!"

    async def _ao_chamarem(self, evento: Evento) -> None:
        if self.tocando:
            await self._bus.publish(TOPICO, {"acao": "abaixar", "volume": self._volume_ouvindo})

    async def _ao_fim_da_conversa(self, evento: Evento) -> None:
        if self.tocando:
            await self._bus.publish(TOPICO, {"acao": "voltar"})
