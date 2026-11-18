"""Musica e desenho (2026-11-17): midia.py (o que tocar), tocador.py (o rosto
toca), os gatilhos sem IA e o planner. Sem mpv e sem rede: tudo injetado."""
from __future__ import annotations

import asyncio
import json

import pytest

from orion.display.tocador import TOPICO, TocadorMidia, comando_mpv
from orion.kernel.event_bus import EventBus, Evento
from orion.mission import mission_planner as mp
from orion.mission.comando_local import casar
from orion.mission.midia import SOM_OCUPADO_MAX_S, ControleMidia

DESENHOS = [
    {
        "nome": "Peppa Pig",
        "apelidos": ["Peppa", "Pepa"],
        "url": "https://www.youtube.com/playlist?list=PEPPA",
    },
    {
        "nome": "Transformers",
        "apelidos": ["Optimus Prime", "Optimus"],
        "url": "https://www.youtube.com/playlist?list=OPTIMUS",
    },
]


async def _controle(**kwargs):
    bus = EventBus()
    publicados: list[dict] = []
    bus.subscribe(TOPICO, lambda e: publicados.append(dict(e.dados)))
    tarefa = asyncio.create_task(bus.iniciar())
    controle = ControleMidia(bus, **kwargs)
    return bus, tarefa, controle, publicados


async def _fim(bus, tarefa):
    await bus.aguardar_fila_vazia()
    bus.parar()
    await tarefa


# ---------------------------------------------------------------- midia.py


@pytest.mark.asyncio
async def test_musica_por_busca_com_cinco_resultados_para_o_pula():
    bus, tarefa, controle, publicados = await _controle()
    fala = await controle.executar("tocar_musica", "Roberto Carlos")
    await _fim(bus, tarefa)
    assert fala == "Vou tocar Roberto Carlos, do YouTube."
    assert publicados[0]["alvo"] == "ytdl://ytsearch5:Roberto Carlos"
    assert publicados[0]["tipo"] == "musica"


@pytest.mark.asyncio
async def test_toca_uma_musica_sem_dizer_qual():
    bus, tarefa, controle, publicados = await _controle()
    await controle.executar("tocar_musica", "")
    await _fim(bus, tarefa)
    assert publicados[0]["alvo"] == "ytdl://ytsearch5:musicas animadas"


@pytest.mark.asyncio
async def test_desenho_so_da_lista_do_dono():
    """Kamal tem 3 anos: o que ele ve e o pai que escolhe, nao uma busca."""
    bus, tarefa, controle, publicados = await _controle(desenhos=DESENHOS)
    fala = await controle.executar("mostrar_desenho", "o optimus prime")
    assert fala == "Vamos ver Transformers!"
    recusa = await controle.executar("mostrar_desenho", "um video de terror")
    await _fim(bus, tarefa)
    assert "ainda nao posso mostrar" in recusa and "Peppa Pig" in recusa
    assert [p["alvo"] for p in publicados] == ["https://www.youtube.com/playlist?list=OPTIMUS"]
    assert publicados[0]["tipo"] == "video" and publicados[0]["aleatorio"] is True


@pytest.mark.asyncio
async def test_sem_lista_ele_diz_que_nao_tem_desenho_liberado():
    bus, tarefa, controle, publicados = await _controle(desenhos=[])
    fala = await controle.executar("mostrar_desenho", "Peppa")
    await _fim(bus, tarefa)
    assert "Ainda nao tenho desenho liberado" in fala
    assert publicados == []
    assert controle.pode_mostrar_video is False


@pytest.mark.asyncio
async def test_desenho_sem_link_nao_entra_na_lista():
    bus, tarefa, controle, _ = await _controle(desenhos=[{"nome": "Peppa Pig", "url": ""}])
    await _fim(bus, tarefa)
    assert controle.pode_mostrar_video is False


