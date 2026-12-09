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
def artifact_download(aid: int, inline: bool = False, s: Session = Depends(get_session)):
    a = s.get(Artifact, aid)
    if not a:
        raise HTTPException(404)
    disp = "inline" if inline else "attachment"
    return Response(a.data, media_type=a.mime,
                    headers={"Content-Disposition": f"{disp}; filename*=UTF-8''{quote(a.filename)}"})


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
def simulator(request: HttpRequest, thread: str = "", s: Session = Depends(get_session)):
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
    samples = SAMPLES
    return _render(request, "admin/simulator.html", threads=threads, thread=thread, convo=convo, req=req,
                   last_in=last_in, samples=samples, nav="simulator",
                   default_sender=(settings.admin_emails[0] if settings.admin_emails else "tester@dongseo.ac.kr"))


@router.post("/simulator/send", dependencies=[Depends(check_same_origin)])
async def simulator_send(sender: str = Form(...), subject: str = Form(""), body: str = Form(""),
                         thread: str = Form(""), files: list[UploadFile] = File(default=[])):
    atts = []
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


SAMPLES = [
    {"label": "SNS 게시문구", "subject": "[SNS] 2026 SW 해커톤 참가자 모집 홍보",
     "body": "안녕하세요. 소프트웨어학과 행사 홍보 부탁드립니다.\n\n행사명: 2026 동서 SW 해커톤\n일시: 2026년 12월 20일(토) 10:00~22:00\n"
             "장소: 공학관 101호\n대상: 소프트웨어학과 재학생 (2~4인 팀)\n시상: 대상 1팀, 우수상 2팀\n신청: 12월 15일까지 학과 홈페이지\n"
             "문의: 학과사무실 051-320-0000\n\n인스타그램이랑 페이스북용으로 부탁드려요."},
    {"label": "카드뉴스", "subject": "[카드뉴스] 학생 수상 소식",
     "body": "컴퓨터공학부 학생팀(팀명: 메일봇)이 2026 대학생 AI 경진대회에서 최우수상을 받았습니다.\n"
             "작품: 이메일 기반 업무 자동화 서비스\n시상일: 12월 5일\n지도교수: 홍길동 교수\n카드뉴스 4~5장으로 만들어 주세요."},
    {"label": "홍보영상", "subject": "[영상] 겨울 계절학기 코딩캠프 숏폼",
     "body": "겨울방학 코딩캠프 홍보용 짧은 영상 부탁드립니다.\n기간: 2027년 1월 6일~1월 24일\n대상: 신입생 및 타 전공 학생\n"
             "내용: 파이썬 기초부터 웹 서비스 만들기까지, 수료증 발급\n밝고 경쾌한 분위기로요."},
    {"label": "영상 편집(첨부)", "subject": "[영상] 해커톤 현장 스케치 숏폼",
     "body": "첨부한 현장 사진과 영상으로 인스타 릴스용 20초 영상 만들어 주세요.\n행사: 2026 SW 해커톤 / 12월 20일 공학관\n"
             "밝고 경쾌하게, 마지막에 '내년에도 만나요' 문구 넣어 주세요. (사진·영상 파일을 첨부하세요)"},
    {"label": "회의록 요약", "subject": "[요약] 12월 학과 회의 내용 정리",
     "body": "회의 메모입니다.\n- 졸업작품 전시회: 12/18 공학관 로비, 준비는 김교수님 담당, 포스터 12/12까지\n"
             "- 신입생 OT: 2/24 예정, 장소 미정, 조교 2명 배정 필요\n- 실습실 PC 교체: 예산 승인됨, 1월 중 설치, 행정실 진행\n"
             "- 다음 회의 1/8\n정리해서 담당자별 할 일 뽑아주세요."},
    {"label": "보완요청 유도", "subject": "[카드뉴스] 특강 홍보",
     "body": "다음 주 특강 카드뉴스 부탁해요."},
    {"label": "개인정보 차단", "subject": "[문의] 장학금 신청 확인",
     "body": "학생 김철수 주민번호 030101-3123456 장학금 신청 확인 부탁드립니다."},
    {"label": "사용 안내", "subject": "도움말", "body": "사용법 알려주세요"},
]
