"""Puxar conversa com calma (2026-11-17) - orion/mission/iniciativa.py."""
from __future__ import annotations

import asyncio
import itertools
import random
import time

import pytest

from orion.kernel.event_bus import EventBus, Evento
from orion.mission.iniciativa import PuxarConversa

FAMILIA = [
    {"nome": "João Paulo", "relacao": "criador", "descricao": "meu criador"},
    {"nome": "Kamal", "relacao": "irmao", "descricao": "tem 3 anos",
     "gostos": ["Transformers (o Optimus Prime)", "Peppa Pig"]},
]


class _Achado:
    def __init__(self, texto):
        self._texto = texto

    def para_falar(self):
        return self._texto


class _Cena:
    """Relogio controlado + tudo que a iniciativa chama, gravado."""

    def __init__(self, hora=15, **kwargs):
        self.t = 1000.0
        self.falas: list[str] = []
        self.sessoes = 0
        self.pedidos: list[str] = []
        self.historico: list[tuple[str, str]] = []
        self.buscas: list[str] = []
        self.hora = hora
        self.resposta_ia: str | None = "Kamal, quer ouvir uma historinha do Optimus Prime?"

        async def falar(texto):
            self.falas.append(texto)

        def abrir_sessao():
            self.sessoes += 1

        async def compor(pedido):
            self.pedidos.append(pedido)
            if self.resposta_ia is None:
                raise TimeoutError("IA fora")
            return self.resposta_ia

        async def internet(termo):
            self.buscas.append(termo)
            if "tempo" in termo:
                return _Achado("Segundo o Open-Meteo, em Barreiras agora faz 31 graus.")
            return None

        self.bus = EventBus()
        self.iniciativa = PuxarConversa(
            self.bus,
            falar=falar,
            abrir_sessao=abrir_sessao,
            compor=compor,
            familia=FAMILIA,
            consultar_internet=internet,
            registrar_no_historico=lambda u, r: self.historico.append((u, r)),
            agora=lambda: self.t,
            relogio=lambda: time.struct_time((2026, 11, 17, self.hora, 0, 0, 0, 321, 0)),
            sorteio=random.Random(0),
            **kwargs,
        )

    async def ver(self, nome, por_s, passo=1.0):
        """A visao reconhece `nome` a cada `passo` segundos por `por_s`."""
        fim = self.t + por_s
        while self.t < fim:
            await self.iniciativa._ao_ver(Evento("vision.person_recognized", {"nome": nome}))
            self.t += passo
        await self.iniciativa._ao_ver(Evento("vision.person_recognized", {"nome": nome}))

    async def conversaram(self):
        await self.iniciativa._ao_conversar(Evento("voice.response_finished", {}))


@pytest.mark.asyncio
async def test_quem_ficou_em_silencio_ouve_uma_pergunta_e_ele_escuta():
    cena = _Cena()
    cena.t += 300  # calma desde o boot
    await cena.ver("Kamal", 25)

    assert await cena.iniciativa.tentar() == "Kamal"
    assert cena.falas == ["Kamal, quer ouvir uma historinha do Optimus Prime?"]
    assert cena.sessoes == 1, "depois da pergunta ele tem que ESCUTAR sem pedir o nome"
    # o "sim" do Kamal so faz sentido se a IA da conversa souber o que foi perguntado
    assert cena.historico and cena.historico[0][1] == cena.falas[0]
    # os gostos dele vao para a IA
    assert "Optimus Prime" in cena.pedidos[0] and "Peppa Pig" in cena.pedidos[0]


@pytest.mark.asyncio
async def test_quem_so_passou_nao_e_puxado_para_conversa():
    cena = _Cena()
    cena.t += 300
    await cena.ver("Kamal", 10)  # menos que os 20 s de presenca
    assert await cena.iniciativa.tentar() is None
    assert cena.falas == []


@pytest.mark.asyncio
async def test_logo_depois_de_uma_conversa_ele_fica_quieto():
    cena = _Cena()
    cena.t += 300
    await cena.conversaram()
    await cena.ver("João Paulo", 30)
    assert await cena.iniciativa.tentar() is None  # 30 s depois, nao 240


@pytest.mark.asyncio
async def test_com_calma_uma_vez_e_depois_espera():
    cena = _Cena()
    cena.t += 300
    await cena.ver("Kamal", 25)
    assert await cena.iniciativa.tentar() == "Kamal"
    await cena.ver("Kamal", 60)
    assert await cena.iniciativa.tentar() is None  # intervalo de 15 min
    assert len(cena.falas) == 1


