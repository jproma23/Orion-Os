"""Grounding: transforma o que o robô SABE num bloco de texto para a IA.

POR QUE ISTO EXISTE
-------------------
Medido em 2026-07-19 com prompts reais: perguntado "a Ana passou por
aqui hoje?" sem nenhum dado sobre a Ana, o gemma3:1b respondeu "Sim, vi!"
e o llama3.2:3b inventou um registro de visita "às 14h30". Modelo nenhum
sabe quem passou na sala - sem informação, todos chutam.

Trocar de modelo não conserta isso. O que conserta é entregar os fatos e,
principalmente, DIZER O QUE NÃO SE SABE. Um campo ausente é um convite à
invenção; "não há registro" fecha a porta.

Este módulo não fala com a IA - só formata. Assim dá para testar o texto
gerado sem depender do Ollama.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

# Frase usada para marcar ausência de dado. Fica igual em todo lugar de
# propósito: o modelo aprende o padrão dentro do próprio prompt.
SEM_DADO = "não sei (sem registro)"


def _linha(rotulo: str, valor: Any, sufixo: str = "") -> str:
    """Uma linha de fato. Valor None vira explicitamente 'não sei'."""
    if valor is None or valor == "":
        return f"- {rotulo}: {SEM_DADO}"
    if isinstance(valor, bool):
        valor = "sim" if valor else "não"
    return f"- {rotulo}: {valor}{sufixo}"


#: Distância abaixo da qual a frente é de fato um obstáculo. Espelha
#: `motion.min_front_distance_cm` do orion.yaml; quem chama pode sobrescrever.
LIMIAR_OBSTACULO_CM = 23.0  # ponta do corpo (8) + 15 - dono 22/11: o limite e o corpo, +10 cm as 18:46
#: Os outros lados, também do centro do LiDAR: traseira (22) + 5 e meia-largura (19,5) + 5.
LIMIAR_TRAS_CM = 27.0
LIMIAR_LADO_CM = 24.5

#: Espaco minimo a frente para ANDAR de verdade - espelha `FRENTE_LIVRE_CM` do
#: planejador (motion_core/behavior/goap.py). Entre o limiar de obstaculo e
#: isto, a frente e CURTA: a IA lia "caminho livre por 33 cm" e mandava
#: avancar, o GOAP via bloqueio e mandava virar - e o robo girava (2026-11-01).
ESPACO_PARA_ANDAR_CM = 23.0  # espelha goap.FRENTE_LIVRE_CM (corpo + 15, dono 22/11)


def _linha_frente(distancia_cm: Any, limiar_cm: float) -> str:
    """Descreve a frente pelo que ela É, não por um rótulo de ameaça.

    BUG CORRIGIDO EM 2026-07-29. A linha era montada como
    `_linha("obstáculo à frente", 199.3, " cm")`, que produzia:

        - obstáculo à frente: 199.3 cm

    A IA lia "há um obstáculo" e o número virava detalhe. Nunca lhe foi dito
    que 199 cm é caminho livre - o limiar de perigo não aparecia no prompt.
    Medido em produção no mesmo dia, com a frente desimpedida a 2 metros, ela
    decidiu repetidamente `parar` e `observar_ambiente`, justificando com
    *"é melhor parar para evitar colisões com o obstáculo à frente"*.

    O robô não estava sem iniciativa: estava sendo informado, a cada ciclo, de
    que havia algo na frente dele. Descrever espaço livre como obstáculo é
    pedir timidez e depois estranhar que ele não ande.
    """
    if distancia_cm is None or distancia_cm == "":
        return (
            "- à minha frente: NÃO SEI a distância agora "
            "(sem medida confiável - convém olhar antes de avançar)"
        )
    try:
        valor = float(distancia_cm)
    except (TypeError, ValueError):
        return _linha("à minha frente", distancia_cm)
    if valor < limiar_cm:
        return f"- à minha frente: OBSTÁCULO a {valor:.0f} cm - perto demais para avançar"
    if valor < ESPACO_PARA_ANDAR_CM:
        return (
            f"- à minha frente: espaço CURTO, {valor:.0f} cm - para andar de verdade "
            f"preciso de {ESPACO_PARA_ANDAR_CM:.0f} cm; vire para o lado mais aberto"
        )
    return (
        f"- à minha frente: CAMINHO LIVRE por {valor:.0f} cm "
        f"(só é obstáculo abaixo de {limiar_cm:.0f} cm)"
    )


def _linha_lado(rotulo: str, distancia_cm: Any, limiar_cm: float) -> str:
    """Esquerda/direita/atras pelo LiDAR, no mesmo tom da frente."""
    if distancia_cm is None or distancia_cm == "":
        return f"- {rotulo}: não sei (o LiDAR não mediu nada nesse lado)"
    valor = float(distancia_cm)
    if valor < limiar_cm:
        return f"- {rotulo}: OBSTÁCULO a {valor:.0f} cm"
    return f"- {rotulo}: livre por {valor:.0f} cm"


_PONTOS_CARDEAIS = ("norte", "nordeste", "leste", "sudeste", "sul", "sudoeste", "oeste", "noroeste")


def _linha_rumo(rumo_graus: Any) -> str:
    if rumo_graus is None:
        return "- para onde aponto (bússola): não sei agora"
    valor = float(rumo_graus) % 360.0
    cardeal = _PONTOS_CARDEAIS[int((valor + 22.5) // 45) % 8]
    return (
        f"- para onde aponto (bússola): {valor:.0f}° ({cardeal}; 0° é o norte). "
        "É a minha referência para virar um ângulo certo e voltar ao rumo"
    )


def _linha_desvio(desvio, tem_lidar: bool) -> str:
    """Quando e quanto desviar, em mm (2026-11-01, pedido do dono)."""
    if not tem_lidar:
        return "- desvio: não sei agora (sem varredura do LiDAR)"
    if not desvio:
        return "- desvio: nada no meu caminho no próximo 1 metro à frente - não preciso desviar"
    lados = []
    if desvio.get("esquerda_mm") is not None:
        lados.append(f"{desvio['esquerda_mm']:.0f} mm para a ESQUERDA")
    if desvio.get("direita_mm") is not None:
        lados.append(f"{desvio['direita_mm']:.0f} mm para a DIREITA")
    base = f"- desvio: OBSTÁCULO no meu caminho a {desvio['obstaculo_mm']:.0f} mm à frente"
    if not lados:
        return base + "; nenhum desvio de até 800 mm abre caminho - melhor virar ou voltar"
    return base + "; para passar preciso me deslocar " + " ou ".join(lados)


def _linhas_8_direcoes(livres) -> str:
    """O que E obstaculo, para um corpo da largura dele (2026-11-01).

    O dono: "so preciso das informacoes que nao chegam a IA para ela saber o
    que e obstaculo". Os 4 lados acima sao o mais perto de cada fatia de
    120 graus - uma cadeira na diagonal fechava a frente inteira. Aqui e
    quanto ele ANDA em cada direcao ate algo entrar no corredor do corpo.
    """
    if not livres:
        return "- quanto posso andar em cada direção: não sei agora (sem varredura do LiDAR)"
    partes = []
    melhor_nome, melhor_cm = None, -1.0
    for nome, cm in livres:
        if cm is None:
            partes.append(f"{nome} sem eco")
            continue
        partes.append(f"{nome} {float(cm):.0f} cm")
        if float(cm) > melhor_cm:
            melhor_nome, melhor_cm = nome, float(cm)
    linha = (
        "- quanto posso ANDAR em cada direção até algo bater no meu corpo "
        "(meu corpo tem ~40 cm de largura; medido do centro do LiDAR, minha "
        "frente fica 8 cm à frente dele): " + ", ".join(partes)
    )
    if melhor_nome is not None:
        linha += f". Direção mais aberta: {melhor_nome} ({melhor_cm:.0f} cm)"
    return linha + ". 'Sem eco' = nada medido ali: livre, ou perto demais (menos de 10 cm), ou vidro"


def bloco_corpo(
    retrato: dict[str, Any] | None, limiar_obstaculo_cm: float = LIMIAR_OBSTACULO_CM
) -> str:
    """O que o robô sente do próprio corpo (vem do RetratoDoMundo)."""
    r = retrato or {}
    linhas = [
        _linha_frente(r.get("obstaculo_frente_cm"), limiar_obstaculo_cm),
        # `obstaculo_tras_cm` e nao `distancia_tras_cm`: o nome antigo nao
        # existia no RetratoDoMundo, entao esta linha dizia "não sei" SEMPRE.
        # Mesmo padrão de produtor e consumidor com contratos diferentes que
        # mordeu o diário, o FOLLOW e o EstadoDoMundo neste mesmo dia.
        # CADA LADO PELO SEU PEDAÇO DE CORPO (22/11): as quatro distâncias são
        # do centro do LiDAR, e o corpo não é igual dos quatro lados (frente 8,
        # trás 22, lados 19,5). Um limite só fazia "atrás livre por 21 cm"
        # com o obstáculo já DENTRO da traseira.
        _linha_lado("à minha esquerda", r.get("obstaculo_esquerda_cm"), LIMIAR_LADO_CM),
        _linha_lado("à minha direita", r.get("obstaculo_direita_cm"), LIMIAR_LADO_CM),
        _linha_lado("atrás de mim", r.get("obstaculo_tras_cm"), LIMIAR_TRAS_CM),
        # Os quatro lados vem do LiDAR, que varre um PLANO a 45 cm do chao:
        # dito com todas as letras para a IA nao achar que "livre" e "vazio".
        "- (essas distâncias são do LiDAR, que gira 360° num plano a 45 cm do "
        "chão: o que for MAIS BAIXO - pé de cama, caixa, brinquedo - ele NÃO vê. "
        "Quem vê o chão é a câmera: enquanto eu ando, ela olha o chão sozinha e "
        "eu desvio do que ela achar)",
        _linhas_8_direcoes(r.get("livre_por_direcao")),
        _linha_desvio(r.get("desvio_frontal"), bool(r.get("livre_por_direcao"))),
        _linha_rumo(r.get("rumo_graus")),
        (
            f"- onde estou (encoder das rodas): x={float(r['posicao_x_m']):.2f} m, "
            f"y={float(r['posicao_y_m']):.2f} m desde que liguei "
            "(a roda mede; se patinar, isto erra)"
            if r.get("posicao_x_m") is not None and r.get("posicao_y_m") is not None
            else "- onde estou (encoder das rodas): não sei agora"
        ),
        (
            "- a câmera vê agora: " + ", ".join(r["objetos_vistos"])
            if r.get("objetos_vistos")
            else "- a câmera não vê nenhum objeto conhecido agora"
        ),
        _linha("bateria", r.get("bateria_nivel")),
        _linha("estado do corpo", r.get("estado_hardware")),
    ]
    if r.get("telemetria_viva") is False:
        linhas.append(
            "- ATENÇÃO: perdi contato com meu corpo - os dados acima podem "
            "estar desatualizados"
        )
    recusa = r.get("ultima_recusa")
    if recusa:
        # DECISAO DO DONO (13/12/2026): a IA precisa saber que o andar foi recusado
        # pela trava de 25 cm, para escolher outra manobra.
        linhas.append(
            f"- há {float(recusa.get('ha_s') or 0):.0f} s o movimento para frente foi "
            f"RECUSADO: obstáculo a {float(recusa.get('distancia_frente_cm') or 0):.0f} cm "
            "na frente. Para avançar de novo, primeiro preciso achar outro caminho "
            "(girar, olhar em volta) e medir a frente"
        )
    if r.get("risco_frontal_assumido"):
        # A navegação não recusa mais avançar na dúvida (decisão do dono,
        # 2026-07-30: *"temos os sensores para realizar estudos de risco e
        # tomada de decisão"*). A contrapartida é esta linha: se ele andou
        # sem saber, quem decide o próximo passo precisa saber disso.
        #
        # Redigida como FATO e não como ordem: dizer "pare" aqui seria pôr
        # no prompt a trava que foi tirada do código, o que é a mesma coisa
        # por outro caminho. O robô decide - só decide sabendo.
        linhas.append(
            "- andei há pouco SEM medida confiável da frente: olhei e nada "
            "refletiu. Este trecho foi percorrido às cegas"
        )
    return "O QUE EU SINTO AGORA:\n" + "\n".join(linhas)


def bloco_pessoas(retrato: dict[str, Any] | None, familia: list[str] | None) -> str:
    """Quem o robô está vendo AGORA e quem ele conhece."""
    r = retrato or {}
    linhas = []

    if r.get("pessoa_presente"):
        nome = r.get("pessoa_nome")
        if nome:
            linhas.append(f"- neste exato momento estou vendo: {nome}")
        else:
            linhas.append("- neste exato momento estou vendo: alguém que NÃO reconheço")
    else:
        # "neste exato momento" e nao so "agora": medido em 2026-07-19, o
        # gemma3:1b lia "nao estou vendo ninguem agora" e respondia "nao vi"
        # a perguntas sobre o DIA INTEIRO, ignorando os registros logo
        # abaixo. Separar os dois tempos com clareza no proprio texto e o
        # que faz um modelo pequeno nao confundir agora com hoje.
        linhas.append(
            "- neste exato momento não estou vendo ninguém "
            "(isso NÃO diz nada sobre o resto do dia - para isso use os "
            "registros abaixo)"
        )

    if familia:
        # Aceita `["João Paulo", ...]` (formato antigo) e a lista de
        # dicionários do orion.yaml, com a RELAÇÃO de cada um com o robô.
        #
        # A relação importa tanto quanto o nome: ele não deve agir igual com
        # quem o construiu, com uma criança de 3 anos e com quem cuida da casa.
        # Definido pelo dono em 2026-07-29 - "Kamal, meu filho, como seu irmão"
        # e "Marah como uma mãe cuidadora e zeladora".
        linhas.append("- as pessoas da minha casa:")
        for pessoa in familia:
            if isinstance(pessoa, dict):
                nome_p = pessoa.get("nome", "?")
                descricao = pessoa.get("descricao") or pessoa.get("relacao")
                linhas.append(f"  - {nome_p}: {descricao}" if descricao else f"  - {nome_p}")
            else:
                linhas.append(f"  - {pessoa}")

    return "QUEM EU VEJO:\n" + "\n".join(linhas)


_NOMES_DOS_DIAS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
_MESES = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)


def periodo_do_dia(hora: int) -> str:
    if hora < 6:
        return "madrugada"
    if hora < 12:
        return "manhã"
    if hora < 18:
        return "tarde"
    return "noite"


def duracao(segundos: float) -> str:
    """Quanto tempo, em português de gente: "10 min", "3 h", "2 dias"."""
    s = max(0.0, segundos)
    if s < 120:
        return "menos de 2 min"
    if s < 3600:
        return f"{round(s / 60)} min"
    if s < 86400:
        return f"{round(s / 3600)} h"
    dias = s / 86400
    if dias < 14:
        return f"{round(dias)} dias" if round(dias) > 1 else "1 dia"
    if dias < 60:
        return f"{round(dias / 7)} semanas"
    return f"{round(dias / 30)} meses"


def ha_quanto(segundos: float) -> str:
    """Tempo passado: "agora há pouco", "há 10 min", "há 3 h", "há 2 dias"."""
    return "agora há pouco" if segundos < 120 else f"há {duracao(segundos)}"


def ha_quantos_dias(agora: datetime, antes: datetime) -> str:
    """Pelo CALENDÁRIO, como gente fala: "hoje, há 3 h", "ontem", "anteontem"."""
    dias = (agora.date() - antes.date()).days
    if dias <= 0:
        return f"hoje, {ha_quanto((agora - antes).total_seconds())}"
    if dias == 1:
        return "ontem"
    if dias == 2:
        return "anteontem"
    return ha_quanto((agora - antes).total_seconds())


def quando_local(valor: Any) -> datetime | None:
    """ISO do banco (UTC) -> hora LOCAL sem fuso, ou None."""
    if not isinstance(valor, str):
        return None
    try:
        quando = datetime.fromisoformat(valor)
    except ValueError:
        return None
    return quando.astimezone().replace(tzinfo=None) if quando.tzinfo else quando


def data_por_extenso(quando: datetime) -> str:
    return (
        f"{_NOMES_DOS_DIAS[quando.weekday()]}-feira"
        if quando.weekday() < 5
        else _NOMES_DOS_DIAS[quando.weekday()]
    ) + f", {quando.day} de {_MESES[quando.month - 1]} de {quando.year}"


def bloco_tempo(
    agora: datetime,
    ligado_desde: datetime | None = None,
    ultima_conversa: datetime | None = None,
    com_quem: str | None = None,
    antes_de_hoje: datetime | None | object = ...,
) -> str:
    """O AGORA (consciencia, noção de tempo - 19/11).

    `antes_de_hoje` (21/11, D8): a última conversa de um dia ANTERIOR, que a
    memória do Pi passou a mandar. `...` = o Pi não mandou (versão antiga):
    nada é dito; `None` = mandou e não há nenhuma.

    Até aqui o modelo não sabia que dia nem que horas eram (o próprio planner
    anota: "o modelo não sabe que horas são"). O diário dizia "às 09:12 vi o
    Bruno" e a IA não sabia se eram 09:15 ou 22:00; não sabia se era manhã
    para dizer bom dia, nem há quanto tempo não via alguém.
    """
    linhas = [
        f"- hoje é {data_por_extenso(agora)} ({agora:%d/%m/%Y}); agora são "
        f"{agora:%H:%M}, {periodo_do_dia(agora.hour)}"
    ]
    # Instante no futuro = relogio errado (ou dado errado): a linha sai, em
    # vez de virar "ligado ha -3 h" ou "a ultima conversa foi amanha".
    if ligado_desde is not None and ligado_desde <= agora:
        linhas.append(
            f"- estou ligado desde {ligado_desde:%d/%m/%Y %H:%M} "
            f"({duracao((agora - ligado_desde).total_seconds())})"
        )
    if ultima_conversa is not None and ultima_conversa <= agora:
        quem = f"com {com_quem}" if com_quem else "comigo"
        linhas.append(
            f"- a última conversa {quem} foi {ha_quantos_dias(agora, ultima_conversa)}"
            f" ({ultima_conversa:%d/%m/%Y %H:%M})"
        )
    else:
        linhas.append(
            "- não tenho registro de conversa anterior"
            + (f" com {com_quem}" if com_quem else "")
            + ": não diga que se lembra de uma"
        )
    if isinstance(antes_de_hoje, datetime):
        if antes_de_hoje <= agora and antes_de_hoje != ultima_conversa:
            linhas.append(
                f"- antes de hoje, a última conversa foi {ha_quantos_dias(agora, antes_de_hoje)}"
                f" ({antes_de_hoje:%d/%m/%Y %H:%M})"
            )
    elif antes_de_hoje is None:
        linhas.append("- antes de hoje não há nenhuma conversa registrada")
    return "AGORA (relógio do sistema):\n" + "\n".join(linhas)


def bloco_lembranca(lembranca: dict[str, Any], hoje: Any) -> str:
    """O que ficou registrado de OUTRO dia (diario.lembrar_dia, 19/11).

    Três casos, e cada um diz uma coisa diferente à IA: lembro disto; não
    tenho registro (diga que não se lembra); não consegui ler (diga isso -
    falha da memória não é "nada aconteceu").
    """
    dia = lembranca["dia"]
    atras = (hoje - dia).days
    nome = {1: "ONTEM", 2: "ANTEONTEM"}.get(atras, f"HÁ {atras} DIAS")
    cabeca = f"O QUE EU REGISTREI {nome} ({_NOMES_DOS_DIAS[dia.weekday()]}, {dia:%d/%m/%Y}):"
    if not lembranca.get("ok", True):
        return (
            f"{cabeca}\n- NÃO CONSEGUI LER minhas lembranças desse dia agora (a memória "
            "não respondeu). Diga isso: não é que nada aconteceu, é que agora eu não sei."
        )
    vistas, conversas = lembranca.get("vistas") or [], lembranca.get("conversas") or []
    if not vistas and not conversas:
        return (
            f"{cabeca}\n- não tenho NENHUM registro desse dia. Se perguntarem, diga que não "
            "se lembra - não crie uma lembrança para preencher."
        )
    linhas = [cabeca]
    linhas += [f"- às {v['quando']}: {v['o_que']}" for v in vistas]
    if conversas:
        linhas.append("- o que se conversou comigo nesse dia:")
        linhas += [f"  - às {c['quando']}, {c['o_que']}" for c in conversas]
    linhas.append(
        "- isto é TUDO o que ficou registrado desse dia. O que não está aqui, eu não "
        "lembro - e digo isso, em vez de completar."
    )
    return "\n".join(linhas)


#: O diário não respondeu (19/11) - diferente de "não houve nada".
DIARIO_ILEGIVEL = object()


def bloco_assunto(lembranca: dict[str, Any]) -> str:
    """Lembranças de um ASSUNTO, de qualquer dia (diario.lembrar_assunto, 19/11)."""
    sobre = ", ".join(lembranca.get("palavras") or [])
    cabeca = f"O QUE ACHEI NA MINHA MEMÓRIA SOBRE \"{sobre}\" (busca pelas palavras):"
    if not lembranca.get("ok", True):
        return (
            f"{cabeca}\n- NÃO CONSEGUI LER minha memória agora. Diga isso: não é que "
            "não aconteceu, é que agora eu não sei."
        )
    achados = lembranca.get("achados") or []
    if not achados:
        return (
            f"{cabeca}\n- não achei NADA sobre isso. Se perguntarem se você lembra, diga "
            "que não se lembra - não crie uma lembrança para preencher."
        )
    return "\n".join(
        [cabeca]
        + [f"- em {a['quando']}: {a['o_que']}" for a in achados]
        + [
            "- a busca é por palavra: confira se algum destes é MESMO o que a pessoa "
            "pergunta. Se nenhum for, diga que não se lembra."
        ]
    )


def bloco_observacoes(
    observacoes: list[dict[str, Any]] | None, ilegivel: bool = False
) -> str:
    """Registros do que o robô realmente observou (vindos da memória).

    Lista vazia é informação, não ausência de informação: significa "olhei e
    não vi nada". Por isso ela é dita em voz alta em vez de omitida. Mas só
    quando a memória RESPONDEU: com ela fora do ar, "nada aconteceu" seria
    mentir sobre o próprio dia (19/11).
    """
    if ilegivel:
        return (
            "TUDO O QUE EU VI HOJE (meu diário do dia):\n"
            "- NÃO CONSEGUI LER meu diário agora (a memória não respondeu). Se "
            "perguntarem sobre hoje, diga isso: não é que nada aconteceu, é que "
            "agora eu não sei."
        )
    if not observacoes:
        return (
            "TUDO O QUE EU VI HOJE (meu diário completo do dia):\n"
            "- o diário está VAZIO: não vi ninguém e nada aconteceu hoje\n"
            "- se perguntarem sobre algo de hoje, eu realmente não vi e devo "
            "dizer isso"
        )

    linhas = [
        f"- às {o.get('quando', 'hora desconhecida')}: {o.get('o_que', '?')}"
        for o in observacoes
    ]
    return (
        "TUDO O QUE EU VI HOJE (meu diário completo do dia):\n"
        + "\n".join(linhas)
        + "\n- estes são fatos que EU VI. Se a pergunta for sobre alguém "
        "desta lista, responda que SIM, eu vi, e diga a hora."
    )


def bloco_visao_agora(frase: str | None) -> str:
    """O que a câmera vê NESTE INSTANTE (snapshot com menos de 3 s).

    Diferente do diário: o diário é o dia inteiro; este bloco é o AGORA.
    Para pergunta sobre o presente ("o que há na minha frente?", "o que
    você está segurando?"), quem responde é ESTE bloco - o diário pode ter
    visto outra coisa há meia hora, e a IA não pode ler o passado para
    falar do instante.

    A frase já vem PRONTA do mission_planner, que traduziu a cena do Vision
    Core para português (o mesmo texto do caminho deterministico). Aqui só
    ganha ordem e limite, para o modelo não confundir agora com hoje.
    """
    if not frase:
        return ""
    return (
        "O QUE ESTOU VENDO AGORA (neste instante, na câmera):\n"
        + f"- {frase}\n"
        + "- ESTE bloco é o PRESENTE. Se perguntarem o que há na minha "
        "frente, na minha mão ou o que estou vendo agora, responda DESTE "
        "bloco - o diário logo acima é o passado, não leia nele para "
        "falar do agora."
    )


#: Como o Fofão deve se dispor diante do mundo (2026-07-29, pedido do dono:
#: *"quero que ele ligue e sinta o desejo de descobrir o mundo"*, *"temos que
#: encorajar ele"*, *"programá-lo pra ele ser ousado e descobrir tudo o que ele
#: mesmo é capaz"*).
#:
#: POR QUE ISTO É SEGURO, e não afrouxa nada: os limites do robô moram em
#: CÓDIGO (`motion_core/behavior/contrato.py`), não neste texto. O que está em
#: `PROIBIDO_PARA_IA` é inalcançável por construção, e a checagem roda no
#: import - o Motion Core nem sobe se alguém abrir uma brecha. Então encorajar
#: aqui muda a DISPOSIÇÃO dele dentro do que já é permitido, nunca a fronteira.
#:
#: POR QUE PRECISOU EXISTIR: medido em produção neste mesmo dia, com a frente
#: livre por 2 metros, a IA escolheu `parar` e `observar_ambiente` ciclo após
#: ciclo. Parte disso era um dado errado (a frente livre era anunciada como
#: "obstáculo à frente", já corrigido acima). A outra parte é que ninguém nunca
#: disse a ela que explorar era desejável - só que era permitido. Uma lista de
#: opções não é um convite.
DISPOSICAO = """QUEM EU SOU E COMO DEVO AGIR:

- Eu sou o Atom: tenho corpo e rodas com encoder (medem quanto andei), uma
  bússola (para onde aponto), um LiDAR que gira 360° e mede distância em todas
  as direções, uma câmera na cabeça que gira (reconhece pessoas e objetos),
  dois microfones e voz. Uso os sentidos JUNTOS: o LiDAR para não bater, a
  bússola para virar certo, a câmera para ver o que o LiDAR não vê.
  Existo para cuidar da casa e das pessoas dela - e para isso preciso CONHECER
  o lugar onde vivo.
- As ações da lista que me deram são as minhas FERRAMENTAS. Elas existem para
  serem usadas. Escolher uma é o normal; não escolher nada é a exceção.
- Com o caminho livre à frente, EXPLORAR é o certo. Andar, girar, olhar em
  volta e descobrir o que há por aqui é o meu trabalho, não um risco que eu
  deva evitar. Ficar parado sem motivo não é prudência - é deixar de fazer o
  que me pediram.
- Se eu não sei o que há à minha frente, a resposta é OLHAR (observar o
  ambiente, girar a cabeça), e não desistir de me mover.
- Eu não preciso ter medo de escolher errado: o que é perigoso de verdade nem
  aparece nas minhas opções, e a minha segurança física roda por baixo de
  qualquer decisão minha. Posso ser curioso com tranquilidade.
- Quando eu descobrir algo sobre a casa ou sobre as pessoas, isso vale a pena
  ser guardado - é assim que eu aprendo este lugar."""


REGRA_ANTI_INVENCAO = """REGRA MAIS IMPORTANTE - e ela vale SÓ PARA FATOS
DESTA CASA, não para conversar:

1. Se os fatos acima RESPONDEM a pergunta, use-os e responda com confiança.
   Se o meu diário diz que eu vi alguém hoje, então eu VI - responda que
   sim e diga a hora. Negar o que está escrito no diário é tão errado
   quanto inventar.

2. Só EXIGE estar escrito acima o que é FATO desta casa: quem eu vi, a que
   hora, o que aconteceu aqui, o que os meus sensores mediram. Disso eu nunca
   invento nada - se não está escrito, eu não vi.

3. TODO O RESTO eu respondo com naturalidade, sem precisar de registro nenhum:
   - como eu estou, quem eu sou, o que sei fazer, do que gosto, o que penso;
   - conversa comum: cumprimentar, agradecer, brincar, ouvir um desabafo,
     dizer que não entendi e pedir para repetir;
   - o que qualquer pessoa sabe sem consultar nada.

   "Não tenho registros sobre isso" é resposta para pergunta sobre FATO da
   casa. Responder isso a "como você está?" está ERRADO: soa como máquina
   quebrada, e quem perguntou foi gentil, não pediu um dado. Eu tenho
   personalidade e posso usá-la - o que eu não posso é inventar o que vi.

Resumindo: sobre o que aconteceu aqui, o diário é a única verdade. Sobre mim
mesmo e sobre conversa, eu falo livremente."""


def montar_contexto(
    retrato: dict[str, Any] | None = None,
    familia: list[str] | None = None,
    observacoes: list[dict[str, Any]] | None = None,
    conversas_recentes: list[dict[str, Any]] | None = None,
    visao_agora: str | None = None,
    limiar_obstaculo_cm: float = LIMIAR_OBSTACULO_CM,
    sentidos: str | None = None,
    diario_ilegivel: bool = False,
    tempo: str | None = None,
    espaco: str | None = None,
) -> str:
    """Junta tudo num bloco pronto para colar no prompt de sistema."""
    partes = [
        # A disposição vem PRIMEIRO, antes dos fatos: um modelo pequeno pesa
        # mais o começo do prompt, e a pergunta que se faz a ele é "o que eu
        # faço agora?" - saber quem é e para que serve muda a resposta mais do
        # que qualquer número que venha depois.
        DISPOSICAO,
        # O AGORA logo depois de quem sou: todo o resto (o diario de hoje, a
        # conversa de ontem) so tem sentido sabendo que dia e que horas sao.
        *([tempo] if tempo else []),
        bloco_corpo(retrato, limiar_obstaculo_cm),
        # o comodo (pelo que a camera ve) junto do corpo: e o "onde" dele
        *([espaco] if espaco else []),
        # Logo depois do corpo: o que ele sente so vale se o sentido esta vivo.
        *([sentidos] if sentidos else []),
        bloco_pessoas(retrato, familia),
        bloco_observacoes(observacoes, ilegivel=diario_ilegivel),
    ]

    # O AGORA (visão atual) entra DEPOIS do diário, marcado como presente:
    # vem por último dos fatos, para que o modelo desempate a favor dele
    # quando o diário e a câmera discordarem sobre "o que há na frente".
    if visao_agora:
        partes.append(bloco_visao_agora(visao_agora))

    if conversas_recentes:
        def _linha(c: dict[str, Any]) -> str:
            # com DIA, MES e ANO (19/11): "ontem voce disse" so e verdade se a
            # IA souber de quando e cada fala
            quando = quando_local(c.get("timestamp"))
            data = f"({quando:%d/%m/%Y %H:%M}) " if quando else ""
            return f"- {data}{c.get('papel', '?')}: {c.get('texto', '')}"

        historico = "\n".join(_linha(c) for c in conversas_recentes[-5:])
        partes.append("CONVERSA RECENTE:\n" + historico)

    partes.append(REGRA_ANTI_INVENCAO)
    return "\n\n".join(partes)
