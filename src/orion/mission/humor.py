"""O humor do robo: um estado so, com causa, que colore rosto, voz e palavras.

Pedido do dono (2026-11-15): *"precisa interagir com o meio em que esta de
forma emotiva, expressiva, falando e tudo"*.

## O que ja existia, e o que faltava

Os impulsos (`motion_core/behavior/impulsos.py`, Pi) ja MEDEM vontade -
solidao, tedio, curiosidade, protecao, corpo - e o rosto ja tinha 8
expressoes. Mas os dois nao se falavam: o rosto so reagia a evento por 1 a
3 s e voltava ao neutro, e a solidao de 40 minutos nunca aparecia na cara,
na voz nem na conversa. Por dentro ele "sentia"; por fora, nada.

## Como funciona (o modelo e o do Kismet, do MIT)

Um humor por vez, com INTENSIDADE que nasce no evento e DECAI com o tempo
(meia-vida por humor). Duas fontes:

- os impulsos do Pi (`behavior.sentindo`): o mais forte vira o humor de fundo
- os eventos daqui: alguem reconhecido ou cumprimentado -> animado

O alerta vem do impulso de PROTECAO do Pi ("tem coisa na minha frente e eu
nao passo"), e nao de `motion.status`: esse topico nao e repassado ao
Notebook (conferido 15/11), e humor de fonte que nao chega seria mais um
assinante no vazio.

O mais intenso agora vence. Abaixo de `LIMIAR`, sereno.

## A regra que mantem isto honesto

**Todo humor tem causa registrada** (`porque`), e a causa e um fato que o
robo observou: "o Kamal chegou", "faz 40 min que nao vejo ninguem". Humor
sem causa nao existe aqui - seria emocao inventada, a mesma familia de
defeito que o projeto mais persegue.

E o humor COLORE, nao narra: o rosto e o ritmo da voz mudam, e a IA recebe
uma linha para ajustar o TOM. Anunciar "estou me sentindo sozinho" sem
ninguem perguntar e narracao nao pedida, e foi tirada da conversa em 09/08.
"""

from __future__ import annotations

from dataclasses import dataclass

SERENO = "sereno"
ANIMADO = "animado"
CURIOSO = "curioso"
SOZINHO = "sozinho"
ALERTA = "alerta"
CANSADO = "cansado"

#: Familia do impulso (impulsos.py) -> humor. `fisiologia` e corpo mudo ou
#: bateria no fim: o mais perto de "cansado" que um robo tem.
HUMOR_DA_FAMILIA = {
    "social": SOZINHO,
    "curiosidade": CURIOSO,
    "protecao": ALERTA,
    "fisiologia": CANSADO,
}

#: Meia-vida da intensidade (s): quanto tempo ate valer a metade.
MEIA_VIDA_S = {
    ANIMADO: 120.0,
    ALERTA: 20.0,
    # os de impulso sao renovados pelo Pi a cada medicao; a meia-vida so
    # garante que, se o Pi calar, o humor nao fica preso para sempre
    CURIOSO: 900.0,
    SOZINHO: 900.0,
    CANSADO: 900.0,
}

#: Abaixo disto nao ha humor que valha mostrar.
LIMIAR = 0.25

#: Humor -> expressao de FUNDO do rosto (rosto_estado.py). Fica por baixo da
#: voz: falando, a boca continua seguindo a fala.
EXPRESSAO_DO_HUMOR = {
    SERENO: "neutro",
    ANIMADO: "feliz",
    CURIOSO: "curioso",
    SOZINHO: "triste",
    # atento (olhos maiores), e nao cara de susto: o susto e o instante do
    # obstaculo, e o rosto ja faz isso sozinho; o alerta dura ~30 s
    ALERTA: "ouvindo",
    CANSADO: "sonolento",
}

#: Humor -> fator no `length_scale` do Piper (>1 fala mais devagar). Pequeno
#: de proposito: a voz tem que soar a mesma pessoa em outro estado de espirito.
RITMO_DA_VOZ = {
    SERENO: 1.0,
    ANIMADO: 0.93,
    CURIOSO: 0.97,
    SOZINHO: 1.07,
    ALERTA: 0.95,
    CANSADO: 1.10,
}


