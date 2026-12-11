from __future__ import annotations

from email.message import EmailMessage

from app.mail.parser import build_mime, parse_raw, reply_subject, strip_quoted
from app.mail.types import IncomingMail, MailAttachment, OutgoingMail
from app.security import check_attachments, check_sender, detect_pii, mask_pii


def _raw(**kw) -> bytes:
    m = EmailMessage()
    m["From"] = kw.get("frm", "김교수 <prof@dongseo.ac.kr>")
    m["To"] = "axmail@dongseo.ac.kr"
    m["Subject"] = kw.get("subject", "[SNS] 테스트")
    m["Message-ID"] = "<abc@dongseo.ac.kr>"
    if kw.get("auth"):
        m["Authentication-Results"] = kw["auth"]
    m.set_content(kw.get("body", "본문입니다"))
    m.add_alternative("<p>본문입니다</p>", subtype="html")
    if kw.get("att"):
        m.add_attachment(b"%PDF-1.4 test", maintype="application", subtype="pdf", filename="안내문.pdf")
    return m.as_bytes()


def test_parse_raw_with_attachment():
    mail = parse_raw(_raw(att=True), transport="gmail", message_id="m1", thread_id="t1")
    assert mail.sender_email == "prof@dongseo.ac.kr"
    assert mail.sender_name == "김교수"
    assert mail.text.strip() == "본문입니다"
    assert mail.attachments[0].filename == "안내문.pdf"
    assert mail.rfc_message_id == "<abc@dongseo.ac.kr>"


def test_strip_quoted():
    t = "승인합니다\n\n2026년 12월 9일 (수) 오후 5:00, 메일로AX <a@b.c>님이 작성:\n> 시안 v1"
    assert strip_quoted(t) == "승인합니다"
    assert strip_quoted("OK\nOn Mon, Dec 8, 2026 at 5 PM X <a@b> wrote:\n> old") == "OK"


def test_reply_subject():
    assert reply_subject("Re: 홍보") == "Re: 홍보"
    assert reply_subject("홍보") == "Re: 홍보"


def test_build_mime_threading():
    m = build_mime(OutgoingMail(to_email="a@b.c", subject="Re: x", text="t", html="<b>t</b>", in_reply_to="<1@x>",
                                references="<0@x>", attachments=[MailAttachment("a.png", "image/png", b"\x89PNG")]),
                   from_addr="ax@dongseo.ac.kr", from_name="메일로AX")
    assert m["In-Reply-To"] == "<1@x>"
    assert "<0@x>" in m["References"] and "<1@x>" in m["References"]
    assert m["Auto-Submitted"] == "auto-replied"


def test_gmail_sender_auth(monkeypatch):
    monkeypatch.setenv("ALLOWED_DOMAINS", "dongseo.ac.kr")
    from app import config

    config.reload_settings()
    ok = parse_raw(_raw(auth="mx.google.com; dkim=pass header.i=@dongseo.ac.kr; spf=pass smtp.mailfrom=prof@dongseo.ac.kr; dmarc=pass header.from=dongseo.ac.kr"),
                   transport="gmail", message_id="1", thread_id="1")
    assert check_sender(ok, "ax@dongseo.ac.kr").action == "allow"
    spoof = parse_raw(_raw(auth="mx.google.com; spf=fail smtp.mailfrom=evil.com; dmarc=fail"),
                      transport="gmail", message_id="2", thread_id="2")
    assert check_sender(spoof, "ax@dongseo.ac.kr").action == "block"
    outsider = parse_raw(_raw(frm="x@gmail.com", auth="mx.google.com; dmarc=pass"), transport="gmail",
                         message_id="3", thread_id="3")
    assert check_sender(outsider, "ax@dongseo.ac.kr").action == "block"
    sub = parse_raw(_raw(frm="p@g.dongseo.ac.kr", auth="mx.google.com; dmarc=pass"), transport="gmail",
                    message_id="4", thread_id="4")
    assert check_sender(sub, "ax@dongseo.ac.kr").action == "allow"


def test_auto_reply_ignored():
    m = EmailMessage()
    m["From"] = "prof@dongseo.ac.kr"
    m["Subject"] = "부재중"
    m["Auto-Submitted"] = "auto-replied"
    m.set_content("부재중입니다")
    mail = parse_raw(m.as_bytes(), transport="local", message_id="x", thread_id="x")
    assert check_sender(mail, "ax@dongseo.ac.kr").action == "ignore"


