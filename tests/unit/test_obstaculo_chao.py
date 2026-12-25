"""Obstaculo no chao pela camera (2026-11-14).

O detector e provado nas FOTOS REAIS da casa (tests/fixtures/chao/, tiradas
com a cabeca a -25 graus em 14/11): piso branco brilhante com rejunte marrom,
reflexo de lampada, migalhas - e o pano roxo e o tapete enrolado. A vigia e
provada com detector e IA falsos: so pergunta quando confirma algo perto, uma
vez por obstaculo, sem travar o laco da visao, e so para se a IA mandar.
"""
import asyncio
from pathlib import Path

import cv2
import numpy as np
import pytest

from orion.vision.obstaculo_chao import Achado, DetectorChao, VigiaChao, lado_do_obstaculo
from orion.vision import obstaculo_chao as oc

FOTOS = Path(__file__).resolve().parents[1] / "fixtures" / "chao"


def _foto(nome):
    imagem = cv2.imread(str(FOTOS / nome))
    assert imagem is not None, f"fixture {nome} sumiu"
    return imagem


def test_piso_limpo_com_rejunte_e_reflexo_nao_tem_nada_perto():
    """chao_0: so piso, rejunte, reflexo e migalhas - nada pode chegar perto."""
    achados = DetectorChao().analisar(_foto("chao_0.jpg"))
    assert not [a for a in achados if a.base >= 0.5], achados


def test_rejunte_grosso_perto_da_camera_nao_e_obstaculo():
    """chao_-30: o rejunte perto da camera engrossa (~12 px) e chega ate a
    borda de baixo - era o falso positivo do prototipo. O pano roxo, longe
    (no alto), continua acusado."""
    achados = DetectorChao().analisar(_foto("chao_-30.jpg"))
    assert not [a for a in achados if a.base >= 0.72], achados
    assert any(a.base < 0.6 and a.x < 0.3 for a in achados), "o pano roxo sumiu"


def test_tapete_enrolado_perto_e_acusado_no_corredor():
    """tapete: o que o LiDAR nao ve e o dono mostrou na foto de 14/11."""
    achados = DetectorChao().analisar(_foto("tapete_perto.jpg"))
    assert any(a.no_corredor and a.base >= 0.72 for a in achados), achados


def test_algo_em_cima_da_faixa_de_referencia_ainda_e_acusado():
    """O obstaculo cobre a propria referencia (muito perto): sem a memoria do
    piso, o detector tomaria o obstaculo por chao e veria nada."""
    d = DetectorChao()
    piso = np.full((480, 640, 3), 200, np.uint8)
    d.analisar(piso)  # aprende o piso
    coberto = piso.copy()
    coberto[380:, :] = (40, 30, 120)  # pano escuro cobrindo a faixa de baixo
    assert any(a.base >= 0.92 for a in d.analisar(coberto))


PLANO_PADRAO = "PLANO:\n1. GIRAR 45 DIREITA\n2. ANDAR 20\n3. PARAR\nOBJETO: tapete enrolado"


@pytest.mark.parametrize("texto, tipo, lado, passos", [
    ("PLANO:\n1. GIRAR 45 DIREITA\n2. ANDAR 20\n3. PARAR\nOBJETO: caixa de papelao",
     "plano", "DIREITA", [("GIRAR", 45, "DIREITA"), ("ANDAR", 20), ("PARAR",)]),
    ("PLANO:\n1. GIRAR 30 ESQUERDA\n2. ANDAR 10\nOBJETO: fio",
     "plano", "ESQUERDA", [("GIRAR", 30, "ESQUERDA"), ("ANDAR", 10)]),
    ("PLANO: NENHUM\nOBJETO: parede", "nenhum", None, []),
])
def test_ler_plano_valido(texto, tipo, lado, passos):
    from orion.vision.obstaculo_chao import _ler_plano
    p = _ler_plano(texto)
    assert (p.tipo, p.lado, p.passos) == (tipo, lado, passos)


