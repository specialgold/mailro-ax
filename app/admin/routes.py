from __future__ import annotations

import asyncio
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request as HttpRequest, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import pipeline, worker
from ..config import settings
from ..db import get_session
from ..mail import active_transports
from ..mail.local import LOCAL_ADDRESS, inject_local_mail
from ..models import (
    Artifact,
    Event,
    InboundMessage,
    LlmUsage,
    LocalMessage,
    OutboxMail,
    Output,
    Request,
    RequestStatus as RS,
    TaskType,
    VideoJob,
)
from ..timeutil import fmt
from . import stats
from .auth import check_same_origin, current_admin

templates = Jinja2Templates(directory=str(__import__("pathlib").Path(__file__).resolve().parent.parent / "templates"))
templates.env.filters["kst"] = fmt
templates.env.filters["num"] = lambda v: f"{int(v or 0):,}"


def _iso_kst(v: str, pattern: str = "%m-%d %H:%M") -> str:
    from datetime import datetime

    try:
        return fmt(datetime.fromisoformat(v), pattern)
    except (TypeError, ValueError):
        return "-"


templates.env.filters["iso_kst"] = _iso_kst
templates.env.globals["settings"] = settings
templates.env.globals["RS"] = RS
templates.env.globals["TaskType"] = TaskType

router = APIRouter(prefix="/admin", dependencies=[Depends(current_admin)])
PAGE_SIZE = 30


def _render(request: HttpRequest, name: str, **ctx):
    ctx.setdefault("admin", current_admin(request))
    ctx.setdefault("nav", name.split("/")[-1].split(".")[0])
    return templates.TemplateResponse(request, name, ctx)


@router.get("", response_class=HTMLResponse)
def dashboard(request: HttpRequest, s: Session = Depends(get_session)):
    data = stats.dashboard(s)
    return _render(request, "admin/dashboard.html", d=data, worker=worker.get_kv("worker"))


@router.get("/api/stats")
def api_stats(s: Session = Depends(get_session)):
    d = stats.dashboard(s)
    return {"kpi": d["kpi"], "daily": d["daily"], "by_type": d["by_type"],
            "by_status": [(a, b) for a, b, _ in d["by_status"]], "by_purpose": d["by_purpose"]}


@router.get("/requests", response_class=HTMLResponse)
def request_list(request: HttpRequest, status: str = "", type: str = "", q: str = "", page: int = 1,
                 s: Session = Depends(get_session)):
    stmt = select(Request)
    if status:
        stmt = stmt.where(Request.status == status)
    if type:
        stmt = stmt.where(Request.task_type == type)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Request.subject.ilike(like), Request.sender_email.ilike(like),
                              Request.ticket.ilike(like)))
    total = s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(s.scalars(stmt.order_by(Request.id.desc()).offset((max(page, 1) - 1) * PAGE_SIZE).limit(PAGE_SIZE)))
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    return _render(request, "admin/requests.html", rows=rows, total=total, page=page, pages=pages,
                   f_status=status, f_type=type, q=q, nav="requests")


@router.get("/requests/{rid}", response_class=HTMLResponse)
def request_detail(rid: int, request: HttpRequest, s: Session = Depends(get_session)):
    req = s.get(Request, rid)
    if not req:
        raise HTTPException(404)
    outputs = list(s.scalars(select(Output).where(Output.request_id == rid).order_by(Output.version.desc())))
    arts = s.execute(select(Artifact.id, Artifact.kind, Artifact.filename, Artifact.size, Artifact.output_id,
                            Artifact.mime).where(Artifact.request_id == rid).order_by(Artifact.id)).all()
    events = list(s.scalars(select(Event).where(Event.request_id == rid).order_by(Event.id)))
    mails = list(s.scalars(select(OutboxMail).where(OutboxMail.request_id == rid).order_by(OutboxMail.id)))
    inbound = list(s.scalars(select(InboundMessage).where(InboundMessage.request_id == rid)
                             .order_by(InboundMessage.id)))
    usage = s.execute(select(func.count(LlmUsage.id), func.coalesce(func.sum(LlmUsage.total_tokens), 0),
                             func.coalesce(func.sum(LlmUsage.cost_usd), 0.0))
                      .where(LlmUsage.request_id == rid)).one()
    jobs = list(s.scalars(select(VideoJob).where(VideoJob.request_id == rid).order_by(VideoJob.id)))
    return _render(request, "admin/request_detail.html", req=req, outputs=outputs, arts=arts, events=events,
                   mails=mails, inbound=inbound, usage=usage, jobs=jobs, nav="requests")


