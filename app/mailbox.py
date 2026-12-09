"""메일함 화면(관리자 시연용 · 공개 체험용) 공통 로직.

체험 사용자는 자기 주소로 보낸 대화와 그 결과물에만 접근할 수 있어야 하므로
발신자 주소를 정확히 비교하고, 첨부·회신 접근 시 소유권을 확인한다.
"""
from __future__ import annotations

import mimetypes
from email.utils import parseaddr
from typing import Callable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import manual
from .config import settings
from .db import session_scope
from .mail.local import LOCAL_ADDRESS, inject_local_mail
from .models import Artifact, LocalMessage, OutboxMail, Request
from .timeutil import fmt

TRIAL_DOMAIN = "trial.mailroax"


def sender_addr(sender: str) -> str:
    return (parseaddr(sender)[1] or sender).strip().lower()


class Urls:
    def __init__(self, att: Callable[[int], str], inatt: Callable[[int, int], str], outbox: Callable[[int], str]):
        self.att, self.inatt, self.outbox = att, inatt, outbox


ADMIN_URLS = Urls(lambda a: f"/admin/artifacts/{a}?inline=1", lambda m, i: f"/admin/api/mailbox/inatt/{m}/{i}",
                  lambda o: f"/admin/outbox/{o}")
TRIAL_URLS = Urls(lambda a: f"/try/api/att/{a}", lambda m, i: f"/try/api/inatt/{m}/{i}", lambda o: f"/try/api/outbox/{o}")


def _kind(mime: str) -> str:
    return "video" if mime.startswith("video/") else "image" if mime.startswith("image/") else "file"


def my_thread_ids(s: Session, me: str) -> list[str]:
    tids: list[str] = []
    for m in s.scalars(select(LocalMessage).order_by(LocalMessage.id)):
        if sender_addr(m.sender) == me and m.thread_id not in tids:
            tids.append(m.thread_id)
    return tids


def owns_thread(s: Session, me: str, tid: str) -> bool:
    return any(sender_addr(m.sender) == me for m in s.scalars(select(LocalMessage).where(LocalMessage.thread_id == tid)))


def owns_artifact(s: Session, me: str, aid: int) -> Optional[Artifact]:
    a = s.get(Artifact, aid)
    if not a or a.kind in ("input_image", "input_media"):
        return None
    req = s.get(Request, a.request_id)
    return a if req and req.transport == "local" and owns_thread(s, me, req.thread_id) else None


def owns_outbox(s: Session, me: str, oid: int) -> Optional[OutboxMail]:
    o = s.get(OutboxMail, oid)
    return o if o and o.transport == "local" and owns_thread(s, me, o.thread_id) else None


def owns_inbound(s: Session, me: str, mid: int) -> Optional[LocalMessage]:
    m = s.get(LocalMessage, mid)
    return m if m and sender_addr(m.sender) == me else None


def threads(s: Session, me: str, urls: Urls) -> list[dict]:
    out = []
    for tid in my_thread_ids(s, me):
        msgs = []
        for m in s.scalars(select(LocalMessage).where(LocalMessage.thread_id == tid)):
            atts = [{"filename": a["filename"], "mime": a.get("mime", ""), "size": len(a.get("b64", "")) * 3 // 4,
                     "url": urls.inatt(m.id, i), "kind": _kind(a.get("mime", ""))}
                    for i, a in enumerate(m.attachments or [])]
            msgs.append({"id": f"in-{m.id}", "dir": "out", "from": m.sender, "subject": m.subject, "at": m.created_at,
                         "text": m.body, "attachments": atts})
        for o in s.scalars(select(OutboxMail).where(OutboxMail.thread_id == tid)):
            ids = o.attachment_ids or []
            arts = list(s.scalars(select(Artifact).where(Artifact.id.in_(ids)))) if ids else []
            msgs.append({"id": f"out-{o.id}", "dir": "in",
                         "from": f"{settings.service_name} <{settings.service_address or LOCAL_ADDRESS}>",
                         "subject": o.subject, "at": o.sent_at, "kind": o.kind, "html_url": urls.outbox(o.id),
                         "text": o.body_text[:200],
                         "attachments": [{"filename": a.filename, "mime": a.mime, "size": a.size, "url": urls.att(a.id),
                                          "kind": _kind(a.mime)} for a in arts]})
        msgs.sort(key=lambda x: x["at"])
        req = s.scalar(select(Request).where(Request.thread_id == tid).order_by(Request.id.desc()))
        for x in msgs:
            x["at_label"] = fmt(x["at"], "%m월 %d일 %H:%M")
            x["at"] = x["at"].isoformat()
        out.append({
            "thread_id": tid, "subject": msgs[0]["subject"] if msgs else "", "messages": msgs,
            "last_at": msgs[-1]["at"] if msgs else "", "last_label": msgs[-1]["at_label"] if msgs else "",
            "ticket": req.ticket if req else "", "status": req.status if req else "",
            "status_label": req.status_label if req else "",
        })
    out.sort(key=lambda t: t["last_at"], reverse=True)
    return out


def send(*, sender: str, subject: str, body: str, thread: str, kit: list[str],
         uploads: list[tuple[str, str, bytes]]) -> str:
    atts = []
    for name in kit:
        p = manual.sample_path(name)
        if p:
            atts.append((name, mimetypes.guess_type(name)[0] or "application/octet-stream", p.read_bytes()))
    atts += uploads
    in_reply_to = ""
    if thread:
        with session_scope() as s:
            last = s.scalar(select(LocalMessage).where(LocalMessage.thread_id == thread).order_by(LocalMessage.id.desc()))
            in_reply_to = last.rfc_message_id if last else ""
    mid = inject_local_mail(sender=sender, subject=subject[:300], body=body[:20000], thread_id=thread,
                            in_reply_to=in_reply_to, attachments=atts)
    with session_scope() as s:
        return s.scalar(select(LocalMessage.thread_id).where(LocalMessage.message_id == mid))
