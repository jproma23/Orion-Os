"""O que o Jarvis sabe FAZER quando alguem pede falando.

Pedido do dono em 2026-08-03: *"o robo tem que saber mexer a cabeca quando eu
pedir"*, *"ele tem que saber todos os comandos"*.

## O que estava errado

O caminho falado reconhecia SETE coisas, por expressao regular
(`_PADROES_COMANDO` no mission_planner): luz, parar, varrer, frente, esquerda,
direita. Nada mais. O catalogo do robo tem 16 acoes e a CABECA nao estava em
nenhuma das duas listas - nao havia como pedir "olha pra esquerda" por voz,
por mais claro que fosse o pedido.

E a deteccao por substring e o defeito que este projeto ja tomou: esta escrito
no `motion_core/behavior/contrato.py` que *"o caminho antigo casava por
SUBSTRING - e 'parar' casa dentro de 'preparar'"*. Cada comando novo por regex
seria mais uma armadilha dessas, e "olha pra cima" tem variacao demais
("levanta a cabeca", "olha pro teto", "poe a cabeca pra cima") para caber em
padrao fixo.

## O que passa a valer

Quem entende a frase e o modelo - que ja esta na conversa de qualquer jeito, e
que entende "levanta a cabeca" sem ninguem lhe ensinar. O que ele NAO faz e
escolher o que acontece: ele devolve um NOME deste catalogo, e o que aquele
nome faz esta escrito AQUI, em codigo.

E a regra 1 do contrato de autoridade, aplicada ao caminho falado:

    A IA nunca emite comando cru. Ela escolhe um NOME deste catalogo. O que
    aquele nome faz esta escrito aqui, nao no que ela respondeu.

Nome fora do catalogo nao vira chute: vira nada, e a frase segue como conversa
normal. Um modelo que alucina `olhar_para_o_infinito` nao encontra caminho
ate servo nenhum.

## Por que o marcador vai no COMECO da resposta

O robo fala frase a frase enquanto o modelo ainda escreve (0,66 s ate o
primeiro som, contra 3,50 s - custou uma sessao inteira conquistar isso). Se a
acao viesse no FIM, o servo so se mexeria depois de a fala acabar: a pessoa
ouviria "olhando pra esquerda" com a cabeca parada, e so entao ela viraria.

No comeco, a acao dispara junto com a primeira frase. E o marcador e retirado
do texto antes de ele virar audio - ninguem quer ouvir "sustenido acao dois
pontos olhar esquerda".

## O que NAO esta aqui, de proposito

**Parar.** Continua sendo regex no mission_planner, e continua sendo a unica.
Nao e sobra do sistema antigo: e a unica ordem que nao pode depender de a
internet estar de pe. Todo o resto deste catalogo passa pelo modelo remoto;
"para!" nao passa.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

#: Como o modelo pede uma acao: primeira linha da resposta, e so ela.
MARCADOR = "#acao:"

#: Casa o marcador no comeco do texto, com ou sem espaco depois dos dois
#: pontos, e come a quebra de linha seguinte para nao sobrar linha vazia na
#: fala. `\A` e nao `^` de proposito: sem MULTILINE, um marcador no meio do
#: texto e texto, nao comando.
#:
#: O segundo grupo e o ARGUMENTO: o resto da LINHA, que so algumas acoes usam.
#: Fica limitado a uma linha porque o que vem depois e a fala, e nao ha
#: delimitador de fim melhor que a quebra de linha num texto que o modelo
#: escreve livremente.
#:
#: TOLERANTE AO MARCADOR MALFORMADO (2026-11-22, medido no robô às 07:51:16):
#: o modelo escreveu "acao:andarparafrente 100 Movendo-me..." - sem o "#" e
#: sem os "_" - e isso foi FALADO em voz alta e o robô não andou. O "#" passa
#: a ser opcional (fala natural nunca começa com "acao:" - a palavra falada é
#: "ação") e o nome é casado também sem os sublinhados (ver `_acao_pelo_nome`).
_RE_MARCADOR = re.compile(r"\A\s*#?\s*acao\s*:\s*([a-z_]+)([^\n]*)\n?")

#: So o marcador e o nome, sem levar o resto da linha junto. O `_RE_MARCADOR`
#: acima engole ate o fim da linha porque ali aquilo e ARGUMENTO da acao; para
#: quem so quer a frase limpa (ver `sem_marcador`) isso apagaria a fala.
_RE_SO_MARCADOR = re.compile(r"\A\s*#?\s*acao\s*:\s*[a-z_]+[ \t]*")

#: Separa o destinatario do conteudo dentro do argumento de um recado.
#: Barra vertical porque ela nao aparece em fala humana - virgula e dois
#: pontos aparecem dentro da propria mensagem ("diga que sim, eu vou").
SEPARADOR_ARGUMENTO = "|"

#: Quem pode executar uma acao. Conjunto fechado, conferido no import: uma
#: entrega escrita errada ("cabeça", com cedilha) cairia em nenhum despachante
#: e a acao nao faria nada, sem erro nenhum - a falha silenciosa de sempre.
ENTREGAS = frozenset(
    {"hardware", "cabeca", "recado", "conhecimento", "internet", "navegacao", "midia",
     "expressao", "sistema", "lugar", "karaoke", "voz"}
)

#: O que se diz -> a cara que o rosto desenha (rosto_estado.EXPRESSOES_PEDIDAS).
#: 17/11, dono: "quando mandar ele ficar bravo ou feliz ele deve expressar
#: emotivamente", "triste e etc". Conferido contra o rosto no teste - uma
#: cara que ele nao sabe desenhar nao pode ser prometida aqui.
SINONIMOS_EXPRESSAO = {
    "bravo": "bravo", "brava": "bravo", "zangado": "bravo", "zangada": "bravo",
    "raiva": "bravo", "irritado": "bravo", "nervoso": "bravo",
    "feliz": "feliz", "alegre": "feliz", "contente": "feliz", "sorrindo": "feliz",
    "triste": "triste", "chateado": "triste", "chorando": "triste",
    "surpreso": "susto", "surpresa": "susto", "assustado": "susto", "susto": "susto",
    "espantado": "susto", "medo": "susto",
    "sono": "sonolento", "sonolento": "sonolento", "cansado": "sonolento",
    "curioso": "curioso", "curiosa": "curioso",
    "pensativo": "pensando", "pensando": "pensando",
    "normal": "neutro", "seria": "neutro", "serio": "neutro",
}


def expressao_pedida(texto: str) -> str | None:
    """'bem bravo' -> 'bravo'; None se nao for uma cara que ele faz."""
    palavras = re.findall(r"[a-z]+", unicodedata.normalize("NFD", (texto or "").lower())
                          .encode("ascii", "ignore").decode())
    for palavra in palavras:
        if palavra in SINONIMOS_EXPRESSAO:
            return SINONIMOS_EXPRESSAO[palavra]
    return None


#: Limites dos servos da cabeca. Os MESMOS numeros do webui/server.py e do
#: joystick - ver a nota la sobre numero repetido: melhor repetido e preso por
#: teste (test_limites_cabeca.py) que um servo forcado contra o batente, que ja derrubou o ESP32
#: inteiro uma vez (2026-08-03).
PAN_MIN, PAN_MAX = -80.0, 80.0
TILT_MIN, TILT_MAX = -30.0, 30.0  # 45 tremia (medido 14/11)

#: Quanto o robo vira quando alguem diz so "olha pra esquerda", sem medida.
#:
#: NAO e o limite do servo, e sim uma folga antes dele. Encostar no batente faz
#: o servo empurrar contra o fim de curso e puxar corrente ate travar - foi
#: assim que um servo em estol derrubou o ESP32 inteiro. "Bem para a esquerda"
#: e 60 graus; os 80 ficam de reserva para quem sabe o que esta pedindo.
PAN_LADO = 60.0
TILT_CIMA = 25.0  # abaixo do topo de 30 (45 tremia, medido 14/11)
TILT_BAIXO = -25.0


@dataclass(frozen=True)
class AcaoFalada:
    """Uma coisa que da para pedir falando.

    `descricao` NAO e documentacao: e o texto que o modelo le para escolher.
    Vale escrever como quem explica a uma pessoa, e nao como quem nomeia uma
    funcao.
    """

    nome: str
    descricao: str
    #: Quem executa: "hardware" (um comando de firmware), "cabeca" (os servos)
    #: ou "recado" (a memoria). Campo EXPLICITO e nao deduzido dos outros: a
    #: versao anterior inferia pela presenca de `comando`, e acrescentar o
    #: terceiro tipo transformaria essa deducao num "se o nome for tal", que e
    #: onde catalogos comecam a mentir.
    entrega: str = "hardware"
    #: Comando de firmware, quando `entrega == "hardware"`.
    comando: str = ""
    #: A `acao` do `navigation.comando` do Pi, quando `entrega == "navegacao"`
    #: (2026-11-10). Antes o despachante mandava FOLLOW para toda acao de
    #: navegacao - so existia uma -, e a segunda acao viraria "me siga".
    acao_navegacao: str = ""
    #: O que pedir ao `ControleMidia` (orion/mission/midia.py), quando
    #: `entrega == "midia"` (2026-11-17): tocar_musica, mostrar_desenho,
    #: pular, parar.
    acao_midia: str = ""
    #: O que pedir ao `ControleSistema` (orion/mission/sistema.py), quando
    #: `entrega == "sistema"` (2026-11-17, autocura): inventario, capacidades,
    #: consertar, melhorar.
    acao_sistema: str = ""
    #: Posicao da cabeca, quando `entrega == "cabeca"`.
    pan: float | None = None
    tilt: float | None = None
    #: Se a acao precisa do texto que vem depois do nome, na mesma linha.
    precisa_argumento: bool = False
    #: O argumento tem DUAS partes separadas por barra (`Mara | recado`)?
    #: Campo explicito e nao deduzido: ate 2026-08-07 as duas acoes com
    #: argumento tinham a mesma forma, e a regra virou 'toda acao com
    #: argumento usa barra'. A busca tem uma parte so - o assunto - e
    #: deduzir a forma pelo nome e onde catalogos comecam a mentir.
    argumento_em_duas_partes: bool = True
    #: O que o robo diz ao fazer. So e usado quando ele nao tem nada melhor a
    #: dizer - a resposta do proprio modelo tem preferencia, porque ela sabe
    #: do contexto e esta nao sabe.
    resposta: str = "Feito."
    #: O resto do COMMAND que vai ao firmware junto do `comando` (2026-10-31).
    #: Ate aqui ia so o nome, e "anda para frente" virava MOVE_FORWARD sem
    #: fim: o robo andava ate alguem mandar parar - ou ate o homem-morto do
    #: firmware cortar 5 s depois. Todo movimento falado agora tem MEDIDA.
    parametros: dict = field(default_factory=dict)
    #: Qual parametro o NUMERO falado substitui ("anda 30 centimetros" ->
    #: distancia_cm=30). Vazio = a acao nao aceita numero.
    parametro_numerico: str = ""
    #: A acao depende da CAMERA (seguir alguem). Com a visao cega o planner
    #: recusa e diz o motivo, em vez de mandar o corpo procurar as cegas.
    precisa_ver: bool = False
    #: Teto do numero falado. Pedido acima disto vira o teto, e nao recusa:
    #: "anda 10 metros" anda o maximo e o robo diz o que fez.
    maximo: float = 0.0
    #: -1 quando o numero falado e sempre positivo mas o firmware quer o
    #: sinal (re = distancia negativa).
    sinal: float = 1.0


_CATALOGO: tuple[AcaoFalada, ...] = (
    AcaoFalada(
        nome="cadastrar_voz",
        descricao=(
            "gravar a voz da pessoa que esta falando para reconhecer ela "
            "depois so pela voz. Escreva depois do nome o nome da pessoa"
        ),
        entrega="voz",
        precisa_argumento=True,
        argumento_em_duas_partes=False,
        resposta="Voz gravada. Agora eu reconheco voce falando.",
    ),
    AcaoFalada(
        nome="me_siga",
        descricao=(
            "andar atrás da pessoa, seguindo ela pela casa e mantendo uns 80 cm; "
            "use quando pedirem para seguir ou acompanhar. Para parar, a pessoa "
            "diz 'para'"
        ),
        entrega="navegacao",
        acao_navegacao="FOLLOW",
        precisa_ver=True,
        resposta="Vou te seguir. Quando quiser que eu pare, diga: Atom, para.",
    ),
    # Pedido do dono (2026-11-14): "pedi para ele mapear a casa inteira e
    # disse q os sensores ainda nao consegui" - e nao havia acao para isso.
    # Quem dirige e o Nav2 com o LiDAR; quem escolhe para onde ir e o
    # explorador de fronteiras (motion_core/navigation/mapeamento.py).
    AcaoFalada(
        nome="mapear_casa",
        descricao=(
            "sair andando sozinho pela casa para fazer o MAPA dela com o LiDAR, "
            "indo até onde o mapa ainda não conhece e desviando dos obstáculos. "
            "Use quando pedirem para mapear, explorar ou conhecer a casa (ou um "
            "cômodo). Demora varios minutos; para interromper a pessoa diz para"
        ),
        entrega="navegacao",
        acao_navegacao="MAPEAR",
        resposta=(
            "Vou mapear a casa. Leva uns minutos e eu ando sozinho; "
            "se precisar que eu pare, diga: Atom, para."
        ),
    ),
    # ---- O MUNDO LA FORA (2026-08-07) -----------------------------------
    # Pedido do dono: "o robo vai usar a internet para aprender sobre o
    # mundo" - e a delimitacao dele na mesma conversa: "e nao eventos de
    # seus sensores". Isto serve para o que e conhecimento geral; o que
    # acontece NESTA CASA continua vindo dos sensores e do banco, e nunca
    # daqui.
    AcaoFalada(
        nome="buscar",
        descricao=(
            "consultar a internet sobre o mundo la fora: um assunto que você "
            "não sabe (uma tecnologia, um lugar, um conceito, uma pessoa "
            "publica), o tempo ('vai chover em Campinas', 'previsão do "
            "tempo') ou as notícias do dia. Use quando lhe perguntarem algo "
            "assim de que você não tem certeza. NÃO use para o que acontece "
            "nesta casa - quem viu quem, que horas, onde estão as coisas: "
            "isso você só sabe pelos seus registros. Escreva o assunto logo "
            "depois do nome da ação, sem mais nada"
        ),
        entrega="internet",
        precisa_argumento=True,
        # Uma parte so: o assunto. Nao ha rotulo a separar.
        argumento_em_duas_partes=False,
        resposta="Não encontrei nada sobre isso.",
    ),
    # ---- MUSICA E DESENHO (2026-11-17) -----------------------------------
    # Dono: "abrir o youtube", "colocar uma musica", "pular o anuncio", "bota
    # um video desenho para o kamal". Quem decide o que toca e quem pode pedir
    # e orion/mission/midia.py (desenho so da lista que o dono aprovou).
    AcaoFalada(
        nome="tocar_musica",
        descricao=(
            "tocar uma música do YouTube no seu alto-falante. Escreva depois do "
            "nome o que tocar (a música, o cantor ou o estilo, como a pessoa "
            "disse); sem nada, você toca músicas animadas"
        ),
        entrega="midia",
        acao_midia="tocar_musica",
        # sem argumento tambem vale ("toca uma musica"): midia.py escolhe
        argumento_em_duas_partes=False,
        resposta="Vou tocar uma música.",
    ),
    AcaoFalada(
        nome="mostrar_desenho",
        descricao=(
            "mostrar um desenho animado na sua tela, só dos que o João Paulo "
            "liberou (para o Kamal, por exemplo). Escreva depois do nome qual "
            "desenho pediram; você mesmo diz se ele não esta liberado"
        ),
        entrega="midia",
        acao_midia="mostrar_desenho",
        # sem argumento tambem vale ("bota um desenho"): midia.py sorteia da lista
        argumento_em_duas_partes=False,
        resposta="Vamos ver um desenho!",
    ),
    AcaoFalada(
        nome="pular_midia",
        descricao="pular para a próxima música ou o próximo vídeo que está tocando",
        entrega="midia",
        acao_midia="pular",
        resposta="Pulando.",
    ),
    AcaoFalada(
        nome="parar_midia",
        descricao="parar a música ou o vídeo que está tocando",
        entrega="midia",
        acao_midia="parar",
        resposta="Pronto, parei.",
    ),
    # ---- A CARA (2026-11-17) -------------------------------------------------
    # Dono: "quando mandar ele ficar bravo ou feliz ele deve expressar
    # emotivamente", "triste e etc". O rosto mostra por alguns segundos, e a
    # fala dele (escrita pela IA) vem no mesmo tom.
    # ---- O LUGAR (2026-11-19, consciencia - espaco) ------------------------
    # "Atom, aqui e a cozinha": os objetos que a camera ve agora viram a
    # assinatura do comodo (orion/mission/lugares.py). Sem gatilho local de
    # proposito: "aqui e o Joao Paulo" apresenta uma PESSOA - quem separa e a IA.
    AcaoFalada(
        nome="nomear_lugar",
        descricao=(
            "guardar o NOME do cômodo onde você está, quando disserem que lugar é este "
            "(\"aqui é a cozinha\", \"este é o quarto do Kamal\"). Escreva o nome do lugar "
            "depois do nome da ação. Não use para apresentar pessoas"
        ),
        entrega="lugar",
        precisa_argumento=True,
        argumento_em_duas_partes=False,
        resposta="Guardei o nome deste lugar.",
    ),
    AcaoFalada(
        nome="fazer_cara",
        descricao=(
            "mostrar uma emoção no seu rosto quando PEDIREM (fica bravo, faz "
            "cara de triste, fica feliz, surpreso, com sono, curioso, pensativo). "
            "Escreva a emoção depois do nome, e responda no mesmo tom, de "
            "brincadeira"
        ),
        entrega="expressao",
        precisa_argumento=True,
        argumento_em_duas_partes=False,
        resposta="Olha só a minha cara!",
    ),
    # ---- OS MEUS SISTEMAS: autocura (2026-11-17) ------------------------
    # Dono: "vamos fazer auto cura", "ele precisa entender todos os sistemas
    # internos dele", "quero lhe dar poderes sobre seus sistemas". Quem faz e
    # orion/autocura/ (no Pi).
    #
    # NAO HA "aplicar" nem "descartar" aqui (revisao 17/11, A6): pela conversa
    # o Kamal, o chat da webui, a propria IA e um joinha aprovavam mudanca de
    # codigo. Bug pequeno ele aplica sozinho; o resto e `tools/autocura.py`, no
    # Pi, por SSH.
    AcaoFalada(
        nome="ver_meus_sistemas",
        descricao=(
            "olhar os seus sistemas por dentro e dizer como estão (código, "
            "servicos, o que está plugado no USB e no I2C, temperatura, memória)"
        ),
        entrega="sistema",
        acao_sistema="inventario",
        resposta="Vou olhar meus sistemas por dentro.",
    ),
    AcaoFalada(
        nome="contar_o_que_sei_fazer",
        descricao=(
            "dizer tudo o que você sabe fazer (o que se pode pedir a você, o que "
            "você faz sozinho e os seus comportamentos), lido do seu proprio código"
        ),
        entrega="sistema",
        acao_sistema="capacidades",
        resposta="Vou olhar tudo o que eu sei fazer.",
    ),
    AcaoFalada(
        nome="tentar_se_consertar",
        descricao=(
            "ler os erros do seu proprio log e tentar escrever um conserto, que "
            "você testa numa copia; bug pequeno você aplica sozinho, o resto o "
            "seu criador aprova no Pi. Use só quando PEDIREM"
        ),
        entrega="sistema",
        acao_sistema="consertar",
        resposta="Vou ler os meus erros e tentar me consertar.",
    ),
    AcaoFalada(
        nome="tentar_se_melhorar",
        descricao=(
            "olhar o que você tenta e falha muitas vezes e propor uma melhoria "
            "no seu proprio código, que o seu criador aprova no Pi. Use só quando PEDIREM"
        ),
        entrega="sistema",
        acao_sistema="melhorar",
        resposta="Vou ver no que eu mais erro e pensar numa melhoria.",
    ),
    # ---- A CABECA (2026-08-03) ------------------------------------------
    # Nenhuma destas existia. Era o buraco que o dono apontou: "ele tem que
    # saber mexer a cabeca quando eu pedir".
    #
    # SINAL: pan positivo e o mesmo lado para onde o joystick da webui manda
    # quando se arrasta o punho para a direita (camera_cabeca.js), e tilt
    # positivo e para cima - a mesma convencao que a visao ja usa para
    # rastrear rosto. Uma convencao so no robo inteiro; se estiver espelhada,
    # esta espelhada para todo mundo e o conserto e aqui.
    AcaoFalada(
        nome="olhar_esquerda",
        descricao="virar a cabeça para a esquerda (olha pra esquerda, olha pra la)",
        entrega="cabeca",
        pan=-PAN_LADO,
        tilt=0.0,
        resposta="Olhando pra esquerda.",
    ),
    AcaoFalada(
        nome="olhar_direita",
        descricao="virar a cabeça para a direita",
        entrega="cabeca",
        pan=PAN_LADO,
        tilt=0.0,
        resposta="Olhando pra direita.",
    ),
    AcaoFalada(
        nome="olhar_cima",
        descricao="levantar a cabeça, olhar para cima ou para o teto",
        entrega="cabeca",
        pan=0.0,
        tilt=TILT_CIMA,
        resposta="Olhando pra cima.",
    ),
    AcaoFalada(
        nome="olhar_baixo",
        descricao="abaixar a cabeça, olhar para baixo ou para o chao",
        entrega="cabeca",
        pan=0.0,
        tilt=TILT_BAIXO,
        resposta="Olhando pra baixo.",
    ),
    AcaoFalada(
        nome="olhar_frente",
        descricao="voltar a cabeça ao centro, olhar para a frente, endireitar a cabeça",
        entrega="cabeca",
        pan=0.0,
        tilt=0.0,
        resposta="Olhando pra frente.",
    ),
    # ---- O que ja existia por regex, agora escolhido pelo modelo ---------
    AcaoFalada(
        nome="acender_luz",
        descricao="acender a luz ou a lanterna do robo",
        comando="LIGHT_ON",
        resposta="Lanterna ligada.",
    ),
    AcaoFalada(
        nome="apagar_luz",
        descricao="apagar a luz ou a lanterna do robo",
        comando="LIGHT_OFF",
        resposta="Lanterna desligada.",
    ),
    AcaoFalada(
        nome="varrer_a_frente",
        descricao="varrer a frente com o sensor de distância, escanear o que tem na frente",
        # PELA NAVEGACAO, NAO PELO FIRMWARE (2026-11-10, auditoria C4-01/C5-03).
        # O SCAN_FRONT cru ia ao ESP32, que nao conhece esse comando (o radar
        # de servo saiu do robo) e mesmo assim devolve ACK: o robo dizia
        # "Varrendo a frente" e nada acontecia. A navegacao do Pi responde
        # SCAN_FRONT medindo pelo LiDAR (`_escanear_a_frente`).
        entrega="navegacao",
        acao_navegacao="SCAN_FRONT",
        resposta="Varrendo a frente.",
    ),
    # ---- O CORPO ANDANDO (2026-10-31) -------------------------------------
    # Pedido do dono: "quando solicita q ele faca um movimento ele deve saber
    # executar". Todo movimento tem MEDIDA e termina sozinho - nenhum anda
    # "ate alguem mandar parar". Quem segura a reta e o firmware (bussola +
    # encoder); quem confere se andou de verdade e o LiDAR, depois.
    #
    # Numero opcional depois do nome: `#acao:andar_para_frente 30` = 30 cm.
    # Sem numero vale o padrao dos `parametros`. Desde a auditoria geral
    # de 2026-12-15 o movimento falado vai pela NAVEGACAO do Pi (GOTO/GIRAR),
    # nao direto ao hardware: passa pela vaga unica, pela trava e pelo teto
    # de 30% (EDR-0037), e um STOP cancela. Agir sem pedido continua
    # permitido (decisao do dono, 09/08); o que muda e o caminho.
    AcaoFalada(
        nome="andar_para_frente",
        descricao=(
            "andar para a frente (o lado da câmera). Escreva depois do nome "
            "quantos CENTIMETROS, se a pessoa disse (ex.: 30); sem número "
            "você anda 50 cm. Maximo 200 cm por vez"
        ),
        comando="MOVE_DISTANCE",
        parametros={"distancia_cm": 50.0, "velocidade_percent": 50.0},  # dono 22/11: inicial 50% (a 40% ficava preso)
        parametro_numerico="distancia_cm",
        maximo=200.0,
        resposta="Indo para frente.",
    ),
    AcaoFalada(
        nome="andar_para_tras",
        descricao=(
            "andar de re, para trás. A palavra \"re\" (ou \"ré\") sozinha "
            "também e este pedido - nunca e para ir para a frente. "
            "Escreva os CENTIMETROS depois do nome, se "
            "a pessoa disse; sem número você recua 30 cm. Maximo 100 cm: "
            "atrás de você não ha olho nenhum além do LiDAR"
        ),
        comando="MOVE_DISTANCE",
        parametros={"distancia_cm": -30.0, "velocidade_percent": 50.0},
        parametro_numerico="distancia_cm",
        maximo=100.0,
        sinal=-1.0,
        resposta="Indo para trás.",
    ),
    AcaoFalada(
        nome="virar_esquerda",
        descricao=(
            "girar o corpo inteiro no lugar para a esquerda (o robo vira, não "
            "só a cabeça). Escreva os GRAUS depois do nome, se a pessoa disse; "
            "sem número você gira 90. Meia volta = 180"
        ),
        comando="TURN_LEFT",
        parametros={"graus": 90.0, "velocidade_percent": 50.0},
        parametro_numerico="graus",
        maximo=360.0,
        resposta="Vou virar à esquerda.",
    ),
    AcaoFalada(
        nome="virar_direita",
        descricao=(
            "girar o corpo inteiro no lugar para a direita (o robo vira, não "
            "só a cabeça). Escreva os GRAUS depois do nome, se a pessoa disse; "
            "sem número você gira 90. Meia volta = 180"
        ),
        comando="TURN_RIGHT",
        parametros={"graus": 90.0, "velocidade_percent": 50.0},
        parametro_numerico="graus",
        maximo=360.0,
        resposta="Vou virar à direita.",
    ),
    AcaoFalada(
        nome="calibrar_bussola",
        descricao=(
            "calibrar a sua bussola: você gira devagar no proprio eixo por 25 "
            "segundos e para sozinho. Use quando pedirem, ou quando a bússola "
            "estiver sem calibração e você precisar andar reto. Precisa de "
            "espaco livre em volta"
        ),
        comando="CALIBRATE_COMPASS",
        # 70% e nao 30%: com a roda de 60 mm (2026-10-31) 30% dava MENOS de
        # uma volta nos 25 s da coleta, e a bussola precisa ver todos os
        # lados. A 70% sao ~1,7 volta.
        parametros={"girar": True, "velocidade_percent": 70.0},
        resposta="Vou girar devagar por uns 25 segundos para calibrar a bússola.",
    ),
    # ---- O que o catalogo do robo tinha e a voz nao alcancava ------------
    AcaoFalada(
        nome="ligar_ventilador",
        descricao="ligar o ventilador",
        comando="FAN_ON",
        resposta="Ventilador ligado.",
    ),
    AcaoFalada(
        nome="desligar_ventilador",
        descricao="desligar o ventilador",
        comando="FAN_OFF",
        resposta="Ventilador desligado.",
    ),
    # ---- RECADO (2026-08-03) --------------------------------------------
    # Nasceu de uma falha real: o dono pediu "avise a Mara quando a vir que eu
    # quero falar com ela", o robo respondeu que sim, e quando a Mara chegou
    # ele a cumprimentou e nao deu o recado. A promessa era do MODELO; nao
    # havia nada em lugar nenhum que a guardasse.
    #
    # E a UNICA acao com argumento, e a razao e que ela e a unica que carrega
    # informacao que so existe na frase: a quem, e o que. "Olhar para a
    # esquerda" e sempre a mesma coisa; um recado nunca e.
    AcaoFalada(
        nome="deixar_recado",
        descricao=(
            "guardar um recado para alguem e entregar quando essa pessoa "
            "aparecer (avise fulano que..., diga a fulano que..., quando "
            "voce ver fulano fale que...). Escreva o argumento como "
            "`nome da pessoa | a mensagem`, e a mensagem na TERCEIRA pessoa, "
            "como voce vai fala-la depois"
        ),
        entrega="recado",
        precisa_argumento=True,
        resposta="Combinado, eu aviso.",
    ),
    # ---- APRENDER UM FATO DA CASA (2026-08-04) ---------------------------
    # Pedido do dono: "vamos inserir conhecimento pra ele".
    #
    # O vault (memoria de longo prazo em texto livre) existia desde 23/07 com
    # ZERO notas dentro: `nota_escrever` funcionava ponta a ponta e nunca
    # tinha sido chamado por ninguem. Esta acao e o caminho que faltava.
    #
    # Vai para o VAULT e nao para a tabela `conhecimento` de proposito: a
    # tabela guarda par chave/valor e e alimentada sozinha pelo ExtratorFatos
    # a partir das conversas. Aqui e o contrario - e a pessoa DIZENDO uma
    # coisa para ele guardar, em texto livre, do tamanho que for.
    AcaoFalada(
        nome="guardar_conhecimento",
        descricao=(
            "guardar para sempre uma informacao que te ensinaram sobre a casa, "
            "as pessoas ou o mundo (guarda isso, anota que..., lembra que..., "
            "quero que voce saiba que...). Escreva o argumento como "
            "`titulo curto | a informacao completa`. O titulo e como voce vai "
            "reencontrar isso depois - use as palavras que alguem usaria ao "
            "perguntar. NAO use para recado a uma pessoa, isso é deixar_recado"
        ),
        entrega="conhecimento",
        precisa_argumento=True,
        resposta="Guardei.",
    ),
    AcaoFalada(
        nome="karaoke",
        descricao=(
            "abrir o karaoke na tela da frente e tocar uma musica para a "
            "pessoa cantar junto, com a letra sincronizada. Escreva depois "
            "do nome a musica pedida, se a pessoa disse; sem nome toca a primeira"
        ),
        entrega="karaoke",
        precisa_argumento=False,
        resposta="Karaokê! A letra está na minha tela.",
    ),
    AcaoFalada(
        nome="karaoke_lista",
        descricao="mostrar na tela a lista de musicas do karaoke, com os nomes",
        entrega="karaoke",
        precisa_argumento=False,
        resposta="A lista de músicas está na minha tela.",
    ),
)

ACOES: dict[str, AcaoFalada] = {acao.nome: acao for acao in _CATALOGO}


def _conferir_catalogo() -> None:
    """O catalogo se confere no IMPORT, e nao em revisao de codigo.

    Mesma escolha do `contrato.py`: se alguem acrescentar amanha uma acao de
    cabeca fora dos limites do servo, o Mission Core nao sobe - em vez de subir
    e o servo descobrir o batente sozinho, que e o defeito que ja derrubou o
    ESP32 uma vez.
    """
    for acao in _CATALOGO:
        if acao.entrega not in ENTREGAS:
            raise RuntimeError(f"acao {acao.nome!r}: entrega {acao.entrega!r} não existe")
        if acao.entrega == "hardware" and not acao.comando:
            raise RuntimeError(f"acao {acao.nome!r} entrega por hardware e não tem comando")
        if (acao.entrega == "navegacao") != bool(acao.acao_navegacao):
            # Sem `acao_navegacao` o despachante nao tem o que pedir ao Pi; com
            # ela fora da navegacao, ninguem a leria.
            raise RuntimeError(f"acao {acao.nome!r}: acao_navegacao só (e sempre) na navegação")
        if (acao.entrega == "midia") != bool(acao.acao_midia):
            raise RuntimeError(f"acao {acao.nome!r}: acao_midia só (e sempre) na mídia")
        if (acao.entrega == "sistema") != bool(acao.acao_sistema):
            raise RuntimeError(f"acao {acao.nome!r}: acao_sistema só (e sempre) no sistema")
        if acao.entrega == "cabeca":
            if acao.pan is None or acao.tilt is None:
                # Meia posicao nao existe: mandar so o pan deixaria o tilt
                # onde a ultima ordem tiver deixado, e "olha pra esquerda"
                # daria resultados diferentes conforme o passado.
                raise RuntimeError(f"acao {acao.nome!r} mexe a cabeça sem pan/tilt completo")
            if not PAN_MIN <= acao.pan <= PAN_MAX:
                raise RuntimeError(f"acao {acao.nome!r}: pan {acao.pan} fora dos limites")
            if not TILT_MIN <= acao.tilt <= TILT_MAX:
                raise RuntimeError(f"acao {acao.nome!r}: tilt {acao.tilt} fora dos limites")
        if acao.parametro_numerico and (
            acao.parametro_numerico not in acao.parametros or acao.maximo <= 0
        ):
            # Sem padrao, "anda para frente" sem numero mandaria o firmware
            # andar 0 cm - ou pior, o valor que o firmware tiver de padrao.
            raise RuntimeError(f"acao {acao.nome!r}: número sem padrao ou sem teto")
        if acao.entrega != "hardware" and acao.comando:
            # Dois caminhos ate o hardware no mesmo instante, e nenhum jeito de
            # dizer qual chegou primeiro.
            raise RuntimeError(f"acao {acao.nome!r} não é de hardware mas tem comando")


_conferir_catalogo()


def bloco_para_prompt() -> str:
    """O catalogo como o modelo o le, gerado DAQUI e nunca copiado.

    Uma fonte so: acrescentar uma acao no catalogo ja a coloca no prompt. A
    alternativa - manter a lista tambem no `prompt_sistema.txt` - criaria duas
    listas que envelhecem em ritmos diferentes, e o defeito que o dono mesmo
    nomeou neste projeto e justamente empilhar camadas em vez de corrigir a
    fonte.
    """
    linhas = [f"- {acao.nome}: {acao.descricao}" for acao in _CATALOGO]
    return (
        "VOCÊ PODE AGIR NO MUNDO, não só responder.\n"
        "Quando a pessoa PEDIR uma destas coisas, comece a resposta com uma\n"
        f"linha `{MARCADOR}nome_da_acao` e depois fale normalmente, curto.\n"
        "Se ninguém pediu nada disso, não escreva essa linha - a maior parte\n"
        "da conversa não é pedido.\n\n"
        "O que você sabe fazer:\n" + "\n".join(linhas) + "\n\n"
        "Exemplos:\n"
        f"{MARCADOR}olhar_esquerda\n"
        "Olhando pra esquerda.\n\n"
        f"{MARCADOR}andar_para_frente 30\n"
        "Andando trinta centimetros.\n\n"
        "Mas SÓ anuncie o movimento quando ele foi pedido ou tem a ver com o\n"
        "assunto. Se você resolveu olhar em volta sozinho no meio de outra\n"
        "conversa, mande a linha da ação e responda o que perguntaram - sem\n"
        "narrar o movimento:\n\n"
        f"{MARCADOR}varrer_a_frente\n"
        "A fotossintese e como a planta faz o proprio alimento.\n\n"
        f"{MARCADOR}deixar_recado Mara {SEPARADOR_ARGUMENTO} o João Paulo quer "
        "falar com você\n"
        "Combinado, aviso a Mara assim que eu a vir.\n\n"
        "NUNCA prometa avisar alguém sem escrever a linha do recado. Sem ela\n"
        "você não está guardando nada, e a pessoa vai contar com isso.\n\n"
        "A MESMA REGRA VALE PARA O CORPO. Sem a linha da ação, você NÃO se\n"
        "mexeu: nenhuma roda girou, nenhum servo virou. Então nunca escreva\n"
        "que foi, que chegou, que olhou ou que voltou.\n\n"
        "E mesmo COM a linha, você não sabe o que aconteceu depois: a ação\n"
        "acabou de ser mandada e você já esta falando. Diga o que vai fazer,\n"
        "nunca o que encontrou. 'Vou dar uma olhada' e verdade; 'dei uma\n"
        "olhada e esta tudo em ordem' e invenção, e e sobre a casa da família.\n"
        "O que você ESTA vendo agora vem só do bloco de fatos acima.\n\n"
        "Se pedirem algo que não está na lista - ir até um cômodo pelo nome,\n"
        "procurar uma pessoa, pegar um objeto - diga que ainda não consegue e\n"
        "ofereca o que da. Não descreva fazendo."
    )


_RE_NUMERO = re.compile(r"\d+(?:[.,]\d+)?")


def parametros_do_comando(acao: AcaoFalada, argumento: str = "") -> dict:
    """O que vai ao firmware junto do `comando`, ja com o numero falado.

    O numero vem do ARGUMENTO que o modelo escreveu depois do nome
    (`#acao:andar_para_frente 30`). Sem numero, vale o padrao. Acima do teto,
    vale o teto - o robo faz o maximo seguro em vez de recusar. Zero ou nada
    legivel tambem cai no padrao: "anda zero centimetros" nao e pedido de
    movimento, e o modelo so escreve a acao quando houve pedido.
    """
    parametros = dict(acao.parametros)
    if not acao.parametro_numerico:
        return parametros
    casado = _RE_NUMERO.search(argumento or "")
    if casado is None:
        return parametros
    valor = float(casado.group().replace(",", "."))
    if valor <= 0:
        return parametros
    parametros[acao.parametro_numerico] = acao.sinal * min(valor, acao.maximo)
    return parametros


#: O catálogo pelo nome SEM sublinhado: "andarparafrente" -> andar_para_frente.
_ACOES_SEM_SUBLINHADO: dict[str, AcaoFalada] = {nome.replace("_", ""): a for nome, a in ACOES.items()}


def _acao_pelo_nome(nome: str) -> AcaoFalada | None:
    return ACOES.get(nome) or _ACOES_SEM_SUBLINHADO.get(nome.replace("_", ""))


def extrair(texto: str) -> tuple[AcaoFalada | None, str, str]:
    """Separa a acao pedida do que deve ser FALADO.

    Devolve `(acao, argumento, texto_limpo)`. Sem marcador, ou com um nome que
    nao esta no catalogo, devolve `(None, "", texto)` - o texto segue inteiro e
    a frase vira conversa normal. Inventar acao a partir de nome desconhecido
    seria exatamente o que este catalogo existe para impedir.

    Acao que EXIGE argumento e veio sem ele tambem cai fora. Um `deixar_recado`
    vazio guardaria um recado sem destinatario e sem mensagem, que nunca seria
    entregue a ninguem - e o robo teria dito "combinado" assim mesmo. Prometer
    e nao ter como cumprir e pior que dizer que nao entendeu.
    """
    casado = _RE_MARCADOR.match(texto)
    if casado is None:
        return None, "", texto
    resto = texto[casado.end():].lstrip()
    argumento = casado.group(2).strip()
    acao = _acao_pelo_nome(casado.group(1))
    if acao is None:
        # Nome fora do catalogo: o marcador some do texto assim mesmo. Ele
        # nao pode ser FALADO, e deixa-lo passar seria transformar uma
        # alucinacao do modelo em ruido no alto-falante.
        return None, "", resto
    if acao.precisa_argumento and not argumento:
        return None, "", resto
    return acao, argumento, resto


def sem_marcador(texto: str) -> str:
    """Tira o marcador do comeco e devolve o resto - sem executar nada.

    Existe para os caminhos que usam o `ai_manager` mas NAO sao a conversa: o
    cumprimento, por exemplo. O prompt do `ai_manager` carrega o catalogo de
    acoes, entao o modelo as vezes abre a frase com `#acao:...` mesmo quando
    ninguem ia agir - e em 2026-08-09 isso foi FALADO em voz alta ("#acao:
    girar_cabeca Ola, criador!", com um nome que nem existe no catalogo).

    Diferente do `extrair`: la o que vem depois do nome na mesma linha e
    ARGUMENTO da acao, e some da fala. Aqui nao ha acao para carregar
    argumento - o resto da linha e a frase, e perde-la deixaria o robo mudo.

    Nome inventado tambem e limpo: o que nao pode e virar audio.
    """
    return _RE_SO_MARCADOR.sub("", texto, count=1).lstrip()


def partir_argumento(argumento: str) -> tuple[str, str]:
    """`"Mara | quero falar com ela"` -> `("Mara", "quero falar com ela")`.

    Serve as duas acoes que carregam argumento, porque as duas tem a mesma
    forma: um rotulo curto e um texto. No recado o rotulo e a PESSOA; no
    conhecimento e o TITULO da nota.

    Devolve `("", "")` quando falta uma das duas metades. Adivinhar seria
    perigoso nos dois sentidos: sem separador, tratar tudo como rotulo
    guardaria um recado para uma pessoa chamada "mara quero falar com ela", e
    tratar tudo como texto guardaria um recado para ninguem.
    """
    if SEPARADOR_ARGUMENTO not in argumento:
        return "", ""
    nome, _, mensagem = argumento.partition(SEPARADOR_ARGUMENTO)
    nome, mensagem = nome.strip(), mensagem.strip()
    if not nome or not mensagem:
        return "", ""
    return nome, mensagem