@router.post("/requests/{rid}/retry", dependencies=[Depends(check_same_origin)])
async def request_retry(rid: int, s: Session = Depends(get_session)):
    req = s.get(Request, rid)
    if not req:
        raise HTTPException(404)
    if req.status not in (RS.FAILED, RS.PROCESSING, RS.RECEIVED):
        raise HTTPException(400, "오류/대기 상태에서만 재처리할 수 있습니다.")
    req.status = RS.FAILED
    req.retry_count = 0
    s.commit()
    pipeline.log_event(rid, "manual_retry", "관리자 재처리")
    await asyncio.to_thread(pipeline.process_request, rid)
    return RedirectResponse(f"/admin/requests/{rid}", status_code=303)


@router.post("/requests/{rid}/approve", dependencies=[Depends(check_same_origin)])
async def request_approve(rid: int, request: HttpRequest, s: Session = Depends(get_session)):
    req = s.get(Request, rid)
    if not req or req.status != RS.AWAITING_APPROVAL:
        raise HTTPException(400, "승인 대기 상태가 아닙니다.")
    await asyncio.to_thread(pipeline.approve, rid, f"admin:{current_admin(request)}")
    return RedirectResponse(f"/admin/requests/{rid}", status_code=303)


@router.get("/artifacts/{aid}")
def artifact_download(aid: int, request: HttpRequest, inline: bool = False, s: Session = Depends(get_session)):
    a = s.get(Artifact, aid)
    if not a:
        raise HTTPException(404)
    return bytes_response(request, a.data, a.mime, a.filename, inline=inline)


def bytes_response(request: HttpRequest, data: bytes, mime: str, filename: str, *, inline: bool) -> Response:
    """Range 요청을 지원하는 파일 응답(브라우저 영상 재생·탐색용)."""
    import re as _re

    headers = {"Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(filename)}",
               "Accept-Ranges": "bytes"}
    rng = request.headers.get("range", "")
    m = _re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
    size = len(data)
    if m and size:
        start = int(m.group(1)) if m.group(1) else max(size - int(m.group(2) or 0), 0)
        end = int(m.group(2)) if (m.group(1) and m.group(2)) else size - 1
        end = min(end, size - 1)
        if start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return Response(data[start:end + 1], status_code=206, media_type=mime, headers=headers)
    return Response(data, media_type=mime, headers=headers)


@router.get("/outbox/{mid}", response_class=HTMLResponse)
def outbox_view(mid: int, s: Session = Depends(get_session)):
    m = s.get(OutboxMail, mid)
    if not m:
        raise HTTPException(404)
    # 메일 HTML은 샌드박스 iframe(srcdoc)으로만 표시
    return HTMLResponse(m.body_html or f"<pre>{m.body_text}</pre>",
                        headers={"Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'"})


@router.get("/usage", response_class=HTMLResponse)
def usage_page(request: HttpRequest, s: Session = Depends(get_session)):
    d = stats.dashboard(s, days=30)
    recent = list(s.scalars(select(LlmUsage).order_by(LlmUsage.id.desc()).limit(50)))
    return _render(request, "admin/usage.html", d=d, daily=stats.usage_daily(s), recent=recent, nav="usage")


# ------------------------------------------------------------------ 시뮬레이터

@router.get("/simulator", response_class=HTMLResponse)
def simulator(request: HttpRequest, thread: str = "", subject: str = "", body: str = "", samples: str = "",
              s: Session = Depends(get_session)):
    threads = s.execute(select(LocalMessage.thread_id, func.min(LocalMessage.subject), func.max(LocalMessage.id),
                               func.count(LocalMessage.id))
                        .group_by(LocalMessage.thread_id).order_by(func.max(LocalMessage.id).desc()).limit(30)).all()
    convo = []
    if thread:
        for m in s.scalars(select(LocalMessage).where(LocalMessage.thread_id == thread)):
            convo.append({"dir": "in", "at": m.created_at, "who": m.sender, "subject": m.subject, "body": m.body,
                          "atts": [a["filename"] for a in m.attachments or []], "processed": m.processed})
        for o in s.scalars(select(OutboxMail).where(OutboxMail.thread_id == thread)):
            ids = o.attachment_ids or []
            metas = s.execute(select(Artifact.id, Artifact.filename, Artifact.mime)
                              .where(Artifact.id.in_(ids))).all() if ids else []
            convo.append({"dir": "out", "at": o.sent_at, "who": LOCAL_ADDRESS, "subject": o.subject, "id": o.id,
                          "kind": o.kind, "atts": metas})
        convo.sort(key=lambda x: x["at"])
    req = s.scalar(select(Request).where(Request.thread_id == thread).order_by(Request.id.desc())) if thread else None
    last_in = s.scalar(select(LocalMessage).where(LocalMessage.thread_id == thread)
                       .order_by(LocalMessage.id.desc())) if thread else None
    from .. import manual

    picked = {x for x in samples.split(",") if x}
    return _render(request, "admin/simulator.html", threads=threads, thread=thread, convo=convo, req=req,
                   last_in=last_in, samples=SAMPLES, nav="simulator", prefill_subject=subject,
                   prefill_body=body, kit=manual.sample_files(), picked=picked,
                   default_sender=(settings.admin_emails[0] if settings.admin_emails else "tester@dongseo.ac.kr"))


