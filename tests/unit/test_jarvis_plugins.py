from unittest.mock import AsyncMock, MagicMock

import pytest

from orion.mission.ai_manager import SEM_IA, AiManager
from orion.mission.jarvis_plugins import carregar, get_registry
from orion.mission.jarvis_plugins.code_executor import CodeExecutorPlugin, PythonREPL
from orion.mission.jarvis_plugins.system_control import SystemControlPlugin
from orion.mission.mission_planner import MissionPlanner


def test_carregar_plugins():
    plugins = carregar()
    assert "code_executor" in plugins
    assert "system_control" in plugins
    registry = get_registry()
    tools = registry.get_tools_openai()
    assert len(tools) >= 2
    for t in tools:
        assert t["type"] == "function"
        assert "name" in t["function"]
        assert "description" in t["function"]
        assert "parameters" in t["function"]


def test_repl_nao_duplica_stdout():
    repl = PythonREPL()
    stdout, stderr, ok = repl.execute("print(2 + 2)")
    assert ok is True
    assert stdout == "4\n"
    assert stderr == ""


def test_repl_captura_excecao():
    repl = PythonREPL()
    stdout, stderr, ok = repl.execute("print('antes'); raise ValueError('erro proposital')")
    assert ok is False
    assert stdout == "antes\n"
    assert "ValueError: erro proposital" in stderr


@pytest.mark.asyncio
async def test_code_executor_plugin_exec():
    plugin = CodeExecutorPlugin()
    res = await plugin.execute(code="a = 10; b = 20; print(a + b)")
    assert res.success is True
    assert "30" in res.data


@pytest.mark.asyncio
async def test_system_control_sysinfo():
    plugin = SystemControlPlugin()
    res = await plugin.execute(action="sysinfo")
    assert res.success is True
    assert "cpu_percent" in res.data or "memory" in res.data or "platform" in res.data


@pytest.mark.asyncio
async def test_ai_manager_responder_com_ferramentas_sem_chave():
    ai = AiManager()
    ai._openai_api_key = ""
    resp, usou = await ai.responder_com_ferramentas("ola", None, [], AsyncMock())
    assert resp == SEM_IA
    assert usou is False


@pytest.mark.asyncio
async def test_ai_manager_responder_com_ferramentas_chamada():
    ai = AiManager()
    ai._openai_api_key = "fake_key"
    mock_cliente = MagicMock()
    ai._cliente_openai = mock_cliente

    # Primeira chamada devolve tool_calls
    tool_call = MagicMock()
    tool_call.id = "call_123"
    tool_call.function.name = "code_executor"
    tool_call.function.arguments = '{"code": "print(42)"}'

    msg1 = MagicMock()
    msg1.tool_calls = [tool_call]
    msg1.content = None
    msg1.model_dump.return_value = {"role": "assistant", "tool_calls": [{"id": "call_123"}]}

    # Segunda chamada devolve resposta final
    msg2 = MagicMock()
    msg2.tool_calls = []
    msg2.content = "O resultado foi 42."

    choice1 = MagicMock(message=msg1)
    choice2 = MagicMock(message=msg2)
    mock_cliente.chat.completions.create.side_effect = [
        MagicMock(choices=[choice1]),
        MagicMock(choices=[choice2]),
    ]

    executar_mock = AsyncMock(return_value="OK: 42")
    ferramentas = [{"type": "function", "function": {"name": "code_executor"}}]

    resp, usou = await ai.responder_com_ferramentas(
        "calcule 42", None, ferramentas, executar_mock
    )

    assert resp == "O resultado foi 42."
    assert usou is True
    executar_mock.assert_awaited_once_with("code_executor", '{"code": "print(42)"}')


@pytest.mark.asyncio
async def test_mission_planner_ignora_se_sem_ferramenta():
    ai = MagicMock()
    ai.responder_com_ferramentas = AsyncMock(return_value=("so conversei", False))
    ai.responder = AsyncMock(return_value="resposta normal de conversa")
    planner = MissionPlanner(ai_manager=ai)

    resp = await planner.processar("boa tarde")
    # Nao pode ter pego "so conversei", deve ter caido na conversa normal
    assert resp == "resposta normal de conversa"
    ai.responder_com_ferramentas.assert_awaited_once()
    ai.responder.assert_awaited_once()


@pytest.mark.asyncio
async def test_mission_planner_retorna_quando_ferramenta_executada():
    ai = MagicMock()
    ai.responder_com_ferramentas = AsyncMock(return_value=("executei e deu 4", True))
    ai.responder = AsyncMock(return_value="nao deve chamar")
    planner = MissionPlanner(ai_manager=ai)

    resp = await planner.processar("execute print 2+2")
    assert resp == "executei e deu 4"
    ai.responder.assert_not_called()
