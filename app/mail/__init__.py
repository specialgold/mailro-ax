from __future__ import annotations

from ..config import settings
from .local import LocalTransport
from .types import IncomingMail, MailAttachment, MailTransport, OutgoingMail

_transports: dict[str, MailTransport] = {}


def get_transport(name: str) -> MailTransport:
    if name not in _transports:
        if name == "gmail":
            from .gmail import GmailTransport

            _transports[name] = GmailTransport()
        elif name == "local":
            _transports[name] = LocalTransport()
        else:
            raise ValueError(f"알 수 없는 전송 방식: {name}")
    return _transports[name]


def set_transport(name: str, transport: MailTransport) -> None:
    """테스트용 주입."""
    _transports[name] = transport


def active_transports() -> list[str]:
    """폴링 대상. 시뮬레이터(local)는 항상 포함."""
    names = ["local"]
    if settings.mail_transport == "gmail":
        names.insert(0, "gmail")
    return names


__all__ = [
    "IncomingMail", "MailAttachment", "MailTransport", "OutgoingMail",
    "get_transport", "set_transport", "active_transports",
]