@router.post("/simulator/send", dependencies=[Depends(check_same_origin)])
async def simulator_send(sender: str = Form(...), subject: str = Form(""), body: str = Form(""),
                         thread: str = Form(""), files: list[UploadFile] = File(default=[]),
                         kit: list[str] = Form(default=[])):
    import mimetypes

    from .. import manual

    atts = []
    for name in kit:  # 테스트 키트 샘플 첨부 (허용 목록만)
        p = manual.sample_path(name)
        if p:
            atts.append((name, mimetypes.guess_type(name)[0] or "application/octet-stream", p.read_bytes()))
    for f in files or []:
        if f.filename:
            data = await f.read()
            atts.append((f.filename, f.content_type or "application/octet-stream", data))
    in_reply_to = ""
    if thread:
        from ..db import session_scope

        with session_scope() as s2:
            last = s2.scalar(select(LocalMessage).where(LocalMessage.thread_id == thread)
                             .order_by(LocalMessage.id.desc()))
            in_reply_to = last.rfc_message_id if last else ""
    mid = inject_local_mail(sender=sender, subject=subject, body=body, thread_id=thread,
                            in_reply_to=in_reply_to, attachments=atts)
    await asyncio.to_thread(worker.tick)
    from ..db import session_scope

    with session_scope() as s2:
        tid = s2.scalar(select(LocalMessage.thread_id).where(LocalMessage.message_id == mid))
    return RedirectResponse(f"/admin/simulator?thread={tid}", status_code=303)


@router.post("/worker/tick", dependencies=[Depends(check_same_origin)])
async def worker_tick(request: HttpRequest):
    await asyncio.to_thread(worker.tick)
    return RedirectResponse(request.headers.get("referer") or "/admin", status_code=303)


@router.get("/system", response_class=HTMLResponse)
def system_page(request: HttpRequest):
    gmail = None
    if settings.mail_transport == "gmail":
        from ..mail import get_transport

        tr = get_transport("gmail")
        gmail = tr.health() if hasattr(tr, "health") else None
    from .. import background
    from ..media import ffmpeg as ff
    from ..media import transcribe

    media = {"ffmpeg": ff.version() if ff.available() else "", "whisper": transcribe.status(),
             "pending": background.pending()}
    return _render(request, "admin/system.html", gmail=gmail, worker=worker.get_kv("worker"),
                   transports=active_transports(), media=media, nav="system")


def _samples() -> list[dict]:
    from .. import manual

    out = [{"label": f["name"], "subject": f["ex_subject"], "body": f["ex_body"], "files": ",".join(f["ex_files"])}
           for f in manual.FORMS]
    out += [
        {"label": "보완요청 유도", "subject": "[카드뉴스] 특강 홍보", "body": "다음 주 특강 카드뉴스 부탁해요.", "files": ""},
        {"label": "개인정보 차단", "subject": "[문의] 장학금 신청 확인",
         "body": "학생 김철수 주민번호 030101-3123456 장학금 신청 확인 부탁드립니다.", "files": ""},
        {"label": "사용 안내", "subject": "도움말", "body": "사용법 알려주세요", "files": ""},
    ]
    return out


SAMPLES = _samples()


# ------------------------------------------------------------------ 시연용 메일함 (시뮬레이터를 메일 앱처럼)

@router.get("/mailbox", response_class=HTMLResponse)
def mailbox_page(request: HttpRequest, user: str = ""):
    from .. import manual

    me = (user or (settings.admin_emails[0] if settings.admin_emails else "tester@dongseo.ac.kr")).strip().lower()
    return templates.TemplateResponse(request, "admin/mailbox.html", {
        "me": me, "service": settings.service_address or LOCAL_ADDRESS, "kit": manual.sample_files(),
        "forms": manual.FORMS, "demo_ai": bool(__import__("os").getenv("LLM_BACKEND")),
    })


def _att_meta(a) -> dict:
    url = f"/admin/artifacts/{a.id}?inline=1"
    return {"filename": a.filename, "mime": a.mime, "size": a.size, "url": url,
            "kind": "video" if a.mime.startswith("video/") else "image" if a.mime.startswith("image/") else "file"}


