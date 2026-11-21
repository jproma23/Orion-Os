"""Onde estou: o comodo reconhecido pelo que a camera VE (consciencia - espaco, 19/11).

Pedido do dono (19/11): *"nocao de tempo e espaco"*, *"lembrar de tudo"*.

## Por que pelo que se ve, e nao pela posicao

A posicao do robo vem do encoder e ZERA a cada boot ("x, y desde que liguei").
O mapa da casa (`data/mapas/casa.pgm`) e do SLAM do Nav2, que so sabe onde o
robo esta enquanto o container esta ligado - e ele fica desligado para poupar
RAM. Dizer "estou na sala" por coordenada seria chute com cara de medida.

O que da para medir a qualquer hora e o que a camera ve: sofa e televisao,
sala; geladeira e pia, cozinha; cama, quarto. E o dono pode ENSINAR: "Atom,
aqui e o escritorio" guarda os objetos vistos agora como a assinatura daquele
lugar, na tabela `ambientes` do Pi - que existe no schema desde o comeco
(`nome`, `descricao`, `assinatura_visual`) e nunca tinha sido usada.

## O que entra no prompt

"provavelmente na sala (vi sofa e televisao ha 20 s)" - sempre com o PORQUE e
com a idade. Sem nada que identifique: "nao sei em que comodo estou". Nunca um
nome sem a evidencia junto.

## Lembrar

Quando o comodo muda, a passagem vai ao diario ("estive na cozinha"), com data
e hora - e o "o que voce fez ontem?" do nivel 2 a encontra.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from typing import Any

from orion.kernel.event_bus import EventBus, Evento

logger = logging.getLogger("orion.mission.lugares")

#: Comodos que todo lar tem, pelas classes do YOLO (COCO). O dono acrescenta e
#: corrige por fala ("aqui e a cozinha") ou pelo `orion.yaml` (`lugares`).
LUGARES_PADRAO: tuple[dict[str, Any], ...] = (
    {"nome": "sala", "objetos": ["couch", "tv", "remote"]},
    {"nome": "cozinha", "objetos": ["refrigerator", "oven", "microwave", "sink", "toaster"]},
    {"nome": "quarto", "objetos": ["bed"]},
    {"nome": "banheiro", "objetos": ["toilet"]},
    {"nome": "sala de jantar", "objetos": ["dining table"]},
)
#: O que foi visto ha mais que isto nao diz mais onde estou.
JANELA_S = 90.0
#: Mesmo piso de confianca do diario: objeto duvidoso nao vira comodo.
CONFIANCA_MINIMA = 0.60
#: Passagem pelo mesmo comodo so vai ao diario de novo depois disto.
INTERVALO_DIARIO_S = 600.0
TIPO_LUGAR = "lugar"

_PT = {
    "couch": "sofá", "tv": "televisão", "remote": "controle remoto",
    "refrigerator": "geladeira", "oven": "forno", "microwave": "micro-ondas",
    "sink": "pia", "toaster": "torradeira", "bed": "cama", "toilet": "vaso sanitário",
    "dining table": "mesa de jantar", "chair": "cadeira", "laptop": "notebook",
    "book": "livro", "potted plant": "vaso de planta", "clock": "relógio",
}


def _em_portugues(classe: str) -> str:
    return _PT.get(classe, classe)


#: comodos que pedem "no" (o resto pede "na"); o dono ensina nomes novos
_MASCULINOS = ("quarto", "banheiro", "escritorio", "escritório", "corredor", "quintal",
               "closet", "porao", "porão", "jardim", "lavabo")


def no_ou_na(nome: str) -> str:
    """ "no quarto", "na sala" - o artigo certo para o comodo."""
    primeira = (nome or "").split(" ")[0]
    return f"no {nome}" if primeira in _MASCULINOS else f"na {nome}"


def o_ou_a(nome: str) -> str:
    primeira = (nome or "").split(" ")[0]
    return f"o {nome}" if primeira in _MASCULINOS else f"a {nome}"


class Lugares:
    def __init__(
        self,
        event_bus: EventBus,
        lugares: list[dict[str, Any]] | None = None,
        memoria=None,
        agora: Callable[[], float] = time.monotonic,
    ) -> None:
        self._memoria = memoria
        self._agora = agora
        #: nome -> conjunto de classes que o identificam (o ensinado vence)
        self._assinaturas: dict[str, set[str]] = {
            str(lugar["nome"]): {str(o) for o in lugar.get("objetos") or []}
            for lugar in (lugares if lugares is not None else LUGARES_PADRAO)
            if lugar.get("nome")
        }
        #: classe -> quando foi vista pela ultima vez
        self._vistos: dict[str, float] = {}
        self._ultimo_lugar: str | None = None
        self._lugar_no_diario: dict[str, float] = {}
        event_bus.subscribe("vision.object_detected", self._ao_ver)

    async def carregar(self, tentativas: int = 1, intervalo_s: float = 0.0) -> bool:
        """Os lugares ensinados, guardados no Pi (tabela `ambientes`).

        INSISTE NO BOOT (2026-11-21, D16): a carga era UMA tentativa, no mesmo
        segundo em que o enlace com o Pi subia - 5 falhas em 20-21/11, e o
        robo passava o dia sem saber que "aqui e a cozinha". Mesma corrida
        que ja tinha mordido as vozes da familia e os rostos. True = leu.
        """
        if self._memoria is None:
            return False
        for tentativa in range(1, max(1, tentativas) + 1):
            try:
                linhas = await self._memoria.recall("ambientes", limite=50)
            except Exception:
                if tentativa == tentativas:
                    logger.warning(
                        "lugares: nao consegui ler os lugares ensinados (%d tentativa(s))",
                        tentativa, exc_info=True,
                    )
                    return False
                await asyncio.sleep(intervalo_s)
                continue
            for linha in linhas:
                objetos = json.loads(linha.get("descricao") or "[]")
                if linha.get("nome") and isinstance(objetos, list):
                    self._assinaturas[str(linha["nome"])] = {str(o) for o in objetos}
            if tentativa > 1:
                logger.info("lugares ensinados carregados na tentativa %d", tentativa)
            return True
        return False

    async def _ao_ver(self, evento: Evento) -> None:
        classe = str(evento.dados.get("classe") or "")
        if not classe or float(evento.dados.get("confianca") or 0.0) < CONFIANCA_MINIMA:
            return
        self._vistos[classe] = self._agora()
        lugar = self.onde_estou()
        if lugar is not None and lugar["lugar"] != self._ultimo_lugar:
            self._ultimo_lugar = lugar["lugar"]
            await self._para_o_diario(lugar["lugar"])

    def _recentes(self) -> dict[str, float]:
        agora = self._agora()
        return {c: agora - t for c, t in self._vistos.items() if agora - t < JANELA_S}

    def onde_estou(self) -> dict[str, Any] | None:
        """O comodo com MAIS objetos seus vistos agora, ou None (empate = nao sei)."""
        recentes = self._recentes()
        placar = sorted(
            ((len(objetos & recentes.keys()), nome) for nome, objetos in self._assinaturas.items()),
            reverse=True,
        )
        if not placar or placar[0][0] == 0:
            return None
        if len(placar) > 1 and placar[1][0] == placar[0][0]:
            return None  # sofa da sala e da sala de jantar ao mesmo tempo: nao sei
        nome = placar[0][1]
        por = sorted(self._assinaturas[nome] & recentes.keys(), key=lambda c: recentes[c])
        return {"lugar": nome, "por": por, "ha_s": min(recentes[c] for c in por)}

    def bloco(self) -> str:
        lugar = self.onde_estou()
        if lugar is None:
            return (
                "ONDE ESTOU (pelo que a câmera vê): não sei em que cômodo estou - não vi "
                "agora nada que identifique um. Se perguntarem, diga isso."
            )
        vistos = " e ".join(_em_portugues(c) for c in lugar["por"])
        return (
            f"ONDE ESTOU (pelo que a câmera vê): provavelmente {no_ou_na(lugar['lugar'])} - "
            f"vi {vistos} há {lugar['ha_s']:.0f} s. É um palpite pelo que vejo, não uma "
            "posição medida: diga \"acho que estou ...\"."
        )

    async def aprender(self, nome: str) -> str:
        """ "Aqui e a cozinha": os objetos vistos AGORA viram a assinatura do lugar."""
        nome = " ".join((nome or "").lower().split()).strip(" .!?")
        for artigo in ("a ", "o ", "as ", "os "):
            if nome.startswith(artigo):
                nome = nome[len(artigo):]
        if not nome:
            return "Qual é o nome deste lugar?"
        vistos = set(self._recentes())
        if not vistos:
            return (
                f"Ainda não vejo nada aqui que me ajude a reconhecer {o_ou_a(nome)} depois. "
                "Me mostra o lugar com a câmera e me diz de novo."
            )
        self._assinaturas[nome] = vistos
        self._ultimo_lugar = nome
        if self._memoria is not None:
            try:
                await self._memoria.remember(
                    "ambientes", {"nome": nome, "descricao": json.dumps(sorted(vistos))}
                )
            except Exception:
                logger.warning("lugares: nao consegui guardar %s", nome, exc_info=True)
                return f"Entendi que aqui é {o_ou_a(nome)}, mas não consegui guardar na memória."
        coisas = ", ".join(_em_portugues(c) for c in sorted(vistos))
        return f"Guardei: aqui é {o_ou_a(nome)}. Vou reconhecer pelo que vejo agora: {coisas}."

    async def _para_o_diario(self, nome: str) -> None:
        agora = self._agora()
        if agora - self._lugar_no_diario.get(nome, float("-inf")) < INTERVALO_DIARIO_S:
            return
        self._lugar_no_diario[nome] = agora
        if self._memoria is None:
            return
        try:
            await self._memoria.remember(
                "eventos",
                {"origem": "diario", "tipo": TIPO_LUGAR,
                 "payload_json": json.dumps({"nome": nome}, ensure_ascii=False)},
            )
        except Exception:
            logger.debug("lugares: passagem pela %s nao foi ao diario", nome, exc_info=True)
