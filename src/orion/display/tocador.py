"""O tocador de musica e video do robo, que mora no ROSTO (2026-11-17).

Pedidos do dono: *"abrir o youtube"*, *"colocar uma musica"*, *"pular o
anuncio"*, *"bota um video desenho para o kamal"*.

## Por que no rosto

O rosto (`tools/rosto.py`) e o dono da tela: e ele que abre o Firefox da aula
por cima de si e se traz de volta quando ela acaba. Um video em tela cheia e o
mesmo caso - se outro processo abrisse o video, o rosto o veria como "fiquei
escondido sem aula" e se traria de volta a cada 2 s, por cima do desenho.

## Por que mpv + yt-dlp, e nao o site do YouTube

O `mpv` toca o video direto (o `yt-dlp` acha o endereco), sem o site: abre em
~2 s, gasta menos que o Firefox (o maior consumidor do Notebook, medido 12/11)
e **nao tem anuncio** - o "pular o anuncio" deixa de existir. Isso contraria os
termos de uso do YouTube; e escolha do dono, num robo de casa.

Quem decide O QUE tocar e o Notebook (`orion/mission/midia.py`): aqui so se
executa o `display.midia` que chega pelo SSE. O endereco e conferido (so
YouTube ou busca do yt-dlp) e vai depois de `--`, para nunca virar opcao do mpv.
"""
from __future__ import annotations

import json
import logging
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger("orion.display.tocador")

TOPICO = "display.midia"
#: Por onde se fala com o mpv que esta tocando (pausar volume, pular).
SOCKET_IPC = "/tmp/orion-mpv.sock"
#: Sites de onde ele toca. Conferido pelo HOST da URL, e nao pelo comeco do
#: texto (revisao 17/11, Y2): "https://www.youtube.com/redirect?..." passava
#: no prefixo e levava a qualquer lugar.
HOSTS_PERMITIDOS = frozenset({"www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be"})
#: Caminhos do YouTube que nao sao video nem lista (redirecionam para fora).
_CAMINHOS_PROIBIDOS = ("/redirect", "/attribution_link")


def endereco_permitido(alvo: str) -> bool:
    """Busca do yt-dlp (`ytdl://ytsearchN:...`) ou uma URL https do YouTube."""
    if alvo.startswith("ytdl://ytsearch"):
        return True
    partes = urlparse(alvo)
    return (
        partes.scheme == "https"
        and partes.hostname in HOSTS_PERMITIDOS
        and not partes.path.startswith(_CAMINHOS_PROIBIDOS)
    )


