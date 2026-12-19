"""Aviso de estranho por e-mail (decisao do dono, 2026-12-15).

O registro da fatia 4 do EDR-0039 ficava dentro do robo: foto, diario e
painel. Este modulo ouve o mesmo `sentinela.alerta` e manda e-mail com a
foto anexada, para o dono saber na hora, fora de casa.

Roda no Notebook, junto da Sentinela, porque e la que a foto esta.

Segredo fora do codigo e fora do orion.yaml: a senha (senha de app do
provedor, ex. Gmail) vem da variavel de ambiente ORION_EMAIL_SENHA.
Sem senha ou sem destinatario, nao envia e avisa no log - nunca derruba
o alerta nem a patrulha.
"""
from __future__ import annotations

import asyncio
import logging
import os
import smtplib
import time
from collections.abc import Callable
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from orion.kernel.event_bus import EventBus

logger = logging.getLogger(__name__)

VARIAVEL_SENHA = "ORION_EMAIL_SENHA"


class AlertaEmail:
    def __init__(
        self,
        event_bus: EventBus,
        conf: dict[str, Any],
        enviar: Callable[[EmailMessage], None] | None = None,
        senha: str | None = None,
    ) -> None:
        self._event_bus = event_bus
        self._conf = conf or {}
        self._enviar_injetado = enviar
        self._senha = senha if senha is not None else os.environ.get(VARIAVEL_SENHA, "")
        self._ultimo_envio = -1e9  # primeiro aviso sai ja (revisao 2026-12-15)
        self._avisou_sem_config = False

    def registrar(self) -> None:
        self._event_bus.subscribe("sentinela.alerta", self._ao_receber_alerta)
        logger.info("Alerta por e-mail ligado (destinatario: %s)", self._conf.get("destinatario"))

    def _configurado(self) -> bool:
        if self._conf.get("destinatario") and self._conf.get("remetente") and self._senha:
            return True
        if not self._avisou_sem_config:
            self._avisou_sem_config = True
            logger.warning(
                "Alerta por e-mail sem configuracao completa (remetente, "
                "destinatario ou %s): estranho fica so no registro do robo",
                VARIAVEL_SENHA,
            )
        return False

    async def _ao_receber_alerta(self, evento) -> None:
        if evento.dados.get("tipo") != "pessoa":
            return
        if not self._configurado():
            return
        # Cooldown proprio, maior que o da Sentinela: estranho parado na
        # frente nao vira enxurrada de e-mail.
        cooldown = float(self._conf.get("cooldown_s", 300))
        agora = time.monotonic()
        if agora - self._ultimo_envio < cooldown:
            return
        self._ultimo_envio = agora
        mensagem = self._montar(evento.dados)
        try:
            await asyncio.to_thread(self._enviar, mensagem)
            logger.info("Alerta de estranho enviado por e-mail")
        except Exception:  # noqa: BLE001 - e-mail fora do ar nao para o robo
            logger.warning("Falha ao enviar alerta de estranho por e-mail", exc_info=True)

    def _montar(self, dados: dict[str, Any]) -> EmailMessage:
        hora = dados.get("hora") or time.strftime("%Y-%m-%d %H:%M:%S")
        quantidade = dados.get("desconhecidos", 1)
        onde = "durante a patrulha" if dados.get("na_patrulha") else "em casa"
        mensagem = EmailMessage()
        mensagem["From"] = self._conf["remetente"]
        mensagem["To"] = self._conf["destinatario"]
        mensagem["Subject"] = f"Atom: pessoa desconhecida {onde} - {hora}"
        mensagem.set_content(
            f"O Atom registrou {quantidade} pessoa(s) desconhecida(s) {onde}, "
            f"as {hora}.\nA foto segue anexada, quando disponivel.\n"
        )
        foto = dados.get("foto")
        if foto and Path(foto).is_file():
            mensagem.add_attachment(
                Path(foto).read_bytes(),
                maintype="image",
                subtype="jpeg",
                filename=Path(foto).name,
            )
        return mensagem

    def _enviar(self, mensagem: EmailMessage) -> None:
        if self._enviar_injetado is not None:
            self._enviar_injetado(mensagem)
            return
        servidor = self._conf.get("smtp_servidor", "smtp.gmail.com")
        porta = int(self._conf.get("smtp_porta", 465))
        if porta == 465:
            with smtplib.SMTP_SSL(servidor, porta, timeout=20) as smtp:
                smtp.login(self._conf["remetente"], self._senha)
                smtp.send_message(mensagem)
        else:
            with smtplib.SMTP(servidor, porta, timeout=20) as smtp:
                smtp.starttls()
                smtp.login(self._conf["remetente"], self._senha)
                smtp.send_message(mensagem)
