"""로컬 시뮬레이터 전송계층.

Google Cloud 설정 전에도 관리자 화면에서 가상 메일을 넣어 전체 흐름을 시연·검증할 수 있다.
발송 메일은 outbox 테이블(공통 기록)에 남으므로 send()는 ID만 만든다.
"""
from __future__ import annotations

import base64
import uuid

from sqlalchemy import select

from ..db import session_scope
from ..models import LocalMessage
from .types import IncomingMail, MailAttachment, OutgoingMail

LOCAL_ADDRESS = "axmail@simulator.local"


class LocalTransport:
    name = "local"

    def own_address(self) -> str:
        return LOCAL_ADDRESS

    def fetch_new(self, limit: int) -> list[IncomingMail]:
        with session_scope() as s:
            rows = s.scalars(
                select(LocalMessage).where(LocalMessage.processed.is_(False)).order_by(LocalMessage.id).limit(limit)
            ).all()
            out = []
            for r in rows:
                name, _, addr = r.sender.rpartition("<")
                email = (addr.rstrip(">") if addr else r.sender).strip().lower()
                atts = [
                    MailAttachment(filename=a["filename"], mime=a.get("mime", "application/octet-stream"),
                                   data=base64.b64decode(a["b64"]))
                    for a in (r.attachments or [])
                ]
                out.append(IncomingMail(
                    transport=self.name, message_id=r.message_id, thread_id=r.thread_id,
                    rfc_message_id=r.rfc_message_id, in_reply_to=r.in_reply_to, references=r.in_reply_to,
                    sender_email=email, sender_name=name.strip().strip('"'), subject=r.subject, text=r.body,
                    attachments=atts,
                ))
            return out

    def mark_processed(self, mail: IncomingMail) -> None:
        with session_scope() as s:
            row = s.scalar(select(LocalMessage).where(LocalMessage.message_id == mail.message_id))
            if row:
                row.processed = True

    def send(self, mail: OutgoingMail) -> str:
        return f"local-out-{uuid.uuid4().hex[:12]}"


def inject_local_mail(*, sender: str, subject: str, body: str, thread_id: str = "",
                      in_reply_to: str = "", attachments: list[tuple[str, str, bytes]] | None = None) -> str:
    """시뮬레이터 수신함에 메일 1건을 넣는다. thread_id를 주면 기존 대화에 대한 회신으로 취급."""
    mid = f"local-{uuid.uuid4().hex[:16]}"
    with session_scope() as s:
        s.add(LocalMessage(
            message_id=mid,
            thread_id=thread_id or f"lt-{uuid.uuid4().hex[:12]}",
            rfc_message_id=f"<{mid}@simulator.local>",
            in_reply_to=in_reply_to,
            sender=sender,
            subject=subject,
            body=body,
            attachments=[
                {"filename": fn, "mime": mime, "b64": base64.b64encode(data).decode()}
                for fn, mime, data in (attachments or [])
            ],
        ))
    return mid
