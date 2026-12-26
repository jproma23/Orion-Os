"""Mission Planner (Cap 7 secao 4) - fluxo de decisao do Mission Core.

1. Receber evento (aqui: texto transcrito de um comando de voz, Cap 9).
2. Consultar contexto e memoria (MemoryClient -> comm.request, Fase 3).
3. Definir prioridade / classificar: comando de movimento, pergunta de
   hora (resposta direta e confiavel, sem depender do LLM "saber" a hora),
   ou pergunta geral (vai para a IA).
4. Consultar IA quando necessario.
5. Criar plano de acao (a resposta a dar / o comando a executar).
6. Enviar missao ao modulo apropriado (`enviar_comando_hardware`, tipicamente
   comm.send ao motion_core, que encaminha ao hardware_core - Cap 14 s.7).
7. Monitorar execucao (o callback injetado e quem aguarda o ACK/erro).
8. Registrar resultado (memory.remember em "conversas").

QUEM CLASSIFICA O PEDIDO (mudou em 2026-08-03). Ate aqui era palavra-chave:
sete expressoes regulares cobriam luz, parar, varrer, frente e os dois lados,
e o resto do que o robo sabe fazer era inalcancavel pela voz - a cabeca, entre
outros. Hoje quem entende a frase e o modelo, escolhendo um nome de catalogo
FECHADO (`acoes_faladas.py`); o que cada nome faz continua em codigo. O
"minimo" da Fase 6 virou o catalogo inteiro.
"""
from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
import time
from collections.abc import Awaitable, Callable
from datetime import date, datetime

from orion.ensino.banco_aulas import normalizar_nivel as _normalizar_nivel
from orion.mission.acoes_faladas import MARCADOR, AcaoFalada
from orion.mission.acoes_faladas import bloco_para_prompt as _bloco_acoes
from orion.mission.acoes_faladas import extrair as _extrair_acao
from orion.mission.acoes_faladas import sem_marcador as _sem_marcador
from orion.mission.acoes_faladas import parametros_do_comando as _parametros_do_comando
from orion.mission.acoes_faladas import partir_argumento as _partir_argumento
from orion.kernel.tarefas import disparar
from orion.mission.ai_manager import SEM_IA, AiManager
from orion.mission.recados import destinatario_conhecido
from orion.mission.acoes_faladas import expressao_pedida as _expressao_pedida
from orion.mission.comando_local import casar as _casar_comando_local
from orion.mission.comando_local import casar_ordem_clara as _casar_ordem_clara
from orion.mission.comando_local import combina_com_acao as _combina_com_acao
from orion.mission.comando_local import pediu_de_fato as _pediu_de_fato
from orion.mission.comando_local import pediu_para_guardar as _pediu_para_guardar
from orion.mission.corpo_agora import contradiz as _contradiz
from orion.mission.diario import assunto_lembrado, dia_lembrado
from orion.mission.grounding import (
    DIARIO_ILEGIVEL,
    bloco_assunto,
    bloco_tempo,
    data_por_extenso,
    quando_local,
)
from orion.mission.extrator_fatos import ExtratorFatos
from orion.mission.grounding import bloco_lembranca
from orion.mission.memory_client import MemoryClient

from orion.communication.service import ErroComunicacao

_NAO_ENTENDI = re.compile(r"\s*n[ãa]o\s+(entendi|compreendi)", re.IGNORECASE)

logger = logging.getLogger("orion.mission.mission_planner")

#: "mais", "de novo", "outra vez", "repete": continuar a ordem anterior.
_PADRAO_CONTINUACAO = re.compile(r"\b(mais|de novo|outra vez|novamente|repete|repita|continua)")
#: Quanto tempo depois de uma ordem um "mais ..." ainda e continuacao dela.
_CONTINUACAO_S = 120.0


def _normalizar_fala(texto: str) -> str:
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFD", (texto or "").lower())
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(re.sub(r"[^\w\s]", " ", sem_acento).split())


#: Manda um COMMAND ao firmware: `(comando)` ou `(comando, parametros)`. Os
#: parametros (2026-10-31) carregam a MEDIDA do movimento - distancia_cm,
#: graus, velocidade. Sem eles "anda para frente" andava sem fim.
CallbackComandoHardware = Callable[..., Awaitable[None]]
#: O corpo AGORA, em texto para o modelo ler: o que o LiDAR ve em volta, a
#: bussola e o que o ultimo movimento fez de verdade. None = nada a dizer.
CallbackEstadoCorpo = Callable[[], Awaitable[str | None]]
#: Move os servos da cabeca para um angulo absoluto (pan, tilt) em graus.
CallbackCabeca = Callable[[float, float], Awaitable[None]]
#: Guarda um recado (para_quem, texto, de_quem). Devolve se CONSEGUIU - e o
#: retorno importa: o robo so pode dizer "combinado" se algo foi de fato
#: guardado. Foi prometer sem guardar que criou este caminho inteiro.
CallbackRecado = Callable[[str, str, str], Awaitable[bool]]
#: Guarda um fato no vault (titulo, conteudo). Devolve se CONSEGUIU, pela
#: mesma razao do recado: "guardei" so pode ser dito se guardou.
CallbackConhecimento = Callable[[str, str], Awaitable[bool]]
#: O que a camera ve AGORA (dict do VisionCore.ver_agora) ou None.
#:
#: Sincrono de proposito: ler o estado da ultima cena e uma leitura em
#: memoria, sem rede nem serial - nada para esperar. Os outros callbacks
#: deste planner sao async porque fazem I/O; este nao faz.
CallbackVisao = Callable[[], dict | None]

#: "voce viu a Ana hoje?", "viu o Bruno?", "voce viu Ana por aqui?"
#: O nome vai ate o fim ou ate uma palavra de corte (hoje/por aqui/ai...).
_PADRAO_VIU_ALGUEM = re.compile(
    # o artigo exige espaco depois: sem isso o "a" de "alguem" era lido
    # como artigo e sobrava "lguem" como nome.
    r"\bviu\s+(?:(?:a|o|as|os)\s+)?(?P<nome>[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ\s]{1,30}?)"
    r"(?:\s+(?:hoje|por\s+aqui|ai|aí|passar|passando|em\s+casa))?\s*[?.!]*$",
    re.IGNORECASE,
)


#: Ate quantas palavras uma frase pode ter para ser tratada como NARRACAO da
#: acao, e nao como conteudo. Oito: "Varrendo a frente aqui para ver o
#: movimento." tem oito e e narracao; passar disso ja e resposta.
_PALAVRAS_DE_NARRACAO = 8

#: Narracao de movimento comeca no GERUNDIO - "Olhando pra frente.",
#: "Varrendo a frente.", "Endireitando a cabeca.", "Deixando o radar ligado".
#:
#: Este foi o segundo desenho. O primeiro cortava qualquer frase curta que
#: falasse do assunto da acao, e um teste com fala real derrubou na hora:
#: "Olha so, agora virei parte da historia!" tem sete palavras, tem "olha" e
#: tem "virei" - e e a resposta de verdade. Tamanho nao separa narracao de
#: conteudo; a forma do verbo separa.
_COMECO_DE_NARRACAO = re.compile(r"^\W*\w+ndo\b", re.IGNORECASE)


def _eh_narracao(frase: str, acao: AcaoFalada) -> bool:
    """Esta frase e o robo anunciando o movimento, e nao respondendo?

    Tres condicoes juntas, e as tres precisam valer: curta, comecando em
    gerundio e falando do assunto DAQUELA acao. Qualquer uma sozinha derruba
    conteudo real - foi assim que o primeiro desenho comeu "Olha so, agora
    virei parte da historia!".

    A frase pronta do catalogo passa mesmo fora dessa forma ("Lanterna
    ligada." nao tem gerundio): ela e narracao por definicao, veio daqui.
    """
    if frase.strip().rstrip(".!?").strip() == acao.resposta.rstrip(".!?"):
        return True
    if len(frase.split()) > _PALAVRAS_DE_NARRACAO:
        return False
    if not _COMECO_DE_NARRACAO.match(frase):
        return False
    return _combina_com_acao(acao.nome, frase)


def _sem_narracao(falado: str, acao: AcaoFalada) -> str:
    """Tira do comeco da fala o anuncio do movimento que ninguem pediu.

    So as frases DO COMECO, e so enquanto elas forem curtas e falarem do
    assunto da acao. O modelo copia o exemplo do prompt e abre a resposta com
    "Olhando pra frente." - no meio de uma conversa sobre outra coisa isso e
    ruido, e foi a queixa do dono em 09/08. As vezes ele encadeia duas
    ("Varrendo a frente. Deixando o radar ligado aqui na frente."), por isso
    laco e nao um corte so.

    Na primeira frase que NAO e narracao, para. O que vem dali para a frente e
    a resposta de verdade, e cortar conteudo para calar um tique seria trocar
    um defeito por um pior.
    """
    texto = falado.strip()
    while texto:
        corte = re.search(r"[.!?]+(?:\s+|$)", texto)
        # Sem pontuacao a fala inteira e uma frase so: se for narracao, some.
        primeira = texto[: corte.end()].strip() if corte else texto
        resto = texto[corte.end():].strip() if corte else ""
        if not _eh_narracao(primeira, acao):
            break
        logger.info("narracao nao pedida descartada: %r (acao %s)", primeira, acao.nome)
        texto = resto
    return texto


def _mesmo_nome(nome: str, descricao: str) -> str:
    """A descricao do diario e livre ("vi Joao Paulo"); casa pelo nome.

    Comparacao por prefixo do primeiro nome, sem acento e sem caixa: quem
    pergunta costuma dizer so o primeiro nome ("viu o Joao?") enquanto o
    diario guarda o nome completo cadastrado ("Joao Paulo").
    """
    import unicodedata

    def _normalizar(t: str) -> str:
        t = unicodedata.normalize("NFD", t.lower())
        return "".join(c for c in t if unicodedata.category(c) != "Mn")

    alvo = _normalizar(nome)
    texto = _normalizar(descricao)
    if not alvo:
        return False
    # casa nome inteiro ou primeiro nome dentro da descricao
    return alvo in texto or alvo.split()[0] in texto.split()


#: A UNICA ordem que ainda e reconhecida por palavra-chave, e a razao nao e
#: sobra do sistema antigo: **parar nao pode depender da internet**.
#:
#: Todo o resto do catalogo e escolhido pelo modelo remoto - o que e melhor
#: para entender o pedido e pior para garanti-lo. Se a rede cair no instante em
#: que alguem grita "para!" com o robo andando, esta linha e o que sobra. Ela
#: nao chama modelo nenhum, nao sai da maquina e responde no mesmo milissegundo.
#:
#: O `\b` nas duas pontas continua sendo o que impede o bug que o projeto ja
#: tomou: sem ele, "parar" casa dentro de "preparar" e o robo obedeceria a uma
#: frase sobre o almoco.
#:
#: "PARA" SOZINHO NAO BASTA (medido em 2026-08-05). O padrao era
#: `\bpar[ae]\b`, e "para" e a preposicao mais comum do portugues: *"deixa um
#: recado PARA o Joao Paulo"* virou STOP, os motores pararam e a frase nunca
#: chegou na IA - o atalho responde "Parado." ANTES de o modelo ver o pedido.
#: Junto com ela caiam "vai para a cozinha", "olha para mim", "liga para a
#: escola": ordens legitimas comidas pelo caminho de emergencia.
#:
#: Entao "para" so vale como ordem quando esta POSICIONADO como ordem - no fim
#: da fala ("fofao, para!") ou seguido do que segue um imperativo ("para
#: tudo", "para de andar", "para com isso"). Como preposicao ele sempre vem
#: seguido do destino ("para o Joao", "para a cozinha", "para mim"), e ai nao
#: para mais nada.
#:
#: `pare`, `parar`, `para` e `stop` continuam parando SEMPRE, em qualquer
#: posicao: nenhuma das quatro e ambigua em portugues, e a emergencia nao pode
#: ficar mais dificil de acionar do que era. So a forma ambigua ganhou regra.
_PADRAO_PARAR = re.compile(
    r"\bpare\b"
    r"|\bparar\b"
    r"|\bpára\b"
    r"|\bstop\b"
    r"|\bpara\b(?=[\s!.,;?]*$|\s+(?:tudo|ja|já|agora|ai|aí|de|com)\b)"
)

