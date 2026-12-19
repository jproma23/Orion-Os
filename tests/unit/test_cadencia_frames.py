"""Cadencia dos frames enviados a IA (decisao do dono, 13/12/2026).

A IA recebe um frame a cada 6 segundos, SO durante o movimento. Parado, nao ha frame
periodico (cota da IA). O LiDAR continua mandando frente e lados sem pedir nada.
"""
import base64

from motion_core.behavior.cadencia_frames import (
    FRAME_INTERVALO_S,
    anexar_frame,
    pedido_com_frame_se_andando,
    deve_pedir_frame,
)


def test_intervalo_do_frame_e_6_segundos():
    assert FRAME_INTERVALO_S == 6.0


def test_andando_e_passou_6s_pede_frame():
    assert deve_pedir_frame(em_movimento=True, ultimo_s=0.0, agora_s=6.0) is True


def test_andando_mas_nao_passou_6s_nao_pede_frame():
    assert deve_pedir_frame(em_movimento=True, ultimo_s=0.0, agora_s=3.0) is False


def test_parado_nao_pede_frame_mesmo_com_muito_tempo():
    # Cota da IA: nada de frame periodico com o robo parado.
    assert deve_pedir_frame(em_movimento=False, ultimo_s=0.0, agora_s=60.0) is False


def test_pedido_sem_frame_nao_leva_imagem():
    assert "frame_jpeg_b64" not in anexar_frame({"comando": "x"}, None)


def test_pedido_com_frame_leva_a_imagem_codificada():
    # O frame vai junto do pedido da IA, em base64 (o pedido e JSON).
    jpeg = b"\xff\xd8frame-de-teste"
    pedido = anexar_frame({"comando": "x"}, jpeg)
    assert base64.b64decode(pedido["frame_jpeg_b64"]) == jpeg
    assert pedido["comando"] == "x"


def test_pedido_andando_passa_frame_a_cada_6s():
    # Andando e passou 6 s: o pedido leva o frame e o relogio do ultimo frame avanca.
    pedido, ultimo = pedido_com_frame_se_andando(
        {"comando": "behavior.aconselhar"}, em_movimento=True, ultimo_s=0.0,
        agora_s=6.0, frame_jpeg=b"jpg",
    )
    assert "frame_jpeg_b64" in pedido
    assert ultimo == 6.0


def test_pedido_parado_nao_leva_frame_e_mantem_o_relogio():
    pedido, ultimo = pedido_com_frame_se_andando(
        {"comando": "behavior.aconselhar"}, em_movimento=False, ultimo_s=0.0,
        agora_s=60.0, frame_jpeg=b"jpg",
    )
    assert "frame_jpeg_b64" not in pedido
    assert ultimo == 0.0


def test_esta_andando_pelo_estado_do_corpo():
    from motion_core.behavior.cadencia_frames import esta_andando

    assert esta_andando("EXECUTING_MISSION") is True
    assert esta_andando("IDLE") is False
    assert esta_andando(None) is False


def test_buscar_frame_devolve_bytes_quando_responde(monkeypatch):
    from motion_core.behavior import cadencia_frames

    class Resposta:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"jpg"

    monkeypatch.setattr(cadencia_frames.urllib.request, "urlopen",
                        lambda url, timeout=None: Resposta())
    assert cadencia_frames.buscar_frame("http://x") == b"jpg"


def test_buscar_frame_devolve_none_quando_falha(monkeypatch):
    from motion_core.behavior import cadencia_frames

    def falha(url, timeout=None):
        raise OSError("sem camera")

    monkeypatch.setattr(cadencia_frames.urllib.request, "urlopen", falha)
    assert cadencia_frames.buscar_frame("http://x") is None