@pytest.mark.asyncio
async def test_de_madrugada_nunca():
    cena = _Cena(hora=23, horario_silencio=(22, 7))
    cena.t += 300
    await cena.ver("João Paulo", 25)
    assert await cena.iniciativa.tentar() is None


@pytest.mark.asyncio
async def test_falando_ou_ouvindo_alguem_ele_nao_interrompe():
    cena = _Cena()
    cena.t += 300
    await cena.ver("João Paulo", 25)
    await cena.iniciativa._ao_mudar_voz(Evento("voice.status", {"estado": "SPEAKING"}))
    assert await cena.iniciativa.tentar() is None


@pytest.mark.asyncio
async def test_adulto_pode_ouvir_o_clima_com_a_fonte():
    cena = _Cena()
    cena.resposta_ia = None  # IA fora: a frase de reserva tem que sair mesmo assim
    cena.iniciativa._sorteio = random.Random(1)
    cena.t += 300
    await cena.ver("João Paulo", 25)

    motivos = await cena.iniciativa._motivos("João Paulo")
    tipos = {m.tipo for m in motivos}
    assert {"curiosidade", "aula", "clima"} <= tipos
    clima = next(m for m in motivos if m.tipo == "clima")
    assert clima.fato.startswith("Segundo o Open-Meteo")  # a fonte vai junto
    assert "noticia" not in tipos  # a internet nao achou: a oferta nao existe

    assert await cena.iniciativa.tentar() == "João Paulo"
    assert cena.falas and cena.falas[0].startswith("João Paulo,")


@pytest.mark.asyncio
async def test_crianca_nao_recebe_noticia_e_nem_internet():
    cena = _Cena()
    tipos = {m.tipo for m in await cena.iniciativa._motivos("Kamal")}
    assert tipos == {"historinha", "brincadeira"}
    assert cena.buscas == []


@pytest.mark.asyncio
async def test_musica_e_desenho_so_quando_ele_sabe_mostrar():
    """Oferecer o que nao cumpre e a promessa vazia."""
    sem = _Cena()
    tipos_sem = {m.tipo for m in await sem.iniciativa._motivos("Kamal")}
    assert "desenho" not in tipos_sem and "musica" not in tipos_sem
    assert "musica" not in {m.tipo for m in await sem.iniciativa._motivos("João Paulo")}

    com = _Cena(pode_tocar_musica=True, pode_mostrar_video=True)
    assert {"desenho", "musica"} <= {m.tipo for m in await com.iniciativa._motivos("Kamal")}
    tipos_adulto = {m.tipo for m in await com.iniciativa._motivos("João Paulo")}
    assert "musica" in tipos_adulto and "desenho" not in tipos_adulto


@pytest.mark.asyncio
async def test_varia_o_assunto_com_a_mesma_pessoa():
    cena = _Cena(intervalo_s=0, por_pessoa_s=0, calma_s=0)
    tipos = []
    for _ in range(4):
        await cena.ver("Kamal", 25)
        await cena.iniciativa.tentar()
        tipos.append(cena.iniciativa._ultimo_tipo["Kamal"])
    assert all(a != b for a, b in itertools.pairwise(tipos)), tipos


@pytest.mark.asyncio
async def test_marcador_de_acao_nao_vai_para_o_alto_falante():
    cena = _Cena()
    cena.resposta_ia = "#acao:olhar_frente\nKamal, quer ouvir uma historinha?"
    cena.t += 300
    await cena.ver("Kamal", 25)
    await cena.iniciativa.tentar()
    assert "#acao" not in cena.falas[0]


@pytest.mark.asyncio
async def test_vigia_roda_sem_parar_mesmo_com_erro():
    cena = _Cena()

    async def quebra():
        raise RuntimeError("boom")

    cena.iniciativa.tentar = quebra
    tarefa = asyncio.create_task(cena.iniciativa.vigiar(intervalo_s=0.01))
    await asyncio.sleep(0.05)
    assert not tarefa.done()
    tarefa.cancel()