def urls_aprovadas_da_config(caminho: str | Path = "config/orion.yaml") -> frozenset[str]:
    """Os links de desenho que o dono aprovou (`midia.desenhos[].url`).

    O rosto le daqui, e nao do evento: a regra "desenho so da lista" valia so
    no Notebook (`midia.py`), e o tocador aceitava video de busca livre de
    quem mandasse o evento (revisao 17/11, Y1). Arquivo ausente ou ilegivel =
    nenhum video aprovado (o mais seguro para uma crianca de 3 anos).
    """
    try:
        import yaml

        dados = yaml.safe_load(Path(caminho).read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        logger.warning("tocador: nao li a lista de desenhos em %s - nenhum video aprovado", caminho)
        return frozenset()
    desenhos = ((dados.get("midia") or {}).get("desenhos")) or []
    return frozenset(str(d.get("url")) for d in desenhos if isinstance(d, dict) and d.get("url"))


#: 480p: a tela do robo e pequena, e o Wi-Fi da casa ja carrega a camera e o audio.
FORMATO_VIDEO = "best[height<=480]/bestvideo[height<=480]+bestaudio/best"
FORMATO_MUSICA = "bestaudio/best"


def comando_mpv(dados: dict, socket_ipc: str = SOCKET_IPC) -> list[str] | None:
    """A linha de comando do mpv para um `tocar`, ou None se o pedido nao vale."""
    alvo = str(dados.get("alvo") or "")
    if not endereco_permitido(alvo):
        logger.warning("midia recusada: endereco fora do YouTube (%r)", alvo[:80])
        return None
    volume = int(max(0, min(100, float(dados.get("volume") or 70))))
    comando = [
        "mpv",
        "--no-terminal",
        f"--input-ipc-server={socket_ipc}",
        f"--volume={volume}",
    ]
    if dados.get("tipo") == "video":
        comando += ["--fs", f"--ytdl-format={FORMATO_VIDEO}"]
    else:
        # musica: so o som, e o rosto continua na tela
        comando += ["--no-video", f"--ytdl-format={FORMATO_MUSICA}"]
    if dados.get("aleatorio"):
        comando.append("--shuffle")
    return [*comando, "--", alvo]


class TocadorMidia:
    """Abre, controla e fecha o mpv. `lancar` e `enviar_ipc` sao injetaveis."""

    def __init__(
        self,
        lancar=None,
        enviar_ipc=None,
        socket_ipc: str = SOCKET_IPC,
        videos_aprovados: frozenset[str] = frozenset(),
    ) -> None:
        #: VIDEO so destes links (a lista do dono) - ver urls_aprovadas_da_config.
        #: Musica (so som) continua por busca.
        self._videos_aprovados = frozenset(videos_aprovados)
        self._lancar = lancar or (lambda comando: subprocess.Popen(comando))
        self._enviar_ipc = enviar_ipc or self._ipc_unix
        self._socket_ipc = socket_ipc
        self._processo = None
        self._tipo = ""
        self._volume = 70

    @property
    def tocando(self) -> bool:
        return self._processo is not None and self._processo.poll() is None

    @property
    def video_na_tela(self) -> bool:
        """Video em tela cheia agora: o rosto nao deve se trazer de volta."""
        return self.tocando and self._tipo == "video"

    def ao_evento(self, topico: str, dados: dict) -> None:
        if topico != TOPICO or not isinstance(dados, dict):
            return
        acao = dados.get("acao")
        if acao == "tocar":
            self._tocar(dados)
        elif acao == "parar":
            self.parar()
        elif acao == "pular":
            self._comandar(["playlist-next", "force"])
        elif acao == "abaixar":
            # alguem chamou "Atom": abaixa para o microfone ouvir a pessoa
            self._comandar(["set_property", "volume", int(dados.get("volume") or 15)])
        elif acao == "voltar":
            self._comandar(["set_property", "volume", self._volume])

    def tique(self) -> None:
        """Percebe quando o mpv acabou sozinho (fim da musica, rede caiu)."""
        if self._processo is not None and self._processo.poll() is not None:
            logger.info("midia: o %s acabou", self._tipo or "tocador")
            self._processo = None
            self._tipo = ""

    def _tocar(self, dados: dict) -> None:
        aprovado = str(dados.get("alvo") or "") in self._videos_aprovados
        if dados.get("tipo") == "video" and not aprovado:
            # A REGRA DO KAMAL MORA AQUI TAMBEM (revisao 17/11, Y1): o video vai
            # para a tela de uma crianca de 3 anos, e quem decide e o dono.
            logger.warning("midia recusada: video fora da lista do dono (%r)", dados.get("alvo"))
            return
        comando = comando_mpv(dados, self._socket_ipc)
        if comando is None:
            return
        self.parar()  # uma coisa tocando por vez
        try:
            self._processo = self._lancar(comando)
        except Exception:  # noqa: BLE001
            logger.exception("nao consegui abrir o mpv (instalado? apt install mpv yt-dlp)")
            return
        self._tipo = "video" if dados.get("tipo") == "video" else "musica"
        self._volume = int(max(0, min(100, float(dados.get("volume") or 70))))
        logger.info("midia: tocando %s - %s", self._tipo, dados.get("titulo") or "?")

    def parar(self) -> None:
        if not self.tocando:
            self._processo = None
            return
        self._processo.terminate()
        try:
            self._processo.wait(timeout=3)
        except Exception:  # noqa: BLE001
            self._processo.kill()
        self._processo = None
        logger.info("midia: parada - volta o rosto")
        self._tipo = ""

    def _comandar(self, comando: list) -> None:
        if not self.tocando:
            return
        try:
            self._enviar_ipc(comando)
        except Exception:  # noqa: BLE001
            logger.debug("mpv nao respondeu ao comando %r", comando, exc_info=True)

    def _ipc_unix(self, comando: list) -> None:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conexao:
            conexao.settimeout(1.0)
            conexao.connect(self._socket_ipc)
            conexao.sendall((json.dumps({"command": comando}) + "\n").encode())
