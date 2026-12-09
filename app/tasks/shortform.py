"""로컬 SNS 숏폼 편집 계획.

ax-local이 첨부 미디어 목록(+음성 받아쓰기)을 보고 장면 구성을 정하면,
코드가 길이·미디어 참조·비율을 검증·보정한 뒤 FFmpeg 렌더러(app.media.render)가 합성한다.
"""
from __future__ import annotations

import io
import os
from typing import Any, Optional

from .. import llm
from ..config import settings
from ..media import frames
from ..media.render import Scene, Sub, chunk_subs
from .common import brief, revision_block, sanitize, system

TITLE_SEC = 2.5
END_SEC = 2.5
TRANSITION = 0.4
MIN_SCENE, MAX_SCENE = 1.5, 8.0


# ------------------------------------------------------------------ 미디어 목록

def inventory_text(inv: list[dict[str, Any]]) -> str:
    if not inv:
        return "(첨부 미디어 없음 — 문구 카드로만 구성)"
    out = []
    for m in inv:
        if m["kind"] == "image":
            out.append(f"{m['no']}. 사진 — {m['filename']} ({m.get('orientation', '')}, {m.get('width')}×{m.get('height')})")
        elif m["kind"] == "video":
            out.append(f"{m['no']}. 영상 — {m['filename']} ({m.get('orientation', '')}, {m['duration']:.1f}초, "
                       f"{'음성 있음' if m.get('has_audio') else '무음'})")
            tr = m.get("transcript") or []
            if tr:
                txt = "\n".join(f"     [{s:.1f}-{e:.1f}] {t}" for s, e, t in tr)
                out.append("   음성 받아쓰기:\n" + txt[:1500])
        elif m["kind"] == "audio":
            out.append(f"{m['no']}. 오디오 — {m['filename']} ({m['duration']:.1f}초) — 배경음악 후보")
    return "\n".join(out)


# ------------------------------------------------------------------ 계획 생성

def plan(fields: dict[str, Any], body: str, source_text: str, inv: list[dict[str, Any]], *, request_id: int,
         previous: str = "", feedback: str = "") -> dict[str, Any]:
    target = settings.video_target_sec
    sys = system("당신은 대학 학과 SNS 숏폼 영상 편집자입니다. 첨부된 사진·영상으로 편집 계획을 세웁니다.") + f"""

규칙:
- 표지(제목 카드)와 마무리(안내 카드)는 자동으로 앞뒤에 붙습니다. scenes에는 본문 장면만 넣으세요.
- 전체 길이는 요청에 길이가 있으면 그것을, 없으면 약 {target}초(최대 {settings.video_max_sec}초)로 맞춥니다.
- 장면 유형: "photo"(사진, media=번호), "clip"(영상 구간, media=번호, start=시작초), "text"(문구 카드).
- 장면 길이 {MIN_SCENE:.0f}~{MAX_SCENE:.0f}초. 첨부 사진·영상은 가능한 한 모두 사용합니다.
- 영상에 음성 받아쓰기가 있으면 의미 있는 발언 구간을 고르고 use_speech_subtitles=true로 하세요(자막이 음성으로 자동 생성).
- caption은 화면 자막으로 24자 이내. 첨부가 없으면 text 장면 3~5개로 핵심을 전달합니다.
- aspects: 요청한 채널에 맞춰 "9:16"(릴스·쇼츠·틱톡), "1:1"(피드), "4:5", "16:9"(유튜브) 중 최대 2개. 언급 없으면 ["9:16"].

출력 JSON:
{{"concept": "편집 콘셉트 한두 문장",
  "title": "표지 제목 16자 이내", "subtitle": "표지 부제 24자 이내",
  "scenes": [{{"type": "photo|clip|text", "media": 1, "start": 0, "duration": 3, "caption": "자막", "headline": "text 장면 큰 문구", "body": "text 장면 설명 40자 이내"}}],
  "ending": {{"title": "마무리 제목 14자 이내", "body": "참여 방법·문의 40자 이내"}},
  "bgm": 오디오번호 또는 null, "keep_audio": true/false, "use_speech_subtitles": true/false,
  "aspects": ["9:16"], "upload_caption": "업로드 본문 200자 이내", "hashtags": ["#태그 3~6개"]}}"""
    user = (brief(fields, body, source_text, source_limit=3000) + "\n\n[첨부 미디어]\n" + inventory_text(inv)
            + revision_block(previous, feedback))
    data = llm.chat_json(sys, user, purpose="video_edit_plan", request_id=request_id, max_tokens=2200)
    return validate(data, inv, fields)


