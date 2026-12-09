"""영상 합성용 정지 이미지(카드·자막 오버레이)를 Pillow로 만든다.

자막을 FFmpeg drawtext/libass 대신 PNG 오버레이로 넣어 한글 폰트 문제를 피한다.
"""
from __future__ import annotations

import io
import math
from typing import Optional

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from ..config import settings
from ..tasks.cardnews import PALETTE, _wrap, font

ASPECTS: dict[str, tuple[int, int]] = {
    "9:16": (9, 16),
    "4:5": (4, 5),
    "1:1": (1, 1),
    "16:9": (16, 9),
}
ASPECT_LABELS = {"9:16": "세로(릴스·쇼츠·틱톡)", "4:5": "피드 세로(4:5)", "1:1": "정사각(피드)", "16:9": "가로(유튜브)"}


def canvas_size(aspect: str, short_side: int | None = None) -> tuple[int, int]:
    a, b = ASPECTS.get(aspect, (9, 16))
    s = short_side or settings.video_resolution
    if a <= b:
        w, h = s, round(s * b / a)
    else:
        w, h = round(s * a / b), s
    return w - w % 2, h - h % 2


def _u(w: int, h: int) -> float:
    """기준(짧은 변 1080) 대비 배율."""
    return min(w, h) / 1080


def _caption_center_y(w: int, h: int) -> int:
    # 세로 영상은 하단 UI(좋아요·설명)가 덮으므로 더 위에 배치
    return int(h * (0.70 if h / w > 1.5 else 0.84))


def _lines(draw, text: str, f, max_w: int, max_lines: int) -> list[str]:
    lines = [ln for ln in _wrap(draw, text.strip(), f, max_w) if ln.strip()]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip()[:-1] + "…"
    return lines


