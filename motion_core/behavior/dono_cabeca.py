"""O dono da cabeca: UM so decide para onde o pan/tilt olha (2026-11-15).

Decisao do dono, ao ver o pan/tilt "mais louco": *"a cabeca tem que ser de um
dono so"* e *"o outro pode solicitar ao dono que mova para onde ele quiser"*.

## O que havia

Oito caminhos mexiam nos mesmos dois servos: repouso, ronda, IA (olhar em
volta), navegacao (seguir/explorar), varredura do chao, joystick da webui e a
recentragem, no Pi; a visao e os pedidos falados ("olha pra cima"), no
Notebook - e esses dois mandavam `SET_PAN_TILT` DIRETO ao corpo, por fora de
qualquer regra do Pi. Medido em 15/11 20:36: em 30 s a cabeca foi da visao
para o centro (repouso), de volta a visao, para a ronda, para o chao
(explorar) e para a vigilia. Ja estava anotado em 29/07 ("dois donos").

## O que passa a haver

Este arbitro mora no Pi, que e quem segura o servo. Todo mundo PEDE
(`motion.pan_tilt` no Pi, `motion.cabeca_pedido` vindo do Notebook) dizendo
quem e (`origem`), e so o que ele aceita vai ao corpo. Um `SET_PAN_TILT` sem
a assinatura do dono e recusado na portaria (`motivo_recusa`).

A regra e de PRIORIDADE com POSSE: quem foi aceito segura a cabeca por
alguns segundos depois do ultimo pedido; um pedido de prioridade MENOR que a
de quem esta com a posse e recusado. Igual ou maior, assume. Assim a ronda
nao arranca a cabeca da pessoa que a visao esta seguindo, e a visao nao
arranca a cabeca do dono no joystick.

As regras que ja existiam (MANUAL = do operador, janela do joystick, varredura
ao andar manda, recentragem so na ociosidade) foram TRAZIDAS para ca, e nao
copiadas: o `__main__` deixou de ter a sua propria lista de `if`.
"""

from __future__ import annotations

from dataclasses import dataclass

#: As origens que existem. Quem pede sem `origem` e um comportamento do
#: maestro (ronda, IA) e cai em MAESTRO.
OPERADOR = "operador_webui"
CONVERSA = "conversa"
VARREDURA = "varredura"
NAVEGACAO = "navegacao"
VISAO = "visao"
MAESTRO = "maestro"
REPOUSO = "repouso"
RECENTRAGEM = "recentragem_ociosidade"

#: A assinatura do dono no `SET_PAN_TILT` que vai ao corpo.
ASSINATURA = "dono_cabeca"

#: Maior manda. O dono no joystick acima de tudo; um pedido falado ("olha pra
#: cima") acima do que o robo faz sozinho; andando, o chao (a varredura) acima
#: de olhar pessoas; seguir alguem acima de olhar em volta.
PRIORIDADE = {
    OPERADOR: 100,
    CONVERSA: 80,
    VARREDURA: 70,
    NAVEGACAO: 60,
    VISAO: 50,
    MAESTRO: 30,
    REPOUSO: 10,
    RECENTRAGEM: 0,
}

#: Por quanto tempo depois do ULTIMO pedido aceito a posse continua (s).
#: A visao manda varios por segundo enquanto ve alguem; 4 s cobre o rosto
#: que some um instante. O operador tem os 10 s da janela do joystick.
POSSE_S = {
    OPERADOR: 10.0,
    CONVERSA: 8.0,
    VARREDURA: 3.0,
    NAVEGACAO: 5.0,
    VISAO: 4.0,
    MAESTRO: 3.0,
    REPOUSO: 0.0,
    RECENTRAGEM: 0.0,
}

#: O repouso nivela a cabeca ao assumir. Logo depois de alguem soltar, isso
#: era o "vai ao centro e volta" que o dono via: a visao perdia o rosto 6 s,
#: o repouso centrava, e 2 s depois ela o achava de novo. So nivela com a
#: cabeca parada ha este tempo.
REPOUSO_SO_PARADA_HA_S = 15.0


@dataclass(frozen=True)
class Decisao:
    aceita: bool
    motivo: str


class DonoDaCabeca:
    """Decide se um pedido de cabeca vai ao corpo. Puro: o relogio vem de fora."""

    def __init__(self) -> None:
        self.dono = ""
        self._posse_ate = float("-inf")
        self._ultimo_aceito = float("-inf")

    @staticmethod
    def origem_de(dados: dict) -> str:
        origem = str((dados or {}).get("origem") or MAESTRO)
        return origem if origem in PRIORIDADE else MAESTRO

    def com_posse(self, agora: float) -> str:
        """Quem segura a cabeca agora ('' = ninguem)."""
        return self.dono if agora < self._posse_ate else ""

    def decidir(
        self, origem: str, agora: float, manual: bool = False, varredura_ativa: bool = False
    ) -> Decisao:
        if origem not in PRIORIDADE:
            origem = MAESTRO
        if origem == OPERADOR:
            return self._aceitar(origem, agora, "o dono no joystick manda")
        com_posse = self.com_posse(agora)

        if origem == RECENTRAGEM:
            # Ela so dispara depois de 3 min sem nenhum pedido aceito; se
            # alguem ainda segura a cabeca, nao e ociosidade.
            if com_posse:
                return Decisao(False, f"recentragem adiada: cabeca com {com_posse}")
            return self._aceitar(origem, agora, "ociosa: volta ao centro")

        if com_posse == OPERADOR:
            return Decisao(False, "cabeca com o operador (joystick)")

        if manual and origem != VARREDURA:
            # EM MANUAL A CABECA E DO OPERADOR, sem prazo (decisao de 04/08).
            # A varredura passa: o Nav2 dirige pelo modo MANUAL, e mapear sem
            # olhar o chao e o que o dono pediu para nao acontecer.
            return Decisao(False, "modo MANUAL: a cabeca e do operador")

        if varredura_ativa and origem not in (VARREDURA, CONVERSA):
            # ANDANDO, A CABECA E DO CHAO (14/11). So um pedido falado tira.
            return Decisao(False, "andando: a cabeca esta olhando o chao")

        if origem == REPOUSO and agora - self._ultimo_aceito < REPOUSO_SO_PARADA_HA_S:
            return Decisao(False, "repouso nao nivela: a cabeca acabou de ser usada")

        if com_posse and PRIORIDADE[origem] < PRIORIDADE[com_posse]:
            return Decisao(False, f"cabeca com {com_posse} (prioridade maior)")
        return self._aceitar(origem, agora, "aceito")

    def _aceitar(self, origem: str, agora: float, motivo: str) -> Decisao:
        self.dono = origem
        self._posse_ate = agora + POSSE_S[origem]
        self._ultimo_aceito = agora
        return Decisao(True, motivo)


#: Os comandos de cabeca que o corpo entende (ponte_corpo_ws).
COMANDOS_DE_CABECA = frozenset({"SET_PAN_TILT", "SET_PAN", "SET_TILT", "GIMBAL", "PAN_TILT"})


def motivo_recusa(payload: dict) -> str | None:
    """Portaria do corpo: cabeca so com a assinatura do dono."""
    if str((payload or {}).get("comando") or "") not in COMANDOS_DE_CABECA:
        return None
    if (payload or {}).get("origem") == ASSINATURA:
        return None
    return "a cabeca tem dono: peca por motion.pan_tilt / motion.cabeca_pedido"
