"""Painel dos sentidos (2026-11-15): o caso da DV20 cega por 13 h sem ninguem saber."""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from orion.mission.grounding import montar_contexto
from orion.mission.mission_planner import MissionPlanner
from orion.mission.sentidos import PainelSentidos

from test_mission_planner import AiManagerFalso


class _Relogio:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _painel(estado):
    relogio = _Relogio()
    painel = PainelSentidos(
        confirmar_s=10.0, relogio=relogio, agora=lambda: datetime(2026, 11, 14, 17, 40)
    )
    painel.registrar("camera", lambda: estado.get("camera"))
    painel.registrar("microfones", lambda: estado.get("mic"))
    return painel, relogio


def test_tudo_bem_diz_que_todos_respondem():
    painel, _ = _painel({})
    painel.avaliar()
    assert "todos respondendo" in painel.bloco()
    assert painel.falhas() == []


def test_piscada_nao_vira_falha():
    estado = {"camera": "a camera nao manda imagem nova"}
    painel, relogio = _painel(estado)
    painel.avaliar()
    relogio.t = 5.0
    painel.avaliar()
    assert painel.falhas() == []


def test_falha_confirmada_diz_desde_quando_e_o_motivo():
    estado = {"camera": "a camera nao manda imagem nova"}
    painel, relogio = _painel(estado)
    painel.avaliar()
    relogio.t = 11.0
    painel.avaliar()

    assert painel.falhas() == [("camera", "a camera nao manda imagem nova", "17:40")]
    bloco = painel.bloco()
    assert "camera: FALHANDO desde as 17:40" in bloco
    assert "microfones" not in bloco  # so o que falha


def test_quando_volta_sai_do_bloco():
    estado = {"camera": "cega"}
    painel, relogio = _painel(estado)
    painel.avaliar()
    relogio.t = 11.0
    painel.avaliar()
    estado.pop("camera")
    painel.avaliar()
    assert painel.falhas() == []


def test_verificador_quebrado_conta_como_falha():
    painel = PainelSentidos(confirmar_s=0.0)

    def explode():
        raise RuntimeError("boom")

    painel.registrar("lidar", explode)
    painel.avaliar()
    assert painel.falhas()[0][0] == "lidar"


def test_bloco_vai_para_o_prompt():
    texto = montar_contexto(sentidos="MEUS SENTIDOS AGORA (autodiagnostico):\n- camera: FALHANDO")
    assert "camera: FALHANDO" in texto


@pytest.mark.asyncio
async def test_planner_poe_os_sentidos_no_contexto():
    estado = {"camera": "cega"}
    painel = PainelSentidos(confirmar_s=0.0)
    painel.registrar("camera", lambda: estado.get("camera"))
    painel.avaliar()

    planner = MissionPlanner(ai_manager=AiManagerFalso())
    planner.registrar_sentidos(painel)
    contexto = await planner._consultar_contexto(None, "como voce esta?")

    assert "camera: FALHANDO" in contexto["sentidos"]


# ------------------------------------------------------------ estado do Pi
from orion.mission.sentidos import LeitorEstadoPi


def _estado(viva=True, valido=True, ts=1.0, bussola=True):
    return {"estado": {
        "mundo": {"telemetria_viva": viva},
        "lidar": {"valido": valido, "timestamp_s": ts},
        "hardware": {"bussola_conectada": bussola},
    }}


def _leitor(resposta):
    relogio = _Relogio()
    leitor = LeitorEstadoPi("http://pi/estado", relogio=relogio, ler=lambda url: resposta["r"])
    return leitor, relogio


def test_pi_saudavel_nao_acusa_nada():
    leitor, _ = _leitor({"r": _estado()})
    leitor.atualizar()
    assert (leitor.corpo(), leitor.lidar(), leitor.bussola()) == (None, None, None)


def test_corpo_sem_telemetria():
    leitor, _ = _leitor({"r": _estado(viva=False)})
    leitor.atualizar()
    assert "ESP32" in leitor.corpo()


def test_lidar_invalido_e_lidar_congelado():
    resposta = {"r": _estado(valido=False)}
    leitor, relogio = _leitor(resposta)
    leitor.atualizar()
    assert "sem leitura" in leitor.lidar()

    resposta["r"] = _estado(ts=5.0)
    leitor.atualizar()
    assert leitor.lidar() is None
    relogio.t = 30.0
    leitor.atualizar()  # mesmo timestamp_s: o LiDAR parou
    assert "parou" in leitor.lidar()


def test_pi_fora_do_ar_aparece_no_corpo_e_nao_duplica_na_bussola():
    def explode(url):
        raise OSError("timed out")

    leitor = LeitorEstadoPi("http://pi/estado", ler=explode)
    leitor.atualizar()
    assert "timed out" in leitor.corpo()
    assert leitor.bussola() is None