@pytest.mark.parametrize("texto", [
    "PLANO:\n1. GIRAR 120 DIREITA\n2. PARAR\nOBJETO: x",
    "PLANO:\n1. GIRAR 45 DIREITA\n2. ANDAR 50\n3. PARAR\nOBJETO: x",
    "PLANO:\n1. GIRAR 45 DIREITA\n2. TRAS 10\n3. PARAR\nOBJETO: x",
    "PLANO:\n1. GIRAR 10 DIREITA\n2. GIRAR 10 DIREITA\n3. GIRAR 10 DIREITA\n4. PARAR\nOBJETO: x",
    "PLANO:\n1. ANDAR 20\n2. PARAR\nOBJETO: x",
    "PLANO:\n1. PARAR\n2. GIRAR 45 DIREITA\nOBJETO: x",
    "Nao consigo pensar agora.",
    "",
])
def test_plano_fora_das_regras_e_invalido(texto):
    from orion.vision.obstaculo_chao import _ler_plano
    assert _ler_plano(texto).tipo == "invalido"


def test_o_procedimento_existe_no_repo():
    texto = oc.carregar_procedimento()
    assert texto is not None
    assert "GIRAR" in texto and "ANDAR" in texto and "PARAR" in texto


class DetectorFalso:
    def __init__(self):
        self.achados = []

    def analisar(self, frame):
        return list(self.achados)


def _vigia(resposta=PLANO_PADRAO):
    relogio = {"t": 1000.0}
    perguntas, comandos, avisos, paradas = [], [], [], []

    async def ia(prompt, jpeg):
        perguntas.append((prompt, jpeg))
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    async def nav(dados):
        if dados.get("acao") == "PARADA_REFLEXO":
            paradas.append(dados)
        else:
            comandos.append(dados)

    async def publicar(topico, dados):
        avisos.append((topico, dados))

    det = DetectorFalso()
    v = VigiaChao(ia, nav, publicar, detector=det, relogio=lambda: relogio["t"])
    v.ativo = True
    v.paradas = paradas
    return v, det, relogio, perguntas, comandos, avisos


QUADRO = np.zeros((480, 640, 3), np.uint8)
PERTO = Achado(x=0.5, largura=0.4, base=0.8, area=0.1, no_corredor=True)


async def _quadro(v, relogio, passo=0.5):
    relogio["t"] += passo
    await v.processar_frame(QUADRO)
    if v.tarefa is not None:
        await v.tarefa


@pytest.mark.asyncio
async def test_desligada_nao_olha():
    v, det, relogio, perguntas, *_ = _vigia()
    v.ativo = False
    det.achados = [PERTO]
    for _ in range(4):
        await _quadro(v, relogio)
    assert perguntas == []


@pytest.mark.asyncio
async def test_um_quadro_so_nao_basta_dois_confirmam_e_o_plano_manda_desviar():
    v, det, relogio, perguntas, comandos, avisos = _vigia()
    det.achados = [PERTO]
    await _quadro(v, relogio)
    assert perguntas == [], "um quadro pode ser ruido"
    await _quadro(v, relogio)
    assert len(perguntas) == 1
    prompt, jpeg = perguntas[0]
    assert "Contrato" in prompt and "Situacao agora" in prompt and jpeg[:2] == b"\xff\xd8"
    # 22/11 (dono: "usar seus olhos e sensores para realizar manobras"): não
    # é mais HOLD, que matava tudo; é DESVIAR. Obstáculo no meio -> pela direita.
    assert comandos == [{"acao": "PLANO_CHAO", "passos": [["GIRAR", 45, "DIREITA"], ["ANDAR", 20], ["PARAR"]], "origem": "visao_chao"}]
    assert avisos[0][0] == "vision.obstaculo_chao"
    assert avisos[0][1]["decisao"] == "plano"


