"""Consulta a internet quando o robo nao sabe - dizendo de onde tirou.

Pedido do dono em 2026-08-07: *"poem o robo para acessar a internet
consultar em busca de resposta"*.

## A REGRA QUE GOVERNA ESTE MODULO

Tudo que sai daqui **tem procedencia colada**: titulo, trecho e URL. Nao
existe caminho por onde um texto da internet chegue ao robo sem dizer que
veio de fora.

Isso nao e formalidade. O projeto inteiro gira em torno de uma distincao:
o que o robo MEDIU nesta casa e verdade dele; o resto, nao. Ele ja
respondeu uma hora plausivel para uma pergunta que ninguem fez ("que
horas"), ja contou que foi a cozinha sem sair do lugar, e ja inventou 27
falas que ninguem disse. Texto de fora, sem etiqueta, seria a quarta forma
do mesmo defeito - e a mais convincente, porque vem redigido.

## POR QUE WIKIPEDIA, E POR QUE SEM CHAVE

Nao exige cadastro, responde em ~0,3 s (medido do Pi em 07/08) e devolve um
resumo curto pronto - que e exatamente o tamanho de uma resposta falada.
Buscador generico devolveria pagina inteira para alguem resumir, e quem
resumiria seria o modelo, gastando a cota que este modulo existe para
poupar.

## O QUE ESTE MODULO NAO FAZ

Nao decide QUANDO buscar. Isso e do planejador - e proposital: dar ao robo
uma ferramenta e decidir por ele quando usa-la sao duas mudancas, e a
segunda merece ser discutida sozinha.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from dataclasses import dataclass

logger = logging.getLogger("orion.mission.internet")

#: pt.wikipedia por padrao - a casa fala portugues.
IDIOMA_PADRAO = "pt"

#: Segundos. Curto de proposito: isto acontece no meio de uma conversa
#: falada, e uma pausa de 8 s no meio de uma frase e pior que nao saber.
TIMEOUT_PADRAO_S = 6.0

#: Tamanho do trecho que volta. Resposta falada longa cansa - e o robo ja
#: aprendeu que resposta curta e o que o faz falar logo.
MAXIMO_CARACTERES = 420

#: A Wikimedia EXIGE contato no User-Agent e devolve 403 sem ele - medido
#: em 07/08, com a mesma URL passando por curl e falhando por httpx so pela
#: falta desta linha. Nao e detalhe de etiqueta: sem contato, nao responde.
_USER_AGENT = "ORION-OS/0.1 (robo assistente domestico; jproma23@gmail.com)"


@dataclass(frozen=True)
class Achado:
    titulo: str
    trecho: str
    url: str
    fonte: str = "Wikipédia"
    #: "a Wikipédia", "o Open-Meteo"; vazio quando a fonte ja vem com artigo
    artigo: str = "a"

    def como_dict(self) -> dict:
        return {
            "titulo": self.titulo,
            "trecho": self.trecho,
            "url": self.url,
            "fonte": self.fonte,
        }

    def para_falar(self) -> str:
        """A frase pronta, COM a procedencia. E o unico jeito de sair daqui."""
        quem = f"{self.artigo} {self.fonte}" if self.artigo else self.fonte
        return f"Segundo {quem}, {self.trecho}"


#: RSS de jornais, na ordem de preferencia: vale o primeiro que responder.
#: O NOME vai junto e nao sai do feed: o da Agencia Brasil se chama "Feed
#: Ultimas" (medido 15/11), e "segundo o Feed Ultimas" nao e procedencia.
FEEDS_NOTICIAS = (
    ("a Agência Brasil", "https://agenciabrasil.ebc.com.br/rss/ultimasnoticias/feed.xml"),
    ("o g1", "https://g1.globo.com/rss/g1/"),
)

_PEDE_CLIMA = re.compile(
    # "temperatura" e "tempo" so com lugar ou hora: sozinhos sao fisica
    # ("temperatura de fusao do ferro") e vao para a Wikipedia.
    r"\b(clima|previsao|chover|chuva|"
    r"(?:tempo|temperatura) (?:de hoje|em|hoje|agora|amanha|la fora))\b"
)
_PEDE_NOTICIAS = re.compile(r"\b(noticias?|manchetes?|jornal|aconteceu no mundo)\b")
_CIDADE_NO_PEDIDO = re.compile(r"\b(?:em|de|para|no|na)\s+([a-z][a-z ]{2,40})$")

#: Codigos WMO que o Open-Meteo devolve, agrupados no que se FALA.
_TEMPO_WMO = (
    ((0,), "com ceu limpo"),
    ((1, 2, 3), "com algumas nuvens"),
    ((45, 48), "com neblina"),
    ((51, 53, 55, 56, 57), "com garoa"),
    ((61, 63, 65, 66, 67, 80, 81, 82), "chovendo"),
    ((71, 73, 75, 77, 85, 86), "nevando"),
    ((95, 96, 99), "com tempestade"),
)


def tipo_de_busca(termo: str) -> str:
    """'clima', 'noticias' ou 'geral' - pelo que o pedido diz, sem modelo."""
    texto = _sem_acento(termo).lower()
    if _PEDE_CLIMA.search(texto):
        return "clima"
    if _PEDE_NOTICIAS.search(texto):
        return "noticias"
    return "geral"


def cidade_do_pedido(termo: str) -> str:
    """'vai chover em Campinas' -> 'campinas'; '' quando o pedido nao diz."""
    texto = re.sub(r"[?!.,]", " ", _sem_acento(termo).lower()).strip()
    texto = re.sub(r"\s+(hoje|agora|amanha|la fora)$", "", texto)
    achado = _CIDADE_NO_PEDIDO.search(texto)
    if not achado:
        return ""
    # A PRIMEIRA preposicao, e nao a ultima: "no rio de janeiro" tem um "de"
    # dentro do nome. O que vem antes da cidade ("de hoje em ...") sai aqui.
    cidade = re.sub(
        r"^(?:hoje|agora|amanha|la fora)\s+(?:em|de|para|no|na)\s+", "", achado.group(1).strip()
    )
    # "o tempo em casa" / "a chuva de hoje" / "de tarde" nao sao cidades
    vazias = {"casa", "hoje", "agora", "amanha", "aqui", "tarde", "manha", "noite"}
    return "" if cidade in vazias else cidade


def descrever_tempo(codigo) -> str:
    for codigos, frase in _TEMPO_WMO:
        if codigo in codigos:
            return frase
    return "sem descrição do tempo"


def _sem_acento(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )


#: Tamanho minimo de palavra que conta como "de peso" na comparacao.
#:
#: TRES, e nao quatro: com quatro, "cor do ceu" nao tinha NENHUMA palavra
#: comparavel (cor e ceu tem tres letras), caia na regra do "nao da para
#: comparar, passa" e aceitava o artigo "Cor dos cabelos". Palavra de tres
#: letras em portugues ja carrega assunto - ceu, mol, luz, gas, som.
_MINIMO_PALAVRA = 3

#: Palavras curtas que NAO carregam assunto. Sem esta lista, baixar o limiar
#: para tres faria "que" e "seu" casarem com meio artigo da Wikipedia.
_VAZIAS = frozenset({
    "que", "com", "por", "para", "seu", "sua", "meu", "voce", "isso", "uma",
    "dos", "das", "nos", "nas", "aos", "ele", "ela", "sao", "tem", "foi",
})


def parece_relacionado(termo: str, titulo: str) -> bool:
    """O artigo achado tem A VER com o que se procurou?

    A busca por titulo da Wikipedia sempre devolve o *menos ruim*, e num
    termo que ela nao conhece isso e qualquer coisa. Esta funcao e o portao:
    o titulo precisa dividir ao menos uma palavra de peso com o termo.

    Nao resolve tudo, e vale saber o que ela NAO pega: "ceu azul" contra o
    municipio "Ceu Azul" divide as duas palavras e passa. O que ela mata sao
    os casos em que nao ha relacao nenhuma - que eram a maioria dos erros
    medidos.

    Compara SEM ACENTO nos dois lados: a primeira versao disto, no gerador de
    aulas, descartou "Celula" por ter procurado "celula".
    """
    def palavras(texto: str) -> set[str]:
        # `.lower()` DEPOIS do _sem_acento, e o detalhe custou a primeira
        # rodada de testes: `_sem_acento` deste modulo tira o acento e
        # PRESERVA a caixa, entao "celula" nao casava com "Celula".
        limpo = _sem_acento(texto).lower()
        return {
            p for p in re.findall(r"\w+", limpo)
            if len(p) >= _MINIMO_PALAVRA and p not in _VAZIAS
        }

    procuradas = palavras(termo)
    if not procuradas:
        # Termo so de palavras curtas ("o que e um mol"): nao ha como
        # comparar, e recusar tudo deixaria o robo mudo. Passa.
        return True
    return bool(procuradas & palavras(titulo))


def _encurtar(texto: str, maximo: int = MAXIMO_CARACTERES) -> str:
    """Corta no fim de frase, nao no meio da palavra."""
    limpo = re.sub(r"\s+", " ", texto).strip()
    if len(limpo) <= maximo:
        return limpo
    corte = limpo[:maximo]
    ponto = corte.rfind(". ")
    if ponto > maximo // 3:
        return corte[: ponto + 1]
    espaco = corte.rfind(" ")
    return (corte[:espaco] if espaco > 0 else corte).rstrip(",;:") + "..."



def _melhor_pagina(paginas: list[dict], termo: str) -> dict | None:
    """Entre os candidatos, o titulo que MAIS casa com o que se perguntou.

    DEFEITO REAL que motivou isto (medido 07/08): pedindo `limit=1`, a
    pergunta "lingua espanhola" devolvia o artigo **"Língua espanhola nos
    Estados Unidos"**. A busca da Wikipedia ordena por relevancia dela, nao
    pela sua - e o primeiro resultado costuma ser um artigo mais especifico
    que o assunto perguntado.

    Isso e pior que nao achar nada: o robo responderia com confianca sobre
    o assunto errado, que e a familia de defeito que este projeto mais
    persegue.

    A regra: titulo IGUAL ao termo ganha; depois, o titulo mais CURTO entre
    os que comecam pelo termo (mais curto = mais generico = mais perto do
    que se perguntou); por ultimo, o primeiro da lista.
    """
    if not paginas:
        return None
    alvo = _sem_acento(termo).lower().strip()

    def _titulo(pagina: dict) -> str:
        return _sem_acento(str(pagina.get("title") or "")).lower().strip()

    exatos = [p for p in paginas if _titulo(p) == alvo]
    if exatos:
        return exatos[0]

    comecam = [p for p in paginas if _titulo(p).startswith(alvo)]
    if comecam:
        return min(comecam, key=lambda p: len(_titulo(p)))

    return paginas[0]


class ConsultaInternet:
    """Busca um resumo na Wikipédia. Nunca levanta - devolve None."""

    def __init__(
        self,
        idioma: str = IDIOMA_PADRAO,
        timeout_s: float = TIMEOUT_PADRAO_S,
        cliente=None,
        cidade_padrao: str = "",
        casa: tuple[float, float] | None = None,
        feeds_noticias: tuple[tuple[str, str], ...] = FEEDS_NOTICIAS,
        chave_tavily: str | None = None,
        fuso: str = "auto",
    ) -> None:
        self._idioma = idioma
        self._timeout_s = timeout_s
        #: injetavel para os testes nao dependerem de rede
        self._cliente = cliente
        #: a cidade da casa, para "vai chover?" sem cidade (orion.yaml)
        self._cidade_padrao = cidade_padrao.strip()
        #: e as coordenadas dela, quando a config tem - pulam a busca de cidade
        self._casa = (
            {"name": self._cidade_padrao or "casa", "latitude": casa[0], "longitude": casa[1]}
            if casa is not None
            else None
        )
        self._feeds = feeds_noticias
        #: o fuso da casa (system.timezone): "hoje" da previsao e o dia DAQUI
        self._fuso = fuso or "auto"
        #: Busca geral paga por uso, com 1.000 gratis por mes. Chave so pelo
        #: ambiente (regra 6), como a do modelo - nunca no codigo nem no yaml.
        self._chave_tavily = (
            chave_tavily if chave_tavily is not None else os.environ.get("TAVILY_API_KEY", "")
        )

    async def _pegar_texto(self, url: str) -> str:
        import httpx

        if self._cliente is not None:
            resposta = await self._cliente.get(url, params=None)
            resposta.raise_for_status()
            return resposta.text
        async with httpx.AsyncClient(
            timeout=self._timeout_s, headers={"User-Agent": _USER_AGENT}, follow_redirects=True
        ) as http:
            resposta = await http.get(url)
            resposta.raise_for_status()
            return resposta.text

    async def _postar_json(self, url: str, corpo: dict):
        import httpx

        if self._cliente is not None:
            resposta = await self._cliente.post(url, json=corpo)
            resposta.raise_for_status()
            return resposta.json()
        async with httpx.AsyncClient(timeout=self._timeout_s) as http:
            resposta = await http.post(url, json=corpo)
            resposta.raise_for_status()
            return resposta.json()

    async def _clima(self, termo: str) -> Achado | None:
        """Agora e hoje, numa frase. A cidade vem do pedido ou da config."""
        cidade = cidade_do_pedido(termo)
        if not cidade and self._casa is not None:
            # A CASA VAI DIRETO PELAS COORDENADAS (medido 15/11: a busca de
            # cidade do Open-Meteo nao respondeu em 20 s, e a previsao sim, em
            # 0,7 s). "Vai chover?" sem cidade e o caso comum, e nao pode
            # depender de um segundo servico.
            lugar = self._casa
        else:
            cidade = cidade or self._cidade_padrao
            if not cidade:
                logger.info("internet: clima sem cidade (internet.cidade_padrao vazio)")
                return None
            lugares = await self._pegar_json(
                "https://geocoding-api.open-meteo.com/v1/search",
                {"name": cidade, "count": 1, "language": self._idioma},
            )
            lugar = ((lugares or {}).get("results") or [None])[0]
            if not lugar:
                return None
        previsao = await self._pegar_json(
            "https://api.open-meteo.com/v1/forecast",
            {
                "latitude": lugar["latitude"],
                "longitude": lugar["longitude"],
                "current": "temperature_2m,weather_code",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": self._fuso,
                "forecast_days": 1,
            },
        )
        agora = (previsao or {}).get("current") or {}
        dia = (previsao or {}).get("daily") or {}
        if "temperature_2m" not in agora:
            return None
        nome = lugar.get("name") or cidade
        trecho = (
            f"em {nome} agora faz {agora['temperature_2m']:.0f} graus, "
            f"{descrever_tempo(agora.get('weather_code'))}"
        )
        maximas, minimas = dia.get("temperature_2m_max") or [], dia.get("temperature_2m_min") or []
        chuva = dia.get("precipitation_probability_max") or []
        if maximas and minimas:
            trecho += f"; hoje a maxima e {maximas[0]:.0f} e a minima {minimas[0]:.0f}"
        if chuva and chuva[0] is not None:
            trecho += f", com {chuva[0]:.0f}% de chance de chuva"
        return Achado(
            titulo=f"Tempo em {nome}",
            trecho=trecho + ".",
            url=f"https://open-meteo.com/en/docs?latitude={lugar['latitude']}&longitude={lugar['longitude']}",
            fonte="Open-Meteo",
            artigo="o",
        )

    async def _noticias(self) -> Achado | None:
        """As tres manchetes mais novas do primeiro jornal que responder."""
        import xml.etree.ElementTree as ET

        for jornal, feed in self._feeds:
            try:
                raiz = ET.fromstring(await self._pegar_texto(feed))
            except Exception:
                logger.info("internet: feed %s fora do ar", feed, exc_info=True)
                continue
            itens = raiz.findall(".//item")[:3]
            manchetes = [(i.findtext("title") or "").strip() for i in itens]
            manchetes = [m for m in manchetes if m]
            if not manchetes:
                continue
            return Achado(
                titulo=f"Manchetes de {jornal}",
                trecho=_encurtar("as manchetes agora sao: " + "; ".join(manchetes) + "."),
                url=(itens[0].findtext("link") or feed).strip(),
                fonte=jornal,
                artigo="",
            )
        return None

    async def _tavily(self, termo: str) -> Achado | None:
        """Busca geral, quando a Wikipedia nao tem verbete para o assunto."""
        dados = await self._postar_json(
            "https://api.tavily.com/search",
            {
                "api_key": self._chave_tavily,
                "query": termo,
                "max_results": 3,
                "include_answer": True,
            },
        )
        resultados = (dados or {}).get("results") or []
        if not resultados:
            return None
        primeiro = resultados[0]
        trecho = (dados.get("answer") or primeiro.get("content") or "").strip()
        if not trecho:
            return None
        url = str(primeiro.get("url") or "")
        site = re.sub(r"^www\.", "", url.split("/")[2]) if url.count("/") >= 2 else "a internet"
        return Achado(
            titulo=str(primeiro.get("title") or termo),
            trecho=_encurtar(trecho),
            url=url,
            fonte=f"uma busca na internet ({site})",
            artigo="",
        )

    async def _pegar_json(self, url: str, parametros: dict | None = None):
        import httpx

        cliente = self._cliente
        if cliente is not None:
            resposta = await cliente.get(url, params=parametros)
            resposta.raise_for_status()
            return resposta.json()
        async with httpx.AsyncClient(
            timeout=self._timeout_s, headers={"User-Agent": _USER_AGENT}
        ) as http:
            resposta = await http.get(url, params=parametros)
            resposta.raise_for_status()
            return resposta.json()

    async def _achar_titulo(self, termo: str) -> str | None:
        """A busca por termo, que aceita o jeito falado de escrever.

        Usa o `rest.php/v1/search/title` e nao o `api.php?action=opensearch`:
        o moderno devolve estrutura (chave, titulo, descricao) em vez de
        quatro listas paralelas, e nao exige montar parametros de namespace.

        Tenta o termo COMO VEIO e depois SEM ACENTO. Quem fala com o robo
        nao acentua, e o Whisper tambem nao garante acento - medido em
        07/08, `sensor ultrassonico` sem acento devolvia vazio.
        """
        url = f"https://{self._idioma}.wikipedia.org/w/rest.php/v1/search/title"
        for tentativa in (termo, _sem_acento(termo)):
            dados = await self._pegar_json(url, {"q": tentativa, "limit": 5})
            paginas = (dados or {}).get("pages") or []
            escolhida = _melhor_pagina(paginas, tentativa)
            if escolhida:
                # `key` e o titulo ja no formato de URL (com underscore)
                return escolhida.get("key") or escolhida.get("title")
        return None

    async def _resumo_de(self, titulo: str) -> dict | None:
        """O resumo de um titulo, ou None se a pagina nao existir.

        404 aqui e resposta legitima ("nao existe artigo com esse nome"), e
        nao falha - por isso ele nao sobe como erro.
        """
        import httpx

        try:
            return await self._pegar_json(
                f"https://{self._idioma}.wikipedia.org/api/rest_v1/page/summary/"
                + titulo.strip().replace(" ", "_")
            )
        except httpx.HTTPStatusError as erro:
            if erro.response.status_code == 404:
                return None
            raise

    async def consultar(self, termo: str) -> Achado | None:
        """A resposta da fonte certa para o pedido, ou None. Nunca levanta.

        O ROTEADOR (2026-11-15, dono: "o robo precisa fazer buscas na
        internet tb"). Ate aqui tudo ia para a Wikipedia, que nao sabe se vai
        chover nem o que aconteceu hoje. Agora:

            clima, chuva, previsao  -> Open-Meteo (sem chave)
            noticias                -> RSS de um jornal (sem chave)
            o resto                 -> Wikipedia; se ela nao achar e houver
                                       TAVILY_API_KEY, a busca geral

        A regra do modulo vale para todas: o Achado sai com fonte e URL.
        """
        termo = (termo or "").strip()
        if len(termo) < 3:
            return None
        tipo = tipo_de_busca(termo)
        try:
            if tipo == "clima":
                return await self._clima(termo)
            if tipo == "noticias":
                return await self._noticias()
        except Exception:
            logger.warning("internet: %s para %r falhou", tipo, termo, exc_info=True)
            return None
        achado = await self._wikipedia(termo)
        if achado is None and self._chave_tavily:
            try:
                achado = await self._tavily(termo)
            except Exception:
                logger.warning("internet: busca geral de %r falhou", termo, exc_info=True)
        return achado

    async def _wikipedia(self, termo: str) -> Achado | None:
        """O resumo do assunto, ou None se nao houver (ou a rede falhar)."""
        try:
            # O TERMO COMO TITULO VEM PRIMEIRO, e a ordem importa: o
            # endpoint de resumo SEGUE REDIRECIONAMENTO, e a busca por
            # titulo nao. Em pt.wikipedia "Lingua espanhola" e redirect
            # para o artigo certo; pela busca, ela devolvia "Lingua
            # espanhola nos Estados Unidos" - resposta plausivel sobre o
            # assunto errado, que e pior que nao achar nada (medido 07/08).
            resumo = await self._resumo_de(termo)
            if resumo is None:
                titulo = await self._achar_titulo(termo)
                if not titulo:
                    logger.info("internet: nada encontrado para %r", termo)
                    return None
                resumo = await self._resumo_de(str(titulo))
                if resumo is None:
                    return None
            titulo = resumo.get("title") or termo
        except Exception:
            # Sem rede o robo simplesmente NAO SABE - que e uma resposta
            # honesta. Derrubar a conversa por causa disso seria trocar
            # "nao sei" por silencio.
            logger.warning("internet: consulta a %r falhou", termo, exc_info=True)
            return None

        extrato = (resumo or {}).get("extract") or ""
        if not extrato.strip():
            return None

        titulo_final = (resumo.get("title") or titulo).strip()
        if not parece_relacionado(termo, titulo_final):
            # A BUSCA POR TITULO ACHA QUALQUER COISA. Medido em 07/08, com o
            # robo respondendo em producao:
            #
            #     odiando                 -> "Odido"
            #     graficos (em cinematica) -> "Graficos isometricos em videojogos"
            #     cor do ceu              -> "Cor dos cabelos"
            #
            # Nao achar e uma resposta honesta; responder com confianca sobre
            # o assunto errado nao e - e e pior num robo que ENSINA, porque
            # quem esta aprendendo nao tem como desconfiar.
            logger.info(
                "internet: descartado - procurei %r e veio %r", termo, titulo_final
            )
            return None

        return Achado(
            titulo=(resumo.get("title") or titulo).strip(),
            trecho=_encurtar(extrato),
            url=((resumo.get("content_urls") or {}).get("desktop") or {}).get("page", ""),
        )
