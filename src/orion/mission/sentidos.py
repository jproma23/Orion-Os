"""Painel dos sentidos: o robo sabe quando esta cego, surdo ou sem corpo.

Pedido do dono (2026-11-15), item 1 do plano de autonomia: "autodiagnostico
que conversa". O caso que o motivou: a DV20 parou de mandar quadros em 14/11
17:40 e por 13 h nenhuma parte do robo soube - ele mapeou, andou, bateu no
corredor e disse "ja estou atras de voce" com a camera cega. Cada sentido ja
sabia dizer o proprio estado (`motivo_cego` da visao, `conectado` dos
ouvidos, o supervisor do link); faltava alguem PERGUNTAR, guardar DESDE
QUANDO, e entregar isso a quem conversa.

Cada sentido e um callable sem argumento: None = estou bem, texto = o motivo
da falha. O painel nao conhece os sentidos por dentro - so pergunta.

Falha so vale depois de `confirmar_s` seguidos: a visao fica "sem cena nova"
por um instante a cada reabertura, e um robo que anuncia cegueira a cada
piscada perde a credibilidade do aviso que importa.

AVISO FALADO (2026-12-12, iniciativa com motivo): com `avisar`, o painel diz
em voz alta quando um sentido CAI ("perdi a camera desde as 17:40: ...") e,
se tinha avisado, quando ele VOLTA. Uma fala por queda. No horario de silencio
nao fala: se o sentido ainda estiver caido quando o silencio acabar, o aviso
sai entao; se voltou de madrugada, ninguem e acordado por uma noticia velha.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Awaitable, Callable

logger = logging.getLogger("orion.mission.sentidos")

Verificador = Callable[[], "str | None"]

#: Quanto tempo seguido falhando ate virar fato (s).
CONFIRMAR_S = 10.0
#: De quanto em quanto tempo o laco de fundo pergunta (s).
INTERVALO_S = 5.0


@dataclass
class _Sentido:
    nome: str
    verificar: Verificador
    #: monotonic de quando comecou a falhar (ainda nao confirmado ou ja).
    falhando_desde: float | None = None
    #: hora local de quando a falha COMECOU - e o que a fala diz ("desde 17:40").
    falhando_desde_hora: datetime | None = None
    confirmado: bool = False
    motivo: str = ""
    #: A queda atual ja foi dita em voz alta.
    avisado: bool = False


class PainelSentidos:
    def __init__(
        self,
        confirmar_s: float = CONFIRMAR_S,
        relogio: Callable[[], float] = time.monotonic,
        agora: Callable[[], datetime] = datetime.now,
        avisar: Callable[[str], Awaitable[None]] | None = None,
        horario_silencio: tuple[int, int] | None = None,
    ) -> None:
        self._confirmar_s = confirmar_s
        self._relogio = relogio
        self._agora = agora
        self._avisar = avisar
        self._horario_silencio = horario_silencio
        self._sentidos: list[_Sentido] = []
        #: Falas de "voltou" esperando o laco: `avaliar` e sincrono.
        self._voltaram: list[str] = []

    def registrar(self, nome: str, verificar: Verificador) -> None:
        self._sentidos.append(_Sentido(nome, verificar))

    def avaliar(self) -> None:
        """Pergunta a cada sentido e registra as bordas (caiu / voltou)."""
        agora = self._relogio()
        for s in self._sentidos:
            try:
                motivo = s.verificar()
            except Exception as erro:  # noqa: BLE001 - verificar quebrado = sentido sem resposta
                motivo = f"nao consegui verificar ({erro})"
            if not motivo:
                if s.confirmado:
                    logger.info("sentido VOLTOU: %s", s.nome)
                if s.avisado:
                    self._voltaram.append(s.nome)
                s.falhando_desde = None
                s.falhando_desde_hora = None
                s.confirmado = False
                s.avisado = False
                s.motivo = ""
                continue
            s.motivo = motivo
            if s.falhando_desde is None:
                s.falhando_desde = agora
                s.falhando_desde_hora = self._agora()
            if not s.confirmado and agora - s.falhando_desde >= self._confirmar_s:
                s.confirmado = True
                logger.error(
                    "sentido CAIU: %s - %s (desde %s)",
                    s.nome, motivo, s.falhando_desde_hora.strftime("%H:%M"),
                )

    def falhas(self) -> list[tuple[str, str, str]]:
        """(nome, motivo, "HH:MM" de quando comecou) dos sentidos confirmados."""
        return [
            (s.nome, s.motivo, s.falhando_desde_hora.strftime("%H:%M"))
            for s in self._sentidos
            if s.confirmado and s.falhando_desde_hora is not None
        ]

    def bloco(self) -> str:
        """O texto que entra no prompt. Vazio se nada foi registrado."""
        if not self._sentidos:
            return ""
        falhas = self.falhas()
        if not falhas:
            nomes = ", ".join(s.nome for s in self._sentidos)
            return f"MEUS SENTIDOS AGORA: todos respondendo ({nomes})."
        linhas = [
            f"- {nome}: FALHANDO desde as {desde} - {motivo}" for nome, motivo, desde in falhas
        ]
        return (
            "MEUS SENTIDOS AGORA (autodiagnostico):\n"
            + "\n".join(linhas)
            + "\n- o que depende de um sentido que falha, eu NAO sei agora: diga isso, "
            "e se perguntarem como estou, conte o que esta falhando e desde quando"
        )

    def em_silencio(self) -> bool:
        """True no horario em que a casa dorme (mesma regra dos impulsos do Pi)."""
        if not self._horario_silencio:
            return False
        inicio, fim = self._horario_silencio
        hora = self._agora().hour
        if inicio <= fim:
            return inicio <= hora < fim
        return hora >= inicio or hora < fim

    def avisos_pendentes(self) -> list[str]:
        """As frases a dizer agora, marcando cada queda como avisada.

        Vazio no silencio: as quedas ficam sem marca e saem quando ele acabar;
        os "voltou" de madrugada sao descartados (so se diz que voltou o que
        se disse que caiu, e de madrugada nada foi dito).
        """
        if self.em_silencio():
            self._voltaram.clear()
            return []
        frases = [f"Voltei a ter {nome}." for nome in self._voltaram]
        self._voltaram.clear()
        for s in self._sentidos:
            if s.confirmado and not s.avisado and s.falhando_desde_hora is not None:
                s.avisado = True
                frases.append(
                    f"Aviso: estou sem {s.nome} desde as "
                    f"{s.falhando_desde_hora.strftime('%H:%M')}. {s.motivo.rstrip('.')}."
                )
        return frases

    async def vigiar(self, intervalo_s: float = INTERVALO_S) -> None:
        """Laco de fundo: sem ele, "desde" seria a hora da primeira pergunta."""
        while True:
            self.avaliar()
            if self._avisar is not None:
                for frase in self.avisos_pendentes():
                    try:
                        await self._avisar(frase)
                    except Exception:
                        logger.warning("nao consegui falar o aviso: %s", frase, exc_info=True)
            await asyncio.sleep(intervalo_s)


class LeitorEstadoPi:
    """O `/estado` da webui do Pi, lido em segundo plano e guardado.

    Os verificadores do painel sao sincronos e rapidos; ler HTTP dentro deles
    travaria o laco. Este leitor busca a cada `intervalo_s` e os verificadores
    so olham o que ele guardou. E a mesma fonte do CorpoAgora e da tela do
    mapa - nenhum caminho novo ate o dado.
    """

    def __init__(
        self,
        url: str,
        intervalo_s: float = INTERVALO_S,
        relogio: Callable[[], float] = time.monotonic,
        ler: Callable[[str], dict] | None = None,
    ) -> None:
        self._url = url
        self._intervalo_s = intervalo_s
        self._relogio = relogio
        self._ler = ler or _ler_json
        self.estado: dict | None = None
        self._erro = ""
        #: (timestamp_s do LiDAR, quando ele mudou pela ultima vez)
        self._lidar_ts: float | None = None
        self._lidar_mudou_em: float | None = None

    def atualizar(self) -> None:
        try:
            self.estado = (self._ler(self._url) or {}).get("estado") or {}
            self._erro = ""
        except Exception as erro:  # noqa: BLE001
            self.estado = None
            self._erro = str(erro) or type(erro).__name__
            return
        ts = (self.estado.get("lidar") or {}).get("timestamp_s")
        if ts != self._lidar_ts:
            self._lidar_ts = ts
            self._lidar_mudou_em = self._relogio()

    async def vigiar(self) -> None:
        while True:
            await asyncio.to_thread(self.atualizar)
            await asyncio.sleep(self._intervalo_s)

    def _sem_estado(self) -> str | None:
        if self.estado is None:
            return f"nao consigo ler o estado do Pi ({self._erro or 'ainda sem leitura'})"
        return None

    def retrato(self) -> dict | None:
        """O RetratoDoMundo do Pi (bloco `mundo`), para o prompt da conversa."""
        if self.estado is None:
            return None
        return self.estado.get("mundo") or None

    def corpo(self) -> str | None:
        if motivo := self._sem_estado():
            return motivo
        if (self.estado.get("mundo") or {}).get("telemetria_viva") is False:
            return "o ESP32 do corpo parou de mandar telemetria"
        return None

    def lidar(self, parado_s: float = CONFIRMAR_S * 2) -> str | None:
        if motivo := self._sem_estado():
            return motivo
        lidar = self.estado.get("lidar") or {}
        if not lidar.get("valido"):
            return "o LiDAR esta sem leitura valida"
        if self._lidar_mudou_em is not None and self._relogio() - self._lidar_mudou_em > parado_s:
            return "o LiDAR parou de mandar leituras novas"
        return None

    def bussola(self) -> str | None:
        if self._sem_estado():
            return None  # quem avisa a falta do Pi e o corpo/LiDAR; uma vez basta
        if (self.estado.get("hardware") or {}).get("bussola_conectada") is False:
            return "a bussola nao responde"
        return None


def _ler_json(url: str) -> dict:
    import json
    import urllib.request

    with urllib.request.urlopen(url, timeout=3) as resposta:  # noqa: S310 - URL da config
        return json.loads(resposta.read().decode("utf-8"))
