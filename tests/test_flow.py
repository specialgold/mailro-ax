from __future__ import annotations

import io

from sqlalchemy import func, select

from app import worker
from app.db import session_scope
from app.mail.local import inject_local_mail
from app.models import Artifact, InboundMessage, LlmUsage, OutboxMail, Output, Request, RequestStatus as RS

SENDER = "홍보담당 <staff@dongseo.ac.kr>"


def _req(thread_id=None):
    with session_scope() as s:
        q = select(Request).order_by(Request.id.desc())
        if thread_id:
            q = q.where(Request.thread_id == thread_id)
        r = s.scalar(q)
        s.expunge(r)
        return r


def _send(subject, body, thread="", attachments=None):
    mid = inject_local_mail(sender=SENDER, subject=subject, body=body, thread_id=thread, attachments=attachments)
    worker.tick()
    with session_scope() as s:
        from app.models import LocalMessage

        return s.scalar(select(LocalMessage.thread_id).where(LocalMessage.message_id == mid))


def _outbox(rid):
    with session_scope() as s:
        rows = list(s.scalars(select(OutboxMail).where(OutboxMail.request_id == rid).order_by(OutboxMail.id)))
        for r in rows:
            s.expunge(r)
        return rows


def test_sns_draft_then_approve(fake_llm):
    t = _send("[SNS] 해커톤 홍보", "행사명 해커톤, 일시 12월 20일, 장소 공학관 101호")
    r = _req(t)
    assert r.status == RS.AWAITING_APPROVAL
    assert r.task_type == "sns_post"
    assert r.ticket.startswith("AX-")
    mails = _outbox(r.id)
    assert mails[-1].kind == "draft"
    assert "010-****-5678" in mails[-1].body_text  # 출력 검증에서 휴대전화 가림
    assert "010-1234-5678" not in mails[-1].body_text
    with session_scope() as s:
        out = s.scalar(select(Output).where(Output.request_id == r.id))
        x = [p for p in out.content["posts"] if p["channel"] == "x"][0]
        assert len(x["text"]) + len(" ".join(x["hashtags"])) <= 141
    _send("Re: [SNS] 해커톤 홍보", "승인합니다.", thread=t)
    r = _req(t)
    assert r.status == RS.COMPLETED
    assert _outbox(r.id)[-1].kind == "approved"
    with session_scope() as s:
        assert s.scalar(select(Output.approved).where(Output.request_id == r.id)) is True
        assert s.scalar(select(func.count(LlmUsage.id))) >= 2


def test_cardnews_renders_png(fake_llm):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (200, 100, 50)).save(buf, "JPEG")
    t = _send("[카드뉴스] 해커톤", "해커톤 일시 12월 20일 공학관", attachments=[("bg.jpg", "image/jpeg", buf.getvalue())])
    r = _req(t)
    assert r.status == RS.AWAITING_APPROVAL
    with session_scope() as s:
        cards = list(s.scalars(select(Artifact).where(Artifact.request_id == r.id, Artifact.kind == "card")))
        assert len(cards) == 5  # 표지 + 3 + 마무리
        im = Image.open(io.BytesIO(cards[0].data))
        assert im.size == (1080, 1350)
    assert len(_outbox(r.id)[-1].attachment_ids) == 5


def test_revision_creates_new_version(fake_llm):
    t = _send("[카드뉴스] 해커톤", "해커톤 일시 12월 20일 공학관")
    _send("Re: 해커톤", "수정: 제목을 더 짧게 바꿔 주세요", thread=t)
    r = _req(t)
    assert r.version == 2
    assert r.status == RS.AWAITING_APPROVAL
    with session_scope() as s:
        o2 = s.scalar(select(Output).where(Output.request_id == r.id, Output.version == 2))
        assert "짧게" in o2.feedback


def test_needs_info_then_proceed(fake_llm):
    t = _send("[카드뉴스] 특강 홍보", "다음 주 특강 카드뉴스 부탁해요.")
    r = _req(t)
    assert r.status == RS.NEEDS_INFO
    assert _outbox(r.id)[-1].kind == "need_info"
    _send("Re: 특강", "일시는 12월 18일 15시, 장소는 공학관 세미나실입니다.", thread=t)
    r = _req(t)
    assert r.status == RS.AWAITING_APPROVAL
    assert "[보완 회신]" in r.body_masked


