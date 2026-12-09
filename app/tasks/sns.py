"""SNS 게시 문구 + 해시태그 + 채널별 변환."""
from __future__ import annotations

from typing import Any

from .. import llm
from .common import brief, revision_block, sanitize, system

CHANNEL_SPECS = {
    "instagram": ("인스타그램", 1200, "첫 줄에 시선을 끄는 문장, 줄바꿈으로 가독성, 해시태그 5~10개"),
    "facebook": ("페이스북", 1500, "행사 정보(일시·장소·대상·문의)를 항목으로 정리, 해시태그 3~5개"),
    "x": ("X(트위터)", 140, "140자 이내 핵심만, 해시태그 1~3개 포함"),
    "kakao": ("카카오톡 채널", 400, "짧은 공지형 문장, 해시태그 없음"),
    "blog": ("블로그/홈페이지", 2500, "제목 + 소제목이 있는 기사형 글, 해시태그 없음"),
    "homepage": ("학과 홈페이지 공지", 2000, "공지 제목 + 본문, 공식 어조, 해시태그 없음"),
}
DEFAULT_CHANNELS = ["instagram", "facebook", "x"]


def channels_for(fields: dict[str, Any]) -> list[str]:
    ch = [c for c in fields.get("channels") or [] if c in CHANNEL_SPECS]
    return ch or DEFAULT_CHANNELS


def generate(fields: dict[str, Any], body: str, source_text: str, *, request_id: int,
             previous: str = "", feedback: str = "") -> dict[str, Any]:
    chans = channels_for(fields)
    spec_lines = "\n".join(
        f'- "{c}": {CHANNEL_SPECS[c][0]}, 최대 {CHANNEL_SPECS[c][1]}자, {CHANNEL_SPECS[c][2]}' for c in chans
    )
    sys = system("당신은 대학 학과 SNS 홍보 담당자입니다. 채널별 게시 문구를 작성합니다.") + f"""

채널별 규칙:
{spec_lines}

출력 JSON:
{{"posts": [{{"channel": "채널키", "title": "제목(블로그/홈페이지만, 그 외 빈 문자열)", "text": "본문(해시태그 제외)", "hashtags": ["#태그"]}}],
  "thumbnail_text": "썸네일/대표이미지에 넣을 12자 이내 문구",
  "check_points": ["게시 전 담당자가 확인할 사항(사실관계 등) 1~3개"]}}"""
    user = brief(fields, body, source_text) + revision_block(previous, feedback)
    data = llm.chat_json(sys, user, purpose="sns_post", request_id=request_id, max_tokens=2500)
    return validate(data, chans)


def validate(data: dict[str, Any], chans: list[str]) -> dict[str, Any]:
    posts_in = data.get("posts") or []
    posts = []
    for p in posts_in if isinstance(posts_in, list) else []:
        if not isinstance(p, dict):
            continue
        c = str(p.get("channel", "")).lower()
        if c not in CHANNEL_SPECS:
            continue
        limit = CHANNEL_SPECS[c][1]
        tags = [t if str(t).startswith("#") else f"#{t}" for t in (p.get("hashtags") or []) if str(t).strip()]
        tags = [str(t).replace(" ", "") for t in tags][:10]
        text = sanitize(str(p.get("text", "")))
        if c == "x":
            room = limit - (len(" ".join(tags)) + 1 if tags else 0)
            if len(text) > room:
                text = text[: max(room - 1, 20)].rstrip() + "…"
        elif len(text) > limit:
            text = text[: limit - 1].rstrip() + "…"
        posts.append({"channel": c, "label": CHANNEL_SPECS[c][0], "title": sanitize(str(p.get("title", ""))),
                      "text": text, "hashtags": tags})
    if not posts:
        raise llm.LlmError("SNS 문구 생성 결과가 비어 있습니다.")
    order = {c: i for i, c in enumerate(chans)}
    posts.sort(key=lambda p: order.get(p["channel"], 99))
    return {
        "posts": posts,
        "thumbnail_text": sanitize(str(data.get("thumbnail_text", "")))[:30],
        "check_points": [sanitize(str(x)) for x in (data.get("check_points") or [])][:3],
    }


def to_text(content: dict[str, Any]) -> str:
    out = []
    for p in content["posts"]:
        out.append(f"■ {p['label']}")
        if p.get("title"):
            out.append(f"[제목] {p['title']}")
        out.append(p["text"])
        if p["hashtags"]:
            out.append(" ".join(p["hashtags"]))
        out.append("")
    if content.get("thumbnail_text"):
        out.append(f"■ 썸네일 문구: {content['thumbnail_text']}")
    return "\n".join(out).strip()
