"""카드뉴스: AI가 장별 문구를 쓰고, 템플릿 렌더링(Pillow)으로 1080x1350 PNG를 만든다."""
from __future__ import annotations

import io
import os
from functools import lru_cache
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .. import llm
from ..config import settings
from .common import brief, revision_block, sanitize, system

W, H = 1080, 1350
MARGIN = 96

PALETTE = {
    "primary": (15, 76, 92),      # deep teal
    "primary_dark": (9, 48, 58),
    "accent": (242, 177, 52),     # warm yellow
    "paper": (246, 244, 238),
    "ink": (30, 41, 59),
    "muted": (100, 116, 139),
    "white": (255, 255, 255),
}

FONT_CANDIDATES = {
    "bold": [
        "/usr/share/fonts/truetype/nanum/NanumGothicExtraBold.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        ("/System/Library/Fonts/AppleSDGothicNeo.ttc", 6),
    ],
    "regular": [
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        ("/System/Library/Fonts/AppleSDGothicNeo.ttc", 0),
    ],
}


@lru_cache(maxsize=64)
def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    if settings.card_font_path and os.path.exists(settings.card_font_path):
        return ImageFont.truetype(settings.card_font_path, size)
    for cand in FONT_CANDIDATES[weight]:
        path, idx = (cand if isinstance(cand, tuple) else (cand, 0))
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size, index=idx)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


# ------------------------------------------------------------------ 문구 생성

def generate(fields: dict[str, Any], body: str, source_text: str, *, request_id: int,
             previous: str = "", feedback: str = "") -> dict[str, Any]:
    sys = system("당신은 대학 학과 카드뉴스 기획자입니다. 인스타그램용 카드뉴스 문구를 장별로 작성합니다.") + """

규칙: 카드 한 장에는 한 가지 메시지만. 짧고 명확하게.
출력 JSON:
{"cover": {"title": "표지 제목 18자 이내", "subtitle": "부제 30자 이내"},
 "slides": [{"title": "15자 이내", "body": "90자 이내, 줄바꿈은 \\n"}],   // 3~5장
 "closing": {"title": "마무리 제목 15자 이내", "body": "참여 방법/문의 등 80자 이내"},
 "caption": "게시물 본문 300자 이내",
 "hashtags": ["#태그", "... 5~8개"]}"""
    user = brief(fields, body, source_text) + revision_block(previous, feedback)
    data = llm.chat_json(sys, user, purpose="card_news", request_id=request_id, max_tokens=2000)
    return validate(data, fields)


def _clip(s: Any, n: int) -> str:
    s = sanitize(str(s or ""))
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def validate(data: dict[str, Any], fields: dict[str, Any]) -> dict[str, Any]:
    cover = data.get("cover") or {}
    slides_in = data.get("slides") or []
    slides = [
        {"title": _clip(s.get("title"), 22), "body": _clip(s.get("body"), 130)}
        for s in slides_in if isinstance(s, dict) and (s.get("title") or s.get("body"))
    ][:5]
    if not slides:
        raise llm.LlmError("카드뉴스 문구 생성 결과가 비어 있습니다.")
    closing = data.get("closing") or {}
    tags = [str(t).replace(" ", "") for t in (data.get("hashtags") or []) if str(t).strip()]
    tags = [t if t.startswith("#") else "#" + t for t in tags][:8]
    return {
        "cover": {"title": _clip(cover.get("title") or fields.get("title"), 26),
                  "subtitle": _clip(cover.get("subtitle"), 40)},
        "slides": slides,
        "closing": {"title": _clip(closing.get("title"), 22), "body": _clip(closing.get("body"), 120)},
        "caption": _clip(data.get("caption"), 600),
        "hashtags": tags,
        "meta": {k: fields.get(k, "") for k in ("event_date", "location", "target", "contact", "organizer")},
    }


def to_text(content: dict[str, Any]) -> str:
    out = [f"[1장·표지] {content['cover']['title']}", f"  {content['cover']['subtitle']}"]
    for i, s in enumerate(content["slides"], start=2):
        out.append(f"[{i}장] {s['title']}\n  {s['body'].replace(chr(10), chr(10) + '  ')}")
    if content["closing"]["title"] or content["closing"]["body"]:
        out.append(f"[{len(content['slides']) + 2}장·마무리] {content['closing']['title']}\n  {content['closing']['body']}")
    out.append(f"\n■ 게시 본문\n{content['caption']}")
    if content["hashtags"]:
        out.append(" ".join(content["hashtags"]))
    return "\n".join(out)


# ------------------------------------------------------------------ 렌더링

