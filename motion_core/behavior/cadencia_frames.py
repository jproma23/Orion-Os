"""Cadencia dos frames enviados a IA (decisao do dono, 13/12/2026).

A IA recebe um frame a cada 6 segundos, SO durante o movimento. Parado, nao ha frame
periodico (cota da IA). O LiDAR segue mandando frente e lados sem pedir nada.
"""

import base64
import urllib.request

#: Intervalo entre frames enviados a IA enquanto o robo anda.
FRAME_INTERVALO_S = 6.0


def deve_pedir_frame(em_movimento: bool, ultimo_s: float, agora_s: float) -> bool:
    """True se e hora de mandar um frame a IA: andando e passou o intervalo."""
    if not em_movimento:
        return False
    return (agora_s - ultimo_s) >= FRAME_INTERVALO_S


def anexar_frame(pedido: dict, frame_jpeg: bytes | None) -> dict:
    """Devolve uma copia do pedido com o frame (JPEG em base64), se houver."""
    novo = dict(pedido)
    if frame_jpeg:
        novo["frame_jpeg_b64"] = base64.b64encode(frame_jpeg).decode("ascii")
    return novo


def pedido_com_frame_se_andando(pedido, em_movimento, ultimo_s, agora_s, frame_jpeg):
    """Pedido da IA com frame SO quando andando e passou o intervalo.

    Devolve (pedido, ultimo_s): ultimo_s avanca so quando o frame foi anexado.
    """
    if deve_pedir_frame(em_movimento, ultimo_s, agora_s) and frame_jpeg:
        return anexar_frame(pedido, frame_jpeg), agora_s
    return dict(pedido), ultimo_s


#: Camera do Notebook (mesma fonte que a webui usa).
URL_FRAME_PADRAO = "http://10.20.20.195:8081/camera/snapshot.jpg"


def esta_andando(estado_hardware) -> bool:
    """True quando o corpo esta executando um movimento."""
    return bool(estado_hardware) and "EXECUTING" in str(estado_hardware).upper()


def buscar_frame(url: str = URL_FRAME_PADRAO, timeout_s: float = 3.0):
    """Baixa um frame JPEG da camera. Devolve None se nao responder."""
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resposta:
            return resposta.read()
    except Exception:
        return None