def _f(v: Any, default: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def validate(data: dict[str, Any], inv: list[dict[str, Any]], fields: dict[str, Any]) -> dict[str, Any]:
    items = {m["no"]: m for m in inv}
    scenes: list[dict[str, Any]] = []
    for s in (data.get("scenes") or [])[:12]:
        if not isinstance(s, dict):
            continue
        t = str(s.get("type", "text")).lower()
        try:
            m = items.get(int(s.get("media")))
        except (TypeError, ValueError):
            m = None
        dur = min(max(_f(s.get("duration"), 3.0), MIN_SCENE), MAX_SCENE)
        cap = sanitize(str(s.get("caption") or ""))[:40]
        if t == "clip" and m and m["kind"] == "video":
            start = min(max(_f(s.get("start"), 0.0), 0.0), max(m["duration"] - 1.0, 0.0))
            dur = max(min(dur, m["duration"] - start), 1.0)
            scenes.append({"type": "clip", "media": m["no"], "start": round(start, 2), "duration": round(dur, 2),
                           "caption": cap})
        elif t in ("photo", "image") and m and m["kind"] == "image":
            scenes.append({"type": "photo", "media": m["no"], "duration": round(dur, 2), "caption": cap})
        else:
            head = sanitize(str(s.get("headline") or cap or ""))[:30]
            if not head:
                continue
            scenes.append({"type": "text", "headline": head, "body": sanitize(str(s.get("body") or ""))[:80],
                           "duration": round(min(max(dur, 2.0), 5.0), 2), "caption": ""})

    # 사용하지 않은 사진·영상은 뒤에 붙인다(요청자가 보낸 자료 누락 방지)
    used = {s.get("media") for s in scenes}
    for m in inv:
        if m["no"] in used:
            continue
        if m["kind"] == "image":
            scenes.append({"type": "photo", "media": m["no"], "duration": 3.0, "caption": ""})
        elif m["kind"] == "video":
            scenes.append({"type": "clip", "media": m["no"], "start": 0.0,
                           "duration": round(min(6.0, max(m["duration"], 1.0)), 2), "caption": ""})
    if not scenes:
        pts = fields.get("key_points") or [fields.get("purpose") or fields.get("title") or "학과 소식"]
        scenes = [{"type": "text", "headline": sanitize(str(p))[:30], "body": "", "duration": 3.0, "caption": ""}
                  for p in pts[:4]]

    # 전체 길이 제한
    fixed = TITLE_SEC + END_SEC - TRANSITION * (len(scenes) + 1)
    body_total = sum(s["duration"] for s in scenes)
    room = settings.video_max_sec - fixed
    if body_total > room > 0:
        ratio = room / body_total
        for s in scenes:
            s["duration"] = round(max(s["duration"] * ratio, MIN_SCENE), 2)
        while scenes and sum(s["duration"] for s in scenes) > room and len(scenes) > 1:
            scenes.pop()

    aspects = [a for a in (data.get("aspects") or []) if a in frames.ASPECTS][:2] or ["9:16"]
    audio_nos = [m["no"] for m in inv if m["kind"] == "audio"]
    try:
        bgm = int(data.get("bgm")) if data.get("bgm") is not None else None
    except (TypeError, ValueError):
        bgm = None
    if bgm not in audio_nos:
        bgm = audio_nos[0] if len(audio_nos) == 1 else None
    has_speech = any(m.get("transcript") for m in inv if m["kind"] == "video")
    has_clip_audio = any(items[s["media"]].get("has_audio") for s in scenes if s["type"] == "clip")
    ending = data.get("ending") or {}
    tags = [str(t).replace(" ", "") for t in data.get("hashtags") or [] if str(t).strip()]
    return {
        "mode": "local",
        "concept": sanitize(str(data.get("concept") or "")),
        "title": sanitize(str(data.get("title") or fields.get("title") or "학과 소식"))[:30],
        "subtitle": sanitize(str(data.get("subtitle") or ""))[:40],
        "scenes": scenes,
        "ending": {"title": sanitize(str(ending.get("title") or "자세한 안내"))[:24],
                   "body": sanitize(str(ending.get("body") or ""))[:80]},
        "bgm": bgm,
        "keep_audio": bool(data.get("keep_audio", has_clip_audio)) and has_clip_audio,
        "use_speech_subtitles": bool(data.get("use_speech_subtitles", has_speech)) and has_speech,
        "aspects": aspects,
        "upload_caption": sanitize(str(data.get("upload_caption") or ""))[:400],
        "hashtags": [t if t.startswith("#") else "#" + t for t in tags][:6],
        "meta": {k: fields.get(k, "") for k in ("event_date", "location", "target", "contact", "organizer")},
    }


def estimated_duration(c: dict[str, Any]) -> float:
    n = len(c["scenes"]) + 2
    return round(TITLE_SEC + END_SEC + sum(s["duration"] for s in c["scenes"]) - TRANSITION * (n - 1), 1)


def to_text(c: dict[str, Any], inv_names: Optional[dict[int, str]] = None) -> str:
    names = inv_names or {}
    out = [f"■ 콘셉트\n{c['concept']}" if c.get("concept") else "",
           f"■ 구성 (약 {estimated_duration(c)}초 · {', '.join(frames.ASPECT_LABELS.get(a, a) for a in c['aspects'])})",
           f"[표지] {c['title']}" + (f" — {c['subtitle']}" if c.get("subtitle") else "")]
    for i, s in enumerate(c["scenes"], 1):
        if s["type"] == "photo":
            what = f"사진 {names.get(s['media'], '#' + str(s['media']))}"
        elif s["type"] == "clip":
            what = f"영상 {names.get(s['media'], '#' + str(s['media']))} {s['start']:.1f}초부터"
        else:
            what = f"문구 카드 “{s['headline']}”"
        cap = f" / 자막: “{s['caption']}”" if s.get("caption") else ""
        out.append(f"{i}. {s['duration']:.1f}초 · {what}{cap}")
    out.append(f"[마무리] {c['ending']['title']}" + (f" — {c['ending']['body']}" if c['ending'].get('body') else ""))
    extras = []
    if c.get("use_speech_subtitles"):
        extras.append("음성 자동 자막")
    if c.get("bgm"):
        extras.append(f"배경음악 {names.get(c['bgm'], '#' + str(c['bgm']))}")
    if c.get("keep_audio"):
        extras.append("영상 원음 유지")
    if extras:
        out.append("· " + " · ".join(extras))
    if c.get("upload_caption"):
        out += ["", f"■ 업로드 본문\n{c['upload_caption']}", " ".join(c.get("hashtags") or [])]
    return "\n".join(x for x in out if x is not None).strip()


# ------------------------------------------------------------------ 장면 생성

def build_scenes(c: dict[str, Any], inv: dict[int, dict[str, Any]], w: int, h: int, workdir: str,
                 tag_suffix: str = "") -> tuple[list[Scene], list[list[tuple[float, float, str]]], bytes]:
    """렌더러 입력 장면, 장면별 상대 자막 목록, 표지 PNG(썸네일)를 만든다."""
    meta = c.get("meta") or {}
    tag = meta.get("organizer") or settings.service_name
    first_photo = next((inv[s["media"]]["path"] for s in c["scenes"] if s["type"] == "photo"), None)
    photo_bytes = open(first_photo, "rb").read() if first_photo else None
    info = "  ·  ".join(x for x in (meta.get("event_date"), meta.get("location")) if x)

    def save(img, name: str) -> str:
        p = os.path.join(workdir, f"{name}{tag_suffix}.png")
        img.save(p)
        return p

    title_img = frames.title_card(w, h, c["title"], c.get("subtitle", ""), tag=tag, info=info, photo=photo_bytes)
    buf = io.BytesIO()
    title_img.convert("RGB").save(buf, "JPEG", quality=90)
    scenes = [Scene(kind="still", duration=TITLE_SEC, path=save(title_img, "title"))]
    caps: list[list[tuple[float, float, str]]] = [[]]
    pan = 1
    text_idx = 0
    for i, s in enumerate(c["scenes"]):
        d = s["duration"]
        if s["type"] == "photo":
            m = inv[s["media"]]
            plate = frames.photo_plate(open(m["path"], "rb").read(), w, h)
            scenes.append(Scene(kind="photo", duration=d, path=save(plate, f"photo{i}"), caption=s.get("caption", ""),
                                tag=tag, pan=pan))
            pan = -pan
            caps.append([(0.2, d - TRANSITION - 0.05, s["caption"])] if s.get("caption") else [])
        elif s["type"] == "clip":
            m = inv[s["media"]]
            subs: list[Sub] = []
            if c.get("use_speech_subtitles") and m.get("transcript"):
                a, b = s["start"], s["start"] + d
                for (ss, ee, tt) in m["transcript"]:
                    if ee <= a or ss >= b:
                        continue
                    subs += chunk_subs(tt, max(ss, a) - a, min(ee, b) - a, max_chars=16 if h > w else 20)
            ratio_clip = (m.get("width") or w) / max(m.get("height") or h, 1)
            fit = "cover" if abs(ratio_clip - w / h) / (w / h) < 0.2 else "blur"
            sc = Scene(kind="clip", duration=d, path=m["path"], clip_start=s["start"],
                       keep_audio=bool(c.get("keep_audio")), caption="" if subs else s.get("caption", ""),
                       subs=subs, tag=tag, clip_has_audio=bool(m.get("has_audio")),
                       clip_duration=m.get("duration", 0), clip_fit=fit)
            scenes.append(sc)
            caps.append([(x.start, x.end, x.text) for x in subs] if subs
                        else ([(0.2, d - TRANSITION - 0.05, s["caption"])] if s.get("caption") else []))
        else:
            text_idx += 1
            img = frames.text_card(w, h, s["headline"], s.get("body", ""), index=text_idx)
            scenes.append(Scene(kind="still", duration=d, path=save(img, f"text{i}")))
            caps.append([])
    rows = [(lbl, meta.get(k)) for k, lbl in
            (("event_date", "일시"), ("location", "장소"), ("target", "대상"), ("contact", "문의")) if meta.get(k)]
    end_img = frames.end_card(w, h, c["ending"]["title"], c["ending"].get("body", ""), rows, tag=tag)
    scenes.append(Scene(kind="still", duration=END_SEC, path=save(end_img, "end")))
    caps.append([])
    return scenes, caps, buf.getvalue()
