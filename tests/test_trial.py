"""공개 체험 메일함(/try)과 외부 발신자 제한."""
from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select


def _client():
    from app.main import app

    return TestClient(app)


def test_trial_flow_and_isolation(fake_llm, monkeypatch):
    monkeypatch.setenv("ADMIN_DEV_MODE", "false")
    from app import config

    config.reload_settings()
    with _client() as a, _client() as b:
        page = a.get("/try")
        assert page.status_code == 200 and "체험 메일함" in page.text
        assert "axtry" in a.cookies
        r = a.post("/try/api/send", data={"subject": "[카드뉴스] 수상 소식", "body": "학생팀 수상 12월 5일",
                                          "kit": ["사진_시상식.jpg"]})
        assert r.status_code == 200, r.text
        tid = r.json()["thread_id"]
        from app import worker

        worker.tick()
        d = a.get("/try/api/mailbox").json()
        t = d["threads"][0]
        assert t["thread_id"] == tid and t["status"] == "awaiting_approval"
        assert d["quota"]["used"] == 1
        reply = [m for m in t["messages"] if m["dir"] == "in"][0]
        card = reply["attachments"][0]["url"]
        assert card.startswith("/try/api/att/") and a.get(card).status_code == 200
        assert a.get(reply["html_url"]).status_code == 200
        inbound = [m for m in t["messages"] if m["dir"] == "out"][0]["attachments"][0]["url"]
        assert a.get(inbound).status_code == 200

        # 다른 체험자: 목록이 비어 있고, 남의 결과물·회신·대화에 접근 불가
        b.get("/try")
        assert b.get("/try/api/mailbox").json()["threads"] == []
        assert b.get(card).status_code == 404
        assert b.get(reply["html_url"]).status_code == 404
        assert b.get(inbound).status_code == 404
        assert b.post("/try/api/send", data={"body": "승인", "thread": tid}).status_code == 403
        # 쿠키 없는 접근
        with _client() as c:
            assert c.get("/try/api/mailbox").status_code == 401
            assert c.get(card).status_code == 401
        # 관리자 화면은 여전히 로그인 필요
        assert a.get("/admin", follow_redirects=False).status_code == 303

        # 승인 회신
        r = a.post("/try/api/send", data={"body": "승인합니다.", "thread": tid})
        worker.tick()
        assert a.get("/try/api/mailbox").json()["threads"][0]["status"] == "completed"


def test_trial_daily_limit(fake_llm, monkeypatch):
    monkeypatch.setenv("TRIAL_DAILY_LIMIT", "2")
    from app import config, worker

    config.reload_settings()
    with _client() as a:
        a.get("/try")
        for i in range(2):
            assert a.post("/try/api/send", data={"subject": "도움말", "body": f"사용법 {i}"}).status_code == 200
            worker.tick()
        r = a.post("/try/api/send", data={"subject": "도움말", "body": "세 번째"})
        assert r.status_code == 429 and "하루 2건" in r.json()["error"]


def test_trial_kit_whitelist(fake_llm):
    from app.db import session_scope
    from app.models import LocalMessage

    with _client() as a:
        a.get("/try")
        a.post("/try/api/send", data={"subject": "[카드뉴스] x", "body": "12월 5일",
                                      "kit": ["../../etc/passwd", "사진_캠퍼스.jpg"]})
    with session_scope() as s:
        m = s.scalar(select(LocalMessage))
        assert [x["filename"] for x in m.attachments] == ["사진_캠퍼스.jpg"]


def test_sender_daily_limit_replies_once(fake_llm, monkeypatch):
    monkeypatch.setenv("SENDER_DAILY_LIMIT", "1")
    monkeypatch.setenv("ALLOWED_DOMAINS", "")
    from app import config, worker
    from app.db import session_scope
    from app.mail.local import inject_local_mail
    from app.models import InboundMessage, OutboxMail

    config.reload_settings()
    for i in range(3):
        inject_local_mail(sender="judge@gmail.com", subject="도움말", body=f"사용법 {i}")
        worker.tick()
    with session_scope() as s:
        kinds = [m.kind for m in s.scalars(select(InboundMessage).order_by(InboundMessage.id))]
        assert kinds == ["new", "limited", "limited"]
        limited_mails = list(s.scalars(select(OutboxMail).where(OutboxMail.kind == "limited")))
        assert len(limited_mails) == 1                         # 안내는 하루 한 번만
