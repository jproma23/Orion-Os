"""Conselheiro: o frame vai como imagem junto do texto (decisao do dono, 13/12/2026)."""
import base64

from orion.mission.conselheiro_comportamento import _conteudo_usuario


def test_sem_frame_o_conteudo_e_so_texto():
    assert _conteudo_usuario("oi", None) == "oi"


def test_com_frame_vai_imagem_em_base64():
    conteudo = _conteudo_usuario("oi", b"jpg")
    assert conteudo[0] == {"type": "text", "text": "oi"}
    url = conteudo[1]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == b"jpg"