@pytest.mark.asyncio
async def test_chamar_o_nome_abaixa_e_o_fim_da_conversa_devolve():
    bus, tarefa, controle, publicados = await _controle()
    await controle._ao_chamarem(Evento("voice.wake_detected", {}))  # nada tocando
    await controle.executar("tocar_musica", "forro")
    await controle._ao_chamarem(Evento("voice.wake_detected", {}))
    await controle._ao_fim_da_conversa(Evento("voice.session_ended", {}))
    await _fim(bus, tarefa)
    assert [p["acao"] for p in publicados] == ["tocar", "abaixar", "voltar"]
    assert publicados[1]["volume"] == 15


@pytest.mark.asyncio
async def test_parar_e_pular_dizem_a_verdade():
    bus, tarefa, controle, publicados = await _controle()
    assert await controle.executar("pular") == "Nao tem nada tocando agora."
    assert await controle.executar("parar") == "Nao tem nada tocando agora."
    await controle.executar("tocar_musica", "samba")
    assert await controle.executar("pular") == "Pulando."
    assert await controle.executar("parar") == "Pronto, parei."
    await _fim(bus, tarefa)
    assert [p["acao"] for p in publicados] == ["parar", "tocar", "pular", "parar"]



@pytest.mark.asyncio
async def test_som_ocupado_enquanto_toca_e_nao_para_sempre():
    # A iniciativa fica quieta enquanto toca; mas o rosto nao avisa quando a
    # musica acaba sozinha, entao "ocupado" tem prazo.
    t = {"agora": 0.0}
    bus, tarefa, controle, _ = await _controle(agora=lambda: t["agora"])
    assert not controle.ocupando_o_som
    await controle.executar("tocar_musica", "samba")
    assert controle.ocupando_o_som
    t["agora"] = SOM_OCUPADO_MAX_S + 1
    assert not controle.ocupando_o_som
    await controle.executar("tocar_musica", "forro")
    assert controle.ocupando_o_som
    await controle.executar("parar")
    assert not controle.ocupando_o_som
    await _fim(bus, tarefa)

# ---------------------------------------------------------------- tocador.py


class _Processo:
    def __init__(self, comando):
        self.comando = comando
        self.vivo = True

    def poll(self):
        return None if self.vivo else 0

    def terminate(self):
        self.vivo = False

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.vivo = False


APROVADOS = frozenset({"https://youtu.be/abc", "https://youtu.be/a"})


def _tocador(aprovados=APROVADOS):
    lancados: list[_Processo] = []
    ipc: list[list] = []

    def lancar(comando):
        lancados.append(_Processo(comando))
        return lancados[-1]

    tocador = TocadorMidia(lancar=lancar, enviar_ipc=ipc.append, videos_aprovados=aprovados)
    return tocador, lancados, ipc


def test_video_em_tela_cheia_e_musica_so_som():
    tocador, lancados, _ = _tocador()
    tocador.ao_evento(TOPICO, {"acao": "tocar", "tipo": "musica", "alvo": "ytdl://ytsearch5:x"})
    assert "--no-video" in lancados[0].comando and not tocador.video_na_tela
    tocador.ao_evento(
        TOPICO, {"acao": "tocar", "tipo": "video", "alvo": "https://youtu.be/abc", "aleatorio": 1}
    )
    assert lancados[0].vivo is False, "uma coisa tocando por vez"
    assert "--fs" in lancados[1].comando and "--shuffle" in lancados[1].comando
    assert tocador.video_na_tela  # o rosto nao se traz de volta por cima do desenho


def test_so_toca_youtube_e_o_endereco_nunca_vira_opcao_do_mpv():
    assert comando_mpv({"alvo": "/etc/passwd"}) is None
    assert comando_mpv({"alvo": "--script=/tmp/x.lua"}) is None
    assert comando_mpv({"alvo": "https://evil.example/https://youtu.be/"}) is None
    comando = comando_mpv({"alvo": "https://youtu.be/abc"})
    assert comando[-2:] == ["--", "https://youtu.be/abc"]


