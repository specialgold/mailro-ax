from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Protocol


@dataclass
class MailAttachment:
    filename: str
    mime: str
    data: bytes

    @property
    def size(self) -> int:
        return len(self.data)


@dataclass
class IncomingMail:
    transport: str
    message_id: str          # 전송계층 고유 ID (Gmail message id 등)
    thread_id: str
    rfc_message_id: str      # Message-ID 헤더
    in_reply_to: str
    references: str
    sender_email: str
    sender_name: str
    subject: str
    text: str
    html: str = ""
    attachments: list[MailAttachment] = field(default_factory=list)
    date: Optional[datetime] = None
    auth_results: str = ""   # Authentication-Results 헤더 원문
    auto_submitted: bool = False  # 자동응답/메일링 여부

    @property
    def sender_domain(self) -> str:
        return self.sender_email.rsplit("@", 1)[-1].lower() if "@" in self.sender_email else ""


@dataclass
class OutgoingMail:
    to_email: str
    subject: str
    text: str
    html: str = ""
    thread_id: str = ""
    in_reply_to: str = ""
    references: str = ""
    attachments: list[MailAttachment] = field(default_factory=list)
    reply_to: str = ""


class MailTransport(Protocol):
    name: str

    def fetch_new(self, limit: int) -> list[IncomingMail]:
        ...

    def mark_processed(self, mail: IncomingMail) -> None:
        ...

    def send(self, mail: OutgoingMail) -> str:
        """발송 후 전송계층 메시지 ID 반환."""
        ...

    def own_address(self) -> str:
        ...
