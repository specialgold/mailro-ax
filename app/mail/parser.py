"""RFC822 메일 파싱/작성 유틸."""
from __future__ import annotations

import html as html_lib
import re
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate, make_msgid, parseaddr, parsedate_to_datetime

from .types import IncomingMail, MailAttachment, OutgoingMail


def html_to_text(html: str) -> str:
    s = re.sub(r"(?is)<(script|style|head).*?</\1>", " ", html)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|li|tr|h[1-6])>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html_lib.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


_QUOTE_HEADERS = [
    re.compile(r"^\s*On .{5,200} wrote:\s*$", re.M),
    re.compile(r"^\s*\d{4}년\s*\d{1,2}월\s*\d{1,2}일.{0,80}(작성|님이 작성).*$", re.M),
    re.compile(r"^\s*-{2,}\s*(Original Message|원본 메시지|Forwarded message|전달된 메시지)\s*-{2,}", re.M | re.I),
    re.compile(r"^\s*(From|보낸 사람|보낸사람)\s*:.+$", re.M),
]


def strip_quoted(text: str) -> str:
    """회신 메일에서 인용된 이전 대화를 제거한다."""
    cut = len(text)
    for pat in _QUOTE_HEADERS:
        m = pat.search(text)
        if m and m.start() < cut:
            cut = m.start()
    body = text[:cut]
    lines = [ln for ln in body.splitlines() if not ln.lstrip().startswith(">")]
    return "\n".join(lines).strip()


# 한국 메일 클라이언트(Outlook 등)가 쓰는 ks_c_5601-1987/euc-kr은 확장 한글을 위해 cp949로 해석
_CP949_ALIASES = {"ks_c_5601-1987", "ks_c_5601_1987", "euc-kr", "euc_kr", "ks_c_5601", "korean", "ksc5601", "x-windows-949"}


def _decode_part(part) -> str:
    payload = part.get_payload(decode=True) or b""
    charset = (part.get_content_charset() or "utf-8").lower()
    if charset in _CP949_ALIASES:
        charset = "cp949"
    for cs in (charset, "utf-8", "cp949"):
        try:
            return payload.decode(cs)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", "replace")


def parse_raw(raw: bytes, *, transport: str, message_id: str, thread_id: str) -> IncomingMail:
    msg: EmailMessage = BytesParser(policy=policy.default).parsebytes(raw)  # type: ignore[assignment]
    name, addr = parseaddr(str(msg.get("From", "")))
    text_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[MailAttachment] = []

    for part in msg.walk():
        if part.is_multipart():
            continue
        disp = part.get_content_disposition()
        filename = part.get_filename()
        ctype = part.get_content_type()
        if disp == "attachment" or (filename and disp != "inline") or (filename and not ctype.startswith("text/")):
            try:
                payload = part.get_payload(decode=True) or b""
            except Exception:
                payload = b""
            attachments.append(MailAttachment(filename=filename or "noname", mime=ctype, data=payload))
            continue
        if ctype == "text/plain":
            text_parts.append(_decode_part(part))
        elif ctype == "text/html":
            html_parts.append(_decode_part(part))

    html = "\n".join(html_parts)
    text = "\n".join(text_parts).strip() or html_to_text(html)

    date = None
    try:
        if msg.get("Date"):
            date = parsedate_to_datetime(str(msg["Date"]))
    except Exception:
        date = None

    auto = str(msg.get("Auto-Submitted", "no")).lower()
    precedence = str(msg.get("Precedence", "")).lower()
    auto_submitted = (auto not in ("", "no")) or precedence in {"bulk", "junk", "list", "auto_reply"} \
        or bool(msg.get("List-Id")) or bool(msg.get("X-Autoreply")) or bool(msg.get("X-Autorespond"))

    return IncomingMail(
        transport=transport,
        message_id=message_id,
        thread_id=thread_id,
        rfc_message_id=str(msg.get("Message-ID", "")).strip(),
        in_reply_to=str(msg.get("In-Reply-To", "")).strip(),
        references=str(msg.get("References", "")).strip(),
        sender_email=addr.strip().lower(),
        sender_name=name.strip(),
        subject=str(msg.get("Subject", "")).strip(),
        text=text,
        html=html,
        attachments=attachments,
        date=date,
        auth_results="\n".join(str(h) for h in (msg.get_all("Authentication-Results") or [])),
        auto_submitted=auto_submitted,
    )


def reply_subject(subject: str) -> str:
    s = subject.strip() or "(제목 없음)"
    return s if re.match(r"(?i)^(re|회신)\s*:", s) else f"Re: {s}"


def build_mime(mail: OutgoingMail, *, from_addr: str, from_name: str = "") -> EmailMessage:
    msg = EmailMessage()
    msg["To"] = mail.to_email
    if from_addr:
        msg["From"] = f"{from_name} <{from_addr}>" if from_name else from_addr
    msg["Subject"] = mail.subject
    msg["Date"] = formatdate(localtime=True)
    domain = from_addr.split("@")[-1] if "@" in from_addr else "axmail.local"
    msg["Message-ID"] = make_msgid(domain=domain)
    msg["Auto-Submitted"] = "auto-replied"  # 자동응답 메일 루프 방지
    if mail.reply_to and mail.reply_to != from_addr:
        msg["Reply-To"] = f"{from_name} <{mail.reply_to}>" if from_name else mail.reply_to
    if mail.in_reply_to:
        msg["In-Reply-To"] = mail.in_reply_to
        refs = (mail.references + " " + mail.in_reply_to).strip() if mail.in_reply_to not in mail.references else mail.references
        msg["References"] = refs
    msg.set_content(mail.text)
    if mail.html:
        msg.add_alternative(mail.html, subtype="html")
    for att in mail.attachments:
        maintype, _, subtype = att.mime.partition("/")
        msg.add_attachment(att.data, maintype=maintype or "application", subtype=subtype or "octet-stream",
                           filename=att.filename)
    return msg
