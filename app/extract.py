"""첨부파일 텍스트 추출 (외부 전송 없이 컨테이너 내부에서 처리)."""
from __future__ import annotations

import io
import os
import re
import zipfile

from .mail.types import MailAttachment

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
MEDIA_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mp3", ".m4a", ".wav", ".aac"}


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp949", "euc-kr"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _xml_text(xml: str, para_tag: str) -> str:
    s = re.sub(rf"</{para_tag}>", "\n", xml)
    s = re.sub(r"<[^>]+>", "", s)
    import html

    return html.unescape(re.sub(r"\n\s*\n+", "\n", s)).strip()


def extract_text(att: MailAttachment, max_chars: int = 20000) -> tuple[str, str]:
    """(텍스트, 메모) 반환. 추출 불가 시 텍스트는 빈 문자열."""
    ext = os.path.splitext(att.filename.lower())[1]
    try:
        if ext in {".txt", ".md", ".csv"}:
            return _decode(att.data)[:max_chars], ""
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(att.data))
            parts = []
            for page in reader.pages[:30]:
                parts.append(page.extract_text() or "")
                if sum(map(len, parts)) > max_chars:
                    break
            txt = "\n".join(parts).strip()
            return txt[:max_chars], "" if txt else "스캔 PDF로 보여 문자 추출 불가(OCR은 후속 버전)"
        if ext == ".docx":
            import docx

            d = docx.Document(io.BytesIO(att.data))
            txt = "\n".join(p.text for p in d.paragraphs)
            for t in d.tables:
                for row in t.rows:
                    txt += "\n" + " | ".join(c.text for c in row.cells)
            return txt[:max_chars], ""
        if ext in {".hwpx", ".pptx", ".xlsx"}:
            with zipfile.ZipFile(io.BytesIO(att.data)) as z:
                names = z.namelist()
                if ext == ".hwpx":
                    files = sorted(n for n in names if re.match(r"Contents/section\d+\.xml", n))
                    tag = "hp:p"
                elif ext == ".pptx":
                    files = sorted(n for n in names if re.match(r"ppt/slides/slide\d+\.xml", n))
                    tag = "a:p"
                else:
                    files = [n for n in names if n == "xl/sharedStrings.xml"]
                    tag = "si"
                total = 0
                parts = []
                for n in files:
                    info = z.getinfo(n)
                    if info.file_size > 20 * 1024 * 1024:  # zip bomb 방지
                        continue
                    t = _xml_text(z.read(n).decode("utf-8", "replace"), tag)
                    parts.append(t)
                    total += len(t)
                    if total > max_chars:
                        break
                return "\n".join(parts)[:max_chars], ""
        if ext in IMAGE_EXT:
            return "", "이미지(카드뉴스·영상 소재로 활용)"
        if ext in MEDIA_EXT:
            return "", "영상/음성(영상 편집·음성 받아쓰기에 활용)"
    except Exception as e:  # noqa: BLE001
        return "", f"추출 실패: {type(e).__name__}"
    return "", "텍스트 추출 미지원 형식"


def is_image(att: MailAttachment) -> bool:
    return os.path.splitext(att.filename.lower())[1] in IMAGE_EXT


def is_media(att: MailAttachment) -> bool:
    return os.path.splitext(att.filename.lower())[1] in MEDIA_EXT