def test_pular_abaixar_e_voltar_pelo_ipc_do_mpv():
    tocador, _, ipc = _tocador()
    tocador.ao_evento(TOPICO, {"acao": "pular"})  # nada tocando: nada a mandar
    assert ipc == []
    tocador.ao_evento(
        TOPICO, {"acao": "tocar", "tipo": "musica", "alvo": "ytdl://ytsearch5:x", "volume": 60}
    )
    tocador.ao_evento(TOPICO, {"acao": "abaixar", "volume": 15})
    tocador.ao_evento(TOPICO, {"acao": "voltar"})
    tocador.ao_evento(TOPICO, {"acao": "pular"})
    assert ipc == [
        ["set_property", "volume", 15],
        ["set_property", "volume", 60],
        ["playlist-next", "force"],
    ]
    json.dumps({"command": ipc[0]})  # vai inteiro como JSON


def test_quando_o_mpv_acaba_o_rosto_volta():
    tocador, lancados, _ = _tocador()
    tocador.ao_evento(TOPICO, {"acao": "tocar", "tipo": "video", "alvo": "https://youtu.be/a"})
    lancados[0].vivo = False  # o desenho acabou sozinho
    tocador.tique()
    assert not tocador.video_na_tela and not tocador.tocando


def test_mpv_ausente_nao_derruba_o_rosto():
    def lancar(comando):
        raise FileNotFoundError("mpv")

    tocador = TocadorMidia(lancar=lancar, enviar_ipc=lambda c: None, videos_aprovados=APROVADOS)
    tocador.ao_evento(TOPICO, {"acao": "tocar", "tipo": "video", "alvo": "https://youtu.be/a"})
    assert not tocador.tocando


# ---------------------------------------------------------------- gatilhos sem IA


@pytest.mark.parametrize(
    "fala, acao, argumento",
    [
        ("Atom, toca uma musica", "tocar_musica", ""),
        ("toca uma musica do Roberto Carlos", "tocar_musica", "roberto carlos"),
        ("bota um desenho", "mostrar_desenho", ""),
        ("coloca o desenho da Peppa", "mostrar_desenho", "peppa"),
        ("pula o anuncio", "pular_midia", ""),
        ("proxima musica", "pular_midia", ""),
        ("desliga a musica", "parar_midia", ""),
    ],
)
def test_pedidos_de_midia_sem_ia(fala, acao, argumento):
    casamento = casar(fala)
    assert casamento is not None and casamento.acao.nome == acao
    assert casamento.argumento == argumento


def test_quero_ver_sem_desenho_nao_vira_video():
    casamento = casar("quero ver voce dancar")
    assert casamento is None or casamento.acao.nome != "mostrar_desenho"


# ---------------------------------------------------------------- planner


class _IaQueNaoDeviaSerChamada:
    async def responder(self, texto, contexto=None, **kwargs):
        raise AssertionError("nao devia chamar a IA")

    async def responder_em_frases(self, texto, contexto=None, **kwargs):
        raise AssertionError("nao devia chamar a IA")
        yield  # pragma: no cover


class _MidiaFalsa:
    def __init__(self):
        self.feitos: list[tuple[str, str]] = []
        self.paradas = 0

    async def executar(self, acao, argumento=""):
        self.feitos.append((acao, argumento))
        return f"feito: {acao}"

    async def parar(self):
        self.paradas += 1


@pytest.mark.asyncio
async def test_o_sim_a_pergunta_da_musica_toca_e_diz_o_que_fez():
    """'Quer ouvir uma musica?' 'Sim' - nao ha vocabulario de musica no 'sim'."""
    midia = _MidiaFalsa()
    planner = mp.MissionPlanner(_IaQueNaoDeviaSerChamada(), controlar_midia=midia)
    fala = await planner._cumprir_acao_pedida("#acao:tocar_musica forro\nClaro!", "sim")
    assert midia.feitos == [("tocar_musica", "forro")]
    assert fala == "feito: tocar_musica"


