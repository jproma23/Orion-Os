"""Karaokê na tela da frente (pedido do dono, 2026-12-15).

Como funciona: músicas locais em `data/karaoke/`, um par por música:
`nome.lrc` (letra sincronizada, formato LRC padrão) e `nome.mp3` (ou
.wav/.ogg) com o mesmo nome. Sem música na pasta, ele diz isso e lista
o que tem - nunca inventa letra de música conhecida.

O módulo publica `display.karaoke` {estado, titulo, linha, proxima,
progresso} e a tela do avatar mostra a linha atual grande, a próxima
embaixo e a barra de progresso. O áudio toca pelo tocador do sistema
(ffplay/mpv/aplay, o que existir); sem tocador, a letra rola mesmo
assim e o log avisa.

Pontuação v1: quem canta é medido pela energia da voz que o módulo de
voz já publica? Ainda não - fica para a fatia 2, com os ouvidos. Aqui
o placar é só diversão no fim: linhas cantadas no tempo da letra.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import time
import unicodedata
from pathlib import Path
from typing import Any

from orion.kernel.event_bus import EventBus

logger = logging.getLogger(__name__)

_LINHA_LRC = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)")
_EXTENSOES_AUDIO = (".mp3", ".wav", ".ogg", ".m4a")


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto.lower())
    limpo = "".join(c if c.isalnum() else " " for c in texto if not unicodedata.combining(c))
    return " ".join(limpo.split())


def ler_lrc(texto: str) -> list[tuple[float, str]]:
    """[(segundo, linha)] ordenado. Linha sem tempo ou vazia sai."""
    linhas: list[tuple[float, str]] = []
    for bruta in texto.splitlines():
        m = _LINHA_LRC.match(bruta.strip())
        if not m:
            continue
        segundo = int(m.group(1)) * 60 + float(m.group(2))
        linha = m.group(3).strip()
        if linha:
            linhas.append((segundo, linha))
    return sorted(linhas)


class Karaoke:
    def __init__(self, event_bus: EventBus, pasta: str = "data/karaoke") -> None:
        self._event_bus = event_bus
        self._pasta = Path(pasta)
        self._tarefa: asyncio.Task | None = None
        self._processo: asyncio.subprocess.Process | None = None

    def registrar(self) -> None:
        # Sem assinatura de karaoke.pedir/parar: ninguem publicava nesses
        # topicos (auditoria do barramento 2026-12-15) e assinatura morta
        # finge uma ligacao que nao existe. O caminho real e o callback
        # do MissionPlanner (iniciar_karaoke -> tocar).
        pass

    def musicas(self) -> list[str]:
        if not self._pasta.is_dir():
            return []
        return sorted(p.stem for p in self._pasta.glob("*.lrc"))

    def _achar(self, pedido: str) -> Path | None:
        alvo = _normalizar(pedido)
        candidatas = list(self._pasta.glob("*.lrc")) if self._pasta.is_dir() else []
        for caminho in candidatas:
            if _normalizar(caminho.stem) == alvo:
                return caminho
        for caminho in candidatas:
            if alvo and alvo in _normalizar(caminho.stem):
                return caminho
        return candidatas[0] if candidatas and not alvo else None

    async def tocar(self, pedido: str = "") -> str:
        """Começa a música pedida (ou a primeira). Devolve o que falar.

        Pedido "lista" mostra as músicas na tela e fala quantas são
        (dono, 2026-12-15: "o karaokê tem a lista das músicas?")."""
        if _normalizar(pedido) in ("lista", "listar", "quais", "quais musicas"):
            musicas = self.musicas()
            await self._event_bus.publish(
                "display.karaoke",
                {"estado": "lista", "titulo": "Karaokê", "linha": "",
                 "proxima": "", "progresso": 0.0, "musicas": musicas},
            )
            if not musicas:
                return "Meu karaokê ainda está vazio. Coloca músicas na pasta data/karaoke do Notebook."
            return f"Tenho {len(musicas)} músicas no karaokê. A lista está na minha tela."
        caminho = self._achar(pedido)
        if caminho is None:
            disponiveis = ", ".join(self.musicas()) or "nenhuma ainda"
            await self._publicar("sem_musica", "", "", "")
            return (
                f"Não achei essa música no meu karaokê. Tenho: {disponiveis}. "
                "Coloca o arquivo da letra e o áudio na pasta data/karaoke do Notebook."
            )
        await self.parar()
        linhas = ler_lrc(caminho.read_text(encoding="utf-8", errors="replace"))
        if not linhas:
            return f"A letra de {caminho.stem} está vazia ou fora do formato."
        self._tarefa = asyncio.create_task(self._cantar(caminho.stem, linhas, caminho))
        return f"Karaokê! {caminho.stem}. A letra está na minha tela, canta comigo!"

    async def parar(self) -> None:
        if self._processo is not None and self._processo.returncode is None:
            self._processo.terminate()
            try:
                await asyncio.wait_for(self._processo.wait(), timeout=2.0)
            except TimeoutError:
                self._processo.kill()
        self._processo = None
        if self._tarefa is not None and not self._tarefa.done():
            self._tarefa.cancel()
            try:
                await self._tarefa
            except asyncio.CancelledError:
                pass
        self._tarefa = None

    async def _publicar(self, estado: str, titulo: str, linha: str, proxima: str,
                        progresso: float = 0.0) -> None:
        await self._event_bus.publish(
            "display.karaoke",
            {"estado": estado, "titulo": titulo, "linha": linha,
             "proxima": proxima, "progresso": round(progresso, 3)},
        )

    async def _tocar_audio(self, letra: Path) -> None:
        for extensao in _EXTENSOES_AUDIO:
            audio = letra.with_suffix(extensao)
            if not audio.is_file():
                continue
            for tocador, args in (("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet"]),
                                  ("mpv", ["--no-video", "--really-quiet"]),
                                  ("aplay", [])):
                caminho_tocador = shutil.which(tocador)
                if caminho_tocador:
                    self._processo = await asyncio.create_subprocess_exec(
                        caminho_tocador, *args, str(audio),
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                    )
                    return
            logger.warning("karaoke: sem tocador de audio (ffplay/mpv/aplay), so a letra")
            return
        logger.warning("karaoke: %s sem arquivo de audio ao lado, so a letra", letra.stem)

    async def _cantar(self, titulo: str, linhas: list[tuple[float, str]], caminho: Path) -> None:
        inicio = time.monotonic()
        duracao = linhas[-1][0] + 5.0
        await self._tocar_audio(caminho)
        try:
            for i, (segundo, linha) in enumerate(linhas):
                espera = inicio + segundo - time.monotonic()
                if espera > 0:
                    await asyncio.sleep(espera)
                proxima = linhas[i + 1][1] if i + 1 < len(linhas) else ""
                await self._publicar("cantando", titulo, linha, proxima, segundo / duracao)
            await asyncio.sleep(3.0)
            await self._publicar("fim", titulo, "👏 Muito bem!", "", 1.0)
        except asyncio.CancelledError:
            await self._publicar("parado", titulo, "", "")
            raise
        except Exception:
            logger.exception("karaoke: erro cantando - encerrando")
            await self._publicar("parado", titulo, "", "")
