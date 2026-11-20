"""O roteador da internet (2026-11-15): clima, noticias e busca geral.

Nenhum teste toca a rede: o cliente e injetado, como em test_internet.py. O
que eles guardam: cada pedido vai para a fonte certa, e TODA resposta sai com
a procedencia colada - a regra do modulo.
"""

import pytest

from orion.mission.internet import (
    ConsultaInternet,
    cidade_do_pedido,
    descrever_tempo,
    tipo_de_busca,
)


class _Resposta:
    def __init__(self, dados=None, texto="", status=200):
        self._dados, self.text, self.status_code = dados, texto, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._dados


class _Cliente:
    """Responde por pedaco de URL, e registra o que foi pedido."""

    def __init__(self, por_url: dict):
        self._por_url = por_url
        self.pedidos: list[str] = []

    def _achar(self, url):
        self.pedidos.append(url)
        for pedaco, resposta in self._por_url.items():
            if pedaco in url:
                return resposta
        return _Resposta({}, status=404)

    async def get(self, url, params=None):
        return self._achar(url)

    async def post(self, url, json=None):
        return self._achar(url)


@pytest.mark.parametrize(
    "pedido,tipo",
    [
        ("vai chover em Campinas?", "clima"),
        ("previsão do tempo", "clima"),
        ("temperatura de hoje em Campinas", "clima"),
        ("temperatura de fusão do ferro", "geral"),
        ("notícias de hoje", "noticias"),
        ("Lidar", "geral"),
    ],
)
def test_cada_pedido_vai_para_a_fonte_certa(pedido, tipo):
    assert tipo_de_busca(pedido) == tipo


@pytest.mark.parametrize(
    "pedido,cidade",
    [
        ("vai chover em Campinas?", "campinas"),
        ("qual a temperatura de hoje em Campinas", "campinas"),
        ("vai chover no Rio de Janeiro", "rio de janeiro"),
        ("previsão do tempo", ""),
        ("vai chover de tarde", ""),
    ],
)
def test_cidade_sai_do_pedido(pedido, cidade):
    assert cidade_do_pedido(pedido) == cidade


GEO = {"results": [{"name": "Campinas", "latitude": -22.9, "longitude": -47.06}]}
PREVISAO = {
    "current": {"temperature_2m": 24.4, "weather_code": 61},
    "daily": {
        "temperature_2m_max": [29.2],
        "temperature_2m_min": [18.1],
        "precipitation_probability_max": [80],
    },
}


@pytest.mark.asyncio
async def test_clima_responde_com_numero_e_fonte():
    consulta = ConsultaInternet(
        cliente=_Cliente({"geocoding": _Resposta(GEO), "forecast": _Resposta(PREVISAO)}),
        chave_tavily="",
    )

    achado = await consulta.consultar("vai chover em Campinas?")

    assert achado.fonte == "Open-Meteo"
    assert achado.para_falar() == (
        "Segundo o Open-Meteo, em Campinas agora faz 24 graus, chovendo; hoje a "
        "maxima e 29 e a minima 18, com 80% de chance de chuva."
    )


@pytest.mark.asyncio
async def test_clima_sem_cidade_usa_a_da_casa_e_sem_ela_nao_chuta():
    cliente = _Cliente({"geocoding": _Resposta(GEO), "forecast": _Resposta(PREVISAO)})
    com_casa = ConsultaInternet(cliente=cliente, cidade_padrao="Campinas", chave_tavily="")
    sem_casa = ConsultaInternet(cliente=cliente, chave_tavily="")

    assert (await com_casa.consultar("previsão do tempo")) is not None
    assert (await sem_casa.consultar("previsão do tempo")) is None


RSS = """<?xml version="1.0"?><rss><channel><title>Agência Brasil</title>
<item><title>Manchete um</title><link>https://ab.br/1</link></item>
<item><title>Manchete dois</title><link>https://ab.br/2</link></item>
<item><title>Manchete tres</title><link>https://ab.br/3</link></item>
<item><title>Manchete quatro</title><link>https://ab.br/4</link></item>
</channel></rss>"""


@pytest.mark.asyncio
async def test_casa_com_coordenadas_nao_depende_da_busca_de_cidade():
    """Medido 15/11: a busca de cidade nao respondeu; a previsao sim."""
    cliente = _Cliente({"forecast": _Resposta(PREVISAO)})
    consulta = ConsultaInternet(
        cliente=cliente, cidade_padrao="Campinas", casa=(-22.9, -47.06), chave_tavily=""
    )

    achado = await consulta.consultar("vai chover hoje?")

    assert achado.trecho.startswith("em Campinas agora faz 24 graus")
    assert not any("geocoding" in url for url in cliente.pedidos)


@pytest.mark.asyncio
async def test_noticias_tres_manchetes_e_o_jornal_dito():
    consulta = ConsultaInternet(
        cliente=_Cliente({"feed.xml": _Resposta(texto=RSS)}), chave_tavily=""
    )

    achado = await consulta.consultar("notícias de hoje")

    assert achado.para_falar().startswith("Segundo a Agência Brasil, as manchetes")
    assert "Manchete um; Manchete dois; Manchete tres." in achado.trecho
    assert "quatro" not in achado.trecho
    assert achado.url == "https://ab.br/1"


@pytest.mark.asyncio
async def test_jornal_fora_do_ar_passa_para_o_proximo():
    consulta = ConsultaInternet(
        cliente=_Cliente({"g1.globo": _Resposta(texto=RSS)}), chave_tavily=""
    )
    assert (await consulta.consultar("manchetes")) is not None


TAVILY = {
    "answer": "O Kismet foi um robo social criado no MIT nos anos 1990.",
    "results": [{"title": "Kismet", "url": "https://www.mit.edu/kismet", "content": "..."}],
}


@pytest.mark.asyncio
async def test_sem_verbete_e_com_chave_vai_a_busca_geral_e_diz_o_site():
    consulta = ConsultaInternet(
        cliente=_Cliente({"tavily": _Resposta(TAVILY)}), chave_tavily="chave-de-teste"
    )

    achado = await consulta.consultar("robo Kismet do MIT")

    assert achado.para_falar().startswith("Segundo uma busca na internet (mit.edu), O Kismet")


@pytest.mark.asyncio
async def test_sem_chave_nao_ha_busca_geral():
    cliente = _Cliente({"tavily": _Resposta(TAVILY)})
    consulta = ConsultaInternet(cliente=cliente, chave_tavily="")

    assert await consulta.consultar("robo Kismet do MIT") is None
    assert not any("tavily" in url for url in cliente.pedidos)


def test_codigo_desconhecido_do_tempo_nao_inventa():
    assert descrever_tempo(None) == "sem descrição do tempo"
    assert descrever_tempo(0) == "com ceu limpo"
