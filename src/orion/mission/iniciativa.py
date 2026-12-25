"""Puxar conversa: ele fala primeiro com quem esta por perto, com calma.

Pedido do dono (2026-11-17): *"o robo tem q buscar alegria tem q ser emotivo
e empatia tem buscar esta proximo das pessoas e conversar"*, *"puxando
conversas"*, *"mais sempre com calma para dar tempo ouvir"*, *"precisa
acessar a internet"*, *"ele tem usar tudo q pode para entreter"* e *"ele deve
perguntar se a pessoa deseja ouvir uma musica ou algo do tipo"*.

## O que ja existia, e o que faltava

A saudacao (`saudacao.py`) fala quando alguem CHEGA. Os impulsos do Pi (solidao,
tedio) fazem ele procurar gente. Faltava o meio: a pessoa esta ali ha um
tempo, ninguem fala nada - e ele, que tem assunto (clima, noticias, o que viu
hoje, aulas, historinhas), fica calado esperando ser chamado.

## As regras que o mantem com calma

- So com quem FICOU: visto sem parar ha `presenca_min_s`. Quem passa pela sala
  recebe a saudacao, nao uma conversa.
- So depois de um silencio: nenhuma conversa, nem saudacao, ha `calma_s`.
- Raro: no maximo uma iniciativa a cada `intervalo_s`, e uma por pessoa a cada
  `por_pessoa_s`. De madrugada (`horario_silencio`), nunca.
- Uma ou duas frases e UMA pergunta no fim. Depois ele ESCUTA: a sessao de
  conversa abre sem precisar dizer o nome (`abrir_sessao`), e fecha sozinha
  no silencio, como qualquer outra.

## A regra que o mantem honesto

Toda iniciativa tem um MOTIVO de verdade: um dado da internet (com a fonte),
algo do diario de hoje, ou uma OFERTA do que ele sabe fazer. Oferta de coisa
que ele nao faz nao entra: "quer ouvir uma musica?" so existe com
`pode_tocar_musica=True` - prometer e nao cumprir e o defeito que este projeto
mais persegue (a "promessa vazia" do GOAP, 04/08). E puxar conversa nao e narrar o que ele
esta fazendo (tirado em 09/08): e falar COM a pessoa, sobre ela ou para ela.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from orion.kernel import tarefas
from orion.kernel.event_bus import EventBus, Evento
from orion.mission.acoes_faladas import sem_marcador

logger = logging.getLogger("orion.mission.iniciativa")

#: Visto ha menos que isto = ainda esta aqui.
VISTO_HA_S = 3.0
#: Depois de chegar perto de alguem, por quanto tempo ele puxa assunto sem a
#: espera de calma (s): a camera pode levar alguns quadros para reconhecer.
CHEGOU_VALE_S = 30.0
#: Sumiu do quadro por mais que isto = a presenca recomeca a contar.
PERDIDO_S = 15.0

#: Estados da voz em que ele esta ocupado (`voice.status`).
VOZ_OCUPADA = frozenset({"WAKE_DETECTED", "TRANSCRIBING", "THINKING", "SPEAKING"})
#: O que conta como "alguem conversou" - zera o relogio da calma.
TOPICOS_DE_CONVERSA = (
    "voice.wake_detected",
    "voice.response_finished",
    "voice.session_ended",
    "voice.saudacao",
)

#: Relacao (orion.yaml, `familia`) que pede o repertorio de crianca.
RELACOES_CRIANCA = frozenset({"irmao"})


@dataclass(frozen=True)
class Motivo:
    """Sobre o que puxar conversa. `fato` vazio = so a oferta."""

    tipo: str
    fato: str
    #: o que pedir a IA que faca com o fato (e o que a frase de reserva diz)
    pedido: str
    #: frase de reserva se a IA nao responder; `{nome}` e `{fato}` sao trocados
    reserva: str


#: As ofertas que NAO dependem de rede. Cada uma e algo que ele de fato faz:
#: `buscar` (Wikipedia) para a curiosidade, o professor para a aula, e a
#: propria IA para a historinha e a conversa sobre o dia.
OFERTAS_ADULTO = (
    Motivo(
        "curiosidade",
        "",
        "ofereca contar uma curiosidade (se a pessoa aceitar, voce busca na "
        "internet um assunto interessante e conta)",
        "{nome}, quer ouvir uma curiosidade?",
    ),
    Motivo(
        "aula",
        "",
        "ofereca uma aula rapidinha no quadro, sobre um assunto que a pessoa escolher",
        "{nome}, quer uma aula rapidinha no quadro? Voce escolhe o assunto.",
    ),
)
OFERTAS_CRIANCA = (
    Motivo(
        "historinha",
        "",
        "ofereca contar uma historinha curta e alegre",
        "{nome}, quer ouvir uma historinha?",
    ),
    Motivo(
        "brincadeira",
        "",
        "convide para uma brincadeira de adivinhar bichos pelo som (voce faz o "
        "som, a crianca adivinha)",
        "{nome}, vamos brincar de adivinhar o bicho? Eu faco o som e voce adivinha!",
    ),
)
#: So entra com `pode_mostrar_video=True`, e so para crianca: o desenho de que
#: ela gosta (dono, 17/11: "perguntar se o Kamal quer ver o Optimus Prime",
#: "Peppa Pig"). O video em si e de uma lista que o dono aprovou - nunca
#: escolhido pela IA para uma crianca de 3 anos.
OFERTA_DESENHO = Motivo(
    "desenho",
    "",
    "pergunte se a crianca quer ver um desenho de que ela gosta, pelo nome do desenho",
    "{nome}, quer ver um desenho?",
)
#: So entra com `pode_tocar_musica=True` - ver o cabecalho.
OFERTA_MUSICA = Motivo(
    "musica",
    "",
    "pergunte se a pessoa quer ouvir uma música",
    "{nome}, quer ouvir uma música?",
)


class PuxarConversa:
    """Decide QUANDO e SOBRE O QUE puxar conversa, e entao fala e escuta.

    Puro no tempo: `agora` (monotonic) e `relogio` (hora local) vem de fora.
    """

    def __init__(
        self,
        event_bus: EventBus,
        falar: Callable[[str], Awaitable[None]],
        abrir_sessao: Callable[[], None],
        compor: Callable[[str], Awaitable[str]] | None = None,
        familia: list[dict] | None = None,
        consultar_internet: Callable[[str], Awaitable[object]] | None = None,
        observacoes: Callable[[], Awaitable[list[dict]]] | None = None,
        ler_humor: Callable[[], object] | None = None,
        registrar_no_historico: Callable[[str, str], None] | None = None,
        pode_tocar_musica: bool = False,
        pode_mostrar_video: bool = False,
        som_ocupado: Callable[[], bool] | None = None,
        presenca_min_s: float = 20.0,
        calma_s: float = 240.0,
        intervalo_s: float = 900.0,
        por_pessoa_s: float = 2400.0,
        horario_silencio: tuple[int, int] | None = (22, 7),
        agora: Callable[[], float] = time.monotonic,
        relogio: Callable[[], time.struct_time] = time.localtime,
        sorteio: random.Random | None = None,
    ) -> None:
        self._falar = falar
        self._abrir_sessao = abrir_sessao
        self._compor = compor
        self._relacao_de = {str(p.get("nome")): str(p.get("relacao", "")) for p in familia or []}
        self._descricao_de = {
            str(p.get("nome")): str(p.get("descricao", "")) for p in familia or []
        }
        #: nome -> do que a pessoa gosta (orion.yaml, `familia[].gostos`). Dono,
        #: 17/11: *"kamal gosta do transformers"*. Vai para a fala como ASSUNTO
        #: possivel, nao como obrigacao: a IA usa quando combina com a oferta.
        self._gostos_de = {
            str(p.get("nome")): [str(g) for g in p.get("gostos") or []] for p in familia or []
        }
        self._consultar_internet = consultar_internet
        self._observacoes = observacoes
        self._ler_humor = ler_humor
        self._registrar_no_historico = registrar_no_historico
        self._pode_tocar_musica = pode_tocar_musica
        self._pode_mostrar_video = pode_mostrar_video
        #: musica ou desenho tocando (ControleMidia.ocupando_o_som): fica quieto
        self._som_ocupado = som_ocupado
        self._presenca_min_s = presenca_min_s
        self._calma_s = calma_s
        self._intervalo_s = intervalo_s
        self._por_pessoa_s = por_pessoa_s
        self._horario_silencio = horario_silencio
        self._agora = agora
        self._relogio = relogio
        self._sorteio = sorteio or random.Random()

        #: nome -> (desde quando esta aqui sem sumir, ultima vez visto)
        self._presenca: dict[str, tuple[float, float]] = {}
        # Ligado ja "calmo ha um tempo" seria falar no boot: comeca contando.
        self._ultima_conversa = agora()
        self._ultima_iniciativa = float("-inf")
        self._por_pessoa: dict[str, float] = {}
        #: nome -> tipo do ultimo motivo usado (para variar o assunto)
        self._ultimo_tipo: dict[str, str] = {}
        self._voz_ocupada = False

        event_bus.subscribe("vision.person_recognized", self._ao_ver)
        event_bus.subscribe("navigation.chegou_perto", self._ao_chegar_perto)
        #: Ate quando "acabou de chegar perto de alguem" vale - ver `candidato`.
        self._chegou_ate = float("-inf")
        event_bus.subscribe("voice.status", self._ao_mudar_voz)
        for topico in TOPICOS_DE_CONVERSA:
            event_bus.subscribe(topico, self._ao_conversar)

    # ------------------------------------------------------------ eventos

    async def _ao_ver(self, evento: Evento) -> None:
        nome = str((evento.dados or {}).get("nome") or "").strip()
        if not nome:
            return
        agora = self._agora()
        desde, ultimo = self._presenca.get(nome, (agora, agora))
        if agora - ultimo > PERDIDO_S:
            desde = agora  # saiu e voltou: a presenca recomeca
        self._presenca[nome] = (desde, agora)

    async def _ao_chegar_perto(self, evento: Evento) -> None:
        """Ele FOI ate a pessoa (2026-11-17): e a hora de falar.

        Revisao independente de 17/11 (C1): o Pi repassava `navigation.chegou_perto`
        e ninguem aqui escutava - ele chegava e ficava mudo na frente da pessoa,
        o "publicar no vazio" de sempre. A calma de 4 min nao vale aqui: ele foi
        ate la justamente para conversar. Fora do despacho do bus: a IA leva
        segundos.
        """
        if (evento.dados or {}).get("resultado") != "chegou":
            return
        self._chegou_ate = self._agora() + CHEGOU_VALE_S
        tarefas.disparar(self.tentar(), "iniciativa_chegou")

    async def _ao_mudar_voz(self, evento: Evento) -> None:
        self._voz_ocupada = str((evento.dados or {}).get("estado") or "") in VOZ_OCUPADA

    async def _ao_conversar(self, evento: Evento) -> None:
        self._ultima_conversa = self._agora()

    # ------------------------------------------------------------ decisao

    def _em_silencio_da_casa(self) -> bool:
        if not self._horario_silencio:
            return False
        inicio, fim = self._horario_silencio
        hora = self._relogio().tm_hour
        return inicio <= hora or hora < fim if inicio > fim else inicio <= hora < fim

    def candidato(self) -> str | None:
        """Com quem puxar conversa AGORA, ou None. Nao fala nada."""
        agora = self._agora()
        if self._voz_ocupada or self._em_silencio_da_casa():
            return None
        if self._som_ocupado is not None and self._som_ocupado():
            return None
        if agora < self._chegou_ate:
            # chegou perto de alguem agora: fala com quem esta a vista, sem a
            # espera de calma, e uma vez so (tentar() zera a janela)
            vistos = [(ultimo, nome) for nome, (_, ultimo) in self._presenca.items()
                      if agora - ultimo < VISTO_HA_S]
            if vistos:
                return max(vistos)[1]
        if agora - self._ultima_conversa < self._calma_s:
            return None
        if agora - self._ultima_iniciativa < self._intervalo_s:
            return None
        presentes = [
            (desde, nome)
            for nome, (desde, ultimo) in self._presenca.items()
            if agora - ultimo < VISTO_HA_S
            and agora - desde >= self._presenca_min_s
            and agora - self._por_pessoa.get(nome, float("-inf")) >= self._por_pessoa_s
        ]
        # quem esta ha mais tempo sem conversa vem primeiro
        return min(presentes)[1] if presentes else None

    async def _motivos(self, nome: str) -> list[Motivo]:
        """Tudo sobre o que ele PODE falar com esta pessoa agora."""
        crianca = self._relacao_de.get(nome) in RELACOES_CRIANCA
        motivos: list[Motivo] = list(OFERTAS_CRIANCA if crianca else OFERTAS_ADULTO)
        if self._pode_tocar_musica:
            motivos.append(OFERTA_MUSICA)
        if crianca:
            if self._pode_mostrar_video:
                motivos.append(OFERTA_DESENHO)
            return motivos

        # A INTERNET (dono: "precisa acessar a internet"). O achado ja vem com a
        # fonte colada (internet.py) - e e isso que vai para a fala.
        if self._consultar_internet is not None:
            for tipo, termo, pedido, reserva in (
                (
                    "clima",
                    "previsao do tempo hoje",
                    "comente o tempo de hoje, citando a fonte, e pergunte algo "
                    "sobre o dia ou os planos da pessoa",
                    "{nome}, {fato} Vai sair hoje?",
                ),
                (
                    "noticia",
                    "noticias de hoje",
                    "conte UMA das manchetes, citando a fonte, e pergunte se a "
                    "pessoa quer saber mais",
                    "{nome}, {fato} Quer saber mais de alguma?",
                ),
            ):
                try:
                    achado = await asyncio.wait_for(self._consultar_internet(termo), 10.0)
                except Exception:
                    logger.info("iniciativa: internet sem %s agora", tipo, exc_info=True)
                    continue
                if achado is not None:
                    motivos.append(Motivo(tipo, achado.para_falar(), pedido, reserva))

        if self._observacoes is not None:
            try:
                vistos = await self._observacoes()
            except Exception:
                logger.debug("iniciativa: diario indisponivel", exc_info=True)
                vistos = []
            if vistos:
                resumo = "; ".join(
                    f"{o.get('quando', '?')} {o.get('o_que', '?')}" for o in vistos[-3:]
                )
                motivos.append(
                    Motivo(
                        "dia",
                        f"hoje você registrou: {resumo}",
                        "pergunte como esta sendo o dia da pessoa; se algo do que "
                        "você registrou tiver a ver com ela, use - sem recitar horarios",
                        "{nome}, como esta sendo o seu dia?",
                    )
                )
        return motivos

    async def _escolher_motivo(self, nome: str) -> Motivo:
        motivos = await self._motivos(nome)
        # varia o assunto: o ultimo tipo usado com esta pessoa vai para o fim
        novos = [m for m in motivos if m.tipo != self._ultimo_tipo.get(nome)] or motivos
        return self._sorteio.choice(novos)

    async def _escrever(self, nome: str, motivo: Motivo) -> str:
        reserva = motivo.reserva.format(nome=nome, fato=motivo.fato).strip()
        if self._compor is None:
            return reserva
        quem = nome
        if descricao := self._descricao_de.get(nome):
            quem = f"{nome} ({descricao})"
        humor = ""
        if self._ler_humor is not None:
            try:
                humor = self._ler_humor().linha_para_prompt()
            except Exception:
                humor = ""
        fato = f"\nO que você tem para contar: {motivo.fato}" if motivo.fato else ""
        if gostos := self._gostos_de.get(nome):
            fato += f"\n{nome} gosta de: {', '.join(gostos)} - use se combinar com a oferta."
        try:
            frase = await asyncio.wait_for(
                self._compor(
                    f"Você vai puxar conversa com {quem}, que está perto de você "
                    f"faz um tempo, em silêncio. Ninguém te chamou.{fato}\n"
                    f"O que fazer: {motivo.pedido}.\n"
                    f"{humor + chr(10) if humor else ''}"
                    "Com CALMA e carinho: no maximo duas frases curtas, e UMA "
                    "pergunta só, no fim, para a pessoa responder. Não diga que "
                    "esta puxando conversa, não narre o que você faz e não "
                    "prometa nada que não foi pedido acima. Fale pelo nome. "
                    "Responda apenas com a fala."
                ),
                timeout=10.0,
            )
        except Exception:
            logger.info("iniciativa: a IA nao escreveu - usando a frase de reserva", exc_info=True)
            return reserva
        frase = sem_marcador(frase or "").strip()
        return frase[:240] if frase else reserva

    async def tentar(self) -> str | None:
        """Puxa conversa se for a hora. Devolve com quem, ou None."""
        nome = self.candidato()
        if nome is None:
            return None
        # Marca ANTES de falar: a proxima volta do vigia nao pode escolher de
        # novo enquanto esta escreve (a IA leva segundos).
        agora = self._agora()
        self._ultima_iniciativa = agora
        self._por_pessoa[nome] = agora
        self._chegou_ate = float("-inf")
        motivo = await self._escolher_motivo(nome)
        frase = await self._escrever(nome, motivo)
        if self._voz_ocupada:
            logger.info("iniciativa: alguem comecou a conversar antes - fico quieto")
            return None
        self._ultimo_tipo[nome] = motivo.tipo
        logger.info("iniciativa: puxei conversa com %s (%s): %r", nome, motivo.tipo, frase)
        await self._falar(frase)
        if self._registrar_no_historico is not None:
            # Para o "sim" da pessoa fazer sentido: a IA da conversa precisa
            # saber o que ELE acabou de perguntar.
            self._registrar_no_historico(
                f"(ninguém disse nada: você puxou conversa com {nome})", frase
            )
        self._abrir_sessao()
        return nome

    async def vigiar(self, intervalo_s: float = 10.0) -> None:
        while True:
            try:
                await self.tentar()
            except Exception:
                logger.warning("iniciativa: falhou ao puxar conversa", exc_info=True)
            await asyncio.sleep(intervalo_s)