def test_pii_blocked_without_llm(fake_llm):
    t = _send("[문의] 장학금", "학생 주민번호 030101-3123456 확인 부탁")
    r = _req(t)
    assert r.status == RS.BLOCKED
    assert "주민등록번호" in r.block_reason
    assert "3123456" not in r.body_masked
    assert fake_llm.calls == []
    assert _outbox(r.id)[-1].kind == "blocked"


def test_disallowed_sender_and_ignore_self(fake_llm):
    inject_local_mail(sender="x@gmail.com", subject="[SNS] 홍보", body="부탁")
    inject_local_mail(sender="axmail@simulator.local", subject="loop", body="loop")
    worker.tick()
    with session_scope() as s:
        r = s.scalar(select(Request).where(Request.sender_email == "x@gmail.com"))
        assert r.status == RS.BLOCKED
        kinds = dict(s.execute(select(InboundMessage.sender_email, InboundMessage.kind)).all())
        assert kinds["axmail@simulator.local"] == "ignored"
    assert fake_llm.calls == []


def test_attachment_security_and_extraction(fake_llm):
    import docx

    d = docx.Document()
    d.add_paragraph("졸업작품 전시회는 12월 18일 공학관 로비에서 열립니다.")
    b = io.BytesIO()
    d.save(b)
    t = _send("[요약] 회의 자료", "첨부 요약 부탁", attachments=[
        ("minutes.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", b.getvalue()),
        ("virus.exe", "application/octet-stream", b"MZ\x90\x00"),
        ("fake.pdf", "application/pdf", b"MZ not a pdf"),
    ])
    r = _req(t)
    assert r.status == RS.COMPLETED
    assert "졸업작품 전시회" in r.source_text
    notes = {fn for fn, _ in r.fields["attachment_notes"]}
    assert {"virus.exe", "fake.pdf"} <= notes
    assert "처리하지 않은 첨부파일" in _outbox(r.id)[-1].body_text


def test_help_uses_no_tokens(fake_llm):
    t = _send("도움말", "사용법")
    r = _req(t)
    assert r.status == RS.COMPLETED and r.task_type == "help"
    assert fake_llm.calls == []


def test_video_flow(fake_llm, fake_video):
    t = _send("[영상] 코딩캠프", "코딩캠프 숏폼 일시 1월 6일")
    r = _req(t)
    assert r.status == RS.AWAITING_APPROVAL
    with session_scope() as s:
        assert s.scalar(select(func.count(Artifact.id)).where(Artifact.request_id == r.id,
                                                              Artifact.kind == "subtitle")) == 1
    _send("Re: 코딩캠프", "승인", thread=t)
    r = _req(t)
    assert r.status == RS.VIDEO_PROCESSING
    worker.tick()  # status → completed → download
    r = _req(t)
    assert r.status == RS.COMPLETED
    last = _outbox(r.id)[-1]
    assert last.kind == "video" and len(last.attachment_ids) == 2
    with session_scope() as s:
        u = s.scalar(select(LlmUsage).where(LlmUsage.provider == "openai-video"))
        assert u.video_seconds == 8 and u.cost_usd > 0


def test_video_daily_limit(fake_llm, fake_video):
    for i in range(3):
        t = _send(f"[영상] 캠프{i}", "코딩캠프 일시 1월 6일")
        _send("Re", "승인", thread=t)
    r = _req(t)
    assert r.status == RS.AWAITING_APPROVAL  # 3번째는 한도 초과
    assert "한도" in _outbox(r.id)[-1].body_text


def test_llm_failure_then_retry(fake_llm):
    fake_llm.fail_next = 10
    t = _send("[SNS] 해커톤", "해커톤 12월 20일 공학관")
    r = _req(t)
    assert r.status == RS.FAILED and r.retry_count == 1
    fake_llm.fail_next = 0
    from app import pipeline

    pipeline.process_request(r.id)
    assert _req(t).status == RS.AWAITING_APPROVAL


def test_duplicate_message_is_skipped(fake_llm):
    from app.mail.local import LocalTransport
    from app import pipeline

    inject_local_mail(sender=SENDER, subject="[SNS] 해커톤", body="12월 20일 공학관")
    mails = LocalTransport().fetch_new(10)
    assert pipeline.handle_incoming(mails[0]) == "new"
    assert pipeline.handle_incoming(mails[0]) == "duplicate"
