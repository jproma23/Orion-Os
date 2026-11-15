"""Um dono so para a cabeca (2026-11-15): os outros PEDEM, o dono decide.

As cenas sao as do log de 15/11 20:36, quando o dono viu o pan/tilt "mais
louco": visao, repouso, ronda, explorar e vigilia trocando a cabeca em 30 s.
"""

from motion_core.behavior import dono_cabeca as d
from motion_core.behavior.dono_cabeca import DonoDaCabeca


def test_ronda_nao_arranca_a_cabeca_da_pessoa_que_a_visao_segue():
    dono = DonoDaCabeca()
    assert dono.decidir(d.VISAO, 0.0).aceita
    recusa = dono.decidir(d.MAESTRO, 1.0)  # IA: olhar_em_volta
    assert not recusa.aceita and "visao" in recusa.motivo
    # passada a posse da visao, a ronda pode
    assert dono.decidir(d.MAESTRO, 1.0 + d.POSSE_S[d.VISAO] + 0.1).aceita


def test_visao_perdendo_o_rosto_um_instante_nao_leva_a_cabeca_ao_centro():
    """O "vai ao centro e volta": 6 s sem rosto, repouso nivelava, 2 s depois
    a visao achava o rosto de novo."""
    dono = DonoDaCabeca()
    dono.decidir(d.VISAO, 0.0)
    assert not dono.decidir(d.REPOUSO, 6.0).aceita
    assert dono.decidir(d.VISAO, 8.0).aceita
    # com a cabeca parada de verdade, o repouso nivela
    assert dono.decidir(d.REPOUSO, 8.0 + d.REPOUSO_SO_PARADA_HA_S + 0.1).aceita


def test_pedido_falado_vence_a_visao_e_segura_a_cabeca():
    dono = DonoDaCabeca()
    dono.decidir(d.VISAO, 0.0)
    assert dono.decidir(d.CONVERSA, 1.0).aceita  # "Atom, olha pra cima"
    assert not dono.decidir(d.VISAO, 2.0).aceita
    assert dono.decidir(d.VISAO, 1.0 + d.POSSE_S[d.CONVERSA] + 0.1).aceita


def test_joystick_manda_em_tudo_e_ninguem_tira_dele_na_janela():
    dono = DonoDaCabeca()
    dono.decidir(d.CONVERSA, 0.0)
    assert dono.decidir(d.OPERADOR, 1.0).aceita
    for outro in (d.CONVERSA, d.VARREDURA, d.VISAO, d.MAESTRO, d.RECENTRAGEM):
        assert not dono.decidir(outro, 2.0).aceita, outro
    assert dono.decidir(d.VISAO, 1.0 + d.POSSE_S[d.OPERADOR] + 0.1).aceita


def test_manual_a_cabeca_e_do_operador_menos_a_varredura():
    dono = DonoDaCabeca()
    assert not dono.decidir(d.VISAO, 0.0, manual=True).aceita
    assert not dono.decidir(d.CONVERSA, 0.0, manual=True).aceita
    assert dono.decidir(d.VARREDURA, 0.0, manual=True).aceita  # Nav2 mapeando
    assert dono.decidir(d.OPERADOR, 1.0, manual=True).aceita


def test_andando_a_cabeca_e_do_chao_e_so_o_pedido_falado_tira():
    dono = DonoDaCabeca()
    assert not dono.decidir(d.VISAO, 0.0, varredura_ativa=True).aceita
    assert not dono.decidir(d.MAESTRO, 0.0, varredura_ativa=True).aceita
    assert dono.decidir(d.VARREDURA, 0.0, varredura_ativa=True).aceita
    assert dono.decidir(d.CONVERSA, 0.5, varredura_ativa=True).aceita


def test_recentragem_so_com_ninguem_segurando():
    dono = DonoDaCabeca()
    dono.decidir(d.VISAO, 0.0)
    assert not dono.decidir(d.RECENTRAGEM, 1.0).aceita
    assert dono.decidir(d.RECENTRAGEM, 10.0).aceita


def test_quem_nao_se_identifica_e_comportamento_do_maestro():
    assert DonoDaCabeca.origem_de({"pan": 10}) == d.MAESTRO
    assert DonoDaCabeca.origem_de({"origem": "inventado"}) == d.MAESTRO
    assert DonoDaCabeca.origem_de({"origem": "visao"}) == d.VISAO


def test_portaria_recusa_cabeca_sem_a_assinatura_do_dono():
    assert d.motivo_recusa({"comando": "SET_PAN_TILT", "pan_graus": 10}) is not None
    assert d.motivo_recusa(
        {"comando": "SET_PAN_TILT", "pan_graus": 10, "origem": d.ASSINATURA}
    ) is None
    assert d.motivo_recusa({"comando": "MOVE_FORWARD"}) is None  # nao e cabeca


def test_os_nomes_batem_com_quem_pede():
    """Um nome errado aqui vira MAESTRO calado - e o joystick perderia a vez."""
    import pathlib
    import re

    from motion_core.navigation.varredura_andar import ORIGEM_VARREDURA
    from motion_core.webui.server import ORIGEM_OPERADOR

    # lido do arquivo: importar o vision_core puxa o YOLO, que o Pi nao tem
    fonte = pathlib.Path("src/orion/vision/vision_core.py").read_text(encoding="utf-8")
    ORIGEM_VISAO = re.search(r'^ORIGEM_VISAO = "([^"]+)"', fonte, re.MULTILINE).group(1)

    assert (ORIGEM_OPERADOR, ORIGEM_VARREDURA, ORIGEM_VISAO) == (
        d.OPERADOR, d.VARREDURA, d.VISAO,
    )


def test_ninguem_mais_manda_set_pan_tilt_direto_em_producao():
    """O furo era esse: a visao e a conversa mandavam ao corpo por fora."""
    import pathlib

    for arquivo in ("src/orion/vision/modulo.py", "tools/conversar_jarvis.py"):
        texto = pathlib.Path(arquivo).read_text(encoding="utf-8")
        assert '"comando": "SET_PAN_TILT"' not in texto, arquivo
        assert "motion.cabeca_pedido" in texto, arquivo
