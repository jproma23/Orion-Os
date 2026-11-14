"""JARVIS Plugins para ORION - Function Calling Capabilities.

Plugins disponiveis:
- code_executor: Python REPL persistente, execucao de arquivos/scripts
- file_operations: read/write/glob/grep/edit/list arquivos
- system_control: processos, systemd, journalctl, apps
- screen_awareness: screenshot + tesseract OCR + analise Gemini Vision
- desktop_control: mouse/teclado/janela (X11/Wayland via pyautogui)
- ros2_navigator: Nav2 goals, pose, mapa, cancel via bridge HTTP

## COMO UM PLUGIN ENTRA NO AR (e por que nenhum entrava)

Cada modulo de plugin chama `register_plugin(...)` no FIM do arquivo, ou
seja: ele so existe para o registry depois de alguem IMPORTAR o modulo.
Ate 2026-09-19 este `__init__` importava apenas `base`, entao o registry
global ficava vazio para sempre.

O efeito em producao era silencioso e completo. `MissionPlanner` fazia:

    schemas = self._jarvis_plugins.get_function_schemas()   # []
    if not schemas:
        return None                                          # sai aqui, sempre

Nenhum erro, nenhuma linha de log, 1.464 linhas de plugin que nunca
executaram uma vez. `carregar()` existe para que essa importacao seja um
ato explicito e configuravel, em vez de um efeito colateral de import.

Uso:
    from orion.mission.jarvis_plugins import carregar, get_registry, execute_plugin

    carregar()                       # importa e registra (o conjunto padrao)
    registry = get_registry()
    tools = registry.get_tools_openai()   # formato OpenAI - ver base.py

    result = await execute_plugin("code_executor", code="print(1+1)")
"""
from __future__ import annotations

import importlib
import logging

from .base import execute_plugin, get_registry  # noqa: F401

logger = logging.getLogger("orion.mission.jarvis_plugins")

#: Plugins carregados quando ninguem diz quais.
#:
#: `plugin_registry` NAO esta aqui de proposito: ele e um meta-plugin que
#: expoe o proprio registry como ferramenta, entao ligar ele e oferecer ao
#: modelo um caminho para chamar plugins por dentro de um plugin. Nao
#: acrescenta capacidade nenhuma - so uma forma de se confundir.
PLUGINS_PADRAO = (
    "code_executor",
    "file_operations",
    "system_control",
    "screen_awareness",
    "desktop_control",
    "ros2_navigator",
)


def carregar(nomes: tuple[str, ...] | list[str] | None = None) -> list[str]:
    """Importa os modulos de plugin, registrando cada um. Devolve os que entraram.

    TOLERA AUSENCIA, plugin a plugin (Cap 6 s.8). Varios destes dependem de
    coisas que podem nao estar instaladas na maquina - `pyautogui` para o
    desktop, `tesseract` para o OCR, o bridge do Nav2 para a navegacao. Um
    ImportError nao pode levar os outros cinco junto, e muito menos derrubar
    o Mission Core inteiro no boot.

    O que NAO e tolerado e o silencio: cada plugin que fica de fora sai no
    log com o motivo. Foi o silencio que escondeu este subsistema inteiro
    por semanas.
    """
    entraram: list[str] = []
    for nome in nomes if nomes is not None else PLUGINS_PADRAO:
        try:
            importlib.import_module(f".{nome}", __package__)
        except Exception as erro:  # noqa: BLE001 - um plugin fora nao derruba os outros
            logger.warning("plugin '%s' indisponivel: %s", nome, erro)
            continue
        entraram.append(nome)
    if entraram:
        logger.info("plugins JARVIS no ar (%d): %s", len(entraram), ", ".join(entraram))
    else:
        logger.warning("nenhum plugin JARVIS carregou - a IA fica sem ferramentas")
    return entraram
