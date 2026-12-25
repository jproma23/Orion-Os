"""Identificacao das duas pontas do link TCP Notebook <-> Pi (EDR-0041).

Desafio e resposta com HMAC-SHA256: as duas pontas provam que conhecem o
segredo sem que ele passe pela rede. Roda ANTES de a conexao virar um link.

Os quadros tem tamanho fixo e sao lidos com `readexactly`: um estranho nao
consegue encher a memoria com um prefixo de tamanho falso, e o que vier colado
depois continua no StreamReader para o decodificador normal.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import secrets

VARIAVEL_SEGREDO = "ORION_SEGREDO_LINK"

#: Quanto o Pi espera a resposta de quem conectou.
PRAZO_SERVIDOR_S = 5.0
#: Quanto o Notebook espera o Pi. Menor que TIMEOUT_CONEXAO_RASPBERRY_S (3 s,
#: boot.py) para o motivo certo chegar ao log em vez de um timeout mudo.
PRAZO_CLIENTE_S = 2.0

_DESAFIO = b"ORION-LINK1?"
_RESPOSTA = b"ORION-LINK1!"
_ACEITO = b"ORION-LINK1+"
_NONCE = 32
_PROVA = hashlib.sha256().digest_size


class ErroIdentificacao(Exception):
    """A outra ponta nao provou que conhece o segredo."""


def segredo_do_ambiente() -> str:
    return os.environ.get(VARIAVEL_SEGREDO, "").strip()


def _prova(segredo: str, papel: bytes, nonce_pi: bytes, nonce_notebook: bytes) -> bytes:
    # O papel entra na conta para a prova de um lado nao servir para o outro.
    return hmac.new(segredo.encode(), papel + nonce_pi + nonce_notebook, hashlib.sha256).digest()


async def _ler(reader: asyncio.StreamReader, marca: bytes, tamanho: int) -> bytes:
    dados = await reader.readexactly(len(marca) + tamanho)
    if not dados.startswith(marca):
        raise ErroIdentificacao("a outra ponta nao se identificou")
    return dados[len(marca) :]


async def identificar_como_servidor(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, segredo: str
) -> None:
    """Lado do Pi. Volta normalmente se o cliente provou o segredo."""
    try:
        async with asyncio.timeout(PRAZO_SERVIDOR_S):
            nonce_pi = secrets.token_bytes(_NONCE)
            writer.write(_DESAFIO + nonce_pi)
            await writer.drain()
            resposta = await _ler(reader, _RESPOSTA, _NONCE + _PROVA)
            nonce_notebook, prova = resposta[:_NONCE], resposta[_NONCE:]
            if not hmac.compare_digest(
                prova, _prova(segredo, b"notebook", nonce_pi, nonce_notebook)
            ):
                raise ErroIdentificacao("segredo diferente")
            writer.write(_ACEITO + _prova(segredo, b"pi", nonce_pi, nonce_notebook))
            await writer.drain()
    except TimeoutError as erro:
        raise ErroIdentificacao("nao se identificou no prazo") from erro
    except (OSError, asyncio.IncompleteReadError) as erro:
        raise ErroIdentificacao("saiu sem se identificar") from erro


async def identificar_como_cliente(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, segredo: str
) -> None:
    """Lado do Notebook. Volta normalmente se o Pi aceitou e tambem provou."""
    try:
        async with asyncio.timeout(PRAZO_CLIENTE_S):
            nonce_pi = await _ler(reader, _DESAFIO, _NONCE)
            nonce_notebook = secrets.token_bytes(_NONCE)
            writer.write(
                _RESPOSTA
                + nonce_notebook
                + _prova(segredo, b"notebook", nonce_pi, nonce_notebook)
            )
            await writer.drain()
            prova = await _ler(reader, _ACEITO, _PROVA)
            if not hmac.compare_digest(prova, _prova(segredo, b"pi", nonce_pi, nonce_notebook)):
                raise ErroIdentificacao("o Pi respondeu com outro segredo")
    except TimeoutError as erro:
        raise ErroIdentificacao(
            f"o Pi nao pediu identificacao no prazo (falta {VARIAVEL_SEGREDO} nele?)"
        ) from erro
    except (OSError, asyncio.IncompleteReadError) as erro:
        raise ErroIdentificacao(
            f"o Pi recusou a conexao ({VARIAVEL_SEGREDO} diferente?)"
        ) from erro