#: AGIR x FALAR NO "PARAR" (auditoria C5-04, 12/11). O atalho acima para as
#: rodas e respondia "Parado." - e a frase morria ali. "Quero PARAR de fumar",
#: "vou PARAR no mercado", "PARE de me chamar de senhor": o robo parava (isso
#: e seguro e continua) e nunca respondia o que foi dito. Agora o STOP sai
#: SEMPRE, na hora; so a RESPOSTA depende da frase: se, tirando a ordem e as
#: palavras que acompanham uma ordem, sobra conteudo (2+ palavras), a frase
#: segue para a conversa. "Fofao, para!", "para tudo agora", "pare de andar"
#: continuam sendo so a ordem.
_PALAVRAS_DA_ORDEM_DE_PARAR = frozenset(
    "pare parar para pára stop tudo ja já agora ai aí ei e de com isso o a os as "
    "no na em por favor voce você pode podes consegue robo robô fofao fofão jarvis atom "
    "se andar girar rodar virar mexer correr ir seguir falar me mim "
    "ja ta tá bom ok hein".split()
)
_PALAVRAS = re.compile(r"[a-zA-Zà-úÀ-Ú]+")

#: O que ele diz ao parar. Texto pronto: este caminho existe justamente para
#: nao precisar de modelo, entao nao ha de onde vir uma frase melhor.
RESPOSTA_PARAR = "Parado."

#: PAUSAR e RETOMAR a aula (2026-08-07). Por expressao regular e nao pelo
#: modelo, pelo mesmo motivo de "parar": e ordem, e ordem nao pode depender
#: de cota, de internet nem de o modelo lembrar de escrever um marcador.
#:
#: "pausa" e "espera" cobrem o jeito natural de pedir; "continua" e "segue"
#: cobrem a volta. Palavra inteira sempre - "pausa" casaria dentro de
#: "pausada" e "segue" dentro de "seguem".
_PADRAO_PAUSAR = re.compile(
    r"\bpausa\b|\bpausar\b|\bpause\b|\bespera\b|\bespere\b|\bum momento\b|\bpera\b"
)
_PADRAO_RETOMAR = re.compile(
    r"\bcontinua\b|\bcontinuar\b|\bcontinue\b|\bsegue\b|\bsiga\b"
    r"|\bpode seguir\b|\bpode continuar\b|\bretoma\b|\bvolta a aula\b"
)

#: Quando a frase e um pedido de AULA (2026-08-07). Palavra inteira, sempre:
#: sem `\b`, "aula" casaria dentro de "Paula" e "curso" dentro de "percurso" -
#: e a deteccao por substring e o defeito que este projeto ja tomou.
#:
#: Exige uma palavra que so aparece em pedido de ensino. "me explica" ficou de
#: FORA de proposito: e frase de conversa normal, e sequestra-la faria o robo
#: responder com uma aula de sete minutos a quem so fez uma pergunta.
#: "Chega de aula por hoje" (2026-11-21, D10): virava PEDIDO de aula, porque
#: tem a palavra "aula" e nao tem "para" - e a resposta era "dessa eu ainda
#: nao tenho aula" + a lista de materias. So vale junto com `_PADRAO_AULA` e
#: fora de pergunta ("quando acaba a aula?" continua sendo pergunta).
_PADRAO_ENCERRAR_AULA = re.compile(
    r"\bchega\b|\bbasta\b|\bencerr[ae]r?\b|\btermin[ae]r?\b|\bacab[ae]r?\b"
    r"|\bcancel[ae]r?\b|\bsem mais\b|\bn[aã]o quero mais\b"
)
_PERGUNTA = re.compile(r"\?|^\s*(quando|quanto|que horas|qual|como|por que)\b")

_PADRAO_AULA = re.compile(
    r"\baulas?\b"
    r"|\bcursos?\b"
    r"|\bme ensin[ae]\b"
    r"|\bquero aprender\b"
    r"|\bpode me ensinar\b"
)

#: "Ativar modo aula" (2026-08-09): o dono quer o cardapio ANTES de
#: escolher - "ele entra com o sistema de cursos e aulas disponiveis e
#: pergunta qual aula ou curso voce gostaria de comecar". Palavra inteira,
#: sempre, pela licao de "parar" dentro de "preparar".
_PADRAO_MODO_AULA = re.compile(
    r"\bmodo (?:de )?aula\b|\bmodo ensino\b|\bmodo professor\b"
    r"|\bquero estudar\b|\bvamos estudar\b"
)

#: Desistencia na janela de escolha da aula. Apertada de proposito: ela so
#: vale por UM turno depois do cardapio, mas mesmo ali "deixa eu ver" nao
#: pode cancelar nada.
_PADRAO_DESISTIR_AULA = re.compile(
    r"\bcancela\b|\bdeixa pra la\b|\bdeixa para la\b|\bdeixa quieto\b"
    r"|\besquece\b|\bnenhuma\b"
)

#: Teto de tempo da escuta da escolha de aula (2026-08-09). "Um turno" so
#: conta quando a fala chega ao planner - e a transcricao vazia NAO chega
#: (`processar_comando` retorna antes). Medido ao vivo no mesmo dia: o STT
#: esvaziou todas as respostas ao cardapio e, dez minutos depois, o wake
#: word "Fofao! Fofao! Fofao!" foi consumido como escolha de aula. Sem teto
#: de tempo, a escuta dura a primeira fala nao-vazia, quando quer que ela
#: venha - o modo grudento que "um turno" existia para impedir.
_ESCOLHA_AULA_TIMEOUT_S = 120.0

#: Como ele anuncia o nivel na frase de abertura.
_ARTIGO_NIVEL = {
    "basico": "basica",
    "intermediario": "intermediaria",
    "avancado": "avancada",
}

#: "QUE HORAS" NEM SEMPRE PERGUNTA O RELOGIO (medido em 2026-08-05).
#:
#: Era `"que horas" in texto or "horario" in texto` - substring cru, sem
#: fronteira e sem posicao, o mesmo defeito de `\bpar[ae]\b` consertado horas
#: antes neste arquivo. Medido ao vivo: *"que horas o Kamal chega da escola?"*
#: foi respondido com **"Agora sao 10 horas e 2 minutos"** e a pergunta nunca
#: chegou na IA. Junto com ela caiam "que horas voce faz a ronda?" e, por causa
#: do segundo termo, qualquer frase com "horario" - "qual o horario do almoco",
#: "me lembra do horario da escola".
#:
#: O atalho existe por um bom motivo (a hora nao precisa de modelo, e o modelo
#: nao sabe que horas sao), mas ele so vale quando a pergunta E o relogio:
#: "que horas sao/e" ou "que horas?" sozinho no fim. Seguido de qualquer outra
#: coisa - de um sujeito, de um verbo - a pergunta e sobre o MUNDO, e quem
#: responde sobre o mundo e a IA com o contexto na mao.
_PADRAO_HORA = re.compile(
    r"\bque horas?\s*(?:sao|são|eh|é)\b"
    r"|\bque horas\s+e\s*[?!.]*$"
    r"|\bque horas\s*[?!.]*$"
    r"|\bhoras agora\b"
    r"|\bhor[áa]rio atual\b"
)

#: "QUE DIA É HOJE" TAMBÉM É O RELÓGIO (2026-11-22, medido no robô). O dono
#: perguntou o dia: "que que é hoje" foi para a IA, levou 11,4 s até o 1º som
#: e saiu cortado ("Doming"). O atalho só conhecia a HORA. Mesma regra dela:
#: só quando a pergunta É o calendário - "que dia é o aniversário do Kamal"
#: continua indo para a IA (tem sujeito depois).
#: Quantas ações seguidas no começo de uma resposta são cumpridas ("olha à
#: esquerda" + "anda 100 cm"). Limite para um modelo em laço não virar uma
#: fila de movimentos.
ACOES_ENCADEADAS_MAX = 3

_PADRAO_DATA = re.compile(
    r"\bque dia (?:(?:da semana )?(?:é|e|eh) )?hoje\b"
    r"|\bhoje (?:é|e|eh) que dia\b"
    r"|\bqual (?:é |e )?(?:a )?data(?: de hoje)?\s*[?!.]*$"
    r"|\bdata de hoje\b"
    r"|\bdia de hoje\b"
    r"|\bem que dia (?:a gente )?(?:estamos|est[áa])\b"
    r"|\bque dia (?:é|e|eh)\s*[?!.]*$"
    # "Que dia e hoje" como o Whisper escreveu em 26/12: "E dia é hoje, Atom!"
    r"|^\s*(?:e |é |qual |o )?dia (?:é|e|eh) hoje\b"
    r"|^\s*(?:o )?que (?:que )?(?:é|e|eh) hoje\s*[?!.]*$"
)

#: "o que é isso?" / "o que é o objeto na minha mão?" / "que objeto é esse?"
#:
#: A pergunta sobre o mundo ATUAL - o que a camera ve AGORA, e nao o que o
#: diario viu ha meia hora. Foi o fio quente apontado em 2026-08-09: o robo
#: respondia do passado ou a IA chutava sem ver o frame. O atalho existe
#: pela mesma razao do relogio: a visao consulta e um sensor, nao precisa de
#: modelo - e o modelo, sem o quadro, inventa.
#:
#: COBERTURA: "o que e isso/isto/esse/este?", "o que e esse objeto", "o que
#: e o objeto na minha mao/ai?", "que objeto e esse?", "o que esta na
#: frente?", "o que voce esta vendo?", "o que voce esta segurando?", "o que
#: tem na (sua/minha) mao" e variacoes transcritas pelo Whisper em producao
#: em 2026-08-09 ("o que e que voce esta segurando a minha mao?").
#:
#: SEGURANCA CONTRA SEQUESTRO (a licao de "parar" dentro de "preparar"):
#: apos o sujeito, so entram palavras fechadas de LUGAR (`_LOCAL_DA_CENA`) -
#: "aí", "na minha mao", "na frente". Qualquer outra palavra depois ("o que
#: e isso QUE voce disse?", "o que e esse discurso?") e outra pergunta, e a
#: cascata segue para a IA. O `$` no fim garante isso.
_LOCAL_DA_CENA = (
    r"(?:(?:a[ií])"
    r"|(?:em\s+|na\s+)?(?:minha\s+|sua\s+)?(?:m[ãa]o|frente)"
    r"|à\s+frente)"
)
#: Pergunta que pede OLHAR (2026-11-14): a foto da camera vai junto para a
#: IA. Junto com `_PADRAO_VER_AGORA` ("o que e isso?"). Nao mais larga que
#: isto: a foto custa so tokens (a chamada e a mesma), mas cada uma soma
#: ~50 KB de envio ao tempo ate a primeira palavra.
_PADRAO_PERGUNTA_VISUAL = re.compile(
    r"\b(?:v[e\u00ea]s?|vendo|enxerg\w*|olh[ae]\w*|repar\w*|"
    r"cor|cores|colorid\w*|roupa|vestid\w*|camiseta|"
    r"segurando|na\s+(?:minha\s+)?m[a\u00e3]o|descrev\w*|aparenc\w*|"
    r"c[a\u00e2]mera|foto|imagem|quantos\s+dedos|gesto|escrito)\b",
    re.IGNORECASE,
)

#: SO PERGUNTA VAI AO ACERVO (2026-11-15). O "Eu ja sei?" le o registro em
#: voz alta, e isso so faz sentido como RESPOSTA. Em 14/11 "atom tb tem" (um
#: comentario no meio do papo sobre o nome) casou com "Relacao dono e Atom" e
#: o robo leu a ficha inteira. Cada vazamento anterior ganhou uma palavra na
#: lista de vazias do saber.py e o proximo achou outra; o que separa os casos
#: nao e a palavra, e a frase ser pergunta. Interrogativa no comeco (depois de
#: um chamado opcional) ou "?" - o Whisper poe "?" quando ouve entonacao.
_PADRAO_PERGUNTA = re.compile(
    r"^\W*(?:(?:atom|atomo|jarvis|ei|oi|ola)\W+)*"
    r"(?:o\s+que|que|qual|quais|quem|como|quando|onde|aonde|quant[oa]s?|"
    r"por\s*que|pra\s+que|para\s+que|explica\w*|"
    r"me\s+(?:fala|conta|diz|explica)\w*|voce\s+sabe|sabe)\b"
)


def _eh_pergunta(texto: str) -> bool:
    if "?" in texto:
        return True
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFD", texto.lower())
        if unicodedata.category(c) != "Mn"
    )
    return bool(_PADRAO_PERGUNTA.match(sem_acento))