@pytest.mark.asyncio
async def test_voz_abre_a_sessao_sem_o_nome():
    """VoiceCore.abrir_sessao: a proxima volta escuta direto, e fecha no silencio."""
    pytest.importorskip("numpy")
    pytest.importorskip("sounddevice")
    pytest.importorskip("faster_whisper")
    pytest.importorskip("piper")
    from orion.voice.voice_core import VoiceCore

    bus = EventBus()
    tarefa = asyncio.create_task(bus.iniciar())
    fins = []
    bus.subscribe("voice.session_ended", lambda e: fins.append(1))
    respostas = []

    class _T:
        def __init__(self):
            self.textos = ["quero sim"]

        async def transcrever(self, audio):
            return self.textos.pop(0) if self.textos else ""

    class _S:
        async def falar(self, texto):
            pass

    async def processar(texto):
        respostas.append(texto)
        return "Era uma vez o Optimus Prime..."

    async def gravar(duracao):
        return object()

    voz = VoiceCore(
        bus,
        indice_microfone=0,
        transcritor=_T(),
        sintetizador=_S(),
        processar_comando=processar,
        gravar_audio=gravar,
        assentamento_pos_fala_s=0.0,
    )
    voz.abrir_sessao()
    await voz.ciclo_uma_vez()
    await bus.aguardar_fila_vazia()
    assert respostas == ["quero sim"], "a resposta da pessoa tem que chegar sem o 'Atom'"
    assert fins == [1]
    # e e uma vez so: a volta seguinte volta a exigir o nome
    assert voz._sessao_pedida is False
    bus.parar()
    await tarefa


# ---------- revisao 17/11 ----------


@pytest.mark.asyncio
async def test_chegou_perto_e_fala_na_hora(monkeypatch):
    """C1: o Pi avisa "cheguei perto" e ninguem escutava - ele chegava mudo.
    Agora ele fala na hora, sem a espera de calma (foi la para conversar)."""
    from orion.kernel import tarefas

    disparadas = []
    monkeypatch.setattr(tarefas, "disparar", lambda coro, nome: disparadas.append(coro))
    cena = _Cena()
    await cena.conversaram()  # conversa agora mesmo: a calma barraria
    await cena.ver("Kamal", 2)
    assert cena.iniciativa.candidato() is None

    # PELO BARRAMENTO, e nao chamando a funcao: o defeito era ninguem ESCUTAR
    tarefa_bus = asyncio.create_task(cena.bus.iniciar())
    await cena.bus.publish("navigation.chegou_perto", {"resultado": "chegou"})
    await cena.bus.aguardar_fila_vazia()
    cena.bus.parar()
    await tarefa_bus
    assert len(disparadas) == 1
    assert await disparadas[0] == "Kamal"
    assert cena.falas and cena.sessoes == 1
    # uma vez so: a janela fecha depois de falar
    assert cena.iniciativa.candidato() is None


@pytest.mark.asyncio
async def test_chegada_que_nao_deu_certo_nao_fala(monkeypatch):
    from orion.kernel import tarefas

    disparadas = []
    monkeypatch.setattr(tarefas, "disparar", lambda coro, nome: disparadas.append(coro))
    cena = _Cena()
    for resultado in ("desistiu", "interrompido", "recente", "ocupado"):
        await cena.iniciativa._ao_chegar_perto(
            Evento("navigation.chegou_perto", {"resultado": resultado})
        )
    assert disparadas == []


@pytest.mark.asyncio
async def test_chegou_de_madrugada_continua_quieto(monkeypatch):
    from orion.kernel import tarefas

    monkeypatch.setattr(tarefas, "disparar", lambda coro, nome: coro.close())
    cena = _Cena(hora=23, horario_silencio=(22, 7))
    await cena.ver("Kamal", 2)
    chegou = Evento("navigation.chegou_perto", {"resultado": "chegou"})
    await cena.iniciativa._ao_chegar_perto(chegou)
    assert cena.iniciativa.candidato() is None


def test_pedido_da_iniciativa_nao_entra_no_historico_da_conversa():
    """P1: o pedido interno entrava no historico como fala de alguem."""
    from pathlib import Path

    fonte = (Path(__file__).resolve().parents[2] / "tools" / "conversar_jarvis.py").read_text(
        encoding="utf-8"
    )
    trecho = fonte[fonte.index("async def _compor_iniciativa"):][:600]
    assert "usar_historico=False" in trecho


@pytest.mark.asyncio
async def test_com_musica_ou_desenho_tocando_ele_fica_quieto():
    # Consolidacao 17/11: falar por cima do desenho do Kamal (e abrir o
    # microfone com a musica alta) era o que a segunda revisao apontou.
    tocando = {"agora": True}
    cena = _Cena(som_ocupado=lambda: tocando["agora"])
    cena.t += 300
    await cena.ver("João Paulo", 25)
    assert await cena.iniciativa.tentar() is None
    assert cena.falas == []
    tocando["agora"] = False
    assert await cena.iniciativa.tentar() == "João Paulo"