@dataclass(frozen=True)
class EstadoHumor:
    nome: str
    intensidade: float
    porque: str

    @property
    def expressao(self) -> str:
        return EXPRESSAO_DO_HUMOR[self.nome]

    @property
    def ritmo(self) -> float:
        return RITMO_DA_VOZ[self.nome]

    def como_dict(self) -> dict:
        return {
            "humor": self.nome,
            "intensidade": round(self.intensidade, 2),
            "porque": self.porque,
            "expressao": self.expressao,
        }

    def linha_para_prompt(self) -> str:
        """A linha que vai a IA da conversa - vazia quando esta sereno."""
        if self.nome == SERENO:
            return ""
        return (
            f"MEU HUMOR AGORA: {self.nome}, porque {self.porque}. Deixe isso colorir "
            "o tom da resposta, sem anunciar o que sente - a não ser que perguntem. "
            # 19/11, regra do dono: emoção aqui e estado SIMULADO, calculado dos
            # impulsos medidos - não prova de sentimento humano.
            "E um estado que eu calculo, não um sentimento como o de uma pessoa."
        )


SEM_HUMOR = EstadoHumor(SERENO, 0.0, "nada fora do comum esta acontecendo")


class Humor:
    """Junta impulsos e eventos num humor so. Puro: o relogio vem de fora."""

    def __init__(self) -> None:
        #: humor -> (intensidade no instante, instante, porque)
        self._fontes: dict[str, tuple[float, float, str]] = {}

    def _sentir(self, humor: str, intensidade: float, porque: str, agora: float) -> None:
        if not porque:
            return  # humor sem causa nao entra (ver o cabecalho)
        self._fontes[humor] = (max(0.0, min(1.0, intensidade)), agora, porque)

    def ao_evento(self, topico: str, dados: dict, agora: float) -> None:
        dados = dados if isinstance(dados, dict) else {}
        if topico == "behavior.sentindo":
            humor = HUMOR_DA_FAMILIA.get(str(dados.get("familia") or ""))
            # Sem impulso forte o Pi manda familia vazia: o humor de impulso
            # acaba ali, e nao espera a meia-vida.
            for de_impulso in set(HUMOR_DA_FAMILIA.values()):
                if de_impulso != humor:
                    self._fontes.pop(de_impulso, None)
            if humor:
                self._sentir(
                    humor,
                    float(dados.get("urgencia") or 0.0),
                    str(dados.get("descricao") or ""),
                    agora,
                )
        elif topico in ("vision.person_recognized", "voice.saudacao"):
            nome = str(dados.get("nome") or dados.get("pessoa") or "").strip()
            if nome:
                self._sentir(ANIMADO, 0.9, f"{nome} esta aqui comigo", agora)
                # companhia chegou: a solidao acabou, nao espera decair
                self._fontes.pop(SOZINHO, None)

    def atual(self, agora: float) -> EstadoHumor:
        melhor = SEM_HUMOR
        for humor, (intensidade, desde, porque) in self._fontes.items():
            agora_vale = intensidade * 0.5 ** (max(0.0, agora - desde) / MEIA_VIDA_S[humor])
            if agora_vale >= LIMIAR and agora_vale > melhor.intensidade:
                melhor = EstadoHumor(humor, agora_vale, porque)
        return melhor


#: Topicos do barramento que mexem no humor (os mesmos de `Humor.ao_evento`).
TOPICOS = ("behavior.sentindo", "vision.person_recognized", "voice.saudacao")

#: Quando o humor e reavaliado (s). O decaimento e lento; 5 s basta.
INTERVALO_S = 5.0


async def acompanhar(bus, humor: Humor, ao_mudar, relogio, intervalo_s: float = INTERVALO_S):
    """Assina os topicos e chama `ao_mudar(EstadoHumor)` quando o humor MUDA.

    Muda = outro humor ou outra causa. So a intensidade caindo nao conta: o
    rosto e a voz nao precisam ser avisados a cada 5 s de que a alegria
    diminuiu um pouco.
    """
    import asyncio

    def _assinante(topico):
        async def _ao_evento(evento) -> None:
            humor.ao_evento(topico, dict(evento.dados or {}), relogio())

        return _ao_evento

    for topico in TOPICOS:
        bus.subscribe(topico, _assinante(topico))
    anterior = None
    while True:
        agora = humor.atual(relogio())
        if anterior is None or (agora.nome, agora.porque) != (anterior.nome, anterior.porque):
            anterior = agora
            try:
                await ao_mudar(agora)
            except Exception:
                import logging

                logging.getLogger("orion.mission.humor").warning(
                    "falha ao aplicar o humor %s", agora.nome, exc_info=True
                )
        await asyncio.sleep(intervalo_s)