_PADRAO_VER_AGORA = re.compile(
    r"\bo\s+que\s+[ée]\s+"
    r"(?:isso|isto|esse|este|essa|esta|essa\s+coisa|esse\s+objeto|este\s+objeto)\b"
    + r"(?:\s+(?:que\s+est[áa]\s+)?" + _LOCAL_DA_CENA + r")?\s*[?.!]*$"
    r"|\bo\s+que\s+[ée]\s+o\s+objeto\b"
    + r"(?:\s+(?:que\s+est[áa]\s+)?" + _LOCAL_DA_CENA + r")?\s*[?.!]*$"
    r"|\bque\s+[ée]\s+(?:isso|isto|esse|este|essa\s+coisa)\b"
    + r"(?:\s+(?:que\s+est[áa]\s+)?" + _LOCAL_DA_CENA + r")?\s*[?.!]*$"
    r"|\bque\s+(?:objeto|coisa)\s+[ée]\s+(?:esse|este|isso|isto|essa)\b"
    + r"(?:\s+(?:que\s+est[áa]\s+)?" + _LOCAL_DA_CENA + r")?\s*[?.!]*$"
    r"|\bo\s+que\s+(?:ta|tá|esta|está|tem)\s+(?:ai\s+|aí\s+)?(?:na\s+)?(?:minha\s+)?frente\s*[?.!]*$"
    r"|\bo\s+que\s+(?:[ée]\s+que\s+)?(?:voce|você|cê)\s+(?:est[áa]|t[áa])?\s*"
    + r"segur(?:ando|a)\b(?:\s+(?:na|a|em)?\s*(?:minha|sua)?\s*m[ãa]o?)?\s*[?.!]*$"
    r"|\bo\s+que\s+(?:tem|est[áa]|t[áa])\s+(?:ai\s+|aí\s+)?(?:na\s+|em\s+)?(?:minha\s+|sua\s+)?m[ãa]o?[?.!]*$"
    r"|\bo\s+que\s+(?:voce|você|cê)\s+(?:esta|está|ta|tá)\s+vendo\s*[?.!]*$"
    r"|(?:voce|você|cê)\s+(?:esta|está|ta|tá)\s+vendo\s+o\s+que\s*[?.!]*$"
)

#: Nome em portugues para as classes do YOLO (COCO) que fazem sentido numa
#: casa. Fora daqui, o nome do modelo vem como ele da. Pequeno de proposito:
#: traducao de catalogo e trabalho do sistema, nao do modelo - o robo fala a
#: classe que E, em portugues, para quem pergunta.
_NOME_PT_DAS_CLASSES = {
    "dog": "cachorro",
    "cat": "gato",
    "bird": "passaro",
    "cell phone": "celular",
    "chair": "cadeira",
    "couch": "sofa",
    "tv": "televisao",
    "book": "livro",
    "remote": "controle remoto",
    "bottle": "garrafa",
    "cup": "copo",
    "keyboard": "teclado",
    "laptop": "notebook",
    "table": "mesa",
    "potted plant": "vaso de planta",
    "backpack": "mochila",
    "clock": "relogio",
    "refrigerator": "geladeira",
}


_PROMESSAS_SEM_EXECUTOR = (
    "vou te avisar", "vou avisar", "vou te lembrar", "vou lembrar de",
    "prometo que", "vou guardar isso", "vou anotar", "depois eu te conto",
    "mais tarde eu", "amanha eu te",
)


def _promete_sem_executor(texto: str) -> bool:
    baixo = texto.lower()
    return any(p in baixo for p in _PROMESSAS_SEM_EXECUTOR)


class _SemCaminho(RuntimeError):
    """A acao existe no catalogo, mas nao ha fio ligado ate o hardware.

    Separada de uma falha de execucao de proposito: "nao consegui agora"
    (a serial caiu, o servo nao respondeu) e passageiro, e "ainda nao consigo"
    (o Mission Core subiu sem o callback) e configuracao. Dizer a mesma coisa
    nos dois casos manda procurar o problema no lugar errado.
    """


class _NaoGuardou(RuntimeError):
    """Prometeu-se um recado e ele nao foi guardado.

    Existe separada porque a resposta ao usuario tem que ser DIFERENTE: nas
    outras falhas o robo pode devolver a frase que o modelo escreveu, e aqui
    nao pode - a frase diz "combinado, eu aviso", e e justamente a promessa
    vazia que este caminho inteiro existe para nao repetir.
    """


