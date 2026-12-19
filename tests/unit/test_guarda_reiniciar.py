"""tools/guarda_autocura.py: se o restart do servico falha, tem que sobrar rastro no log."""

import importlib.util
import logging
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "guarda_autocura_teste", RAIZ / "tools" / "guarda_autocura.py"
)
guarda = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guarda)


def test_restart_com_codigo_de_erro_deixa_rastro_no_log(monkeypatch, caplog):
    # ANTES DA CORRECAO: systemctl que saia com codigo de erro nao gerava nada.
    caplog.set_level(logging.WARNING)

    def systemctl_com_erro(args, **kwargs):
        return subprocess.CompletedProcess(args, 1)

    monkeypatch.setattr(guarda.subprocess, "run", systemctl_com_erro)
    guarda._reiniciar("orion-motion")
    assert any("orion-motion" in r.getMessage() for r in caplog.records)


def test_restart_sem_systemctl_deixa_rastro_no_log(monkeypatch, caplog):
    # ANTES DA CORRECAO: sem systemctl (FileNotFoundError) o `except: pass`
    # engolia o erro e ninguem ficava sabendo que o servico nao reiniciou.
    caplog.set_level(logging.WARNING)

    def sem_systemctl(args, **kwargs):
        raise FileNotFoundError("systemctl")

    monkeypatch.setattr(guarda.subprocess, "run", sem_systemctl)
    guarda._reiniciar("orion-motion")
    assert any("orion-motion" in r.getMessage() for r in caplog.records)
