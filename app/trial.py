"""공개 체험 메일함 (/try) — 로그인·이메일 권한 없이 누구나 메일로AX를 써 볼 수 있다.

- 브라우저마다 서명된 쿠키로 체험 주소(guest-xxxx@trial.mailroax)를 발급
- 자기 대화·결과물에만 접근 (소유권 확인)
- 사용량 보호: 1인/일, IP/일, 처리 대기열, 업로드 용량 제한
"""
from __future__ import annotations

import asyncio
import base64
import secrets
import threading
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request as HttpRequest, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import background, mailbox, manual, session, worker
from .admin.auth import check_same_origin, client_ip
from .admin.routes import bytes_response, templates
from .config import settings
from .db import get_session
from .mail.local import LOCAL_ADDRESS
from .models import Request
from .timeutil import local_day_start_utc

router = APIRouter(prefix="/try")
COOKIE = "axtry"
_ip_counts: dict[tuple[str, str], int] = {}
_ip_lock = threading.Lock()


def _identity(request: HttpRequest) -> tuple[str, str] | None:
    data = session.verify(request.cookies.get(COOKIE, ""))
    if data and data.get("role") == "trial" and data.get("id"):
        gid = str(data["id"])
        return gid, f"guest-{gid}@{mailbox.TRIAL_DOMAIN}"
    return None


def me(request: HttpRequest) -> str:
    if not settings.trial_enabled:
        raise HTTPException(404)
    ident = _identity(request)
    if not ident:
        raise HTTPException(401, "체험 세션이 없습니다. 페이지를 새로고침해 주세요.")
    return ident[1]


def _used_today(s: Session, addr: str) -> int:
    return s.scalar(select(func.count(Request.id)).where(Request.sender_email == addr,
                                                         Request.created_at >= local_day_start_utc())) or 0


@router.get("", response_class=HTMLResponse)
def try_page(request: HttpRequest, form: str = "", s: Session = Depends(get_session)):
    if not settings.trial_enabled:
        raise HTTPException(404, "체험 기능이 꺼져 있습니다.")
    ident = _identity(request)
    new_cookie = None
    if not ident:
        gid = secrets.token_hex(4)
        ident = (gid, f"guest-{gid}@{mailbox.TRIAL_DOMAIN}")
        new_cookie = session.sign({"role": "trial", "id": gid}, 90 * 86400)
    prefill = None
    for f in manual.FORMS:
        if f["key"] == form:
            prefill = {"subject": f["ex_subject"], "body": f["ex_body"], "kit": f["ex_files"]}
    used = _used_today(s, ident[1])
    resp = templates.TemplateResponse(request, "admin/mailbox.html", {
        "me": ident[1], "me_label": f"체험 사용자 · guest-{ident[0]}",
        "service": settings.service_address or LOCAL_ADDRESS, "kit": manual.sample_files(), "forms": manual.FORMS,
        "demo_ai": bool(__import__("os").getenv("LLM_BACKEND")),
        "api_list": "/try/api/mailbox", "api_send": "/try/api/send", "trial": True,
        "back_url": "/", "back_label": "사용 안내", "prefill": prefill,
        "quota": {"used": used, "limit": settings.trial_daily_limit},
    })
    if new_cookie:
        resp.set_cookie(COOKIE, new_cookie, max_age=90 * 86400, httponly=True, samesite="lax",
                        secure=session.is_https(request), path="/")
    return resp


@router.get("/api/mailbox")
def try_mailbox(request: HttpRequest, s: Session = Depends(get_session)):
    addr = me(request)
    return {"threads": mailbox.threads(s, addr, mailbox.TRIAL_URLS),
            "quota": {"used": _used_today(s, addr), "limit": settings.trial_daily_limit}}


def _ip_hit(ip: str) -> int:
    key = (ip, date.today().isoformat())
    with _ip_lock:
        for k in [k for k in _ip_counts if k[1] != key[1]]:
            _ip_counts.pop(k, None)
        _ip_counts[key] = _ip_counts.get(key, 0) + 1
        return _ip_counts[key]


@router.post("/api/send", dependencies=[Depends(check_same_origin)])
async def try_send(request: HttpRequest, subject: str = Form(""), body: str = Form(""), thread: str = Form(""),
                   files: list[UploadFile] = File(default=[]), kit: list[str] = Form(default=[]),
                   s: Session = Depends(get_session)):
    addr = me(request)
    if not body.strip() and not subject.strip():
        return JSONResponse({"error": "제목이나 본문을 입력해 주세요."}, status_code=400)
    if thread and not mailbox.owns_thread(s, addr, thread):
        raise HTTPException(403, "내 대화가 아닙니다.")
    if not thread and _used_today(s, addr) >= settings.trial_daily_limit:
        return JSONResponse({"error": f"체험은 하루 {settings.trial_daily_limit}건까지입니다. 내일 다시 이용해 주세요."},
                            status_code=429)
    if background.pending() >= settings.trial_queue_max:
        return JSONResponse({"error": "지금 처리 중인 요청이 많습니다. 1~2분 뒤 다시 보내 주세요."}, status_code=503)
    if _ip_hit(client_ip(request)) > settings.trial_ip_daily_limit:
        return JSONResponse({"error": "오늘 이 네트워크의 체험 한도를 넘었습니다."}, status_code=429)
    uploads, total = [], 0
    limit = int(settings.trial_upload_mb * 1048576)
    for f in files or []:
        if not f.filename:
            continue
        data = await f.read(limit + 1)
        total += len(data)
        if total > limit:
            return JSONResponse({"error": f"첨부는 합계 {settings.trial_upload_mb:.0f}MB까지 가능합니다."}, status_code=413)
        uploads.append((f.filename, f.content_type or "application/octet-stream", data))
    sender = f"체험 사용자 <{addr}>"
    tid = await asyncio.to_thread(mailbox.send, sender=sender, subject=subject, body=body, thread=thread,
                                  kit=kit, uploads=uploads)
    if background._sync():
        await asyncio.to_thread(worker.tick)  # 테스트: 처리 완료까지 대기
    else:
        asyncio.get_running_loop().run_in_executor(None, worker.tick)
    return {"thread_id": tid}


@router.get("/api/att/{aid}")
def try_artifact(aid: int, request: HttpRequest, s: Session = Depends(get_session)):
    a = mailbox.owns_artifact(s, me(request), aid)
    if not a:
        raise HTTPException(404)
    return bytes_response(request, a.data, a.mime, a.filename, inline=True)


@router.get("/api/inatt/{mid}/{idx}")
def try_inbound(mid: int, idx: int, request: HttpRequest, s: Session = Depends(get_session)):
    m = mailbox.owns_inbound(s, me(request), mid)
    if not m or idx >= len(m.attachments or []):
        raise HTTPException(404)
    a = m.attachments[idx]
    return bytes_response(request, base64.b64decode(a["b64"]), a.get("mime") or "application/octet-stream",
                          a["filename"], inline=True)


@router.get("/api/outbox/{oid}", response_class=HTMLResponse)
def try_outbox(oid: int, request: HttpRequest, s: Session = Depends(get_session)):
    o = mailbox.owns_outbox(s, me(request), oid)
    if not o:
        raise HTTPException(404)
    return HTMLResponse(o.body_html or f"<pre>{o.body_text}</pre>",
                        headers={"Content-Security-Policy": "default-src 'none'; img-src data:; style-src 'unsafe-inline'"})
