"""Degrau 1: o robo se conhecer por dentro (2026-11-17).

Uma FOTO dos sistemas de uma maquina, tirada de onde o proprio Linux conta -
nunca de um documento, que envelhece sozinho (o README mentiu por meses,
13/08): qual codigo esta rodando, quais servicos estao de pe, o que esta
plugado no USB, quais barramentos I2C existem, portas seriais, cameras,
temperatura, disco e memoria.

Tudo passa por `ler_arquivo` e `executar`, injetaveis: o teste roda sem
Linux, e o Pi e o Notebook usam a mesma funcao. Nada aqui levanta: um pedaco
que falha vira "nao sei", nunca derruba quem pediu.
"""

from __future__ import annotations

import glob
import logging
import os
import platform
import socket
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger("orion.autocura.inventario")

#: (comando, prazo em s) -> (codigo de saida, saida)
Executor = Callable[[list[str], float], tuple[int, str]]


def executar_de_verdade(
    comando: list[str], prazo_s: float = 10.0, env: dict | None = None
) -> tuple[int, str]:
    """`env` substitui o ambiente SO deste processo (a oficina tira as chaves)."""
    try:
        feito = subprocess.run(comando, capture_output=True, text=True, timeout=prazo_s, env=env)
    except Exception as erro:  # noqa: BLE001 - programa ausente, prazo, permissao
        return 127, str(erro)
    return feito.returncode, (feito.stdout or "") + (feito.stderr or "")


def ler_arquivo_de_verdade(caminho: str) -> str | None:
    try:
        return Path(caminho).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _usb(ler_arquivo, listar) -> list[dict]:
    """O que esta plugado no USB, lido do /sys (sem depender do `lsusb`)."""
    achados = []
    for pasta in sorted(listar("/sys/bus/usb/devices/*")):
        vid = ler_arquivo(f"{pasta}/idVendor")
        pid = ler_arquivo(f"{pasta}/idProduct")
        if not vid or not pid:
            continue  # interface, nao aparelho
        achados.append(
            {
                "vid": vid.lower(),
                "pid": pid.lower(),
                "nome": ler_arquivo(f"{pasta}/product") or "",
                "fabricante": ler_arquivo(f"{pasta}/manufacturer") or "",
                "porta": os.path.basename(pasta),
            }
        )
    return achados


def _git(raiz: str, executar: Executor) -> dict:
    _, commit = executar(["git", "-C", raiz, "rev-parse", "--short", "HEAD"], 5.0)
    _, branch = executar(["git", "-C", raiz, "rev-parse", "--abbrev-ref", "HEAD"], 5.0)
    codigo, sujo = executar(["git", "-C", raiz, "status", "--porcelain"], 10.0)
    return {
        "commit": commit.strip() or "?",
        "branch": branch.strip() or "?",
        # o que mudou e nao foi commitado: e o "trabalho do dono sem commit"
        # que ja segurou merges inteiros (31/10)
        "sem_commit": [] if codigo else [linha[3:] for linha in sujo.splitlines() if linha.strip()],
    }


def _memoria(ler_arquivo) -> dict:
    campos = {}
    for linha in (ler_arquivo("/proc/meminfo") or "").splitlines():
        nome, _, valor = linha.partition(":")
        if nome in ("MemTotal", "MemAvailable"):
            campos[nome] = int(valor.split()[0]) // 1024  # kB -> MB
    return {"total_mb": campos.get("MemTotal"), "livre_mb": campos.get("MemAvailable")}


def _temperatura(ler_arquivo, listar) -> float | None:
    """A mais quente das zonas termicas (o Pi chegou a 82 C, 09/2026)."""
    valores = []
    for caminho in listar("/sys/class/thermal/thermal_zone*/temp"):
        bruto = ler_arquivo(caminho)
        if bruto and bruto.lstrip("-").isdigit():
            valores.append(int(bruto) / 1000.0)
    return max(valores) if valores else None