def test_pii():
    text = "주민 900101-1234567, 카드 4111 1111 1111 1111, 폰 010-9876-5432, 학과 051-320-1234, 계좌 110-123-456789"
    found = detect_pii(text)
    assert found["rrn"] == 1 and found["card"] == 1 and found["mobile"] == 1 and found["account"] == 1
    masked = mask_pii(text)
    assert "1234567" not in masked and "4111 1111" not in masked and "9876" not in masked
    assert "051-320-1234" in masked  # 사무실 유선번호는 유지
    assert detect_pii("학번 20231234, 2026년 12월 20일") == {}


def test_attachments():
    res = check_attachments([
        MailAttachment("a.pdf", "application/pdf", b"%PDF-1.7"),
        MailAttachment("b.pdf", "application/pdf", b"MZ\x90"),
        MailAttachment("c.zip", "application/zip", b"PK\x03\x04"),
        MailAttachment("d.docm", "application/x", b"PK\x03\x04"),
        MailAttachment("e.jpg", "image/jpeg", b"\x89PNG"),
    ])
    assert [a.filename for a in res.accepted] == ["a.pdf"]
    assert len(res.rejected) == 4


def test_hwpx_extract():
    import io
    import zipfile

    from app.extract import extract_text

    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("Contents/section0.xml", "<hs:sec><hp:p><hp:t>행사 안내</hp:t></hp:p><hp:p><hp:t>12월 20일</hp:t></hp:p></hs:sec>")
    txt, note = extract_text(MailAttachment("a.hwpx", "application/hwp+zip", b.getvalue()))
    assert "행사 안내" in txt and "12월 20일" in txt


