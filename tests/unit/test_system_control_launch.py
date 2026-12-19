"""Plugin system_control: a resposta do launch tem que mostrar o nome do app."""

import asyncio

from orion.mission.jarvis_plugins import system_control


class _ProcFalso:
    pass


def test_launch_mensagem_mostra_o_nome_do_app(monkeypatch):
    # ANTES DA CORRECAO: faltava o f na string, e a resposta saia com o texto
    # "{app or command}" literal, sem o nome do app.
    async def lancar_falso(*args, **kwargs):
        return _ProcFalso()

    monkeypatch.setattr(system_control.asyncio, "create_subprocess_exec", lancar_falso)
    plugin = system_control.SystemControlPlugin.__new__(system_control.SystemControlPlugin)

    resultado = asyncio.run(plugin._action_launch(app="gedit"))

    texto = str(resultado.to_dict())
    assert "gedit" in texto
    assert "{app or command}" not in texto