@pytest.mark.parametrize("pan,x,esperado", [
    (30.0, 0.9, ("DIREITA", 54.0)),    # cabeca a direita, achado a direita do quadro
    (-30.0, 0.1, ("ESQUERDA", -54.0)),
    (0.0, 0.6, ("CENTRO", 6.0)),       # perto da frente: o Pi escolhe o lado
    (30.0, 0.1, ("CENTRO", 6.0)),      # cabeca a direita, achado a esquerda: a frente
])
def test_lado_do_obstaculo(pan, x, esperado):
    """EDR-0039: sem o lado, o Pi nao sabe para onde desviar."""
    assert lado_do_obstaculo(pan, x) == esperado


@pytest.mark.asyncio
@pytest.mark.parametrize("x, lado", [(0.2, "DIREITA"), (0.8, "ESQUERDA")])
async def test_desvia_pelo_lado_oposto_ao_do_obstaculo(x, lado):
    v, det, relogio, _perguntas, comandos, _avisos = _vigia("Nao consigo pensar agora.")
    det.achados = [Achado(x=x, largura=0.2, base=0.8, area=0.1, no_corredor=True)]
    await _quadro(v, relogio)
    await _quadro(v, relogio)
    assert comandos and comandos[0]["acao"] == "DESVIAR" and comandos[0]["lado"] == lado


@pytest.mark.asyncio
async def test_muito_perto_pergunta_no_primeiro_quadro():
    v, det, relogio, perguntas, *_ = _vigia()
    det.achados = [Achado(0.5, 0.4, 0.95, 0.1, True)]
    await _quadro(v, relogio)
    assert len(perguntas) == 1


@pytest.mark.asyncio
async def test_plano_manda_desviar_pelo_lado_que_a_ia_calculou():
    v, det, relogio, perguntas, comandos, avisos = _vigia(
        "PLANO:\n1. GIRAR 30 ESQUERDA\n2. ANDAR 10\n3. PARAR\nOBJETO: fio")
    det.achados = [Achado(x=0.2, largura=0.2, base=0.8, area=0.1, no_corredor=True)]
    await _quadro(v, relogio)
    await _quadro(v, relogio)
    # a imagem diria DIREITA (obstaculo a esquerda); o plano calculado manda ESQUERDA
    assert comandos == [{"acao": "PLANO_CHAO", "passos": [["GIRAR", 30, "ESQUERDA"], ["ANDAR", 10], ["PARAR"]], "origem": "visao_chao"}]
    assert avisos[0][1]["decisao"] == "plano"


@pytest.mark.asyncio
async def test_plano_nenhum_segura_o_robo_e_nao_desvia():
    v, det, relogio, perguntas, comandos, avisos = _vigia("PLANO: NENHUM\nOBJETO: parede")
    det.achados = [PERTO]
    await _quadro(v, relogio)
    await _quadro(v, relogio)
    assert comandos == [{"acao": "HOLD", "origem": "visao_chao"}]
    assert avisos[0][1]["decisao"] == "nenhum"


@pytest.mark.asyncio
async def test_ia_fora_usa_a_regra_padrao():
    v, det, relogio, perguntas, comandos, avisos = _vigia(RuntimeError("cota acabou"))
    det.achados = [Achado(x=0.2, largura=0.2, base=0.8, area=0.1, no_corredor=True)]
    await _quadro(v, relogio)
    await _quadro(v, relogio)
    assert comandos == [{"acao": "DESVIAR", "lado": "DIREITA", "mm": 400.0, "origem": "visao_chao"}]
    assert avisos[0][1]["decisao"] == "regra_padrao"


@pytest.mark.asyncio
async def test_a_ia_recebe_o_procedimento_e_a_situacao():
    v, det, relogio, perguntas, *_ = _vigia()
    det.achados = [PERTO]
    await _quadro(v, relogio)
    await _quadro(v, relogio)
    prompt, _jpeg = perguntas[0]
    assert "Contrato" in prompt and "Situacao agora" in prompt and "no meio" in prompt