def _wrap(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        words = para.split(" ")
        cur = ""
        for w in words:
            trial = (cur + " " + w).strip()
            if draw.textlength(trial, font=f) <= max_w:
                cur = trial
                continue
            if cur:
                lines.append(cur)
            cur = ""
            # 한 단어가 너무 길면 글자 단위로 자른다
            for ch in w:
                if draw.textlength(cur + ch, font=f) > max_w and cur:
                    lines.append(cur)
                    cur = ch
                else:
                    cur += ch
        lines.append(cur)
    return [ln for ln in lines]


def _draw_block(draw, xy, text, f, fill, max_w, line_gap=1.35, max_lines=None) -> int:
    x, y = xy
    lines = _wrap(draw, text, f, max_w)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip()[:-1] + "…"
    step = int(f.size * line_gap)
    for ln in lines:
        draw.text((x, y), ln, font=f, fill=fill)
        y += step
    return y


def _footer(draw, page: int, total: int, organizer: str, dark: bool) -> None:
    col = PALETTE["white"] if dark else PALETTE["muted"]
    f = font("regular", 28)
    draw.text((MARGIN, H - 96), organizer or settings.service_name, font=f, fill=col)
    label = f"{page} / {total}"
    draw.text((W - MARGIN - draw.textlength(label, font=f), H - 96), label, font=f, fill=col)


def _cover(content: dict[str, Any], bg: Optional[bytes], total: int) -> Image.Image:
    img = Image.new("RGB", (W, H), PALETTE["primary"])
    if bg:
        try:
            photo = Image.open(io.BytesIO(bg)).convert("RGB")
            photo = ImageOps.fit(photo, (W, H), method=Image.Resampling.LANCZOS)
            photo = photo.filter(ImageFilter.GaussianBlur(1))
            img.paste(photo)
            overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            for y in range(H):  # 아래로 갈수록 진해지는 그라디언트
                a = int(90 + 150 * (y / H))
                od.line([(0, y), (W, y)], fill=(*PALETTE["primary_dark"], a))
            img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        except Exception:  # noqa: BLE001
            pass
    d = ImageDraw.Draw(img)
    meta = content["meta"]
    # 상단 라벨
    tag_f = font("bold", 30)
    tag = meta.get("organizer") or settings.service_name
    tw = d.textlength(tag, font=tag_f)
    d.rounded_rectangle([MARGIN, 120, MARGIN + tw + 48, 120 + 60], radius=30, fill=PALETTE["accent"])
    d.text((MARGIN + 24, 132), tag, font=tag_f, fill=PALETTE["primary_dark"])
    # 제목
    y = _draw_block(d, (MARGIN, 500), content["cover"]["title"], font("bold", 96), PALETTE["white"],
                    W - 2 * MARGIN, line_gap=1.22, max_lines=4)
    d.rectangle([MARGIN, y + 24, MARGIN + 120, y + 32], fill=PALETTE["accent"])
    y = _draw_block(d, (MARGIN, y + 70), content["cover"]["subtitle"], font("regular", 44), PALETTE["white"],
                    W - 2 * MARGIN, max_lines=3)
    # 일시·장소
    info = "  ·  ".join(x for x in (meta.get("event_date"), meta.get("location")) if x)
    if info:
        _draw_block(d, (MARGIN, H - 250), info, font("bold", 34), PALETTE["accent"], W - 2 * MARGIN, max_lines=2)
    _footer(d, 1, total, "", dark=True)
    return img


def _body(slide: dict[str, str], page: int, total: int, organizer: str) -> Image.Image:
    img = Image.new("RGB", (W, H), PALETTE["paper"])
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 16], fill=PALETTE["primary"])
    num = f"{page - 1:02d}"
    d.text((MARGIN, 150), num, font=font("bold", 150), fill=PALETTE["accent"])
    y = _draw_block(d, (MARGIN, 380), slide["title"], font("bold", 72), PALETTE["primary"], W - 2 * MARGIN,
                    line_gap=1.25, max_lines=3)
    d.rectangle([MARGIN, y + 20, W - MARGIN, y + 23], fill=(214, 211, 200))
    _draw_block(d, (MARGIN, y + 70), slide["body"], font("regular", 46), PALETTE["ink"], W - 2 * MARGIN,
                line_gap=1.6, max_lines=9)
    _footer(d, page, total, organizer, dark=False)
    return img


def _closing(content: dict[str, Any], page: int, total: int) -> Image.Image:
    img = Image.new("RGB", (W, H), PALETTE["primary"])
    d = ImageDraw.Draw(img)
    meta = content["meta"]
    title = content["closing"]["title"] or "자세한 안내"
    y = _draw_block(d, (MARGIN, 220), title, font("bold", 80), PALETTE["white"], W - 2 * MARGIN, max_lines=2)
    if content["closing"]["body"]:
        y = _draw_block(d, (MARGIN, y + 40), content["closing"]["body"], font("regular", 44), PALETTE["white"],
                        W - 2 * MARGIN, line_gap=1.55, max_lines=5)
    rows = [(lbl, meta.get(k)) for k, lbl in
            (("event_date", "일시"), ("location", "장소"), ("target", "대상"), ("contact", "문의")) if meta.get(k)]
    if rows:
        top = max(y + 60, 720)
        box_h = 70 + 78 * len(rows)
        d.rounded_rectangle([MARGIN, top, W - MARGIN, top + box_h], radius=28, fill=PALETTE["primary_dark"])
        ry = top + 40
        for lbl, val in rows:
            d.text((MARGIN + 44, ry), lbl, font=font("bold", 36), fill=PALETTE["accent"])
            _draw_block(d, (MARGIN + 180, ry), str(val), font("regular", 36), PALETTE["white"],
                        W - 2 * MARGIN - 220, max_lines=1)
            ry += 78
    _footer(d, page, total, meta.get("organizer", ""), dark=True)
    return img


def render(content: dict[str, Any], background: Optional[bytes] = None) -> list[tuple[str, bytes]]:
    """[(파일명, PNG bytes)]"""
    has_closing = bool(content["closing"]["title"] or content["closing"]["body"] or
                       any(content["meta"].get(k) for k in ("event_date", "location", "contact")))
    total = 1 + len(content["slides"]) + (1 if has_closing else 0)
    images = [_cover(content, background, total)]
    for i, s in enumerate(content["slides"], start=2):
        images.append(_body(s, i, total, content["meta"].get("organizer", "")))
    if has_closing:
        images.append(_closing(content, total, total))
    out = []
    for i, im in enumerate(images, start=1):
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
        out.append((f"card_{i:02d}.png", buf.getvalue()))
    return out
