"""메일 수신 → 발신자·권한 확인 → 첨부 보안점검 → 개인정보 점검 → 분류 → AI 처리·출력 검증 → 회신.

모든 상태는 DB에 기록되므로 처리 도중 중단돼도 워커가 재시도할 수 있다.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import timedelta
from typing import Any, Callable, Optional

from sqlalchemy import func, select

from . import background, classifier, llm, reply
from .config import settings
from .db import session_scope
from .extract import extract_text, is_image, is_media
from .mail import IncomingMail, MailAttachment, OutgoingMail, get_transport
from .mail.parser import reply_subject, strip_quoted
from .models import (
    Artifact,
    Event,
    InboundMessage,
    Output,
    OutboxMail,
    Request,
    RequestStatus as RS,
    TaskType,
    VideoJob,
    utcnow,
)
from .security import blocking_pii, check_attachments, check_sender, detect_pii, mask_pii, pii_label
from .tasks import cardnews, shortform, sns, summary, video
from .timeutil import local_date_str, local_day_start_utc

log = logging.getLogger(__name__)

MAX_INPUT_IMAGES = 10
MAX_INPUT_MEDIA = 6

# task_type -> (생성함수, 텍스트변환, 승인 필요 여부)
Runner = Callable[..., dict[str, Any]]
RUNNERS: dict[str, tuple[Runner, Callable[[dict[str, Any]], str], bool]] = {
    TaskType.SNS_POST: (sns.generate, sns.to_text, True),
    TaskType.CARD_NEWS: (cardnews.generate, cardnews.to_text, True),
    TaskType.VIDEO: (video.generate, video.to_text, True),
    TaskType.SUMMARY: (summary.generate, summary.to_text, False),
    TaskType.GENERAL: (summary.answer, lambda c: c["answer"], False),
}


# ====================================================================== 공통

def log_event(request_id: Optional[int], code: str, message: str = "", level: str = "info", **data: Any) -> None:
    with session_scope() as s:
        s.add(Event(request_id=request_id, code=code, message=message[:4000], level=level, data=data))
    if level == "error":
        log.error("[%s] %s %s", request_id, code, message)


def _new_ticket(s) -> str:
    prefix = f"AX-{local_date_str()}-"
    last = s.scalar(select(func.max(Request.ticket)).where(Request.ticket.like(prefix + "%")))
    n = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{n:04d}"


def _update_fields(req: Request, **kv: Any) -> None:
    req.fields = {**(req.fields or {}), **kv}  # JSON 변경 감지를 위해 새 dict 할당


def send_reply(request_id: int, kind: str, content: tuple[str, str], *,
               artifacts: list[Artifact] | None = None, subject: str = "") -> None:
    text, html = content
    with session_scope() as s:
        req = s.get(Request, request_id)
        assert req is not None
        transport_name = req.transport
        out = OutgoingMail(
            to_email=req.sender_email,
            subject=subject or reply_subject(req.subject),
            text=text, html=html,
            thread_id=req.thread_id,
            in_reply_to=req.last_rfc_message_id,
            references=req.references,
            attachments=[MailAttachment(a.filename, a.mime, a.data) for a in (artifacts or [])],
        )
    provider_id = get_transport(transport_name).send(out)
    with session_scope() as s:
        req = s.get(Request, request_id)
        s.add(OutboxMail(
            request_id=request_id, kind=kind, transport=transport_name, to_email=out.to_email,
            subject=out.subject, body_text=text, body_html=html, thread_id=out.thread_id,
            attachment_ids=[a.id for a in (artifacts or [])], provider_message_id=provider_id,
        ))
        if req and req.first_reply_at is None:
            req.first_reply_at = utcnow()
    log_event(request_id, f"reply_{kind}", f"회신 발송: {out.subject}", attachments=len(out.attachments))


def _send_unlinked_reply(mail: IncomingMail, content: tuple[str, str], kind: str) -> None:
    """요청 레코드 없이(차단 등) 회신."""
    text, html = content
    out = OutgoingMail(to_email=mail.sender_email, subject=reply_subject(mail.subject), text=text, html=html,
                       thread_id=mail.thread_id, in_reply_to=mail.rfc_message_id, references=mail.references)
    pid = get_transport(mail.transport).send(out)
    with session_scope() as s:
        s.add(OutboxMail(request_id=None, kind=kind, transport=mail.transport, to_email=out.to_email,
                         subject=out.subject, body_text=text, body_html=html, thread_id=mail.thread_id,
                         provider_message_id=pid))


def _record_inbound(mail: IncomingMail, kind: str, request_id: Optional[int] = None, note: str = "") -> None:
    with session_scope() as s:
        s.add(InboundMessage(message_id=mail.message_id, thread_id=mail.thread_id, request_id=request_id,
                             sender_email=mail.sender_email, subject=mail.subject[:998], kind=kind, note=note[:512]))


def _ingest_attachments(request_id: int, atts: list[MailAttachment]) -> tuple[str, list[tuple[str, str]], list[str]]:
    """첨부 보안점검 + 텍스트 추출 + 이미지 보관. (추출텍스트, 거부목록, 수락파일명) 반환."""
    chk = check_attachments(atts)
    texts: list[str] = []
    notes: list[tuple[str, str]] = list(chk.rejected)
    with session_scope() as s:
        n_img = s.scalar(select(func.count(Artifact.id)).where(
            Artifact.request_id == request_id, Artifact.kind == "input_image")) or 0
        n_media = s.scalar(select(func.count(Artifact.id)).where(
            Artifact.request_id == request_id, Artifact.kind == "input_media")) or 0
        for a in chk.accepted:
            if is_image(a):
                if n_img < MAX_INPUT_IMAGES:
                    s.add(Artifact(request_id=request_id, kind="input_image", filename=a.filename, mime=a.mime,
                                   size=a.size, data=a.data))
                    n_img += 1
                else:
                    notes.append((a.filename, f"사진은 최대 {MAX_INPUT_IMAGES}장까지 사용"))
                continue
            if is_media(a):
                if n_media < MAX_INPUT_MEDIA:
                    s.add(Artifact(request_id=request_id, kind="input_media", filename=a.filename, mime=a.mime,
                                   size=a.size, data=a.data))
                    n_media += 1
                else:
                    notes.append((a.filename, f"영상·음성은 최대 {MAX_INPUT_MEDIA}개까지 사용"))
                continue
            txt, note = extract_text(a)
            if txt:
                texts.append(f"--- {a.filename} ---\n{txt}")
            elif note:
                notes.append((a.filename, note))
    for fn, why in chk.rejected:
        log_event(request_id, "attachment_rejected", f"{fn}: {why}", level="warn")
    return "\n\n".join(texts), notes, [a.filename for a in chk.accepted]


# ====================================================================== 수신 처리

def handle_incoming(mail: IncomingMail) -> str:
    transport = get_transport(mail.transport)
    with session_scope() as s:
        dup = s.scalar(select(InboundMessage.id).where(InboundMessage.message_id == mail.message_id))
    if dup:
        transport.mark_processed(mail)
        return "duplicate"

    chk = check_sender(mail, transport.own_address())
    if chk.action == "ignore":
        _record_inbound(mail, "ignored", note=chk.reason)
        transport.mark_processed(mail)
        log_event(None, "ignored", f"{mail.sender_email}: {chk.reason}")
        return "ignored"

    if chk.action == "block":
        with session_scope() as s:
            req = Request(
                ticket=_new_ticket(s), transport=mail.transport, thread_id=mail.thread_id,
                first_message_id=mail.message_id, last_rfc_message_id=mail.rfc_message_id,
                references=mail.references, sender_email=mail.sender_email, sender_name=mail.sender_name,
                subject=mail.subject[:998], status=RS.BLOCKED, block_reason=chk.reason,
                attachment_names=[a.filename for a in mail.attachments],
            )
            s.add(req)
            s.flush()
            rid = req.id
        _record_inbound(mail, "blocked", rid, chk.reason)
        transport.mark_processed(mail)
        log_event(rid, "blocked_sender", chk.reason, level="warn", sender=mail.sender_email)
        # 위조 의심 메일에는 회신하지 않는다(백스캐터 방지)
        if "인증" not in chk.reason:
            send_reply(rid, "blocked", reply.blocked(None, chk.reason, "서비스 이용 등록은 담당자에게 문의해 주세요."))
        return "blocked"

    # 같은 대화의 진행 중 요청이 있으면 후속 메일로 처리
    with session_scope() as s:
        open_req = s.scalar(
            select(Request).where(
                Request.transport == mail.transport, Request.thread_id == mail.thread_id,
                Request.status.in_(RS.OPEN | {RS.FAILED}),
            ).order_by(Request.id.desc())
        )
        open_id = open_req.id if open_req else None
    if open_id:
        _record_inbound(mail, "followup", open_id)
        transport.mark_processed(mail)
        handle_followup(open_id, mail)
        return "followup"

    # 발신자별 하루 요청 수 제한 (외부 발신자 허용 시 자원 보호)
    with session_scope() as s:
        today = local_day_start_utc()
        used = s.scalar(select(func.count(Request.id)).where(Request.sender_email == mail.sender_email,
                                                             Request.created_at >= today)) or 0
        warned = s.scalar(select(func.count(InboundMessage.id)).where(
            InboundMessage.sender_email == mail.sender_email, InboundMessage.kind == "limited",
            InboundMessage.received_at >= today)) or 0
    if settings.sender_daily_limit and used >= settings.sender_daily_limit:
        _record_inbound(mail, "limited", note=f"일일 {settings.sender_daily_limit}건 초과")
        transport.mark_processed(mail)
        log_event(None, "sender_limit", f"{mail.sender_email}: 일일 한도 초과", level="warn")
        if not warned:  # 하루 한 번만 안내(메일 폭주·반사 방지)
            _send_unlinked_reply(mail, reply.blocked(
                None, f"오늘 요청 한도({settings.sender_daily_limit}건)를 모두 사용했습니다.",
                "내일 다시 요청해 주세요."), "limited")
        return "limited"

    rid = create_request(mail)
    transport.mark_processed(mail)
    process_request(rid)
    return "new"


def create_request(mail: IncomingMail) -> int:
    with session_scope() as s:
        req = Request(
            ticket=_new_ticket(s), transport=mail.transport, thread_id=mail.thread_id,
            first_message_id=mail.message_id, last_rfc_message_id=mail.rfc_message_id,
            references=(mail.references + " " + mail.rfc_message_id).strip(),
            sender_email=mail.sender_email, sender_name=mail.sender_name, subject=mail.subject[:998],
            status=RS.RECEIVED, fields={"info_round": 0},
        )
        s.add(req)
        s.flush()
        rid = req.id
    _record_inbound(mail, "new", rid)
    log_event(rid, "received", f"{mail.sender_email} · {mail.subject}", attachments=len(mail.attachments))

    source, notes, accepted = _ingest_attachments(rid, mail.attachments)
    raw_all = f"{mail.subject}\n{mail.text}\n{source}"
    pii = detect_pii(raw_all)
    block = blocking_pii(pii)
    with session_scope() as s:
        req = s.get(Request, rid)
        req.body_masked = mask_pii(mail.text)[:50000]
        req.source_text = mask_pii(source)[:settings.llm_max_input_chars]
        req.subject = mask_pii(req.subject)
        req.attachment_names = accepted
        req.pii_types = sorted(pii.keys())
        _update_fields(req, attachment_notes=notes)
        if block:
            req.status = RS.BLOCKED
            req.block_reason = f"개인정보 포함({pii_label(block)})"
    if pii:
        log_event(rid, "pii_detected", pii_label(sorted(pii.keys())), level="warn" if block else "info", counts=pii)
    if block:
        send_reply(rid, "blocked", reply.blocked(
            None, f"메일 또는 첨부파일에 {pii_label(block)}가 포함되어 있습니다.",
            "해당 정보를 삭제한 뒤 새 메일로 다시 보내주세요. (개인정보 보호를 위해 이 요청의 원문은 저장하지 않았습니다.)"))
    return rid


def _attachment_section(req: Request) -> list[reply.Section]:
    sec = reply.attachment_notice([tuple(x) for x in (req.fields or {}).get("attachment_notes", [])])
    return [sec] if sec else []


def _has_media(request_id: int) -> bool:
    with session_scope() as s:
        return (s.scalar(select(func.count(Artifact.id)).where(
            Artifact.request_id == request_id, Artifact.kind.in_(["input_media", "input_image"]))) or 0) > 0


def _needs_background(request_id: int, task_type: str, fields: dict[str, Any]) -> bool:
    if task_type == TaskType.VIDEO:
        return settings.video_local and settings.video_configured
    if fields.get("transcribed"):
        return False
    with session_scope() as s:
        n = s.scalar(select(func.count(Artifact.id)).where(Artifact.request_id == request_id,
                                                           Artifact.kind == "input_media")) or 0
    from .media import transcribe

    return n > 0 and transcribe.available()


def process_request(request_id: int, feedback: str = "", _bg: bool = False) -> None:
    with session_scope() as s:
        req = s.get(Request, request_id)
        if req is None or req.status in (RS.BLOCKED, RS.COMPLETED):
            return
        if req.status == RS.VIDEO_PROCESSING and not _bg:
            return
        req.status = RS.VIDEO_PROCESSING if (_bg and req.task_type == TaskType.VIDEO) else RS.PROCESSING
        req.error = ""
        subject, body, source = req.subject, req.body_masked, req.source_text
        fields = dict(req.fields or {})
        pii_masked = "mobile" in (req.pii_types or [])
    t0 = time.monotonic()
    try:
        classified = fields.get("classified")
        if not classified:
            forced = classifier.tag_type(subject)
            if forced == TaskType.HELP or (forced is None and classifier.is_help(subject, body)):
                _finish_help(request_id)
                return
            classified = classifier.classify(subject, body, source, request_id=request_id, forced_type=forced)
            with session_scope() as s:
                req = s.get(Request, request_id)
                _update_fields(req, classified=classified)
                req.task_type = classified["task_type"]
            log_event(request_id, "classified", f"{TaskType.LABELS.get(classified['task_type'])}"
                      + (" (제목 태그)" if forced else ""), fields=classified)

        task_type = classified["task_type"]
        if task_type == TaskType.HELP:
            _finish_help(request_id)
            return

        missing = classifier.missing_info(classified)
        if task_type == TaskType.VIDEO and _has_media(request_id):
            missing = []  # 영상 편집은 첨부 자료가 곧 내용
        if missing and fields.get("info_round", 0) == 0 and not feedback:
            send_reply(request_id, "need_info", reply.need_info(_get(request_id), missing))
            with session_scope() as s:
                req = s.get(Request, request_id)
                req.status = RS.NEEDS_INFO
                _update_fields(req, info_round=1)
            log_event(request_id, "need_info", ", ".join(missing))
            return

        if not _bg and _needs_background(request_id, task_type, fields):
            with session_scope() as s:
                req = s.get(Request, request_id)
                if task_type == TaskType.VIDEO:
                    req.status = RS.VIDEO_PROCESSING
            log_event(request_id, "queued_background", "영상 편집/음성 인식 작업 대기열에 등록")
            background.submit(f"req-{request_id}", process_request, request_id, feedback, True)
            return

        if task_type != TaskType.VIDEO and not fields.get("transcribed"):
            extra = _transcribe_media(request_id)
            if extra:
                source = (source + "\n\n" + extra).strip()

        if task_type == TaskType.VIDEO and settings.video_local and settings.video_configured:
            _run_local_video(request_id, classified, body, source, feedback, pii_masked)
        else:
            _run_task(request_id, task_type, classified, body, source, feedback, pii_masked)
    except Exception as e:  # noqa: BLE001
        _fail(request_id, e)
    finally:
        with session_scope() as s:
            req = s.get(Request, request_id)
            if req:
                req.processing_ms = (req.processing_ms or 0) + int((time.monotonic() - t0) * 1000)


def _get(request_id: int) -> Request:
    with session_scope() as s:
        req = s.get(Request, request_id)
        assert req is not None
        s.expunge(req)
        return req


def _finish_help(request_id: int) -> None:
    send_reply(request_id, "help", reply.help_mail())
    with session_scope() as s:
        req = s.get(Request, request_id)
        req.task_type = TaskType.HELP
        req.status = RS.COMPLETED
        req.completed_at = utcnow()


def _run_task(request_id: int, task_type: str, fields: dict[str, Any], body: str, source: str,
              feedback: str, pii_masked: bool) -> None:
    gen, to_text, needs_approval = RUNNERS[task_type]

    # 재시도 시: 이미 생성했지만 발송하지 못한 시안이 있으면 재생성하지 않고 재발송(토큰 절약)
    with session_scope() as s:
        req = s.get(Request, request_id)
        unsent = s.scalar(select(Output).where(Output.request_id == request_id, Output.version == req.version,
                                               Output.sent.is_(False)))
        prev = s.scalar(select(Output).where(Output.request_id == request_id).order_by(Output.version.desc()))
        previous_text = prev.text if prev else ""
        unsent_id = unsent.id if unsent else None

    if unsent_id is None:
        content = gen(fields, body, source, request_id=request_id, previous=previous_text if feedback else "",
                      feedback=feedback)
        text = to_text(content)
        with session_scope() as s:
            req = s.get(Request, request_id)
            req.version = (req.version or 0) + 1
            out = Output(request_id=request_id, version=req.version, task_type=task_type, content=content,
                         text=text, feedback=feedback[:4000])
            s.add(out)
            s.flush()
            output_id = out.id
            version = req.version
            if task_type == TaskType.CARD_NEWS:
                bg = s.scalar(select(Artifact).where(Artifact.request_id == request_id,
                                                     Artifact.kind == "input_image").order_by(Artifact.id))
                for fn, png in cardnews.render(content, bg.data if bg else None):
                    s.add(Artifact(request_id=request_id, output_id=output_id, kind="card",
                                   filename=f"{req.ticket}_v{version}_{fn}", mime="image/png", size=len(png), data=png))
            if task_type == TaskType.VIDEO:
                srt = video.to_srt(content).encode("utf-8")
                s.add(Artifact(request_id=request_id, output_id=output_id, kind="subtitle",
                               filename=f"{req.ticket}_v{version}_자막.srt", mime="application/x-subrip",
                               size=len(srt), data=srt))
        log_event(request_id, "output_created", f"{TaskType.LABELS[task_type]} v{version}"
                  + (" (수정 반영)" if feedback else ""))
    else:
        output_id = unsent_id
        log_event(request_id, "output_resend", "생성된 시안 재발송")

    with session_scope() as s:
        out = s.get(Output, output_id)
        req = s.get(Request, request_id)
        arts = list(s.scalars(select(Artifact).where(Artifact.output_id == output_id).order_by(Artifact.id)))
        for a in arts:
            s.expunge(a)
        text, version, content = out.text, out.version, out.content
        s.expunge(req)

    extra = _attachment_section(req)
    if task_type == TaskType.SNS_POST and content.get("check_points"):
        extra.insert(0, ("게시 전 확인사항", "\n".join(f"· {x}" for x in content["check_points"])))
    if needs_approval:
        note = ""
        if task_type == TaskType.CARD_NEWS:
            note = f"카드뉴스 이미지 {len(arts)}장(1080×1350 PNG)을 첨부했습니다."
        elif task_type == TaskType.VIDEO:
            note = "장면별 자막 파일(SRT)을 첨부했습니다."
        content_mail = reply.draft(req, task_type, text, version, extra=extra, attachments_note=note,
                                   pii_masked=pii_masked)
        send_reply(request_id, "draft", content_mail, artifacts=arts)
        new_status = RS.AWAITING_APPROVAL
    else:
        title = "문서 요약 결과" if task_type == TaskType.SUMMARY else "요청하신 답변입니다"
        send_reply(request_id, "result", reply.result(req, title, text, extra=extra, pii_masked=pii_masked),
                   artifacts=arts)
        new_status = RS.COMPLETED

    with session_scope() as s:
        out = s.get(Output, output_id)
        out.sent = True
        req = s.get(Request, request_id)
        req.status = new_status
        req.retry_count = 0
        if new_status == RS.COMPLETED:
            req.completed_at = utcnow()


# ====================================================================== 미디어 (로컬 영상·음성)

def _media_inventory(request_id: int, workdir: str, *, transcripts: bool) -> list[dict[str, Any]]:
    """첨부 사진·영상·오디오를 작업 폴더에 풀고 분석(+음성 받아쓰기). 결과는 요청에 캐시."""
    import io
    import os

    from PIL import Image

    from .media import ffmpeg, transcribe

    with session_scope() as s:
        arts = [(a.id, a.kind, a.filename, a.data) for a in s.scalars(
            select(Artifact).where(Artifact.request_id == request_id,
                                   Artifact.kind.in_(["input_image", "input_media"])).order_by(Artifact.id))]
        cache = dict((s.get(Request, request_id).fields or {}).get("media_meta") or {})
    inv: list[dict[str, Any]] = []
    no = 1
    for aid, kind, filename, data in arts:
        ext = os.path.splitext(filename.lower())[1] or ".bin"
        path = os.path.join(workdir, f"m{aid}{ext}")
        with open(path, "wb") as f:
            f.write(data)
        meta = cache.get(str(aid))
        if meta is None:
            try:
                if kind == "input_image":
                    with Image.open(io.BytesIO(data)) as im:
                        from PIL import ImageOps

                        im = ImageOps.exif_transpose(im)
                        meta = {"kind": "image", "width": im.width, "height": im.height, "duration": 0,
                                "has_audio": False}
                else:
                    info = ffmpeg.probe(path)
                    if info.kind == "image":
                        raise ffmpeg.FFmpegError("재생 가능한 영상/음성 스트림 없음")
                    meta = {"kind": info.kind, "width": info.width, "height": info.height,
                            "duration": info.duration, "has_audio": info.has_audio}
            except Exception as e:  # noqa: BLE001
                meta = {"kind": "invalid", "error": str(e)[:200]}
                log_event(request_id, "media_invalid", f"{filename}: {e}", level="warn")
        if (transcripts and meta.get("kind") in ("video", "audio") and meta.get("has_audio")
                and "transcript" not in meta and transcribe.available()):
            t0 = time.monotonic()
            try:
                segs = transcribe.transcribe(path)
                meta["transcript"] = [[sg.start, sg.end, mask_pii(sg.text)] for sg in segs]
                log_event(request_id, "transcribed", f"{filename}: {len(segs)}구간, "
                          f"{time.monotonic() - t0:.1f}초", model=settings.whisper_model)
            except Exception as e:  # noqa: BLE001
                meta["transcript"] = []
                log_event(request_id, "transcribe_failed", f"{filename}: {e}", level="warn")
        cache[str(aid)] = meta
        if meta.get("kind") == "invalid":
            continue
        w, h = meta.get("width") or 0, meta.get("height") or 0
        orient = "-" if not (w and h) else ("가로" if w / h > 1.1 else ("세로" if w / h < 0.9 else "정사각"))
        inv.append({**meta, "no": no, "artifact_id": aid, "filename": filename, "path": path, "orientation": orient})
        no += 1
    with session_scope() as s:
        req = s.get(Request, request_id)
        _update_fields(req, media_meta=cache)
    return inv


def _transcribe_media(request_id: int) -> str:
    """요약·문의 등에서 첨부 녹음/영상의 음성을 텍스트로 바꿔 자료에 추가."""
    import tempfile

    from .media import transcribe

    with session_scope() as s:
        n = s.scalar(select(func.count(Artifact.id)).where(Artifact.request_id == request_id,
                                                           Artifact.kind == "input_media")) or 0
    if not n:
        return ""
    texts = []
    if transcribe.available():
        with tempfile.TemporaryDirectory(prefix="axt-") as td:
            for m in _media_inventory(request_id, td, transcripts=True):
                if m.get("transcript"):
                    texts.append(f"--- 음성 받아쓰기: {m['filename']} ---\n" + " ".join(t for _, _, t in m["transcript"]))
    extra = "\n\n".join(texts)
    with session_scope() as s:
        req = s.get(Request, request_id)
        if extra:
            req.source_text = (req.source_text + "\n\n" + extra).strip()[:settings.llm_max_input_chars * 2]
        _update_fields(req, transcribed=True)
    return extra


def _run_local_video(request_id: int, fields: dict[str, Any], body: str, source: str, feedback: str,
                     pii_masked: bool) -> None:
    import os
    import tempfile

    from .media import frames
    from .media import render as mrender

    with session_scope() as s:
        req = s.get(Request, request_id)
        unsent = s.scalar(select(Output).where(Output.request_id == request_id, Output.version == req.version,
                                               Output.sent.is_(False)))
        prev = s.scalar(select(Output).where(Output.request_id == request_id).order_by(Output.version.desc()))
        previous_text = prev.text if prev else ""
        reuse = (unsent.id, unsent.version, dict(unsent.content), unsent.text) \
            if unsent is not None and (unsent.content or {}).get("mode") == "local" else None
        ticket = req.ticket

    with tempfile.TemporaryDirectory(prefix="axv-") as td:
        inv = _media_inventory(request_id, td, transcripts=True)
        names = {m["no"]: m["filename"] for m in inv}
        if reuse:
            output_id, version, content, text = reuse
            log_event(request_id, "output_resend", "기존 편집 계획으로 다시 렌더링")
        else:
            content = shortform.plan(fields, body, source, inv, request_id=request_id,
                                     previous=previous_text if feedback else "", feedback=feedback)
            text = shortform.to_text(content, names)
            with session_scope() as s:
                req = s.get(Request, request_id)
                req.version = (req.version or 0) + 1
                out = Output(request_id=request_id, version=req.version, task_type=TaskType.VIDEO, content=content,
                             text=text, feedback=feedback[:4000])
                s.add(out)
                s.flush()
                output_id, version = out.id, req.version
            log_event(request_id, "output_created", f"영상 편집 계획 v{version}" + (" (수정 반영)" if feedback else ""))

        with session_scope() as s:
            for a in s.scalars(select(Artifact).where(Artifact.output_id == output_id)):
                s.delete(a)  # 재렌더링 시 이전 결과 정리
            job = VideoJob(request_id=request_id, output_id=output_id, provider="local", model="ffmpeg",
                           prompt=content.get("concept", ""), seconds=int(shortform.estimated_duration(content)),
                           size=",".join(content["aspects"]), status="in_progress")
            s.add(job)
            s.flush()
            job_id = job.id

        t0 = time.monotonic()
        try:
            inv_by_no = {m["no"]: m for m in inv}
            bgm = inv_by_no.get(content.get("bgm") or -1, {}).get("path")
            bgm_vol = 0.25 if content.get("keep_audio") else 0.8
            rendered: list[tuple[str, bytes, float]] = []
            thumb, srt = b"", ""
            for i, aspect in enumerate(content["aspects"]):
                w, h = frames.canvas_size(aspect)
                wd = os.path.join(td, f"r{i}")
                os.makedirs(wd, exist_ok=True)
                scenes, caps, title_jpg = shortform.build_scenes(content, inv_by_no, w, h, wd)
                outp = os.path.join(wd, "out.mp4")
                res = mrender.render(scenes, w, h, outp, wd, bgm=bgm, bgm_volume=bgm_vol,
                                     transition=shortform.TRANSITION, timeout=settings.video_render_timeout_sec)
                with open(outp, "rb") as f:
                    rendered.append((aspect, f.read(), res.duration))
                if i == 0:
                    thumb = title_jpg
                    srt = mrender.to_srt([(res.starts[k] + a, res.starts[k] + b, t)
                                          for k, cl in enumerate(caps) for (a, b, t) in cl])
        except Exception as e:
            with session_scope() as s:
                j = s.get(VideoJob, job_id)
                j.status, j.error = "failed", f"{type(e).__name__}: {str(e)[:1000]}"
            raise

        elapsed = time.monotonic() - t0
        with session_scope() as s:
            first_id = None
            for aspect, data, dur in rendered:
                a = Artifact(request_id=request_id, output_id=output_id, kind="video", mime="video/mp4",
                             filename=f"{ticket}_v{version}_{aspect.replace(':', 'x')}.mp4", size=len(data), data=data)
                s.add(a)
                s.flush()
                first_id = first_id or a.id
            s.add(Artifact(request_id=request_id, output_id=output_id, kind="thumbnail", mime="image/jpeg",
                           filename=f"{ticket}_v{version}_썸네일.jpg", size=len(thumb), data=thumb))
            if srt.strip():
                b = srt.encode("utf-8")
                s.add(Artifact(request_id=request_id, output_id=output_id, kind="subtitle",
                               mime="application/x-subrip", filename=f"{ticket}_v{version}_자막.srt",
                               size=len(b), data=b))
            j = s.get(VideoJob, job_id)
            j.status, j.progress, j.artifact_id = "completed", 100, first_id
            j.seconds = int(round(rendered[0][2]))
        from .models import LlmUsage

        with session_scope() as s:
            s.add(LlmUsage(request_id=request_id, provider="local-ffmpeg", model="ffmpeg", purpose="video_render",
                           video_seconds=int(sum(r[2] for r in rendered)), latency_ms=int(elapsed * 1000)))
        log_event(request_id, "video_rendered", " · ".join(
            f"{a} {d:.1f}초 {len(b) / 1048576:.1f}MB" for a, b, d in rendered) + f" · 렌더링 {elapsed:.0f}초")

    # --- 시안 회신
    limit = settings.video_max_attach_mb * 1048576
    with session_scope() as s:
        arts = list(s.scalars(select(Artifact).where(Artifact.output_id == output_id).order_by(Artifact.id)))
        attach, links, used = [], [], 0
        for a in arts:
            if a.kind == "video" and used + a.size > limit:
                links.append((a.filename, f"{settings.public_base_url}/files/{a.token}" if settings.public_base_url
                              else "관리자 화면에서 내려받기"))
                continue
            used += a.size
            attach.append(a)
        for a in attach:
            s.expunge(a)
        req = s.get(Request, request_id)
        s.expunge(req)
    vids = [r for r in rendered]
    note = " · ".join(f"{frames.ASPECT_LABELS.get(a, a)} MP4 {d:.0f}초" for a, _, d in vids) + ", 썸네일(JPG)"
    if srt.strip():
        note += ", 자막(SRT)"
    note += " 첨부"
    extra = _attachment_section(req)
    if links:
        extra.insert(0, ("내려받기 링크(용량이 커서 첨부 대신)", "\n".join(f"· {fn}: {url}" for fn, url in links)))
    send_reply(request_id, "draft", reply.draft(req, TaskType.VIDEO, text, version, extra=extra,
                                                attachments_note=note, pii_masked=pii_masked, video_ready=True),
               artifacts=attach)
    with session_scope() as s:
        s.get(Output, output_id).sent = True
        req = s.get(Request, request_id)
        req.status = RS.AWAITING_APPROVAL
        req.retry_count = 0


def _fail(request_id: int, e: Exception) -> None:
    msg = f"{type(e).__name__}: {e}"
    with session_scope() as s:
        req = s.get(Request, request_id)
        req.status = RS.FAILED
        req.retry_count = (req.retry_count or 0) + 1
        req.error = msg[:4000]
        final = req.retry_count >= settings.max_retries and not (req.fields or {}).get("failure_notified")
        if final:
            _update_fields(req, failure_notified=True)
    log_event(request_id, "error", msg, level="error")
    if final:
        try:
            send_reply(request_id, "error", reply.failure(_get(request_id)))
        except Exception as e2:  # noqa: BLE001
            log_event(request_id, "error", f"오류 안내 발송 실패: {e2}", level="error")


# ====================================================================== 후속 메일

APPROVE_RE = re.compile(r"(승인|확정|approve|ok\b|오케이|좋습니다|좋아요|진행해\s*주세요|이대로)", re.I)
REVISE_RE = re.compile(r"^\s*(수정|변경|revise|고쳐)\s*[:：]?", re.I)
REVISE_HINT = re.compile(r"(수정|바꿔|변경|고쳐|빼\s*주|추가해|줄여|늘려|다시)", re.I)
PROCEED_RE = re.compile(r"그대로\s*진행|그냥\s*진행|진행해", re.I)


def detect_intent(text: str, request_id: int) -> tuple[str, str]:
    """(approve|revise|other, 수정요청문)"""
    t = text.strip()
    if not t:
        return "other", ""
    m = REVISE_RE.match(t)
    if m:
        return "revise", t[m.end():].strip() or t
    head = t[:200]
    if APPROVE_RE.search(head) and not REVISE_HINT.search(head):
        return "approve", ""
    if len(t) < 6:
        return "other", ""
    try:
        data = llm.chat_json(
            "요청자가 AI 시안에 대해 보낸 회신입니다. 의도를 분류하세요. "
            '{"intent": "approve|revise|other"} — approve: 시안을 그대로 확정, revise: 내용 변경 요청, other: 그 외.',
            t[:1500], purpose="intent", request_id=request_id, max_tokens=50, temperature=0)
        intent = str(data.get("intent", "other")).lower()
    except llm.LlmError:
        intent = "revise" if REVISE_HINT.search(t) else "other"
    if intent not in {"approve", "revise", "other"}:
        intent = "other"
    return intent, (t if intent == "revise" else "")


def handle_followup(request_id: int, mail: IncomingMail) -> None:
    text = strip_quoted(mail.text)
    pii = detect_pii(text)
    block = blocking_pii(pii)
    with session_scope() as s:
        req = s.get(Request, request_id)
        req.last_rfc_message_id = mail.rfc_message_id or req.last_rfc_message_id
        refs = req.references or ""
        if mail.rfc_message_id and mail.rfc_message_id not in refs:
            req.references = (refs + " " + mail.rfc_message_id).strip()
        status = req.status
    log_event(request_id, "followup", f"{mail.sender_email}: {text[:200]}")
    if block:
        log_event(request_id, "pii_detected", pii_label(block), level="warn")
        send_reply(request_id, "blocked", reply.blocked(
            _get(request_id), f"회신에 {pii_label(block)}가 포함되어 처리하지 않았습니다.",
            "해당 정보를 삭제하고 다시 회신해 주세요."))
        return
    masked = mask_pii(text)

    if mail.attachments:
        source, notes, accepted = _ingest_attachments(request_id, mail.attachments)
        if source and detect_pii(source) and blocking_pii(detect_pii(source)):
            send_reply(request_id, "blocked", reply.blocked(
                _get(request_id), "회신 첨부파일에 민감한 개인정보가 포함되어 처리하지 않았습니다."))
            return
        with session_scope() as s:
            req = s.get(Request, request_id)
            req.source_text = (req.source_text + "\n\n" + mask_pii(source)).strip()[:settings.llm_max_input_chars]
            req.attachment_names = list(req.attachment_names or []) + accepted
            _update_fields(req, attachment_notes=notes)

    if status == RS.NEEDS_INFO:
        with session_scope() as s:
            req = s.get(Request, request_id)
            if not PROCEED_RE.search(masked) or len(masked) > 30:
                req.body_masked = (req.body_masked + "\n\n[보완 회신]\n" + masked)[:50000]
                f = dict(req.fields or {})
                f.pop("classified", None)  # 보완 정보로 다시 분류
                req.fields = f
        process_request(request_id)
    elif status == RS.FAILED:
        with session_scope() as s:
            req = s.get(Request, request_id)
            req.retry_count = 0
            if masked:
                req.body_masked = (req.body_masked + "\n\n[추가 회신]\n" + masked)[:50000]
        process_request(request_id)
    elif status == RS.AWAITING_APPROVAL:
        intent, fb = detect_intent(masked, request_id)
        log_event(request_id, f"intent_{intent}", fb[:200])
        if intent == "approve":
            approve(request_id, mail.sender_email)
        elif intent == "revise":
            process_request(request_id, feedback=fb)
        else:
            send_reply(request_id, "guide", reply.render("다음 단계 안내", [("", reply.APPROVAL_GUIDE)],
                                                         ticket=_get(request_id).ticket))
    else:
        send_reply(request_id, "status", reply.status(_get(request_id)))


def approve(request_id: int, approver: str) -> None:
    with session_scope() as s:
        req = s.get(Request, request_id)
        out = s.scalar(select(Output).where(Output.request_id == request_id).order_by(Output.version.desc()))
        if out is None:
            return
        out.approved = True
        out.approved_by = approver
        out.approved_at = utcnow()
        task_type, version, output_id, content = req.task_type, out.version, out.id, dict(out.content)
    log_event(request_id, "approved", f"v{version} 승인 · {approver}")

    if task_type == TaskType.VIDEO and content.get("mode") == "local":
        with session_scope() as s:
            has_video = (s.scalar(select(func.count(Artifact.id)).where(
                Artifact.output_id == output_id, Artifact.kind == "video")) or 0) > 0
            req = s.get(Request, request_id)
            req.status = RS.COMPLETED
            req.completed_at = utcnow()
        if has_video:
            send_reply(request_id, "approved", reply.approved(_get(request_id), version, video=True))
        else:
            send_reply(request_id, "video", reply.video_unavailable(
                _get(request_id), "영상 편집 도구(FFmpeg)가 설정되지 않아 기획안만 확정했습니다."))
        return

    if task_type != TaskType.VIDEO:
        with session_scope() as s:
            req = s.get(Request, request_id)
            req.status = RS.COMPLETED
            req.completed_at = utcnow()
        send_reply(request_id, "approved", reply.approved(_get(request_id), version))
        return

    # 영상: 승인 후 제작
    if not settings.video_configured:
        with session_scope() as s:
            req = s.get(Request, request_id)
            req.status = RS.COMPLETED
            req.completed_at = utcnow()
        send_reply(request_id, "video", reply.video_unavailable(
            _get(request_id), "현재 AI 영상 생성 기능이 설정되지 않았습니다(관리자 설정 필요)."))
        return
    with session_scope() as s:
        today = s.scalar(select(func.count(VideoJob.id)).where(VideoJob.created_at >= local_day_start_utc())) or 0
    if today >= settings.video_daily_limit:
        send_reply(request_id, "video", reply.video_unavailable(
            _get(request_id), f"오늘의 영상 제작 한도({settings.video_daily_limit}건)를 모두 사용했습니다. "
                              "내일 이 메일에 “승인”이라고 다시 회신해 주세요."))
        log_event(request_id, "video_limit", "일일 한도 초과", level="warn")
        return
    with session_scope() as s:
        job = VideoJob(request_id=request_id, output_id=output_id, provider="openai", model=settings.video_model,
                       prompt=content["sora_prompt"], seconds=int(content.get("seconds") or settings.video_seconds),
                       size=content.get("size") or settings.video_size)
        s.add(job)
        s.flush()
        job_id, secs = job.id, job.seconds
        req = s.get(Request, request_id)
        req.status = RS.VIDEO_PROCESSING
    _submit_video(job_id)
    send_reply(request_id, "video", reply.video_started(_get(request_id), secs))


# ====================================================================== 영상 작업

def _submit_video(job_id: int) -> None:
    with session_scope() as s:
        job = s.get(VideoJob, job_id)
        prompt, secs, size, model, rid = job.prompt, job.seconds, job.size, job.model, job.request_id
    try:
        pid = video.provider().submit(prompt, secs, size, model)
        with session_scope() as s:
            job = s.get(VideoJob, job_id)
            job.provider_job_id = pid
            job.status = "in_progress"
        log_event(rid, "video_submitted", f"{model} {secs}s {size} · {pid}")
    except Exception as e:  # noqa: BLE001
        _video_failed(job_id, f"제출 실패: {type(e).__name__}: {str(e)[:300]}")


def _video_failed(job_id: int, reason: str) -> None:
    with session_scope() as s:
        job = s.get(VideoJob, job_id)
        job.status = "failed"
        job.error = reason
        rid = job.request_id
        req = s.get(Request, rid)
        req.status = RS.AWAITING_APPROVAL  # 기획안 수정 후 재승인 가능
    video.record_usage(rid, 0, ok=False)
    log_event(rid, "video_failed", reason, level="error")
    send_reply(rid, "video", reply.video_failed(_get(rid), reason.split(":")[0]))


def poll_video_jobs() -> None:
    with session_scope() as s:
        jobs = [(j.id, j.status, j.provider_job_id, j.created_at, j.request_id) for j in
                s.scalars(select(VideoJob).where(VideoJob.status.in_(["queued", "in_progress"]),
                                                 VideoJob.provider == "openai"))]  # 로컬 렌더링은 백그라운드 스레드가 관리
    for job_id, status, pid, created, rid in jobs:
        try:
            if status == "queued" or not pid:
                _submit_video(job_id)
                continue
            if utcnow() - created > timedelta(minutes=60):
                _video_failed(job_id, "제작 시간 초과(60분)")
                continue
            st, progress, err = video.provider().status(pid)
            with session_scope() as s:
                s.get(VideoJob, job_id).progress = progress
            if st == "failed":
                _video_failed(job_id, f"생성 실패: {err or '알 수 없는 오류'}")
            elif st == "completed":
                _video_completed(job_id)
        except Exception as e:  # noqa: BLE001
            log_event(rid, "video_poll_error", f"{type(e).__name__}: {str(e)[:300]}", level="warn")


def _video_completed(job_id: int) -> None:
    with session_scope() as s:
        job = s.get(VideoJob, job_id)
        pid, rid, secs, output_id, t_created = job.provider_job_id, job.request_id, job.seconds, job.output_id, job.created_at
        ticket = s.get(Request, rid).ticket
    data = video.provider().download(pid)
    with session_scope() as s:
        art = Artifact(request_id=rid, output_id=output_id, kind="video", filename=f"{ticket}_홍보영상.mp4",
                       mime="video/mp4", size=len(data), data=data)
        s.add(art)
        s.flush()
        job = s.get(VideoJob, job_id)
        job.status = "completed"
        job.progress = 100
        job.artifact_id = art.id
        srt = s.scalar(select(Artifact).where(Artifact.output_id == output_id, Artifact.kind == "subtitle"))
        attach = [art] if len(data) <= settings.video_max_attach_mb * 1048576 else []
        if srt:
            attach.append(srt)
        for a in attach:
            s.expunge(a)
        token = art.token
    video.record_usage(rid, secs, ok=True, latency_ms=int((utcnow() - t_created).total_seconds() * 1000))
    log_event(rid, "video_completed", f"{len(data) / 1048576:.1f}MB")
    attached = any(a.kind == "video" for a in attach)
    link = f"{settings.public_base_url}/files/{token}" if settings.public_base_url else "(관리자 화면에서 내려받을 수 있습니다)"
    send_reply(rid, "video", reply.video_done(_get(rid), attached=attached, link=link), artifacts=attach)
    with session_scope() as s:
        req = s.get(Request, rid)
        req.status = RS.COMPLETED
        req.completed_at = utcnow()


# ====================================================================== 유지보수

def retry_failed() -> int:
    now = utcnow()
    with session_scope() as s:
        cands = [(r.id, r.retry_count, r.updated_at) for r in s.scalars(
            select(Request).where(Request.status == RS.FAILED, Request.retry_count < settings.max_retries))]
    n = 0
    for rid, cnt, updated in cands:
        if now - updated >= timedelta(seconds=60 * (2 ** max(cnt - 1, 0))):
            log_event(rid, "retry", f"자동 재시도 {cnt}회차")
            process_request(rid)
            n += 1
    return n


def recover_stuck() -> int:
    cutoff = utcnow() - timedelta(minutes=15)
    with session_scope() as s:
        rows = [r for r in s.scalars(select(Request).where(
            Request.status.in_([RS.PROCESSING, RS.VIDEO_PROCESSING]), Request.updated_at < cutoff))
            if not background.is_running(f"req-{r.id}")
            and not s.scalar(select(VideoJob.id).where(VideoJob.request_id == r.id, VideoJob.provider == "openai",
                                                       VideoJob.status.in_(["queued", "in_progress"])))]
        for r in rows:
            r.status = RS.FAILED
            r.error = "처리 중 중단됨(재시작 등)"
        ids = [r.id for r in rows]
    for rid in ids:
        log_event(rid, "recovered", "중단된 요청을 재시도 대기로 전환", level="warn")
    return len(ids)