def coletar(
    raiz: str,
    servicos: tuple[str, ...] = (),
    executar: Executor = executar_de_verdade,
    ler_arquivo: Callable[[str], str | None] = ler_arquivo_de_verdade,
    listar: Callable[[str], list[str]] = glob.glob,
) -> dict:
    """A foto de agora. Cada parte e independente: uma falha so a deixa vazia."""
    inventario: dict = {
        "maquina": socket.gethostname(),
        "quando": time.strftime("%Y-%m-%d %H:%M:%S"),
        "python": platform.python_version(),
    }
    partes = {
        "git": lambda: _git(raiz, executar),
        "servicos": lambda: {
            nome: (executar(["systemctl", "--user", "is-active", nome], 5.0)[1].strip() or "?")
            for nome in servicos
        },
        "usb": lambda: _usb(ler_arquivo, listar),
        "i2c": lambda: sorted(os.path.basename(p) for p in listar("/dev/i2c-*")),
        "seriais": lambda: sorted(listar("/dev/ttyUSB*") + listar("/dev/ttyACM*")),
        "cameras": lambda: sorted(listar("/dev/video*")),
        "temperatura_c": lambda: _temperatura(ler_arquivo, listar),
        "memoria": lambda: _memoria(ler_arquivo),
        "disco_livre_gb": lambda: round(_disco_livre(raiz), 1),
    }
    for nome, coletor in partes.items():
        try:
            inventario[nome] = coletor()
        except Exception:  # noqa: BLE001
            logger.debug("inventario: %s falhou", nome, exc_info=True)
            inventario[nome] = None
    return inventario


def _disco_livre(raiz: str) -> float:
    estado = os.statvfs(raiz)
    return estado.f_bavail * estado.f_frsize / 1e9


def texto(inventario: dict, nomes_usb: Callable[[dict], str] | None = None) -> str:
    """O inventario em portugues, para a IA e para ele responder em voz.

    Numero e fato, sem opiniao: "temperatura 71 C", e nao "estou quente".
    `nomes_usb` traduz um aparelho USB conhecido (dispositivos.nome_usb).
    """
    linhas = [
        f"MEUS SISTEMAS POR DENTRO ({inventario.get('maquina', '?')}, "
        f"{inventario.get('quando', '?')}):"
    ]
    git = inventario.get("git") or {}
    if git:
        sem = git.get("sem_commit") or []
        linhas.append(
            f"- codigo: {git.get('branch')} em {git.get('commit')}"
            + (f", com {len(sem)} arquivo(s) mudados sem commit" if sem else "")
        )
    servicos = inventario.get("servicos") or {}
    if servicos:
        linhas.append(
            "- servicos: " + ", ".join(f"{n} {estado}" for n, estado in sorted(servicos.items()))
        )
    usb = inventario.get("usb")
    if usb is not None:
        nomes = [
            nomes_usb(u) if nomes_usb else (u.get("nome") or f"{u['vid']}:{u['pid']}") for u in usb
        ]
        linhas.append(f"- USB ({len(usb)}): " + (", ".join(nomes) if nomes else "nada plugado"))
    for chave, rotulo in (
        ("i2c", "barramentos I2C"),
        ("seriais", "portas seriais"),
        ("cameras", "cameras"),
    ):
        valor = inventario.get(chave)
        if valor is not None:
            linhas.append(f"- {rotulo}: " + (", ".join(valor) if valor else "nenhum"))
    if (temperatura := inventario.get("temperatura_c")) is not None:
        linhas.append(f"- temperatura: {temperatura:.0f} C")
    memoria = inventario.get("memoria") or {}
    if memoria.get("total_mb"):
        linhas.append(f"- memoria: {memoria.get('livre_mb')} MB livres de {memoria['total_mb']} MB")
    if inventario.get("disco_livre_gb") is not None:
        linhas.append(f"- disco livre: {inventario['disco_livre_gb']} GB")
    return "\n".join(linhas)
