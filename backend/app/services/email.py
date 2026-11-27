"""Outgoing email over SMTP.

Email is optional: when `SMTP_HOST` is not configured no sender is built and callers fall
back to sharing links manually (the API tells the client which happened). Sending runs in
a background task after the response, and failures are logged, never raised to clients.
"""

from __future__ import annotations

import html
import logging
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from typing import Protocol

from app.core.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class OutgoingEmail:
    to: str
    subject: str
    text_body: str
    html_body: str | None = None


class EmailSender(Protocol):
    def send(self, message: OutgoingEmail) -> None: ...


class SmtpEmailSender:
    def __init__(self, settings: Settings) -> None:
        if not settings.smtp_host:
            raise ValueError("SMTP_HOST is not configured")
        self._host = settings.smtp_host
        self._port = settings.smtp_port
        self._username = settings.smtp_username
        self._password = (
            settings.smtp_password.get_secret_value() if settings.smtp_password else None
        )
        self._starttls = settings.smtp_starttls
        self._ssl = settings.smtp_ssl
        self._timeout = settings.smtp_timeout_seconds
        self._sender = settings.email_from

    def send(self, message: OutgoingEmail) -> None:
        msg = EmailMessage()
        msg["From"] = self._sender
        msg["To"] = message.to
        msg["Subject"] = message.subject
        msg.set_content(message.text_body)
        if message.html_body:
            msg.add_alternative(message.html_body, subtype="html")

        context = ssl.create_default_context()
        smtp: smtplib.SMTP
        if self._ssl:
            smtp = smtplib.SMTP_SSL(self._host, self._port, timeout=self._timeout, context=context)
        else:
            smtp = smtplib.SMTP(self._host, self._port, timeout=self._timeout)
        with smtp:
            if self._starttls and not self._ssl:
                smtp.starttls(context=context)
            if self._username and self._password:
                smtp.login(self._username, self._password)
            smtp.send_message(msg)


def build_email_sender(settings: Settings) -> EmailSender | None:
    return SmtpEmailSender(settings) if settings.smtp_host else None


def _mask_email(address: str) -> str:
    local, _, domain = address.partition("@")
    return f"{local[:1]}***@{domain}"


def send_email_safely(sender: EmailSender, message: OutgoingEmail) -> None:
    """Background-task entry point: deliver and log the outcome without leaking addresses."""
    try:
        sender.send(message)
        logger.info("Email '%s' sent to %s", message.subject, _mask_email(message.to))
    except Exception:
        logger.exception(
            "Failed to send email '%s' to %s", message.subject, _mask_email(message.to)
        )


def build_invitation_email(
    *,
    to: str,
    gym_name: str,
    inviter_name: str,
    role: str,
    invite_url: str,
    expires_at: datetime,
) -> OutgoingEmail:
    expires = expires_at.strftime("%Y-%m-%d %H:%M UTC")
    text_body = (
        f"Hi,\n\n{inviter_name} invited you to join {gym_name} on GymNexus AI as a {role}.\n\n"
        f"Accept the invitation: {invite_url}\n\n"
        f"This link expires on {expires}. If you were not expecting this invitation, "
        "you can ignore this email.\n"
    )
    # All user-controlled values are HTML-escaped to prevent markup injection.
    safe_gym, safe_inviter, safe_role = (html.escape(v) for v in (gym_name, inviter_name, role))
    safe_url = html.escape(invite_url, quote=True)
    html_body = (
        f"<p>Hi,</p><p><strong>{safe_inviter}</strong> invited you to join "
        f"<strong>{safe_gym}</strong> on GymNexus AI as a <strong>{safe_role}</strong>.</p>"
        f'<p><a href="{safe_url}">Accept the invitation</a></p>'
        f"<p>This link expires on {html.escape(expires)}. If you were not expecting this "
        "invitation, you can ignore this email.</p>"
    )
    return OutgoingEmail(
        to=to,
        subject=f"You're invited to join {gym_name} on GymNexus AI",
        text_body=text_body,
        html_body=html_body,
    )
