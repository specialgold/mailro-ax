"""발신자 권한 확인 · 첨부파일 보안점검 · 개인정보 점검."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from .config import settings
from .mail.types import IncomingMail, MailAttachment

# ---------------------------------------------------------------- 발신자


@dataclass
class SenderCheck:
    action: str  # allow | ignore | block
    reason: str = ""


def _auth_passed(mail: IncomingMail) -> bool:
    """Gmail이 붙인 Authentication-Results로 발신자 위조 여부 확인 (DMARC/DKIM/SPF)."""
    ar = mail.auth_results.lower()
    if not ar:
        return False
    dom = mail.sender_domain
    if re.search(r"\bdmarc=pass\b", ar):
        return True
    for m in re.finditer(r"\bdkim=pass\b[^;]*?header\.(?:i|d)=@?([\w.\-]+)", ar):
        d = m.group(1).lower()
        if dom == d or dom.endswith("." + d) or d.endswith("." + dom):
            return True
    for m in re.finditer(r"\bspf=pass\b[^;]*?smtp\.mailfrom=(?:[^@\s;]*@)?([\w.\-]+)", ar):
        d = m.group(1).lower()
        if dom == d or dom.endswith("." + d):
            return True
    return False


def check_sender(mail: IncomingMail, own_address: str) -> SenderCheck:
    sender = mail.sender_email
    if not sender or "@" not in sender:
        return SenderCheck("ignore", "발신자 주소 없음")
    if own_address and sender == own_address.lower():
        return SenderCheck("ignore", "자기 자신이 보낸 메일")
    if mail.auto_submitted:
        return SenderCheck("ignore", "자동응답/대량메일")
    if re.match(r"^(mailer-daemon|postmaster|no-?reply|donotreply)@", sender):
        return SenderCheck("ignore", "시스템 발신 주소")
    if mail.transport == "local" and mail.sender_domain == "trial.mailroax":
        return SenderCheck("allow")  # 공개 체험 메일함 (사용량 제한은 /try에서 적용)
    if mail.transport == "gmail" and os.getenv("REQUIRE_SENDER_AUTH", "true").lower() != "false":
        own_domain = own_address.rsplit("@", 1)[-1].lower() if "@" in own_address else ""
        # 같은 Workspace 내부 메일은 Authentication-Results 헤더가 없을 수 있다
        internal = not mail.auth_results and own_domain and mail.sender_domain == own_domain
        if not internal and not _auth_passed(mail):
            return SenderCheck("block", "발신자 인증(DMARC/DKIM/SPF) 실패 — 위조 가능성")
    if settings.allowed_senders or settings.allowed_domains:
        dom = mail.sender_domain
        ok = sender in settings.allowed_senders or any(
            dom == d or dom.endswith("." + d) for d in settings.allowed_domains
        )
        if not ok:
            return SenderCheck("block", "허용되지 않은 발신자")
    return SenderCheck("allow")


# ---------------------------------------------------------------- 첨부파일

MEDIA_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mp3", ".m4a", ".wav", ".aac"}
ALLOWED_EXT = {
    ".txt", ".md", ".csv", ".pdf", ".docx", ".hwpx", ".pptx", ".xlsx",
    ".png", ".jpg", ".jpeg", ".gif", ".webp",
} | MEDIA_EXT
BLOCKED_EXT = {
    ".exe", ".dll", ".bat", ".cmd", ".com", ".scr", ".pif", ".msi", ".vbs", ".vbe", ".js", ".jse",
    ".ws", ".wsf", ".wsh", ".ps1", ".psm1", ".jar", ".sh", ".app", ".lnk", ".hta", ".cpl", ".reg",
    ".iso", ".img", ".zip", ".7z", ".rar", ".gz", ".tar", ".docm", ".xlsm", ".pptm", ".dotm", ".html", ".htm",
    ".svg",
}
# 확장자 위장 탐지용 시그니처
MAGIC = {
    ".pdf": [b"%PDF"],
    ".png": [b"\x89PNG"],
    ".jpg": [b"\xff\xd8\xff"],
    ".jpeg": [b"\xff\xd8\xff"],
    ".gif": [b"GIF8"],
    ".webp": [b"RIFF"],
    ".docx": [b"PK\x03\x04"],
    ".hwpx": [b"PK\x03\x04"],
    ".pptx": [b"PK\x03\x04"],
    ".xlsx": [b"PK\x03\x04"],
}
EXEC_MAGIC = [b"MZ", b"\x7fELF", b"\xca\xfe\xba\xbe", b"\xcf\xfa\xed\xfe", b"#!"]


def _media_sig_ok(ext: str, data: bytes) -> bool:
    if ext in {".mp4", ".mov", ".m4v", ".m4a"}:
        return data[4:8] in {b"ftyp", b"moov", b"wide", b"mdat", b"free", b"skip"}
    if ext == ".webm":
        return data.startswith(b"\x1a\x45\xdf\xa3")
    if ext == ".mp3":
        return data.startswith(b"ID3") or data[:2] in {b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xe3"}
    if ext == ".wav":
        return data.startswith(b"RIFF") and data[8:12] == b"WAVE"
    if ext == ".aac":
        return data[:2] in {b"\xff\xf1", b"\xff\xf9"} or data.startswith(b"ADIF")
    return True


@dataclass
class AttachmentCheck:
    accepted: list[MailAttachment] = field(default_factory=list)
    rejected: list[tuple[str, str]] = field(default_factory=list)  # (filename, reason)


def _ext(name: str) -> str:
    return os.path.splitext(name.lower())[1]


def check_attachments(atts: list[MailAttachment]) -> AttachmentCheck:
    res = AttachmentCheck()
    total = 0
    per_limit = int(settings.max_attachment_mb * 1024 * 1024)
    total_limit = int(settings.max_total_attachment_mb * 1024 * 1024)
    for a in atts:
        ext = _ext(a.filename)
        head = a.data[:8]
        if ext in BLOCKED_EXT:
            res.rejected.append((a.filename, f"허용되지 않는 형식({ext})"))
            continue
        if ext not in ALLOWED_EXT:
            res.rejected.append((a.filename, f"지원하지 않는 형식({ext or '확장자 없음'})"))
            continue
        if any(head.startswith(m) for m in EXEC_MAGIC):
            res.rejected.append((a.filename, "실행 파일로 의심됨"))
            continue
        sigs = MAGIC.get(ext)
        if (sigs and not any(head.startswith(s) for s in sigs)) or (ext in MEDIA_EXT and not _media_sig_ok(ext, a.data[:16])):
            res.rejected.append((a.filename, "확장자와 실제 파일 형식이 다름"))
            continue
        limit = int(settings.max_media_mb * 1024 * 1024) if ext in MEDIA_EXT else per_limit
        if a.size > limit:
            res.rejected.append((a.filename, f"파일 크기 초과({a.size / 1048576:.1f}MB)"))
            continue
        if total + a.size > total_limit:
            res.rejected.append((a.filename, "전체 첨부 용량 초과"))
            continue
        total += a.size
        res.accepted.append(a)
    return res


# ---------------------------------------------------------------- 개인정보

RRN = re.compile(r"(?<!\d)(\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))\s?-?\s?([1-8]\d{6})(?!\d)")
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
MOBILE = re.compile(r"(?<!\d)01[016789][ -.]?\d{3,4}[ -.]?\d{4}(?!\d)")
PASSPORT = re.compile(r"(?<![A-Za-z0-9])[MSROD]\d{8}(?![A-Za-z0-9])")
ACCOUNT_HINT = re.compile(r"(계좌|account)[^\n]{0,15}?(\d[\d-]{9,20}\d)", re.I)

PII_LABELS = {
    "rrn": "주민등록번호/외국인등록번호",
    "card": "카드번호",
    "passport": "여권번호",
    "account": "계좌번호",
    "mobile": "휴대전화번호",
}
# 발견 시 요청 자체를 차단하는 유형 (그 외는 가린 후 진행)
BLOCK_TYPES = {"rrn", "card", "passport", "account"}


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def detect_pii(text: str) -> dict[str, int]:
    found: dict[str, int] = {}

    def add(k: str, n: int = 1) -> None:
        if n:
            found[k] = found.get(k, 0) + n

    add("rrn", len(RRN.findall(text)))
    cards = 0
    for m in CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits) and not digits.startswith("010"):
            cards += 1
    add("card", cards)
    add("passport", len(PASSPORT.findall(text)))
    add("account", len(ACCOUNT_HINT.findall(text)))
    add("mobile", len(MOBILE.findall(text)))
    return found


def mask_pii(text: str) -> str:
    text = RRN.sub(lambda m: m.group(1)[:2] + "****-*******", text)

    def card_sub(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits) and not digits.startswith("010"):
            return "[카드번호 가림]"
        return m.group(0)

    text = CARD.sub(card_sub, text)
    text = PASSPORT.sub("[여권번호 가림]", text)
    text = ACCOUNT_HINT.sub(lambda m: m.group(1) + " [계좌번호 가림]", text)
    text = MOBILE.sub(lambda m: m.group(0)[:3] + "-****-" + re.sub(r"\D", "", m.group(0))[-4:], text)
    return text


def blocking_pii(found: dict[str, int]) -> list[str]:
    return [k for k in found if k in BLOCK_TYPES]


def pii_label(types: list[str]) -> str:
    return ", ".join(PII_LABELS.get(t, t) for t in types)