@pytest.mark.asyncio
async def test_sem_controle_de_midia_ele_diz_que_nao_consegue():
    planner = mp.MissionPlanner(_IaQueNaoDeviaSerChamada())
    fala = await planner._cumprir_acao_pedida("#acao:tocar_musica forro", "toca forro")
    assert "nao consigo" in fala.lower() or "Ainda nao" in fala


@pytest.mark.asyncio
async def test_pare_tambem_para_a_musica():
    enviados = []

    async def hw(comando, parametros=None):
        enviados.append(comando)

    midia = _MidiaFalsa()
    planner = mp.MissionPlanner(
        _IaQueNaoDeviaSerChamada(), enviar_comando_hardware=hw, controlar_midia=midia
    )
    await planner.processar("Atom, para!")
    assert enviados[:1] == ["STOP"]
    assert midia.paradas == 1, "parar as rodas e deixar a musica seria obedecer pela metade"


class _IaSemCota:
    """A cota acabou (500/dia): a IA responde SEM_IA e o caminho local assume."""

    async def responder(self, texto, contexto=None, **kwargs):
        return mp.SEM_IA


@pytest.mark.asyncio
async def test_toca_uma_musica_funciona_com_a_ia_fora():
    midia = _MidiaFalsa()
    planner = mp.MissionPlanner(_IaSemCota(), controlar_midia=midia)
    fala = await planner.processar("toca uma musica do Roberto Carlos")
    assert midia.feitos == [("tocar_musica", "roberto carlos")]
    assert fala == "feito: tocar_musica"


# ---------------------------------------------------------------- revisao 17/11


def test_video_fora_da_lista_e_recusado_no_proprio_tocador():
    """Y1: a regra do Kamal valia so no midia.py; o tocador aceitava video de
    busca livre de quem mandasse o evento."""
    tocador, lancados, _ = _tocador()
    for alvo in ("ytdl://ytsearch5:qualquer coisa", "https://www.youtube.com/watch?v=outro"):
        tocador.ao_evento(TOPICO, {"acao": "tocar", "tipo": "video", "alvo": alvo})
    assert lancados == []
    # musica (so som) continua por busca
    tocador.ao_evento(TOPICO, {"acao": "tocar", "tipo": "musica", "alvo": "ytdl://ytsearch5:samba"})
    assert len(lancados) == 1


def test_sem_lista_nenhum_video():
    tocador, lancados, _ = _tocador(aprovados=frozenset())
    tocador.ao_evento(TOPICO, {"acao": "tocar", "tipo": "video", "alvo": "https://youtu.be/abc"})
    assert lancados == []


@pytest.mark.parametrize(
    "alvo",
    [
        "https://www.youtube.com/redirect?q=https://site.ruim",
        "https://youtube.com.site-ruim.com/watch?v=x",
        "http://www.youtube.com/watch?v=x",
        "https://youtube.com@site-ruim.com/x",
    ],
)
def test_endereco_conferido_pelo_site_e_nao_pelo_comeco_do_texto(alvo):
    """Y2: o prefixo de texto deixava passar o redirecionador do YouTube."""
    assert comando_mpv({"tipo": "musica", "alvo": alvo}) is None


def test_lista_de_desenhos_lida_da_config(tmp_path):
    from orion.display.tocador import urls_aprovadas_da_config

    config = tmp_path / "orion.yaml"
    linhas = [
        "midia:",
        "  desenhos:",
        "    - nome: Peppa",
        "      url: https://youtu.be/abc",
        "    - nome: sem link",
    ]
    config.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    assert urls_aprovadas_da_config(config) == frozenset({"https://youtu.be/abc"})
    assert urls_aprovadas_da_config(tmp_path / "nao-existe.yaml") == frozenset()