def caption_overlay(w: int, h: int, text: str, *, tag: str = "") -> Image.Image:
    """투명 배경 위 자막 박스(+좌상단 소속 태그)."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    u = _u(w, h)
    if tag:
        tf = font("bold", int(30 * u))
        tw = d.textlength(tag, font=tf)
        x0, y0 = int(56 * u), int(h * (0.075 if h / w > 1.5 else 0.06))
        d.rounded_rectangle([x0, y0, x0 + tw + 40 * u, y0 + 56 * u], radius=int(28 * u), fill=(*PALETTE["accent"], 235))
        d.text((x0 + 20 * u, y0 + 10 * u), tag, font=tf, fill=PALETTE["primary_dark"])
    text = (text or "").strip()
    if text:
        f = font("bold", int(58 * u))
        max_w = int(w * 0.84)
        lines = _lines(d, text, f, max_w, 2)
        lh = int(f.size * 1.32)
        box_w = int(max(d.textlength(ln, font=f) for ln in lines)) + int(64 * u)
        box_h = lh * len(lines) + int(40 * u)
        cy = _caption_center_y(w, h)
        x0, y0 = (w - box_w) // 2, cy - box_h // 2
        d.rounded_rectangle([x0, y0, x0 + box_w, y0 + box_h], radius=int(22 * u), fill=(9, 20, 28, 200))
        y = y0 + int(20 * u)
        for ln in lines:
            lw = d.textlength(ln, font=f)
            d.text(((w - lw) / 2, y), ln, font=f, fill=(255, 255, 255, 255))
            y += lh
    return img


def _fit_bg(photo: Image.Image, w: int, h: int, *, darken: int = 110, blur: int = 0) -> Image.Image:
    bg = ImageOps.fit(photo.convert("RGB"), (w, h), method=Image.Resampling.LANCZOS)
    if blur:
        bg = bg.filter(ImageFilter.GaussianBlur(blur))
    if darken:
        shade = Image.new("RGB", (w, h), PALETTE["primary_dark"])
        bg = Image.blend(bg, shade, darken / 255)
    return bg


def title_card(w: int, h: int, title: str, subtitle: str = "", *, tag: str = "", info: str = "",
               photo: Optional[bytes] = None) -> Image.Image:
    u = _u(w, h)
    if photo:
        try:
            img = _fit_bg(ImageOps.exif_transpose(Image.open(io.BytesIO(photo))), w, h, darken=150, blur=2)
        except Exception:  # noqa: BLE001
            img = Image.new("RGB", (w, h), PALETTE["primary"])
    else:
        img = Image.new("RGB", (w, h), PALETTE["primary"])
        d0 = ImageDraw.Draw(img)
        # 배경 장식: 큰 원 두 개
        r = int(min(w, h) * 0.55)
        d0.ellipse([w - r * 0.9, -r * 0.4, w + r * 1.1, r * 1.6], fill=PALETTE["primary_dark"])
        d0.ellipse([-r * 0.6, h - r * 0.9, r * 0.8, h + r * 0.5], fill=(18, 88, 106))
    d = ImageDraw.Draw(img)
    mx = int(80 * u)
    vertical = h / w > 1.5
    if tag:
        tf = font("bold", int(34 * u))
        tw = d.textlength(tag, font=tf)
        ty = int(h * (0.14 if vertical else 0.12))
        d.rounded_rectangle([mx, ty, mx + tw + 48 * u, ty + 64 * u], radius=int(32 * u), fill=PALETTE["accent"])
        d.text((mx + 24 * u, ty + 12 * u), tag, font=tf, fill=PALETTE["primary_dark"])
    tf = font("bold", int((104 if vertical else 92) * u))
    lines = _lines(d, title or "", tf, w - 2 * mx, 3)
    lh = int(tf.size * 1.2)
    y = int(h * (0.36 if vertical else 0.34))
    for ln in lines:
        d.text((mx, y), ln, font=tf, fill=PALETTE["white"])
        y += lh
    d.rectangle([mx, y + 24 * u, mx + 130 * u, y + 34 * u], fill=PALETTE["accent"])
    y += int(70 * u)
    if subtitle:
        sf = font("regular", int(50 * u))
        for ln in _lines(d, subtitle, sf, w - 2 * mx, 2):
            d.text((mx, y), ln, font=sf, fill=PALETTE["white"])
            y += int(sf.size * 1.4)
    if info:
        inf = font("bold", int(40 * u))
        iy = int(h * (0.80 if vertical else 0.82))
        for ln in _lines(d, info, inf, w - 2 * mx, 2):
            d.text((mx, iy), ln, font=inf, fill=PALETTE["accent"])
            iy += int(inf.size * 1.35)
    return img


def text_card(w: int, h: int, headline: str, body: str = "", *, index: int = 1) -> Image.Image:
    u = _u(w, h)
    img = Image.new("RGB", (w, h), PALETTE["paper"])
    d = ImageDraw.Draw(img)
    mx = int(88 * u)
    vertical = h / w > 1.5
    d.rectangle([0, 0, w, int(18 * u)], fill=PALETTE["primary"])
    d.text((mx, int(h * (0.22 if vertical else 0.14))), f"{index:02d}", font=font("bold", int(150 * u)),
           fill=PALETTE["accent"])
    hf = font("bold", int(84 * u))
    y = int(h * (0.36 if vertical else 0.40))
    for ln in _lines(d, headline or "", hf, w - 2 * mx, 3):
        d.text((mx, y), ln, font=hf, fill=PALETTE["primary"])
        y += int(hf.size * 1.25)
    if body:
        d.rectangle([mx, y + 20 * u, w - mx, y + 24 * u], fill=(214, 211, 200))
        y += int(64 * u)
        bf = font("regular", int(52 * u))
        for ln in _lines(d, body, bf, w - 2 * mx, 4 if vertical else 2):
            d.text((mx, y), ln, font=bf, fill=PALETTE["ink"])
            y += int(bf.size * 1.55)
    return img


def end_card(w: int, h: int, title: str, body: str = "", rows: list[tuple[str, str]] | None = None,
             *, tag: str = "") -> Image.Image:
    u = _u(w, h)
    img = Image.new("RGB", (w, h), PALETTE["primary"])
    d = ImageDraw.Draw(img)
    mx = int(80 * u)
    vertical = h / w > 1.5
    y = int(h * (0.20 if vertical else 0.14))
    tf = font("bold", int(88 * u))
    for ln in _lines(d, title or "자세한 안내", tf, w - 2 * mx, 2):
        d.text((mx, y), ln, font=tf, fill=PALETTE["white"])
        y += int(tf.size * 1.22)
    if body:
        y += int(24 * u)
        bf = font("regular", int(48 * u))
        for ln in _lines(d, body, bf, w - 2 * mx, 3):
            d.text((mx, y), ln, font=bf, fill=PALETTE["white"])
            y += int(bf.size * 1.5)
    rows = [r for r in (rows or []) if r[1]]
    if rows:
        top = max(y + int(60 * u), int(h * (0.50 if vertical else 0.52)))
        rh = int(82 * u)
        d.rounded_rectangle([mx, top, w - mx, top + int(60 * u) + rh * len(rows)], radius=int(28 * u),
                            fill=PALETTE["primary_dark"])
        ry = top + int(36 * u)
        lf, vf = font("bold", int(38 * u)), font("regular", int(38 * u))
        for lbl, val in rows:
            d.text((mx + 44 * u, ry), lbl, font=lf, fill=PALETTE["accent"])
            v = _lines(d, str(val), vf, w - 2 * mx - int(240 * u), 1)
            d.text((mx + 200 * u, ry), v[0] if v else "", font=vf, fill=PALETTE["white"])
            ry += rh
    if tag:
        f = font("bold", int(34 * u))
        tw = d.textlength(tag, font=f)
        d.text(((w - tw) / 2, h - int(140 * u)), tag, font=f, fill=PALETTE["accent"])
    return img


def photo_plate(photo: bytes, w: int, h: int, overscan: float = 1.1) -> Image.Image:
    """사진 장면용 판. 패닝을 위해 화면보다 overscan배 크게 만든다.
    화면 비율과 많이 다르면 흐린 배경 위에 원본 비율 그대로 얹는다."""
    W, H = int(w * overscan) // 2 * 2, int(h * overscan) // 2 * 2
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(photo))).convert("RGB")
    if abs(math.log((im.width / im.height) / (w / h))) < 0.28:
        return ImageOps.fit(im, (W, H), method=Image.Resampling.LANCZOS)
    bg = _fit_bg(im, W, H, darken=90, blur=int(min(W, H) * 0.04))
    fg = ImageOps.contain(im, (int(W * 0.92), int(H * 0.92)), method=Image.Resampling.LANCZOS)
    bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    return bg