class MissionPlanner:
    def __init__(
        self,
        ai_manager: AiManager,
        enviar_comando_hardware: CallbackComandoHardware | None = None,
        memory_client: MemoryClient | None = None,
        diario=None,
        familia: list[dict] | None = None,
        mover_cabeca: CallbackCabeca | None = None,
        deixar_recado: CallbackRecado | None = None,
        guardar_conhecimento: CallbackConhecimento | None = None,
        comandar_navegacao=None,
        consultar_internet=None,
        consultar_visao: CallbackVisao | None = None,
        professor=None,
        autoconhecimento=None,
        ementas=None,
        estado_corpo: CallbackEstadoCorpo | None = None,
        cadastrar_voz=None,
        controlar_midia=None,
        mostrar_expressao=None,
        pedir_ao_sistema=None,
        iniciar_karaoke=None,
    ) -> None:
        #: Musica e desenho (2026-11-17): um `ControleMidia` (orion/mission/
        #: midia.py). `executar(acao, argumento)` faz e devolve o que ele FALA;
        #: `parar()` e o que o "para" de emergencia usa tambem.
        self._controlar_midia = controlar_midia
        #: A cara pedida (2026-11-17): `mostrar_expressao(expressao)` publica
        #: `display.expressao` - o rosto mostra por alguns segundos.
        self._mostrar_expressao = mostrar_expressao
        #: Autocura (2026-11-17): `pedir_ao_sistema(acao)` devolve o que ele
        #: FALA - ver orion/mission/sistema.py (ControleSistema.executar).
        self._pedir_ao_sistema = pedir_ao_sistema
        #: O corpo agora (LiDAR, bussola, ultimo movimento conferido) - entra
        #: no prompt junto do catalogo de acoes. Sem isto o modelo decidia
        #: "anda para frente" sem saber se havia uma parede a 20 cm.
        self._estado_corpo = estado_corpo
        self._iniciar_karaoke = iniciar_karaoke
        self._cadastrar_voz = cadastrar_voz
        #: Responde "o que voce ensina?" a partir do mapa das ementas.
        self._ementas = ementas
        # A escuta da escolha de aula dura UM turno (modo aula,
        # 2026-08-09). Modo grudento que reinterpreta conversa fora
        # dele e o sequestro que este projeto persegue.
        self._aguardando_escolha_aula = False
        #: ...e tem teto de tempo (`_ESCOLHA_AULA_TIMEOUT_S`): turno vazio
        #: nao chega aqui, entao "um turno" sozinho nao expira nunca.
        self._escolha_aula_expira_em = 0.0
        #: O que ele sabe sobre o proprio corpo (2026-08-07). None = ele nao
        #: responde sobre si e a pergunta vai para a IA - que vai inventar.
        self._autoconhecimento = autoconhecimento
        #: Quem da aula a partir do banco local (2026-08-07). None = o robo
        #: nao da aula e o pedido segue para a conversa normal. Mesmo
        #: contrato dos outros callbacks: sem caminho, ele nao finge.
        self._professor = professor
        self._ai_manager = ai_manager
        self._enviar_comando_hardware = enviar_comando_hardware
        #: Quem move os servos da cabeca. Callback e nao `comm.send` direto de
        #: proposito: mover a cabeca aqui nao e so mandar SET_PAN_TILT - a
        #: visao mantem uma ESTIMATIVA da posicao dos servos e calcula a
        #: correcao seguinte a partir dela. Quem mexe na cabeca por fora tem
        #: que avisa-la, senao a proxima correcao sai de uma base que nao
        #: existe e a cabeca da um pulo ("o pan/tilt fica maluco depois de
        #: horas funcionando bem"). Quem monta o Mission Core e que sabe fazer
        #: as duas coisas; aqui so se pede.
        self._mover_cabeca = mover_cabeca
        #: Quem guarda os recados. Ver `orion/mission/recados.py` - e o modulo
        #: que existe porque o robo prometeu avisar a Mara e nao avisou.
        self._deixar_recado = deixar_recado
        #: Consulta a internet (2026-08-07). None = o robo nao busca nada e
        #: a acao responde que nao consegue - mesmo contrato dos outros
        #: callbacks: sem caminho, ele DIZ que nao consegue.
        self._consultar_internet = consultar_internet
        #: Quem escreve no vault de longo prazo. Ate 2026-08-04 o vault tinha
        #: ZERO notas: `nota_escrever` funcionava ponta a ponta e nenhum
        #: codigo do robo o chamava. Este e o fio que faltava.
        self._guardar_conhecimento = guardar_conhecimento
        #: Pede a navegacao do Pi (FOLLOW do "me siga", 08/11; SCAN_FRONT do
        #: "varre a frente", 10/11) - recebe o dict de `navigation.comando`.
        self._comandar_navegacao = comandar_navegacao
        #: Quem diz o que a camera ve AGORA (2026-08-09). None = o robo nao
        #: responde "o que e isso?" por aqui e a pergunta vai para a IA -
        #: que nao ve o frame e inventa. Mesmo contrato dos outros callbacks:
        #: sem caminho, ele nao finge.
        self._consultar_visao = consultar_visao
        #: POR QUE a visao esta cega, ou None (auditoria 12/11) - ver
        #: `registrar_consultar_visao`.
        self._motivo_cego: Callable[[], str | None] | None = None
        #: A foto da camera em JPEG, ou None (2026-11-14) - ver
        #: `registrar_foto_camera`. None = a IA conversa sem ver.
        self._foto_camera: Callable[[], bytes | None] | None = None
        self._memory_client = memory_client
        self._extrator: ExtratorFatos | None = None
        # Diario das observacoes (camada 2). Sem ele o grounding recebe
        # lista vazia e o robo responde "nao tenho registro de hoje" - que
        # e correto, so que ele nunca teria registro de nada.
        self._diario = diario
        #: o "hoje" de quem pergunta "e ontem?" - trocavel nos testes
        self._hoje: Callable[[], date] = date.today
        #: o relogio do AGORA no prompt (noção de tempo, 19/11) - trocavel nos testes
        self._agora_local: Callable[[], datetime] = datetime.now
        self._ligado_em = datetime.now()
        #: Quem sao as pessoas da casa e o que elas sao PARA ELE - vem da secao
        #: `familia` do orion.yaml (Joao Paulo e o criador, Kamal e como um
        #: irmao de 3 anos, Marah e como uma mae cuidadora).
        #:
        #: Ligado aqui em 2026-07-29 a pedido do dono ("poe contexto familiar
        #: para entender tudo"). A secao ja chegava a IA que DECIDE (no Pi) e
        #: NAO chegava a IA que CONVERSA - o robo decidia sabendo de quem se
        #: tratava e conversava sem saber, com a mesma pessoa, no mesmo minuto.
        self._familia = familia

    async def processar(self, texto_usuario: str, pessoa_id: int | None = None) -> str:
        resposta, contexto = await self._resposta_sem_ia(texto_usuario, pessoa_id)
        foi_a_ia = resposta is None
        if resposta is None:
            await self._contar_consulta_ia()
            bruta = await self._ai_manager.responder(
                texto_usuario, contexto, imagem_jpeg=self._foto_se_visual(texto_usuario)
            )
            # Mesmo degrau do caminho por frases: se a IA nao respondeu, ele
            # tenta obedecer sozinho antes de dizer que nao consegue pensar.
            if bruta == SEM_IA and (local := await self._sem_ia(texto_usuario)):
                resposta = local
                foi_a_ia = False  # a IA nao respondeu: o extrator tambem falharia
            else:
                mandou_mover = _extrair_acao(bruta)[0] is not None
                resposta = await self._cumprir_acao_pedida(bruta, texto_usuario)
                if not mandou_mover:
                    resposta = self._conferir_a_fala(resposta)

        await self._registrar_interacao(pessoa_id, texto_usuario, resposta, extrair=foi_a_ia)
        return resposta

    async def responder_em_frases(self, texto_usuario: str, pessoa_id: int | None = None):
        """Mesma decisao de `responder`, entregue FRASE A FRASE (T5, 2026-07-30).

        Existe para a fala poder comecar antes de a resposta terminar de ser
        gerada. Medido pareado, com o prompt real: 3,33 s -> 1,84 s ate o
        primeiro som (-45%).

        Os caminhos CURTOS (parar, pergunta de hora, resposta tirada do
        diario) nao passam pela IA: sao texto pronto, e saem numa frase so.
        Nao ha o que transmitir em pedacos, e picotar uma frase de seis
        palavras deixaria a fala pior, nao melhor.

        So o caminho da IA usa o streaming - e e justamente o unico que demora.
        """
        self._acao_sem_corpo = False
        self._acao_navegacao_feita = False
        resposta, contexto = await self._resposta_sem_ia(texto_usuario, pessoa_id)

        if resposta is not None:
            yield resposta
            await self._registrar_interacao(pessoa_id, texto_usuario, resposta, extrair=False)
            return

        # O registro da interacao precisa do texto INTEIRO, e ele so existe
        # depois da ultima frase - por isso as partes sao acumuladas aqui em
        # vez de gravadas uma a uma. Gravar por frase encheria o historico de
        # fragmentos e quebraria o "conversas_recentes" que volta no contexto.
        partes = []
        primeira = True
        #: a resposta que MANDA um movimento nao e conferida: a medida dele
        #: ainda nao existe, e a "ultima" seria de outro movimento
        conferir_fala = True
        corrigiu = False
        await self._contar_consulta_ia()
        async for frase in self._ai_manager.responder_em_frases(
            texto_usuario, contexto, imagem_jpeg=self._foto_se_visual(texto_usuario)
        ):
            if primeira:
                # A ACAO SO PODE ESTAR AQUI. O marcador e a primeira coisa que
                # o modelo escreve (ver acoes_faladas), entao ele vem colado na
                # primeira frase - e e por isso que o servo comeca a se mexer
                # junto com o primeiro som, e nao depois da fala inteira.
                primeira = False
                # A IA NAO RESPONDEU (cota, chave, rede). Antes de repetir
                # "nao consigo pensar", tenta obedecer sozinho: o catalogo
                # inteiro estava trancado atras do modelo, e foi assim que a
                # cota esgotada deixou o robo sem fazer NADA em 07/08.
                if frase == SEM_IA:
                    local = await self._sem_ia(texto_usuario)
                    if local is not None:
                        yield local
                        await self._registrar_interacao(
                            pessoa_id, texto_usuario, local, extrair=False
                        )
                        return
                # `pode_calar`: aqui sobrar nada e aceitavel, porque as frases
                # seguintes ainda vem. Era exatamente nesta primeira frase que
                # a narracao nao pedida saia no alto-falante.
                conferir_fala = _extrair_acao(frase)[0] is None
                frase = await self._cumprir_acao_pedida(
                    frase, texto_usuario, pode_calar=True
                )
                if not frase:
                    # A resposta era so o marcador. Nao ha o que falar ainda -
                    # e um yield vazio faria o sintetizador carregar o Piper
                    # para produzir silencio.
                    continue
                if self._acao_sem_corpo or self._acao_navegacao_feita:
                    # O corpo nao esta na rede: as frases seguintes da IA ainda diziam
                    # "estou te seguindo" (log de 13/12, 00:26). Fala so o aviso e para.
                    yield frase
                    await self._registrar_interacao(pessoa_id, texto_usuario, frase, extrair=False)
                    return
                if _NAO_ENTENDI.match(frase):
                    if getattr(self, "_ultima_nao_entendi", False):
                        # "Nao entendi" seguido: nao repete (2026-12-13).
                        self._ultima_nao_entendi = False
                        return
                    self._ultima_nao_entendi = True
                else:
                    self._ultima_nao_entendi = False
            else:
                # MARCADOR FORA DA PRIMEIRA FRASE (2026-11-08): so a primeira
                # executa acao, mas o modelo as vezes escreve `#acao:` depois -
                # e ele ia para o alto-falante e para o banco (2 vezes no chat
                # de 01-08/11). Aqui so sai do texto; nao executa nada.
                frase = _sem_marcador(frase)
                if not frase:
                    continue
            if conferir_fala and (corrigida := self._conferir_a_fala(frase)) != frase:
                if corrigiu:
                    # a medida ja foi dita: repetir a afirmacao errada depois
                    # dela seria o robo se contradizendo na mesma resposta
                    continue
                frase, corrigiu = corrigida, True
            partes.append(frase)
            yield frase
        if partes:
            await self._registrar_interacao(pessoa_id, texto_usuario, " ".join(partes))

    async def _mapear_se_pediu(self, texto_usuario: str) -> str | None:
        """Pedido claro de mapear a casa: executa a acao e devolve a fala dela.

        DECISAO DO DONO (13/12/2026): mapear nao depende do modelo. None = nao e
        pedido de mapear, segue o caminho normal.
        """
        casamento = _casar_comando_local(texto_usuario)
        if casamento is None or casamento.acao.nome != "mapear_casa":
            return None
        return await self._cumprir_acao_pedida(f"{MARCADOR}mapear_casa")

    async def _cumprir_ordem_clara(self, texto_usuario: str) -> str | None:
        """"Anda 20 cm para frente" nao espera a IA (dono, 26/12/2026).

        Segue pelo mesmo `_cumprir_acao_pedida` da IA: trava, teto e aviso de
        falha sao os de sempre. None = nao e so uma ordem, segue a cascata.
        """
        ordem = _casar_ordem_clara(texto_usuario)
        if ordem is None:
            return None
        marcador = f"{MARCADOR}{ordem.acao.nome} {ordem.argumento}".rstrip()
        return await self._cumprir_acao_pedida(marcador, texto_usuario)

    async def _resposta_sem_ia(
        self, texto_usuario: str, pessoa_id: int | None
    ) -> tuple[str | None, dict | None]:
        """A cascata de respostas prontas, ANTES da IA: (resposta, contexto).

        `resposta` None = nenhum degrau respondeu e a frase vai para a IA, com
        o `contexto` ja montado. Era escrita duas vezes, igual, em `processar`
        e em `responder_em_frases` (unificada em 2026-11-10).

        PARAR VEM ANTES DO CONTEXTO (2026-11-10, auditoria C5-02). O
        `_consultar_contexto` faz ate 3 idas a memoria do Pi, de 2 s cada
        quando o link nao responde (a SSD solta depois de uma queda): o
        "Jarvis, para" levou 6,03 s medidos para sair. Parar nao precisa de
        memoria nenhuma - entao o STOP sai primeiro, e o contexto (None) nem
        e montado.
        """
        if self._pediu_para_parar(texto_usuario):
            # "para" tambem encerra a aula. Sem isto, o robo pararia as rodas
            # e continuaria dando aula - obedecendo pela metade, que e pior
            # que nao obedecer, porque parece que ele ignorou. As rodas
            # primeiro: a aula pode esperar alguns milissegundos, o corpo nao.
            resposta = await self._executar_comando("STOP", RESPOSTA_PARAR)
            # e CALA (2026-11-22): ele parava as rodas e seguia falando a
            # resposta inteira - `interromper_fala` existia e ninguém chamava.
            if (calar := getattr(self, "_calar", None)) is not None:
                try:
                    calar()
                except Exception:
                    logger.warning("falha ao calar a fala no 'para'", exc_info=True)
            if self._professor is not None:
                await self._professor.parar()
            # e a musica/o desenho, pelo mesmo motivo da aula (2026-11-17):
            # "pare a musica" cai aqui, e parar so as rodas seria obedecer
            # pela metade.
            if (parar_midia := getattr(self._controlar_midia, "parar", None)) is not None:
                try:
                    await parar_midia()
                except Exception:
                    logger.warning("falha ao parar a midia no 'para'", exc_info=True)
            if self._so_ordem_de_parar(texto_usuario):
                return resposta, None
            # Parou (AGIR) - e a frase tinha mais que a ordem: segue para a
            # conversa (FALAR), em vez de virar so "Parado." (C5-04).
            logger.info("parei e sigo a conversa: %r", texto_usuario)

        # MAPEAR A CASA NAO DEPENDE DO MODELO (decisao do dono, 13/12/2026): o modelo
        # respondia "Iniciando o mapeamento" sem o marcador, e nada era executado.
        if (resposta_mapa := await self._mapear_se_pediu(texto_usuario)) is not None:
            return resposta_mapa, None

        if (resposta_ordem := await self._cumprir_ordem_clara(texto_usuario)) is not None:
            return resposta_ordem, None

        # O CONTEXTO SO QUANDO FOR USADO (auditoria C5-05, 12/11). Ele faz ate
        # 4 idas a memoria do Pi e era montado ANTES da cascata - para depois
        # a hora, a aula ou o "quem sou eu" responderem sem olhar para ele.
        # Dos degraus, so o diario ("viu o Kamal?") o usa; a IA tambem.
        contexto: dict | None = None
        if (encerrada := await self._encerrar_aula(texto_usuario)) is not None:
            resposta = encerrada
        elif (aula_pausada := self._pausar_ou_retomar(texto_usuario)) is not None:
            resposta = aula_pausada
        elif (escolha := await self._escolher_aula_pendente(texto_usuario)) is not None:
            resposta = escolha
        elif (modo_aula := self._ativar_modo_aula(texto_usuario)) is not None:
            resposta = modo_aula
        elif (aula := await self._tentar_dar_aula(texto_usuario)) is not None:
            resposta = aula
        elif (programa := self._responder_ementa(texto_usuario)) is not None:
            resposta = programa
        elif (sobre_mim := self._responder_sobre_mim(texto_usuario)) is not None:
            resposta = sobre_mim
        elif self._eh_pergunta_de_hora(texto_usuario) or self._eh_pergunta_de_data(texto_usuario):
            resposta = self._responder_relogio(texto_usuario)
        else:
            resposta = None
        if resposta is not None:
            return resposta, None

        contexto = await self._consultar_contexto(pessoa_id, texto_usuario)
        if (resposta_diario := await self._responder_sobre_quem_viu(
            texto_usuario, contexto
        )) is not None:
            resposta = resposta_diario
        elif (visao_agora := await self._responder_sobre_o_que_ve(
            texto_usuario
        )) is not None:
            resposta = visao_agora
        return resposta, contexto

    async def _consulta_corpo(self) -> str | None:
        if self._estado_corpo is None:
            return None
        try:
            return await self._estado_corpo()
        except Exception:
            logger.exception("falha ao ler o estado do corpo")
            return None

    async def _consulta_memoria(self, pessoa_id: int | None, texto_usuario: str) -> dict:
        # `sobre=texto_usuario` fecha a ultima ponta da memoria de longo prazo
        # (2026-08-02): sem ele o banco escolhia os fatos por DATA, sem saber
        # do que a pessoa estava falando.
        if self._memory_client is None:
            return {}
        try:
            return await self._memory_client.context(pessoa_id, sobre=texto_usuario) or {}
        except Exception:
            logger.exception("Falha ao consultar contexto da memoria")
            return {}

    async def _consulta_diario(self, texto_usuario: str) -> list | object | None:
        if self._diario is None:
            return None
        try:
            return await self._diario.observacoes_de_hoje(
                sem_o_pedido=texto_usuario, levantar_se_falhar=True
            )
        except TypeError:
            # diario sem o parametro novo (testes antigos, versao velha)
            return await self._diario.observacoes_de_hoje(sem_o_pedido=texto_usuario)
        except Exception:
            logger.exception("Falha ao ler o diario de observacoes")
            # NAO e lista vazia (19/11): vazia diria "nada aconteceu hoje"
            return DIARIO_ILEGIVEL

    async def _consulta_lembranca(self, texto_usuario: str) -> str | None:
        """O bloco de OUTRO dia, quando a frase fala de um (consciencia nivel 2).

        Sem dia na frase nao vai ao Pi: e a maioria das falas, e a conversa
        nao pode pagar uma ida a mais pelo link por nada.
        """
        lembrar = getattr(self._diario, "lembrar_dia", None)
        if lembrar is None:
            return None
        hoje = self._hoje()
        if (dia := dia_lembrado(texto_usuario, hoje)) is None:
            # sem dia, talvez um ASSUNTO: "voce lembra quando falamos do Optimus?"
            return await self._consulta_assunto(texto_usuario)
        try:
            return bloco_lembranca(await lembrar(dia), hoje)
        except Exception:
            logger.exception("falha ao montar a lembranca de %s", dia)
            return bloco_lembranca({"dia": dia, "ok": False}, hoje)

    async def _consulta_assunto(self, texto_usuario: str) -> str | None:
        lembrar = getattr(self._diario, "lembrar_assunto", None)
        if lembrar is None or (palavras := assunto_lembrado(texto_usuario)) is None:
            return None
        try:
            return bloco_assunto(await lembrar(palavras))
        except Exception:
            logger.exception("falha ao montar a lembranca de %s", palavras)
            return bloco_assunto({"palavras": palavras, "ok": False})

    async def _consulta_notas(self, texto_usuario: str) -> list | None:
        # Vault de conhecimento (EDR-0021) - opcional, tolera SSD ausente.
        if self._memory_client is None:
            return None
        try:
            return await self._memory_client.nota_buscar(texto_usuario)
        except Exception:
            logger.debug("Falha ao buscar notas do vault (SSD ausente?)", exc_info=True)
            return None

    async def _consulta_acervo(self, texto_usuario: str) -> list:
        """As fichas do "Eu ja sei?", como CONTEXTO da IA (2026-11-15).

        Ate aqui o portao respondia NA FRENTE da IA lendo titulo + corpo da
        ficha em voz alta, e cada vazamento ganhava um remendo. No dia do
        ultimo, "faz um autodiagnostico: quais sentidos estao funcionando?"
        leu a ficha "Ciclo de projeto do dono". Agora a IA recebe a ficha e
        decide se ela responde; com a IA fora, `_sem_ia` ainda le a ficha.
        """
        if not _eh_pergunta(texto_usuario) or self._memory_client is None:
            return []
        try:
            return await self._memory_client.saber_buscar(texto_usuario, limite=2) or []
        except Exception:
            logger.debug("falha ao consultar o acervo para o contexto", exc_info=True)
            return []

    async def _consultar_contexto(self, pessoa_id: int | None, texto_usuario: str) -> dict | None:
        contexto: dict = {}

        # O CATALOGO DE ACOES entra sempre, como a familia: nao depende de
        # rede, de banco nem de diario. Um robo que so as vezes sabe mexer a
        # cabeca e pior que um que nunca soube - ninguem descobre a regra.
        #
        # Gerado do codigo a cada consulta e nao guardado: e uma juncao de
        # strings, custa nada, e cache aqui so criaria uma segunda versao do
        # catalogo com prazo de validade proprio.
        contexto["acoes"] = _bloco_acoes()
        # O CORPO AGORA vai colado ao catalogo, e nao num bloco proprio: e
        # onde o modelo decide se vai agir, e o mapa e o que faz essa decisao
        # ter fundamento. Falhar aqui so tira a informacao - nunca a conversa.
        # AS CINCO CONSULTAS VAO JUNTAS (2026-11-15). Ate aqui corpo, memoria,
        # diario, notas e acervo eram perguntados UM DE CADA VEZ - quatro deles
        # atravessam o link ate o Pi, cada um com ate 2 s de espera, e o tempo
        # de cada um se SOMAVA antes de a IA comecar a pensar. Elas nao
        # dependem umas das outras, entao agora a espera e a da mais lenta.
        # Cada uma continua falhando sozinha: falhar so tira a informacao,
        # nunca a conversa.
        corpo, memoria, observacoes, notas, achados, lembranca = await asyncio.gather(
            self._consulta_corpo(),
            self._consulta_memoria(pessoa_id, texto_usuario),
            self._consulta_diario(texto_usuario),
            self._consulta_notas(texto_usuario),
            self._consulta_acervo(texto_usuario),
            self._consulta_lembranca(texto_usuario),
        )
        if lembranca:
            contexto["lembranca"] = lembranca

        # O CORPO AGORA vai colado ao catalogo, e nao num bloco proprio: e
        # onde o modelo decide se vai agir, e o mapa e o que faz essa decisao
        # ter fundamento.
        if corpo:
            contexto["acoes"] += "\n\n" + corpo

        # A familia entra SEMPRE, e primeiro: nao depende de rede, de banco nem
        # de diario, e e o que faz ele falar com uma pessoa em vez de com um
        # usuario. Vem da config, entao nao ha por que arriscar perde-la numa
        # falha de qualquer uma das consultas.
        if self._familia:
            contexto["familia"] = self._familia

        contexto.update(memoria)

        # ONDE ESTOU (19/11): o comodo pelo que a camera ve - ou "nao sei".
        if (lugares := getattr(self, "_lugares", None)) is not None:
            try:
                contexto["espaco"] = lugares.bloco()
            except Exception:
                logger.debug("falha ao ler o lugar", exc_info=True)

        # O AGORA (19/11): data por extenso com ano, hora, periodo do dia, ha
        # quanto tempo esta ligado e ha quanto foi a ultima conversa. Calculado
        # aqui, nunca falha: e relogio, nao rede.
        try:
            contexto["tempo"] = self._bloco_tempo(contexto)
        except Exception:
            logger.debug("falha ao montar o AGORA", exc_info=True)

        # As observacoes entram SEMPRE que houver diario, mesmo vazias: a
        # lista vazia e o que o grounding transforma em "nao tenho NENHUM
        # registro hoje", e e justamente isso que impede a IA de inventar
        # uma visita. Omitir o campo faria o silencio voltar.
        if observacoes is DIARIO_ILEGIVEL:
            contexto["diario_ilegivel"] = True
        elif observacoes is not None:
            contexto["observacoes"] = observacoes

        if notas is not None:
            contexto["notas_relevantes"] = notas

        # O ACERVO VIRA CONTEXTO, NAO RESPOSTA (2026-11-15) - ver
        # `_consulta_acervo`.
        fichas = [
            (str(a.get("titulo") or "").strip(), str(a.get("corpo") or "").strip()[:500])
            for a in achados or []
        ]
        if fichas := [f for f in fichas if f[0]]:
            contexto["acervo"] = fichas

        if (ler_retrato := getattr(self, "_ler_retrato", None)) is not None:
            try:
                if retrato := ler_retrato():
                    contexto["retrato"] = retrato
            except Exception:
                logger.debug("falha ao ler o retrato do corpo", exc_info=True)

        if (ler_humor := getattr(self, "_ler_humor", None)) is not None:
            try:
                if linha := ler_humor().linha_para_prompt():
                    contexto["humor"] = linha
            except Exception:
                logger.debug("falha ao ler o humor", exc_info=True)

        # O QUE ELE MEDIU DE SI (2026-11-19, consciencia nivel 1): o inventario
        # do Pi, com a idade. Sem medicao vem o "nao sei" - nunca levanta.
        if (ler_autopercepcao := getattr(self, "_ler_autopercepcao", None)) is not None:
            try:
                if bloco := ler_autopercepcao():
                    contexto["autopercepcao"] = bloco
            except Exception:
                logger.debug("falha ao ler a autopercepcao", exc_info=True)

        # O AUTODIAGNOSTICO VAI JUNTO (2026-11-15): com a camera cega por
        # 13 h a IA conversava, andava e seguia sem saber. Nunca levanta.
        painel = getattr(self, "_sentidos", None)
        if painel is not None:
            try:
                if bloco := painel.bloco():
                    contexto["sentidos"] = bloco
            except Exception:
                logger.debug("falha ao ler o painel dos sentidos", exc_info=True)

        # A VISAO ATUAL entra quando a cena e fresca (<3 s): o AGORA na
        # frente da camera, diferente do diario (o dia inteiro). Sem este
        # bloco, uma pergunta sobre o instante que nao casar com o padrao
        # deterministico cai na IA e ela responde do diario ou inventa - o
        # impasse medido em producao em 2026-08-09, quando o Whisper
        # transcreveu "o que e que voce esta segurando a minha mao?" fora do
        # padrao e a IA respondeu "e o celular ou o controle?". O snapshot
        # no prompt faz a resposta sair dos fatos da camera.
        #
        # `ver_agora()` devolve None para cena velha: abertura sem
        # afirmacao - sem o bloco, a IA nao fala do passado como se fosse
        # agora. Quando a camera VE algo (mesmo "nada"), a frase descreve a
        # cena traduzida, com o mesmo texto que o caminho deterministico.
        if self._consultar_visao is not None:
            try:
                cena = self._consultar_visao()
                if cena is not None:
                    contexto["visao_agora"] = self._descrever_cena(cena)
                else:
                    # Cego e diferente de "cena velha" (auditoria 12/11): a IA
                    # precisa saber que NAO ha camera, senao responde do diario.
                    motivo = self._perguntar_motivo_cego()
                    if motivo:
                        contexto["visao_agora"] = f"Não consigo enxergar agora: {motivo}."
            except Exception:
                logger.debug("Falha ao consultar a visao atual para o contexto", exc_info=True)

        return contexto or None

    async def _encerrar_aula(self, texto: str) -> str | None:
        """"Chega de aula por hoje" encerra a aula. None = nao era isso (D10)."""
        if self._professor is None:
            return None
        minusculo = texto.lower()
        if not (_PADRAO_AULA.search(minusculo) and _PADRAO_ENCERRAR_AULA.search(minusculo)):
            return None
        if _PERGUNTA.search(minusculo):
            return None
        if self._professor.dando_aula:
            await self._professor.parar()
            return "Tá bom, encerrei a aula por hoje."
        return "Tudo bem, sem aula por hoje."

    def _pausar_ou_retomar(self, texto: str) -> str | None:
        """Segura e solta a aula. None = a frase nao era sobre isso.

        SO responde quando ha aula em andamento: sem essa guarda, "espera ai"
        no meio de uma conversa qualquer viraria uma resposta sobre aula que
        ninguem esta tendo.

        Existe porque o robo NAO ESCUTA enquanto fala (ver `sintese.py`), e
        numa aula de doze minutos ele ficaria surdo o tempo todo. A janela em
        que ele ouve e a pausa entre os passos - e por isso ela subiu para
        1,5 s no professor.
        """
        if self._professor is None or not self._professor.dando_aula:
            return None
        if _PADRAO_RETOMAR.search(texto.lower()):
            return "Continuando a aula." if self._professor.retomar() else None
        if _PADRAO_PAUSAR.search(texto.lower()):
            if self._professor.pausar():
                return "Pausei a aula. Fala continua quando quiser seguir."
            return None
        return None

    def _responder_ementa(self, texto: str) -> str | None:
        """"O que voce ensina?" - respondido do mapa, sem modelo.

        Diz o que ele sabe E o que ainda nao sabe, com numero. Um robo que
        listasse as 312 entradas do programa como se soubesse todas estaria
        mentindo; a lista honesta e mais util, porque diz o que dá para pedir
        hoje.
        """
        if self._ementas is None:
            return None
        try:
            return self._ementas(texto)
        except Exception:
            logger.exception("falha ao consultar as ementas")
            return None

    def _responder_sobre_mim(self, texto: str) -> str | None:
        """O que ele sabe do proprio corpo - antes da IA, e nao depois.

        Diferente do comando local, este caminho NAO e um substituto para
        quando falta cota: e a resposta certa mesmo com a IA no ar. O modelo
        nao conhece este hardware e, perguntado sobre o proprio corpo, ele
        inventa - ja chegou a este projeto um catalogo que dava ao robo uma
        acao de "pegar" e "trazer", e o robo NAO TEM BRACOS.
        """
        if self._autoconhecimento is None:
            return None
        try:
            return self._autoconhecimento.responder(texto)
        except Exception:
            # Banco ausente ou corrompido nao pode emudecer a conversa: ele
            # so perde essa resposta e segue para a IA.
            logger.exception("falha ao consultar o autoconhecimento")
            return None

    async def _responder_do_saber(self, texto: str) -> str | None:
        """O "Eu ja sei?" - a memoria cognitiva, antes da IA e nao depois.

        O autoconhecimento cobre o CORPO; este degrau cobre o que ele APRENDEU
        e guardou: conhecimentos, experiencias, procedimentos, dispositivos e
        relacoes (a fundacao da Camada 1, 2026-08-09). Quando a fala COBRE um
        registro no `saber_fts`, a resposta sai daqui, do proprio acervo - a
        IA (a consultora externa) nao e chamada.

        None = ele nao sabe (ou a memoria esta ausente/fora) e a fala segue
        para a IA. Mesmo contrato dos outros degraus locais: sem caminho, ele
        nao finge - e a resposta que sai daqui so contem o que foi guardado.
        """
        if self._memory_client is None or not _eh_pergunta(texto):
            return None
        try:
            achados = await self._memory_client.saber_buscar(texto)
        except Exception:
            # Memoria fora nao pode emudecer a conversa: ele perde essa
            # resposta e segue para a IA, como em todos os degraus locais.
            logger.exception("falha ao consultar o conhecimento proprio")
            return None
        if not achados:
            return None
        topo = achados[0]
        titulo = str(topo.get("titulo") or "").strip()
        corpo = str(topo.get("corpo") or "").strip()
        if not titulo:
            return None
        # A resposta e o proprio conhecimento, montado do registro. Nada
        # inventado: ele diz o que sabe, e so o que sabe.
        return f"{titulo}. {corpo}".strip() if corpo else titulo

    async def _contar_consulta_ia(self) -> None:
        """Conta mais uma consulta a IA - a medida de dependencia externa.

        Roda quando a cascata DE FATO caiu no modelo (a consultora externa).
        O contador vive no Pi (`configuracao_memoria`); o planner apenas
        dispara o incremento como tarefa em segundo plano, para o numero
        subir sem esperar rede - atrasar a fala por estatistica nao vale,
        e perder um incremento por corrida seria aceitavel do mesmo jeito.
        """
        if self._memory_client is None:
            return

        async def _contar() -> None:
            try:
                await self._memory_client.registrar_consulta_ia()
            except Exception:
                logger.warning("falha ao contar a consulta a IA", exc_info=True)

        # `disparar` e nao `asyncio.create_task` solto (auditoria C5-11): sem
        # referencia guardada o Python pode recolher a tarefa no meio.
        disparar(_contar(), "contar_consulta_ia")

    async def _obedecer_sem_ia(self, texto: str) -> str | None:
        """Executa a acao pedida quando a IA NAO RESPONDEU. None = nao deu.

        Roda so depois de o modelo falhar (cota esgotada, sem chave, rede
        fora). Com a IA no ar, nada disto e consultado - o degrau e ABAIXO
        dela, nao acima, e e isso que o separa do classificador de intencao
        que este projeto recusou.

        O casador escreve O MESMO MARCADOR que o modelo escreveria, e a
        execucao segue pelo caminho de sempre: um caminho so ate o hardware,
        ja testado, em vez de uma segunda maneira de acionar as mesmas acoes
        que precisaria ser mantida em paralelo.
        """
        casamento = _casar_comando_local(texto)
        if casamento is None:
            return None
        marcador = f"{MARCADOR}{casamento.acao.nome}"
        if casamento.argumento:
            marcador += f" {casamento.argumento}"
        return await self._cumprir_acao_pedida(marcador)

    def _ativar_modo_aula(self, texto: str) -> str | None:
        """'Ativar modo aula': ele mostra o cardapio e PERGUNTA por onde comecar.

        Pedido do dono (2026-08-09): entrar no sistema de cursos com o
        contexto do que ha de pronto, e a pergunta "qual aula ou curso voce
        gostaria de comecar" - em vez de exigir que quem pergunta saiba o
        nome da aula de cor. A resposta seguinte e tratada como ESCOLHA
        (`_escolher_aula_pendente`): vale dizer so "banco de dados".
        """
        if self._professor is None:
            return None
        if not _PADRAO_MODO_AULA.search(texto.lower()):
            return None
        self._aguardando_escolha_aula = True
        self._escolha_aula_expira_em = time.monotonic() + _ESCOLHA_AULA_TIMEOUT_S
        return self._professor.apresentar_cardapio()

    async def _escolher_aula_pendente(self, texto: str) -> str | None:
        """A resposta ao "qual aula voce queria comecar?" - vale o nome seco.

        A escuta expira SEMPRE neste turno: achou a aula, desistiu ou falou
        de outra coisa, ela acabou e a frase segue a cascata normal. Um modo
        que ficasse escutando para sempre reinterpretaria conversa que nao
        e escolha - o sequestro que este projeto persegue. E expira tambem
        por TEMPO (`_ESCOLHA_AULA_TIMEOUT_S`): turno vazio nao passa por
        aqui, e sem o teto a escuta esperava a primeira fala nao-vazia por
        tempo indeterminado.
        """
        if not self._aguardando_escolha_aula:
            return None
        if time.monotonic() > self._escolha_aula_expira_em:
            self._aguardando_escolha_aula = False
            return None  # a janela fechou: a frase e conversa normal
        if _PADRAO_MODO_AULA.search(texto.lower()):
            return None  # pediu o cardapio de novo; quem responde e _ativar
        self._aguardando_escolha_aula = False
        if _PADRAO_DESISTIR_AULA.search(texto.lower()):
            return "Combinado, sem aula por agora. Se quiser, é só pedir."
        if self._professor is None:
            return None
        aula = self._professor.procurar(texto, nivel=_normalizar_nivel(texto))
        if aula is None:
            # Ele PERGUNTOU qual aula; ouvir um nome que nao tem no banco
            # tem resposta honesta pronta ("nao tenho, sei dar estas"), e
            # nao queda para a IA conversar de outra coisa como se a
            # escolha nao tivesse acontecido.
            return self._professor.oferecer_o_que_tem()
        await self._professor.dar_aula(aula)
        # Mesma frase de abertura do pedido direto: ela diz o NIVEL que ele
        # escolheu, porque pode nao ser o que a pessoa pediu.
        return f"Vou dar uma aula {_ARTIGO_NIVEL[aula.nivel]} sobre {aula.titulo}. Olha o quadro."

    async def _tentar_dar_aula(self, texto: str) -> str | None:
        """Da aula a partir do BANCO LOCAL, sem chamar modelo nenhum.

        Este e o primeiro degrau da cascata que o dono desenhou em
        2026-08-07: o conteudo esta em arquivo, o robo le. Nao gasta cota,
        nao muda a cada vez, e funciona sem internet - e dar aula seria
        justamente o uso que mais gastaria cota.

        `None` significa "nao e pedido de aula" OU "nao tenho essa aula", e
        nos dois casos a frase segue o caminho normal, que termina na IA. E
        de proposito que os dois casos se parecem aqui: quem decide o que
        fazer quando o banco nao sabe e a cascata inteira, nao este metodo.

        O gatilho e por PALAVRA INTEIRA (`\\b`), e nao por substring. Este
        projeto ja tomou esse defeito: "parar" casa dentro de "preparar", e
        e o motivo registrado para o classificador de intencao ter sido
        recusado. Aqui, sem o limite de palavra, "aula" casaria dentro de
        "Paula".
        """
        if self._professor is None:
            return None
        if not _PADRAO_AULA.search(texto):
            return None
        nivel = _normalizar_nivel(texto)
        aula = self._professor.procurar(texto, nivel=nivel)
        if aula is None:
            # NAO devolve None aqui: era pedido de aula, e mandar para a IA
            # faria o robo dizer "nao consigo pensar" a um pedido que ele
            # sabe responder - ele sabe QUE NAO TEM, e sabe o que tem.
            #
            # Nasceu de um caso real (07/08): "me da uma aula de ciencia"
            # devolvia a aula de equacao do segundo grau. Dizer que nao tem,
            # e oferecer o que tem, e melhor que as duas coisas.
            logger.info("pedido de aula sem aula no banco: %r", texto)
            return self._professor.oferecer_o_que_tem()
        await self._professor.dar_aula(aula)
        # A frase de abertura vem daqui e nao do banco: ela precisa dizer o
        # nivel que ele escolheu, porque pode nao ser o que a pessoa pediu -
        # quem pede "avancado" e recebe "basico" tem que saber disso.
        return f"Vou dar uma aula {_ARTIGO_NIVEL[aula.nivel]} sobre {aula.titulo}. Olha o quadro."

    def _continua_o_pedido(self, nome_acao: str, texto: str) -> bool:
        """"mais 50 graus", "mais re", "de novo" LOGO depois da mesma ordem.

        Dirigindo pelo chat (15/11 21:00) o dono mandou "gire a esquerda 50
        graus" e depois "mais 50 graus": a segunda nao repete o verbo, entao
        nao casava com nada e a confirmacao era descartada como narracao.
        Continuacao so vale para a MESMA acao e dentro de 2 min - "mais" solto
        depois de meia hora nao e continuacao de nada.
        """
        anterior = getattr(self, "_ultimo_pedido", None)
        if anterior is None or anterior[0] != nome_acao:
            return False
        if time.monotonic() - anterior[1] > _CONTINUACAO_S:
            return False
        return _PADRAO_CONTINUACAO.search(_normalizar_fala(texto)) is not None

    @staticmethod
    def _pediu_para_parar(texto: str) -> bool:
        return _PADRAO_PARAR.search(texto.lower()) is not None

    @staticmethod
    def _so_ordem_de_parar(texto: str) -> bool:
        """A frase e so a ordem de parar? (ver `_PALAVRAS_DA_ORDEM_DE_PARAR`)"""
        sobra = [
            p for p in _PALAVRAS.findall(texto.lower()) if p not in _PALAVRAS_DA_ORDEM_DE_PARAR
        ]
        return len(sobra) < 2

    async def _executar_comando(self, comando: str, resposta_pronta: str = "Feito.") -> str:
        if self._enviar_comando_hardware is not None:
            try:
                await self._enviar_comando_hardware(comando)
            except Exception:
                logger.exception("Falha ao enviar comando '%s' ao Hardware Core", comando)
                return "Não consegui executar esse comando agora."
        return resposta_pronta

    async def _cumprir_acao_pedida(
        self, texto: str, texto_usuario: str = "", pode_calar: bool = False, _encadeadas: int = 0
    ) -> str:
        """Faz o que o modelo pediu e devolve so o que deve ser FALADO.

        Sem marcador, devolve o texto intacto - que e o caso da maioria
        esmagadora das frases, porque conversa nao e pedido.

        A FALA TEM PREFERENCIA SOBRE A FRASE PRONTA do catalogo. O modelo
        escreveu "Claro, olhando pra esquerda agora" sabendo com quem esta
        falando e do que estavam falando; a `resposta` do catalogo nao sabe de
        nada disso. Ela so entra quando o modelo mandou a acao e nao escreveu
        nada depois - um robo que age em silencio parece um robo que travou.

        AGIR SEM PEDIDO E PERMITIDO; ANUNCIAR SEM PEDIDO, NAO (dono, 09/08:
        *"ele pode se mexer sem ninguem pedir, ele e autonomo; o q precisa e
        nao ficar falando coisas q nao tem nada a ver"*). Entao a acao roda
        sempre - nada aqui a barra - e o que some e a NARRACAO dela quando a
        frase da pessoa nao pediu nada daquilo. Medido no chat de 08 e 09/08:
        "Voce conhece a Biblia?" recebia "Olhando pra frente.".

        `pode_calar` diz se sobrar nada e aceitavel. No caminho por frases sim,
        porque as frases seguintes ainda vem; na resposta inteira nao, porque
        ali o silencio seria a resposta toda.

        FALHAR AQUI NAO EMUDECE O ROBO: se o servo nao responde, ele diz que
        nao conseguiu. O modo de falha que este projeto mais repete e o
        contrario - a acao nao acontece e ninguem fica sabendo.
        """
        acao, argumento, falado = _extrair_acao(texto)
        if acao is None:
            # PROMESSA SEM EXECUTOR (costura 2026-12-15): a IA promete
            # "vou te avisar", "vou guardar", "prometo lembrar" sem
            # marcador de acao - nada foi agendado nem gravado. A frase
            # sai corrigida na hora, nao descoberta depois.
            if _promete_sem_executor(falado):
                logger.warning("promessa sem executor corrigida: %r", falado)
                return (
                    falado.rstrip()
                    + " Mas sendo honesto: eu nao tenho como garantir isso "
                    "sozinho ainda, entao nao conta comigo para isso."
                )
            return falado

        pedida = _pediu_de_fato(acao.nome, texto_usuario) or self._continua_o_pedido(
            acao.nome, texto_usuario
        )
        if pedida:
            self._ultimo_pedido = (acao.nome, time.monotonic())
        logger.info(
            "acao falada: %s %s (pedida=%s)", acao.nome, argumento, pedida
        )
        try:
            if acao.entrega == "hardware":
                await self._despachar_comando(acao, argumento)
                if acao.comando.startswith(("TURN", "MOVE")):
                    # Movimento entregue ao corpo: a fala e a intencao do catalogo, e a IA nao
                    # continua depois dela (2026-12-13: "Virando..." antes do corpo virar).
                    self._acao_navegacao_feita = True
                    return acao.resposta
            elif acao.entrega == "cabeca":
                await self._despachar_cabeca(acao)
            elif acao.entrega == "recado":
                if (aviso := await self._despachar_recado(argumento)) is not None:
                    # Guardou, mas o nome nao casa com ninguem: a frase do
                    # modelo ("combinado, eu aviso") seria promessa vazia.
                    return aviso
            elif acao.entrega == "navegacao":
                if self._comandar_navegacao is None:
                    raise _SemCaminho("sem callback de navegação")
                # SEGUIR SEM ENXERGAR (2026-11-15): a DV20 parou de mandar
                # imagem em 14/11 17:40 e, as 06:56 de 15/11, "me siga" fez o
                # Pi girar 10 s procurando ninguem enquanto a IA dizia "ja
                # estou atras de voce". Com a camera cega, quem pediu ouve o
                # motivo e o corpo nem sai do lugar.
                if acao.precisa_ver and (cego := self._perguntar_motivo_cego()):
                    logger.warning("acao %r recusada: camera cega (%s)", acao.nome, cego)
                    return f"Não consigo fazer isso agora: {cego}."
                try:
                    await self._comandar_navegacao(
                        {"acao": acao.acao_navegacao, **_parametros_do_comando(acao, argumento)}
                    )
                except ErroComunicacao:
                    # Sem o corpo na rede, "estou te seguindo" seria mentira (2026-12-13).
                    logger.warning("acao %r nao chegou ao corpo: sem rota", acao.nome)
                    self._acao_sem_corpo = True
                    return "Não consigo fazer isso agora: o corpo está desligado."
                # Acao de navegacao entregue: a fala e a frase do catalogo (a intencao),
                # e a IA nao continua a fala depois dela (2026-12-13).
                self._acao_navegacao_feita = True
                return acao.resposta
            elif acao.entrega == "voz":
                if self._cadastrar_voz is None:
                    raise _SemCaminho("sem callback de cadastro de voz")
                return await self._cadastrar_voz(argumento)
            elif acao.entrega == "midia":
                # Como a busca, SAI AQUI: o que aconteceu (tocou, nao esta na
                # lista, nada tocando) e a resposta, e nao a frase que o modelo
                # escreveu antes de saber. E sai mesmo sem "pedida": o "sim" a
                # "quer ouvir uma musica?" nao tem vocabulario de musica.
                if self._controlar_midia is None:
                    raise _SemCaminho("sem controle de mídia")
                return await self._controlar_midia.executar(acao.acao_midia, argumento)
            elif acao.entrega == "expressao":
                if self._mostrar_expressao is None:
                    raise _SemCaminho("sem rosto para mostrar a cara")
                if (expressao := _expressao_pedida(argumento)) is None:
                    return "Essa cara eu ainda não sei fazer."
                await self._mostrar_expressao(expressao)
                # A fala da IA E a emocao ("Grrr! Estou furioso!"): sai como
                # veio, mesmo sem vocabulario de "pedido" - o filtro de
                # narracao a trocaria pela frase pronta.
                return falado or acao.resposta
            elif acao.entrega == "lugar":
                # SAI AQUI: o que ele guardou (ou por que nao conseguiu) e a
                # resposta, e nao a frase que o modelo escreveu antes de saber.
                if getattr(self, "_lugares", None) is None:
                    raise _SemCaminho("sem reconhecimento de lugares")
                return await self._lugares.aprender(argumento)
            elif acao.entrega == "sistema":
                # A resposta e o que de fato foi pedido ao Pi, e nao a frase do
                # modelo. Aplicar nao existe aqui (so no Pi, por SSH).
                if self._pedir_ao_sistema is None:
                    raise _SemCaminho("sem acesso aos meus sistemas")
                return await self._pedir_ao_sistema(acao.acao_sistema)
            elif acao.entrega == "karaoke":
                if self._iniciar_karaoke is None:
                    raise _SemCaminho("sem callback de karaoke")
                return await self._iniciar_karaoke("lista" if acao.nome == "karaoke_lista" else argumento)
            elif acao.entrega == "internet":
                # SAI AQUI, e a saida antecipada e o ponto: nas outras acoes
                # a fala do modelo vence (`falado or acao.resposta`), porque
                # ele sabe do contexto e a acao nao. Na busca e o INVERSO -
                # o achado E a resposta, e o modelo nao o conhecia quando
                # escreveu a frase. Deixar `falado` vencer aqui faria o robo
                # dizer o que ele imaginou em vez do que leu.
                return await self._despachar_busca(argumento)
            elif not _pediu_para_guardar(texto_usuario):
                # NAO grava o que ninguem mandou gravar - ver
                # `pediu_para_guardar`. E diz que nao gravou, porque a frase
                # do modelo aqui costuma ser "guardei" ou "anotei", e deixar
                # isso passar seria a mentira de sempre com o agravante de o
                # acervo ficar limpo enquanto a pessoa acha que ensinou.
                logger.info(
                    "guardar_conhecimento ignorado, ninguem mandou guardar: %r",
                    argumento,
                )
                return "Não anotei isso — se quiser que eu guarde, é só dizer 'guarda isso'."
            else:
                await self._despachar_conhecimento(argumento)
        except _SemCaminho as erro:
            logger.warning("acao %r pedida sem caminho ate o hardware: %s", acao.nome, erro)
            # "Ainda nao consigo fazer isso" e resposta a um PEDIDO. Sem
            # pedido ela e a mesma intromissao que esta funcao existe para
            # tirar - so que agora anunciando uma falha que ninguem esperava.
            if not pedida:
                return _sem_narracao(falado, acao)
            return falado or "Ainda não consigo fazer isso."
        except _NaoGuardou:
            # NAO devolve `falado`: a frase do modelo diz "combinado, eu
            # aviso" ou "guardei", e essa e exatamente a mentira que este
            # caminho existe para nao repetir. Quem esta ouvindo precisa saber
            # que nao pode contar com isso.
            return "Desculpe, não consegui guardar isso."
        except Exception as erro:
            # A TRAVA DO LIDAR DIZ POR QUE (2026-11-01). O Pi recusa comando
            # de roda com obstaculo no caminho e manda o motivo no NACK
            # ("obstaculo a 24 cm para frente"). Ate aqui ele virava
            # "Nao consegui" e o dono achava que o robo estava quebrado.
            motivo = str(erro)
            if "obstaculo a " in motivo:
                trecho = motivo.split("obstaculo a ", 1)[1].split(" (limite", 1)[0]
                logger.info("acao %r recusada pela trava do LiDAR: %s", acao.nome, trecho)
                return f"Não vou andar: tem um obstáculo a {trecho}."
            if "nao ando as cegas" in motivo:
                return "Não vou andar: estou sem leitura do LiDAR agora."
            logger.exception("falha ao executar a acao %r", acao.nome)
            return "Não consegui fazer isso agora."

        # AÇÕES EM SEQUÊNCIA (2026-11-22, medido às 07:51:16): "pode vir
        # direto" virou "#acao:olhar_esquerda" + "acao:andarparafrente 100" -
        # ele olhou, e a segunda ação foi FALADA em vez de feita. Os
        # marcadores do começo da resposta agora são cumpridos em ordem (até
        # ACOES_ENCADEADAS_MAX), e o que sobra depois deles é a fala.
        if _extrair_acao(falado)[0] is not None and _encadeadas < ACOES_ENCADEADAS_MAX:
            return await self._cumprir_acao_pedida(
                falado, texto_usuario, pode_calar=pode_calar, _encadeadas=_encadeadas + 1
            )
        falado = _sem_marcador(falado) if falado.lstrip().lower().lstrip("#").startswith("acao") else falado

        if pedida:
            return falado or acao.resposta
        limpo = _sem_narracao(falado, acao)
        # Sobrou nada e nao da para calar: a frase pronta volta. Um robo mudo
        # depois de ouvir seu nome e pior que um robo que narra demais - e
        # este e o unico caminho em que o silencio seria a resposta inteira.
        return limpo if (limpo or pode_calar) else acao.resposta

    async def _despachar_busca(self, termo: str) -> str:
        """Consulta a internet e devolve o que sera FALADO, com a fonte.

        Uma chamada ao modelo, nao duas: o achado ja vem redigido e vira a
        resposta direto. O caminho de pedir ao modelo que reescreva o
        resultado custaria o dobro da cota, e a cota deste projeto acabou
        as 10h da manha de 07/08.
        """
        if self._consultar_internet is None:
            raise _SemCaminho("sem callback de consulta a internet")
        achado = await self._consultar_internet(termo)
        if achado is None:
            # NAO devolve a frase do modelo: ela foi escrita supondo que a
            # busca daria certo. Dizer que nao achou e a verdade.
            #
            # E DIZ O QUE PROCUROU. Sem isso, "procurei e nao encontrei" e
            # indistinguivel de "entendi errado o que voce falou" - e as duas
            # coisas aconteceram em uso real no mesmo dia, uma delas com o
            # Whisper transcrevendo a frase errada. Falando o termo, quem
            # perguntou conserta na hora, repetindo de outro jeito.
            return f"Procurei sobre {termo} na internet e não encontrei nada."
        return achado.para_falar()

    async def _despachar_comando(self, acao: AcaoFalada, argumento: str = "") -> None:
        if self._enviar_comando_hardware is None:
            raise _SemCaminho("sem callback de comando de hardware")
        parametros = _parametros_do_comando(acao, argumento)
        if parametros:
            await self._enviar_comando_hardware(acao.comando, parametros)
        else:
            # So o nome, como sempre foi: quem implementa o callback com um
            # parametro so (luz, ventilador, testes antigos) continua valendo.
            await self._enviar_comando_hardware(acao.comando)

    async def _despachar_cabeca(self, acao: AcaoFalada) -> None:
        if self._mover_cabeca is None:
            raise _SemCaminho("sem callback de cabeça")
        await self._mover_cabeca(float(acao.pan or 0.0), float(acao.tilt or 0.0))

    async def _despachar_recado(self, argumento: str) -> str | None:
        """Guarda o recado. Devolve a frase de AVISO quando o destinatario nao
        casa com ninguem da familia (o recado fica guardado assim mesmo - nunca
        se perde -, mas o robo nao promete entregar o que nao vai achar)."""
        if self._deixar_recado is None:
            raise _SemCaminho("sem callback de recado")
        para, mensagem = _partir_argumento(argumento)
        if not para:
            raise _NaoGuardou(f"argumento sem destinatario ou sem texto: {argumento!r}")
        if not await self._deixar_recado(para, mensagem, ""):
            raise _NaoGuardou(f"o banco recusou o recado para {para!r}")
        conhecido, sugestao = destinatario_conhecido(para, self._familia)
        if conhecido:
            return None
        logger.warning("recado para quem nao conheco: %r (sugestao %r)", para, sugestao)
        if sugestao:
            return (
                f"Guardei o recado, mas não conheço ninguém chamado {para}. "
                f"Você quis dizer {sugestao}?"
            )
        return f"Guardei o recado, mas não conheço ninguém chamado {para}. Para quem e?"

    async def _despachar_conhecimento(self, argumento: str) -> None:
        if self._guardar_conhecimento is None:
            raise _SemCaminho("sem callback de conhecimento")
        titulo, conteudo = _partir_argumento(argumento)
        if not titulo:
            raise _NaoGuardou(f"argumento sem titulo ou sem conteudo: {argumento!r}")
        if not await self._guardar_conhecimento(titulo, conteudo):
            raise _NaoGuardou(f"o vault recusou a nota {titulo!r}")

    async def _responder_sobre_quem_viu(
        self, texto: str, contexto: dict | None
    ) -> str | None:
        """Responde "voce viu o fulano hoje?" consultando o diario.

        POR QUE ISTO NAO VAI PARA A IA
        ------------------------------
        Isto e consulta a banco, nao tarefa de linguagem - e modelo pequeno
        erra justamente aqui. Medido em 2026-07-19 com o diario contendo
        APENAS "09:12 vi Bruno", perguntado sobre a Ana:

            gemma3:1b -> "Sim, vi. as 09:12."
            gemma3:4b -> "Sim, eu vi a Ana as 09:12!"

        Os dois viram um registro com hora e responderam que sim, sem
        conferir DE QUEM era. Nenhuma redacao de prompt conserta isso de
        forma confiavel: com enfase em nao inventar, o 1b passou a negar ate
        o que ESTAVA no diario; com enfase em usar os fatos, passou a
        afirmar o que nao estava. Ele segue o tom da instrucao, nao os
        dados.

        Entao a resposta e montada aqui, por comparacao de nome, e a IA
        fica com o que ela faz bem: conversa livre.

        Devolve None quando a pergunta nao e desse tipo - ai segue o fluxo
        normal.
        """
        if self._diario is None:
            return None

        nome = self._extrair_nome_perguntado(texto)
        if nome is None:
            return None

        observacoes = (contexto or {}).get("observacoes") or []
        encontrados = [
            o for o in observacoes
            if _mesmo_nome(nome, str(o.get("o_que", "")))
        ]

        if not encontrados:
            return f"Não, hoje eu não vi {nome} por aqui."
        if len(encontrados) == 1:
            return f"Vi sim! Foi as {encontrados[0].get('quando', '?')}."
        horas = ", ".join(o.get("quando", "?") for o in encontrados)
        return f"Vi sim, mais de uma vez: {horas}."

    @staticmethod
    def _extrair_nome_perguntado(texto: str) -> str | None:
        """Pega o nome em perguntas do tipo "voce viu a Ana hoje?"."""
        casado = _PADRAO_VIU_ALGUEM.search(texto)
        if casado is None:
            return None
        nome = casado.group("nome").strip(" ?.!,")
        # "alguem"/"alguma pessoa" nao e nome proprio - deixa para a IA.
        if not nome or nome.lower() in {"alguem", "alguém", "alguma coisa", "algo"}:
            return None
        return nome

    def registrar_consultar_visao(
        self,
        callback: CallbackVisao | None,
        motivo_cego: Callable[[], str | None] | None = None,
    ) -> None:
        """Liga a visao ao planner DEPOIS de ela subir (2026-08-09).

        No `conversar_jarvis.py` o MissionPlanner e construido ANTES do
        ModuloVisao (a camera carrega o YOLO no `iniciar()`), entao este fio
        nao pode nascer no `__init__`. Quem monta o boot chama este metodo
        assim que o modulo de visao esta no ar.

        None desliga de novo: se a visao cair a meio do dia, o robo volta a
        deixar a pergunta "o que e isso?" para a IA - e volta a inventar,
        que e honesto demais para nao ser, mas e o que o contrato manda
        (sem caminho, ele nao finge).

        `motivo_cego` (auditoria 12/11): diz POR QUE a camera nao esta vendo
        (escuro, sem sinal, pausada, desconectada). Sem ele, cego e sala
        vazia davam a mesma frase: "nao estou vendo nada".
        """
        self._consultar_visao = callback
        self._motivo_cego = motivo_cego

    def registrar_humor(self, ler_humor) -> None:
        """O humor de agora (orion/mission/humor.py), para o TOM da conversa.

        `ler_humor()` devolve um EstadoHumor; a linha so entra quando ha humor
        de verdade (sereno = nada), e pede para colorir o tom, nao anunciar.
        """
        self._ler_humor = ler_humor

    def registrar_foto_camera(self, callback: Callable[[], bytes | None] | None) -> None:
        """Liga a FOTO da camera a conversa (2026-11-14). Mesmo motivo do
        `registrar_consultar_visao`: a camera sobe depois do planner."""
        self._foto_camera = callback

    def registrar_retrato(self, ler_retrato) -> None:
        """De onde vem o "O QUE EU SINTO AGORA" da conversa (2026-11-15).

        O bloco do corpo no prompt le `contexto["retrato"]`, e no Notebook
        NINGUEM o preenchia: a IA da conversa via "a minha frente: nao sei"
        em toda frase - inclusive em 14/11 18:15, quando mandou
        `andar_para_frente 50` com a parede a 8 cm e bateu. So a IA do Pi
        recebia o retrato. `ler_retrato()` devolve o `mundo` do /estado do Pi
        (o RetratoDoMundo de la) ou None quando nao ha leitura.
        """
        self._ler_retrato = ler_retrato

    def _bloco_tempo(self, contexto: dict) -> str:
        conversas = contexto.get("conversas_recentes") or []
        # a lista vem em ordem cronologica: a ultima e a mais recente (a fala
        # de AGORA so e gravada depois da resposta, entao nao esta aqui)
        ultima = quando_local(conversas[-1].get("timestamp")) if conversas else None
        nome = (contexto.get("pessoa") or {}).get("nome")
        # D8 (21/11): o Pi antigo nao manda a chave -> `...` (nada e dito)
        antes_de_hoje: object = ...
        if "ultima_conversa_antes_de_hoje" in contexto:
            antes_de_hoje = quando_local(contexto["ultima_conversa_antes_de_hoje"])
        return bloco_tempo(self._agora_local(), self._ligado_em, ultima, nome, antes_de_hoje)

    def registrar_lugares(self, lugares) -> None:
        """Onde estou, pelo que a camera ve (orion/mission/lugares.py, 19/11)."""
        self._lugares = lugares

    def registrar_calar(self, calar) -> None:
        """`calar()` corta a fala em andamento (VoiceCore.calar). Usado pelo "para"."""
        self._calar = calar

    def registrar_ultimo_movimento(self, ler) -> None:
        """`ler()` -> o ultimo movimento conferido (CorpoAgora.ultimo_conferido)."""
        self._ler_ultimo_movimento = ler

    def _conferir_a_fala(self, frase: str) -> str:
        """A fala contra a MEDIDA (consciencia nivel 2, 19/11). Nunca levanta."""
        ler = getattr(self, "_ler_ultimo_movimento", None)
        if ler is None or not frase:
            return frase
        try:
            correcao = _contradiz(frase, ler())
        except Exception:
            logger.debug("falha ao conferir a fala", exc_info=True)
            return frase
        if correcao is None:
            return frase
        logger.warning("contradicao: a fala %r foi trocada pela medida: %r", frase, correcao)
        return correcao

    def registrar_autopercepcao(self, ler) -> None:
        """O que o robo MEDIU de si (`ControleSistema.autopercepcao`, 19/11)."""
        self._ler_autopercepcao = ler

    def registrar_sentidos(self, painel) -> None:
        """O painel dos sentidos (orion/mission/sentidos.py, 2026-11-15)."""
        self._sentidos = painel

    def _foto_se_visual(self, texto: str) -> bytes | None:
        """A foto de agora, se a pergunta pede olhar. Nunca levanta."""
        if getattr(self, "_foto_camera", None) is None:
            return None
        if not (_PADRAO_PERGUNTA_VISUAL.search(texto) or _PADRAO_VER_AGORA.search(texto.lower())):
            return None
        try:
            foto = self._foto_camera()
        except Exception:
            logger.debug("falha ao pegar a foto da camera", exc_info=True)
            return None
        if foto:
            logger.info("conversa: foto da camera anexada (%d KB)", len(foto) // 1024)
        return foto or None

    async def _sem_ia(self, texto: str) -> str | None:
        """O que da para responder com a IA FORA: a cena do YOLO, depois o
        catalogo de acoes. A cena entra aqui porque, com a IA no ar e a foto
        ligada, ela nao responde mais na frente (ver `_responder_sobre_o_que_ve`)."""
        if (cena := await self._responder_sobre_o_que_ve(texto, mesmo_com_foto=True)) is not None:
            return cena
        if (ja_sei := await self._responder_do_saber(texto)) is not None:
            return ja_sei
        return await self._obedecer_sem_ia(texto)

    async def _responder_sobre_o_que_ve(
        self, texto: str, mesmo_com_foto: bool = False
    ) -> str | None:
        """Responde "o que e isso?" com o que a camera ve AGORA.

        MESMA RAZAO DO DIARIO (NAO VAI PARA A IA): e leitura de sensor, no
        instante. O modelo nao ve o frame - e, perguntado, inventa: foi o
        impasse que abriu esta pendencia ("nao identifica objetos"). A
        resposta vem de quem tem o dado do momento (o Vision Core), nao de
        quem apalpa no escuro.

        None = nao ha de onde tirar a resposta (callback ausente) ou a frase
        nao e essa pergunta - a cascata segue para os proximos degraus.
        """
        if self._consultar_visao is None:
            return None
        if not _PADRAO_VER_AGORA.search(texto.lower()):
            return None
        if not mesmo_com_foto and getattr(self, "_foto_camera", None) is not None:
            # SUBSTITUI, NAO EMPILHA (2026-11-14): com a foto ligada quem
            # responde "o que e isso?" e a IA OLHANDO - o YOLO so conhece 80
            # classes e nao ve cor, texto nem o que esta na mao. A cena dele
            # continua no contexto da IA e volta a responder sozinha quando a
            # IA cai (`_sem_ia`).
            return None
        try:
            cena = self._consultar_visao()
        except Exception:
            logger.exception("falha ao consultar a visao atual")
            return "Não consigo enxergar agora: a visão deu erro."
        if cena is None:
            motivo = self._perguntar_motivo_cego()
            if motivo:
                return f"Não consigo enxergar agora: {motivo}."
        return self._descrever_cena(cena)

    def _perguntar_motivo_cego(self) -> str | None:
        motivo_cego = getattr(self, "_motivo_cego", None)
        if motivo_cego is None:
            return None
        try:
            return motivo_cego()
        except Exception:
            logger.debug("falha ao consultar o motivo da cegueira", exc_info=True)
            return None

    @staticmethod
    def _descrever_cena(cena: dict | None) -> str:
        """Transforma o snapshot da visao na fala: "estou vendo X, Y e o Z".

        Resposta direta, dos fatos da cena - nada inventado. O robo diz o
        que a camera diz, traduzido so no rotulo (pesquisa em catalogo, nao
        achismo do modelo).
        """
        if not isinstance(cena, dict):
            return "Não estou vendo nada na minha frente agora."
        itens: list[str] = []
        vistos: set[str] = set()
        for objeto in cena.get("objetos") or []:
            if not isinstance(objeto, dict):
                continue
            classe = str(objeto.get("classe") or "").strip()
            if not classe or classe == "person":
                continue
            rotulo = _NOME_PT_DAS_CLASSES.get(classe, classe)
            if rotulo in vistos:
                continue
            vistos.add(rotulo)
            itens.append(rotulo)
        for reconhecido in cena.get("reconhecidos") or []:
            if not isinstance(reconhecido, dict):
                continue
            nome = str(reconhecido.get("nome") or "").strip()
            if nome:
                itens.append(f"o {nome}")
        desconhecidos = int(cena.get("desconhecidos") or 0)
        if desconhecidos > 0:
            itens.append("alguém que eu não conheço")
        # GENTE SEM ROSTO TAMBEM E GENTE (2026-11-01). A classe `person` e
        # pulada acima porque quem tem rosto achado ja entra pelo nome ou como
        # desconhecido. Mas de costas, longe ou de lado o rosto nao e achado,
        # e ate aqui a resposta era "nao estou vendo nada" com o YOLO vendo
        # alguem. Conta as pessoas que sobram depois dos rostos.
        pessoas = int(cena.get("pessoas") or 0)
        if not pessoas and any(
            isinstance(o, dict) and o.get("classe") == "person"
            for o in cena.get("objetos") or []
        ):
            pessoas = 1
        sem_rosto = pessoas - len(cena.get("reconhecidos") or []) - desconhecidos
        if sem_rosto == 1:
            itens.append("uma pessoa")
        elif sem_rosto > 1:
            itens.append(f"{sem_rosto} pessoas")
        if not itens:
            return "Não estou vendo nada na minha frente agora."
        if len(itens) == 1:
            return f"Na minha frente agora estou vendo {itens[0]}."
        return "Na minha frente agora estou vendo {}, e {}.".format(
            ", ".join(itens[:-1]), itens[-1]
        )

    @staticmethod
    def _eh_pergunta_de_hora(texto: str) -> bool:
        return _PADRAO_HORA.search(texto.lower()) is not None

    @staticmethod
    def _responder_hora() -> str:
        agora = datetime.now()
        # "8 horas e 1 minutos" (medido 22/11 08:01): singular quando é 1.
        horas = "1 hora" if agora.hour == 1 else f"{agora.hour} horas"
        minutos = "1 minuto" if agora.minute == 1 else f"{agora.minute} minutos"
        verbo = "É" if agora.hour == 1 else "Agora são"
        return f"{verbo} {horas} e {minutos}."

    @staticmethod
    def _eh_pergunta_de_data(texto: str) -> bool:
        return _PADRAO_DATA.search(texto.lower()) is not None

    def _responder_relogio(self, texto: str) -> str:
        """Hora, data, ou as duas - do relógio, sem IA (2026-11-22)."""
        partes = []
        if self._eh_pergunta_de_data(texto):
            partes.append(f"Hoje é {data_por_extenso(self._agora_local())}.")
        if self._eh_pergunta_de_hora(texto):
            partes.append(self._responder_hora())
        return " ".join(partes)

    @property
    def extrator(self) -> ExtratorFatos | None:
        """Criado sob demanda, e so quando ha memoria para escrever nele.

        Preguicoso de proposito: o planner e construido em varios caminhos
        (boot, testes, ferramentas de bancada) e nem todos tem memoria. Um
        extrator sem para onde gravar seria uma chamada de modelo jogada fora
        a cada quatro turnos.
        """
        if self._memory_client is None:
            return None
        if self._extrator is None:
            self._extrator = ExtratorFatos(self._ai_manager, self._memory_client)
        return self._extrator

    async def encerrar(self) -> None:
        """Fecha o planner: destila o que a ultima conversa deixou pendente.

        POR QUE EXISTE (2026-08-03): o extrator acumula turnos e so destila ao
        encher o lote ou apos silencio. No `Ctrl+C` nao ha nem uma coisa nem
        outra - e ate esta data ninguem chamava `encerrar()` nele, entao o
        resto do lote era descartado a cada desligamento. Com sessoes curtas
        (86% delas tem menos de 4 turnos) isso significava perder quase tudo.

        Usa o proprio `_extrator`, e nao a propriedade `extrator`: a
        propriedade CRIA um extrator sob demanda, e criar um extrator so para
        encerra-lo seria trabalho para nada.
        """
        if self._extrator is not None:
            await self._extrator.encerrar()

    async def _registrar_interacao(
        self,
        pessoa_id: int | None,
        texto_usuario: str,
        resposta: str,
        extrair: bool = True,
    ) -> None:
        if self._memory_client is None:
            return
        # A conversa vira FATO em segundo plano (2026-08-02). `agendar` volta
        # na hora: a extracao acontece depois, sem ninguem esperando. Perder um
        # fato e barato; atrasar a fala nao e.
        #
        # `extrair=False` (auditoria C5-05, 12/11): turno respondido pela
        # cascata (hora, aula, "Parado.", o que a camera ve) nao tem fato de
        # ninguem - e mandava ao extrator, que gasta COTA da IA (500/dia) para
        # destilar "Parado.". A conversa continua sendo gravada igual.
        extrator = self.extrator if extrair else None
        if extrator is not None:
            extrator.agendar(texto_usuario, resposta)
        try:
            await self._memory_client.remember(
                "conversas", {"pessoa_id": pessoa_id, "papel": "usuario", "texto": texto_usuario}
            )
            await self._memory_client.remember(
                "conversas", {"pessoa_id": pessoa_id, "papel": "robo", "texto": resposta}
            )
        except Exception:
            logger.exception("Falha ao registrar conversa na memoria")