def test_llm_parse_json():
    from app.llm import parse_json

    assert parse_json('<think>x</think>```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('결과: {"a": {"b": 2}} 끝') == {"a": {"b": 2}}


def test_admin_pages(fake_llm):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        c.post("/admin/simulator/send", data={"sender": "staff@dongseo.ac.kr", "subject": "[SNS] 해커톤",
                                              "body": "12월 20일 공학관 해커톤"})
        for path in ["/", "/healthz", "/admin", "/admin/requests", "/admin/requests/1", "/admin/usage",
                     "/admin/simulator", "/admin/system", "/admin/api/stats", "/admin/outbox/1"]:
            r = c.get(path)
            assert r.status_code == 200, (path, r.text[:500])
        assert c.get("/files/short").status_code == 404


def test_admin_login_flow(monkeypatch):
    monkeypatch.setenv("ADMIN_DEV_MODE", "false")
    from app import config
    from fastapi.testclient import TestClient

    config.reload_settings()
    from app.main import app

    with TestClient(app) as c:
        r = c.get("/admin", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/admin/login")
        assert c.get("/admin/api/stats").status_code == 401
        assert c.get("/").status_code == 200                      # 메인은 로그인 없이
        bad = c.post("/admin/login", data={"username": "admin", "password": "wrong"}, follow_redirects=False)
        assert "error=1" in bad.headers["location"]
        ok = c.post("/admin/login", data={"username": "admin", "password": "qwe123", "next": "/admin/usage"},
                    follow_redirects=False)
        assert ok.status_code == 303 and ok.headers["location"] == "/admin/usage"
        assert c.get("/admin").status_code == 200
        evil = c.post("/admin/login", data={"username": "admin", "password": "qwe123", "next": "https://evil.com"},
                      follow_redirects=False)
        assert evil.headers["location"] == "/admin"               # 외부 주소로 리다이렉트 금지
        assert c.post("/admin/worker/tick", headers={"Origin": "https://evil.com"}).status_code == 403
        c.get("/admin/logout")
        assert c.get("/admin", follow_redirects=False).status_code == 303


def test_admin_login_lockout(monkeypatch):
    monkeypatch.setenv("ADMIN_DEV_MODE", "false")
    from app import config
    from app.admin import auth
    from fastapi.testclient import TestClient

    config.reload_settings()
    auth._fails.clear()
    from app.main import app

    with TestClient(app) as c:
        for _ in range(10):
            c.post("/admin/login", data={"username": "admin", "password": "x"}, follow_redirects=False)
        r = c.post("/admin/login", data={"username": "admin", "password": "qwe123"}, follow_redirects=False)
        assert "error=locked" in r.headers["location"]
    auth._fails.clear()


def test_korean_legacy_charset():
    import base64

    raw = ("From: a@dongseo.ac.kr\r\nSubject: test\r\nContent-Type: text/plain; charset=\"ks_c_5601-1987\"\r\n"
           "Content-Transfer-Encoding: base64\r\n\r\n" + base64.b64encode("안녕하세요 똠방각하".encode("cp949")).decode() + "\r\n").encode()
    assert parse_raw(raw, transport="local", message_id="k", thread_id="k").text == "안녕하세요 똠방각하"


def test_internal_workspace_mail_without_auth_header(monkeypatch):
    monkeypatch.setenv("ALLOWED_DOMAINS", "g.dongseo.ac.kr")
    from app import config

    config.reload_settings()
    m = parse_raw(_raw(frm="p@g.dongseo.ac.kr"), transport="gmail", message_id="i", thread_id="i")
    assert check_sender(m, "ax@g.dongseo.ac.kr").action == "allow"
    assert check_sender(m, "ax@gmail.com").action == "block"


def test_home_manual_and_kit(monkeypatch):
    monkeypatch.setenv("SERVICE_ADDRESS", "mailro.ax@gmail.com")
    from app import config
    from fastapi.testclient import TestClient

    config.reload_settings()
    from app.main import app

    with TestClient(app) as c:
        html = c.get("/").text
        assert "mailro.ax@gmail.com" in html and "[카드뉴스]" in html and "테스트 키트" in html
        assert "mailto:mailro.ax@gmail.com?subject=" in html and "mail.google.com/mail/?view=cm" in html
        z = c.get("/samples/kit.zip")
        assert z.status_code == 200 and z.content[:2] == b"PK"
        import io
        import zipfile

        names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
        assert "예시_메일_본문.txt" in names and "사진_캠퍼스.jpg" in names
        assert c.get("/static/samples/%EC%82%AC%EC%A7%84_%EC%BA%A0%ED%8D%BC%EC%8A%A4.jpg").status_code == 200
        sim = c.get("/admin/simulator?subject=%5BSNS%5D%20x&body=hello&samples=사진_캠퍼스.jpg").text
        assert "hello</textarea>" in sim and 'value="사진_캠퍼스.jpg" checked' in sim


def test_simulator_attaches_kit_files(fake_llm):
    from fastapi.testclient import TestClient
    from sqlalchemy import select

    from app.db import session_scope
    from app.main import app
    from app.models import Artifact

    with TestClient(app) as c:
        r = c.post("/admin/simulator/send", data={"sender": "staff@dongseo.ac.kr", "subject": "[카드뉴스] 수상",
                                                  "body": "수상 소식 12월 5일", "kit": ["사진_시상식.jpg", "../../etc/passwd"]})
        assert r.status_code == 200
    with session_scope() as s:
        names = [a.filename for a in s.scalars(select(Artifact).where(Artifact.kind == "input_image"))]
        assert names == ["사진_시상식.jpg"]


def test_gmail_query_plus_address_and_reply_to(monkeypatch):
    from app import config

    monkeypatch.setenv("SERVICE_ADDRESS", "Me+ax@gmail.com")
    config.reload_settings()
    q = config.settings.gmail_effective_query
    assert q.startswith("deliveredto:me+ax@gmail.com") and "in:inbox" not in q
    monkeypatch.setenv("SERVICE_ADDRESS", "mailro@gmail.com")
    config.reload_settings()
    assert config.settings.gmail_effective_query == "in:inbox newer_than:3d"
    monkeypatch.setenv("GMAIL_QUERY", "label:custom")
    config.reload_settings()
    assert config.settings.gmail_effective_query == "label:custom"

    m = build_mime(OutgoingMail(to_email="a@dongseo.ac.kr", subject="Re: x", text="t", reply_to="me+ax@gmail.com"),
                   from_addr="me@gmail.com", from_name="메일로AX")
    assert "me+ax@gmail.com" in m["Reply-To"] and "me@gmail.com" in m["From"]


def test_gmail_transport_with_fake_service(monkeypatch):
    """Gmail API를 흉내 내어 수신→처리 라벨→회신(threadId, Reply-To) 흐름을 확인."""
    import base64

    from app import config
    from app.mail.gmail import GmailTransport

    monkeypatch.setenv("SERVICE_ADDRESS", "me+ax@gmail.com")
    config.reload_settings()
    raw = _raw(frm="staff@dongseo.ac.kr", auth="mx.google.com; dmarc=pass", subject="[SNS] 테스트")
    calls = {}

    class Exec:
        def __init__(self, v, name=None, kw=None):
            self.v, self.name, self.kw = v, name, kw

        def execute(self):
            if self.name:
                calls.setdefault(self.name, []).append(self.kw)
            return self.v

    class Svc:
        def users(self):
            return self

        def labels(self):
            return self

        def messages(self):
            return self

        def getProfile(self, userId):
            return Exec({"emailAddress": "me@gmail.com"})

        def list(self, userId, q=None, maxResults=None):
            if q is None:
                return Exec({"labels": [{"id": "L1", "name": "AXMAIL-processed"}]})
            return Exec({"messages": [{"id": "m1"}]}, "list", {"q": q})

        def get(self, userId, id, format):
            return Exec({"raw": base64.urlsafe_b64encode(raw).decode(), "threadId": "t1"})

        def modify(self, userId, id, body):
            return Exec({}, "modify", body)

        def send(self, userId, body, media_body):
            return Exec({"id": "sent1"}, "send", {"body": body, "raw": media_body._fd.getvalue()})

    tr = GmailTransport()
    tr._service = Svc()
    mails = tr.fetch_new(5)
    assert calls["list"][0]["q"].startswith("deliveredto:me+ax@gmail.com") and "-from:me" in calls["list"][0]["q"]
    assert mails[0].thread_id == "t1" and mails[0].sender_email == "staff@dongseo.ac.kr"
    tr.mark_processed(mails[0])
    assert calls["modify"][0] == {"addLabelIds": ["L1"], "removeLabelIds": ["UNREAD"]}
    assert tr.send(OutgoingMail(to_email="staff@dongseo.ac.kr", subject="Re: [SNS] 테스트", text="ok",
                                thread_id="t1", in_reply_to="<abc@dongseo.ac.kr>")) == "sent1"
    sent = calls["send"][0]
    assert sent["body"] == {"threadId": "t1"}
    assert b"Reply-To:" in sent["raw"] and b"me+ax@gmail.com" in sent["raw"] and b"From:" in sent["raw"]


def test_same_origin_behind_proxy():
    """프록시가 Host를 내부 이름으로 바꿔도 브라우저의 같은 출처 요청은 통과, 외부 사이트는 차단."""
    import pytest
    from fastapi import HTTPException
    from starlette.requests import Request as SReq

    from app.admin.auth import check_same_origin

    def req(headers):
        return SReq({"type": "http", "headers": [(k.encode(), v.encode()) for k, v in headers.items()]})

    ext = "https://mailro-ax.ax.dongseo.ac.kr"
    check_same_origin(req({"host": "mailro-ax-svc:8000", "origin": ext, "sec-fetch-site": "same-origin"}))
    check_same_origin(req({"host": "svc:8000", "x-forwarded-host": "mailro-ax.ax.dongseo.ac.kr", "origin": ext}))
    check_same_origin(req({"host": "mailro-ax.ax.dongseo.ac.kr", "origin": ext}))
    for h in ({"host": "svc", "origin": "https://evil.example", "sec-fetch-site": "cross-site"},
              {"host": "svc", "origin": "https://evil.example"}):
        with pytest.raises(HTTPException):
            check_same_origin(req(h))


def test_llm_clean_reasoning_variants():
    from app.llm import clean, parse_json

    assert clean('<think>a{"x":1}</think>{"ok": 1}') == '{"ok": 1}'
    assert clean('reasoning with { braces }</think>\n{"ok": 2}') == '{"ok": 2}'
    assert clean("<think>잘린 추론 {") == ""
    assert parse_json('생각 {x}</think>```json\n{"ok": 3}\n```') == {"ok": 3}


def test_openai_backend_disables_thinking_and_falls_back(monkeypatch):
    """추론 끄기 옵션을 보내고, 서버가 거부하면 옵션을 빼고 다시 호출한다."""
    from types import SimpleNamespace as NS

    from app import llm

    calls = []

    class Comp:
        def create(self, **kw):
            calls.append(kw)
            if len(calls) == 1:
                raise RuntimeError("unsupported param chat_template_kwargs")
            return NS(choices=[NS(message=NS(content='{"a": 1}'), finish_reason="stop")],
                      usage=NS(prompt_tokens=3, completion_tokens=4))

    monkeypatch.setattr(llm, "_client", NS(chat=NS(completions=Comp())))
    monkeypatch.setattr(llm.settings, "openai_api_key", "x")
    r = llm._openai_backend([{"role": "user", "content": "hi"}], 100, 0.1, True)
    assert r.text == '{"a": 1}'
    assert calls[0]["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    assert "extra_body" not in calls[1] and calls[1]["response_format"] == {"type": "json_object"}

    calls.clear()

    class Trunc:
        def create(self, **kw):
            return NS(choices=[NS(message=NS(content=""), finish_reason="length")], usage=None)

    monkeypatch.setattr(llm, "_client", NS(chat=NS(completions=Trunc())))
    import pytest

    with pytest.raises(llm.LlmError, match="잘려"):
        llm._openai_backend([{"role": "user", "content": "hi"}], 100, 0.1, True)