def test_bussola_desconectada():
    leitor, _ = _leitor({"r": _estado(bussola=False)})
    leitor.atualizar()
    assert "bussola" in leitor.bussola()


# ------------------------------------------------- o corpo no prompt da conversa
@pytest.mark.asyncio
async def test_conversa_recebe_a_frente_medida_pelo_lidar():
    """14/11 18:15: a IA da conversa mandou andar 50 cm com a parede a 8 cm -
    o contexto dela nunca tinha recebido o retrato do corpo."""
    leitor = LeitorEstadoPi(
        "http://pi/estado",
        ler=lambda url: {"estado": {"mundo": {"obstaculo_frente_cm": 8.0, "telemetria_viva": True}}},
    )
    leitor.atualizar()
    ai = AiManagerFalso()
    planner = MissionPlanner(ai_manager=ai)
    planner.registrar_retrato(leitor.retrato)

    contexto = await planner._consultar_contexto(None, "sai do corredor")

    assert contexto["retrato"]["obstaculo_frente_cm"] == 8.0
    assert "8 cm" in montar_contexto(retrato=contexto["retrato"])


def test_sem_leitura_do_pi_nao_ha_retrato():
    def explode(url):
        raise OSError("fora")

    leitor = LeitorEstadoPi("http://pi/estado", ler=explode)
    leitor.atualizar()
    assert leitor.retrato() is None


# ------------------------------------------- aviso falado (2026-12-12)
class _Hora:
    """datetime.now injetavel: a hora muda no meio do teste."""

    def __init__(self, hora: int):
        self.hora = hora

    def __call__(self):
        return datetime(2026, 12, 12, self.hora, 40)


def _painel_que_avisa(estado, hora):
    relogio = _Relogio()
    painel = PainelSentidos(
        confirmar_s=10.0, relogio=relogio, agora=hora, horario_silencio=(22, 7)
    )
    painel.registrar("camera", lambda: estado.get("camera"))
    return painel, relogio


def _cair(painel, relogio):
    painel.avaliar()
    relogio.t = 11.0
    painel.avaliar()


def test_queda_confirmada_vira_um_aviso_falado_com_o_motivo():
    estado = {"camera": "a camera nao manda quadros."}
    painel, relogio = _painel_que_avisa(estado, _Hora(17))
    _cair(painel, relogio)

    avisos = painel.avisos_pendentes()

    assert avisos == ["Aviso: estou sem camera desde as 17:40. a camera nao manda quadros."]
    assert painel.avisos_pendentes() == []  # uma fala por queda


def test_volta_so_e_dita_quando_a_queda_foi_dita():
    estado = {"camera": "sem quadros"}
    painel, relogio = _painel_que_avisa(estado, _Hora(17))
    _cair(painel, relogio)
    painel.avisos_pendentes()

    estado["camera"] = None
    painel.avaliar()

    assert painel.avisos_pendentes() == ["Voltei a ter camera."]


def test_piscada_antes_de_confirmar_nao_fala():
    estado = {"camera": "sem quadros"}
    painel, _ = _painel_que_avisa(estado, _Hora(17))
    painel.avaliar()
    estado["camera"] = None
    painel.avaliar()

    assert painel.avisos_pendentes() == []


def test_de_madrugada_nao_fala_e_avisa_quando_o_silencio_acaba():
    estado = {"camera": "sem quadros"}
    hora = _Hora(3)
    painel, relogio = _painel_que_avisa(estado, hora)
    _cair(painel, relogio)

    assert painel.avisos_pendentes() == []

    hora.hora = 7
    assert painel.avisos_pendentes() == [
        "Aviso: estou sem camera desde as 03:40. sem quadros."
    ]


def test_caiu_e_voltou_de_madrugada_ninguem_e_acordado():
    estado = {"camera": "sem quadros"}
    hora = _Hora(3)
    painel, relogio = _painel_que_avisa(estado, hora)
    _cair(painel, relogio)
    painel.avisos_pendentes()
    estado["camera"] = None
    painel.avaliar()

    hora.hora = 8
    assert painel.avisos_pendentes() == []


@pytest.mark.asyncio
async def test_vigiar_fala_pelo_sintetizador(monkeypatch):
    estado = {"camera": "sem quadros"}
    falas: list[str] = []

    async def falar(frase):
        falas.append(frase)

    relogio = _Relogio()
    painel = PainelSentidos(
        confirmar_s=0.0, relogio=relogio, agora=_Hora(17), avisar=falar,
        horario_silencio=(22, 7),
    )
    painel.registrar("camera", lambda: estado.get("camera"))

    async def para(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", para)
    with pytest.raises(asyncio.CancelledError):
        await painel.vigiar()

    assert falas == ["Aviso: estou sem camera desde as 17:40. sem quadros."]
