"""Fio solto novo derruba a suite (plano de costura, 2026-12-15).

Roda a auditoria do barramento e confere que todo orfao esta na lista
de excecoes justificadas. Publicar nao falha - este teste e quem falha.
"""
import pathlib
import subprocess
import sys

RAIZ = pathlib.Path(__file__).resolve().parents[2]

#: Orfaos conhecidos e justificados. Entrada nova aqui exige motivo.
EXCECOES = {
    # Maquina cruzada: nasce numa, quem escuta esta na outra (repasse).
    "behavior.pedir_conselho", "behavior.conselho",
    "vision.person_detected", "vision.object_detected", "vision.obstaculo_chao",
    # Nome montado dinamicamente no comm (motion.* do firmware).
    "motion.status", "motion.obstacle_front",
    # Nome vem de tabela (mission/sistema.py) e quem escuta assina num laco
    # (autocura/servico.py): a busca por texto nao enxerga nenhum dos dois.
    "sistema.inventario_pedido", "sistema.capacidades_pedido",
    "sistema.consertar_pedido", "sistema.melhorar_pedido",
}


def test_nenhum_fio_solto_novo():
    saida = subprocess.run(
        [sys.executable, "tools/auditar_barramento.py", "."],
        cwd=RAIZ, capture_output=True, text=True, timeout=120,
    ).stdout
    orfaos = {
        linha.strip()[2:].strip()
        for linha in saida.splitlines() if linha.strip().startswith("X ")
    }
    novos = orfaos - EXCECOES
    assert not novos, f"fios soltos novos sem justificativa: {sorted(novos)}"
