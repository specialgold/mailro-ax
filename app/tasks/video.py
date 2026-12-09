"""홍보 영상.

1단계(시안): ax-local로 콘셉트·장면 스크립트·자막·Sora 프롬프트 작성 → 메일로 시안 회신.
2단계(승인 후): ChatGPT(OpenAI Sora) API로 영상 생성 → 자막(SRT)과 함께 회신.
로컬 영상 제작(FFmpeg 합성 등)은 담당자 승인 후 추가 예정이며 현재 비활성.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

from .. import llm
from ..config import settings
from ..db import session_scope
from ..models import LlmUsage
from .common import brief, revision_block, sanitize, system

log = logging.getLogger(__name__)


def generate(fields: dict[str, Any], body: str, source_text: str, *, request_id: int,
             previous: str = "", feedback: str = "") -> dict[str, Any]:
    secs = int(settings.video_seconds)
    sys = system("당신은 대학 홍보 숏폼 영상 기획자입니다.") + f"""

{secs}초 길이의 세로형 숏폼 영상을 기획합니다. 영상은 AI 영상 생성 모델(Sora)로 만듭니다.
Sora 프롬프트 규칙: 영어로 작성, 실존 인물·유명인·특정 브랜드 로고·저작권 캐릭터 금지,
화면 속 글자(텍스트) 렌더링 요구 금지(자막은 별도 파일로 제공), 장면·카메라·조명·분위기를 구체적으로.

출력 JSON:
{{"concept": "영상 콘셉트 한두 문장(한국어)",
  "scenes": [{{"start": 0, "end": 3, "visual": "장면 설명(한국어)", "caption": "자막 20자 이내"}}],
  "sora_prompt": "English prompt, 80~150 words",
  "upload_caption": "업로드용 본문 200자 이내",
  "hashtags": ["#태그 3~6개"]}}
장면들의 시간은 0초부터 {secs}초까지 겹치지 않게 나눕니다."""
    user = brief(fields, body, source_text) + revision_block(previous, feedback)
    data = llm.chat_json(sys, user, purpose="video_plan", request_id=request_id, max_tokens=1800)
    return validate(data, secs)


def validate(data: dict[str, Any], secs: int) -> dict[str, Any]:
    scenes = []
    for s in data.get("scenes") or []:
        if not isinstance(s, dict):
            continue
        try:
            st, en = float(s.get("start", 0)), float(s.get("end", 0))
        except (TypeError, ValueError):
            continue
        st, en = max(0.0, min(st, secs)), max(0.0, min(en, secs))
        if en <= st:
            continue
        scenes.append({"start": st, "end": en, "visual": sanitize(str(s.get("visual", ""))),
                       "caption": sanitize(str(s.get("caption", "")))[:30]})
    prompt = str(data.get("sora_prompt", "")).strip()
    if not prompt or not scenes:
        raise llm.LlmError("영상 기획 결과가 불완전합니다.")
    tags = [str(t).replace(" ", "") for t in data.get("hashtags") or [] if str(t).strip()]
    return {
        "concept": sanitize(str(data.get("concept", ""))),
        "scenes": scenes,
        "sora_prompt": prompt[:2000],
        "upload_caption": sanitize(str(data.get("upload_caption", "")))[:400],
        "hashtags": [t if t.startswith("#") else "#" + t for t in tags][:6],
        "seconds": secs,
        "size": settings.video_size,
    }


def to_text(c: dict[str, Any]) -> str:
    out = [f"■ 콘셉트\n{c['concept']}", "", f"■ 장면 구성 ({c['seconds']}초, {c['size']})"]
    for s in c["scenes"]:
        out.append(f"- {s['start']:.0f}~{s['end']:.0f}초: {s['visual']}  / 자막: “{s['caption']}”")
    out += ["", f"■ 업로드 본문\n{c['upload_caption']}", " ".join(c["hashtags"])]
    return "\n".join(out)


def to_srt(c: dict[str, Any]) -> str:
    def ts(x: float) -> str:
        ms = int(round(x * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    blocks = []
    for i, s in enumerate([s for s in c["scenes"] if s["caption"]], start=1):
        blocks.append(f"{i}\n{ts(s['start'])} --> {ts(s['end'])}\n{s['caption']}\n")
    return "\n".join(blocks)


# ------------------------------------------------------------------ OpenAI Sora

_client = None


def _video_client():
    global _client
    if _client is None:
        from openai import OpenAI

        _client = OpenAI(api_key=settings.video_api_key, base_url=settings.video_base_url or None,
                         timeout=120, max_retries=2)
    return _client


class VideoProvider:
    """테스트에서 교체 가능하도록 분리."""

    def submit(self, prompt: str, seconds: int, size: str, model: str) -> str:
        v = _video_client().videos.create(model=model, prompt=prompt, seconds=str(seconds), size=size)
        return v.id

    def status(self, job_id: str) -> tuple[str, int, str]:
        v = _video_client().videos.retrieve(job_id)
        err = ""
        if getattr(v, "error", None):
            err = getattr(v.error, "message", "") or str(v.error)
        return v.status, int(getattr(v, "progress", 0) or 0), err

    def download(self, job_id: str) -> bytes:
        return _video_client().videos.download_content(job_id, variant="video").read()


_provider: VideoProvider = VideoProvider()


def set_provider(p: VideoProvider) -> None:
    global _provider
    _provider = p


def provider() -> VideoProvider:
    return _provider


def record_usage(request_id: Optional[int], seconds: int, ok: bool, latency_ms: int = 0) -> None:
    with session_scope() as s:
        s.add(LlmUsage(
            request_id=request_id, provider="openai-video", model=settings.video_model, purpose="video_render",
            video_seconds=seconds if ok else 0,
            cost_usd=round(seconds * settings.video_cost_per_sec_usd, 4) if ok else 0.0,
            latency_ms=latency_ms, success=ok,
        ))


def now_ms() -> int:
    return int(time.time() * 1000)