@pytest.mark.asyncio
async def test_sem_o_procedimento_nao_chama_a_ia_e_usa_a_regra_padrao(monkeypatch, tmp_path):
    monkeypatch.setattr(oc, "CAMINHO_PROCEDIMENTO", tmp_path / "nao_existe.md")
    v, det, relogio, perguntas, comandos, _avisos = _vigia()
    det.achados = [Achado(x=0.2, largura=0.2, base=0.8, area=0.1, no_corredor=True)]
    await _quadro(v, relogio)
    await _quadro(v, relogio)
    assert perguntas == []
    assert comandos == [{"acao": "DESVIAR", "lado": "DIREITA", "mm": 400.0, "origem": "visao_chao"}]


@pytest.mark.asyncio
async def test_o_mesmo_obstaculo_nao_queima_a_cota():
    v, det, relogio, perguntas, *_ = _vigia("PLANO: NENHUM\nOBJETO: sombra")
    det.achados = [PERTO]
    for _ in range(10):  # 5 s de obstaculo a frente
        await _quadro(v, relogio)
    assert len(perguntas) == 1


@pytest.mark.asyncio
async def test_longe_ou_fora_do_corredor_nao_pergunta():
    v, det, relogio, perguntas, *_ = _vigia()
    det.achados = [
        Achado(0.5, 0.3, 0.4, 0.1, True),   # longe (no alto da imagem)
        Achado(0.05, 0.1, 0.9, 0.05, False),  # perto, mas fora do caminho
    ]
    for _ in range(4):
        await _quadro(v, relogio)
    assert perguntas == []


@pytest.mark.asyncio
async def test_cabeca_girando_espera_assentar():
    v, det, relogio, perguntas, *_ = _vigia()
    det.achados = [Achado(0.5, 0.4, 0.95, 0.1, True)]

    class Ev:
        dados = {"pan": 30.0}

    await v.ao_mover_cabeca(Ev())
    await v.processar_frame(QUADRO)  # mesmo instante: servo ainda girando
    assert perguntas == []
    await _quadro(v, relogio)
    assert len(perguntas) == 1


@pytest.mark.asyncio
async def test_a_pergunta_nao_trava_o_laco_da_visao():
    lento = asyncio.Event()
    v, det, relogio, perguntas, *_ = _vigia()

    async def ia_lenta(prompt, jpeg):
        await lento.wait()
        return "PLANO: NENHUM\nOBJETO: fio"

    v._perguntar_ia = ia_lenta
    det.achados = [Achado(0.5, 0.4, 0.95, 0.1, True)]
    relogio["t"] += 0.5
    await asyncio.wait_for(v.processar_frame(QUADRO), timeout=0.5)
    lento.set()
    await v.tarefa


@pytest.mark.asyncio
async def test_a_ia_responde_sem_parada_de_reflexo():
    lento = asyncio.Event()
    v, det, relogio, perguntas, comandos, avisos = _vigia()

    async def ia_lenta(prompt, jpeg):
        await lento.wait()
        return PLANO_PADRAO

    v._perguntar_ia = ia_lenta
    det.achados = [Achado(0.5, 0.4, 0.95, 0.1, True)]
    relogio["t"] += 0.5
    await v.processar_frame(QUADRO)
    await asyncio.sleep(0.05)
    # a IA ainda nao respondeu, e NENHUMA parada foi enviada (decisao do dono, 13/12)
    assert v.paradas == []
    assert comandos == []
    lento.set()
    await v.tarefa
    assert comandos[0]["acao"] == "PLANO_CHAO"


@pytest.mark.asyncio
async def test_chao_nao_manda_parada_de_reflexo():
    # DECISAO DO DONO (13/12/2026, 17:03): obstaculo no chao com LiDAR livre ->
    # desviar devagar, SEM parar. ANTES DA CORRECAO: a parada de reflexo ia ao Pi
    # antes de qualquer IA, e cancelava o movimento a cada alerta.
    v, det, relogio, perguntas, comandos, avisos = _vigia()
    det.achados = [Achado(0.5, 0.4, 0.95, 0.1, True)]
    relogio["t"] += 0.5

    await v.processar_frame(QUADRO)
    await asyncio.sleep(0.2)

    assert v.paradas == []