@router.get("/api/mailbox")
def mailbox_api(user: str, s: Session = Depends(get_session)):
    me = user.strip().lower()
    rows = list(s.scalars(select(LocalMessage).order_by(LocalMessage.id)))
    mine = [m for m in rows if me in m.sender.lower()]
    tids = []
    for m in mine:
        if m.thread_id not in tids:
            tids.append(m.thread_id)
    threads = []
    for tid in tids:
        msgs = []
        for m in (x for x in rows if x.thread_id == tid):
            atts = [{"filename": a["filename"], "mime": a.get("mime", ""), "size": len(a.get("b64", "")) * 3 // 4,
                     "url": f"/admin/api/mailbox/inatt/{m.id}/{i}",
                     "kind": "video" if a.get("mime", "").startswith("video/") else
                     "image" if a.get("mime", "").startswith("image/") else "file"}
                    for i, a in enumerate(m.attachments or [])]
            msgs.append({"id": f"in-{m.id}", "dir": "out", "from": m.sender, "subject": m.subject, "at": m.created_at,
                         "text": m.body, "attachments": atts})
        for o in s.scalars(select(OutboxMail).where(OutboxMail.thread_id == tid)):
            ids = o.attachment_ids or []
            arts = list(s.scalars(select(Artifact).where(Artifact.id.in_(ids)))) if ids else []
            msgs.append({"id": f"out-{o.id}", "dir": "in", "from": f"{settings.service_name} <{settings.service_address or LOCAL_ADDRESS}>",
                         "subject": o.subject, "at": o.sent_at, "kind": o.kind, "html_url": f"/admin/outbox/{o.id}",
                         "text": o.body_text[:200], "attachments": [_att_meta(a) for a in arts]})
        msgs.sort(key=lambda x: x["at"])
        req = s.scalar(select(Request).where(Request.thread_id == tid).order_by(Request.id.desc()))
        for x in msgs:
            x["at_label"] = fmt(x["at"], "%m월 %d일 %H:%M")
            x["at"] = x["at"].isoformat()
        threads.append({
            "thread_id": tid, "subject": msgs[0]["subject"] if msgs else "", "messages": msgs,
            "last_at": msgs[-1]["at"] if msgs else "", "last_label": msgs[-1]["at_label"] if msgs else "",
            "ticket": req.ticket if req else "", "status": req.status if req else "",
            "status_label": req.status_label if req else "",
        })
    threads.sort(key=lambda t: t["last_at"], reverse=True)
    return {"threads": threads}


@router.get("/api/mailbox/inatt/{mid}/{idx}")
def mailbox_inbound_attachment(mid: int, idx: int, request: HttpRequest, s: Session = Depends(get_session)):
    import base64

    m = s.get(LocalMessage, mid)
    if not m or idx >= len(m.attachments or []):
        raise HTTPException(404)
    a = m.attachments[idx]
    return bytes_response(request, base64.b64decode(a["b64"]), a.get("mime") or "application/octet-stream",
                          a["filename"], inline=True)


@router.post("/api/mailbox/send", dependencies=[Depends(check_same_origin)])
async def mailbox_send(sender: str = Form(...), subject: str = Form(""), body: str = Form(""),
                       thread: str = Form(""), files: list[UploadFile] = File(default=[]),
                       kit: list[str] = Form(default=[])):
    import mimetypes

    from .. import manual
    from ..db import session_scope

    atts = []
    for name in kit:
        p = manual.sample_path(name)
        if p:
            atts.append((name, mimetypes.guess_type(name)[0] or "application/octet-stream", p.read_bytes()))
    for f in files or []:
        if f.filename:
            atts.append((f.filename, f.content_type or "application/octet-stream", await f.read()))
    in_reply_to = ""
    if thread:
        with session_scope() as s2:
            last = s2.scalar(select(LocalMessage).where(LocalMessage.thread_id == thread)
                             .order_by(LocalMessage.id.desc()))
            in_reply_to = last.rfc_message_id if last else ""
    mid = inject_local_mail(sender=sender, subject=subject, body=body, thread_id=thread, in_reply_to=in_reply_to,
                            attachments=atts)
    with session_scope() as s2:
        tid = s2.scalar(select(LocalMessage.thread_id).where(LocalMessage.message_id == mid))
    # 처리는 백그라운드로 (메일 앱처럼 보내기 후 바로 돌아오고, 회신은 나중에 도착)
    asyncio.get_running_loop().run_in_executor(None, worker.tick)
    return {"thread_id": tid}
