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


def test_admin_auth_required(monkeypatch):
    monkeypatch.setenv("ADMIN_DEV_MODE", "false")
    monkeypatch.setenv("ADMIN_EMAILS", "boss@dongseo.ac.kr")
    from app import config
    from fastapi.testclient import TestClient

    config.reload_settings()
    from app.main import app

    with TestClient(app) as c:
        assert c.get("/admin").status_code == 403
        assert c.get("/admin", headers={"X-Auth-Request-Email": "other@dongseo.ac.kr"}).status_code == 403
        assert c.get("/admin", headers={"X-Auth-Request-Email": "boss@dongseo.ac.kr"}).status_code == 200
        assert c.post("/admin/worker/tick", headers={"X-Auth-Request-Email": "boss@dongseo.ac.kr",
                                                     "Origin": "https://evil.com"}).status_code == 403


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
