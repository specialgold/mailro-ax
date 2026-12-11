"""텍스트 AI 호출 래퍼 (AX 플레이그라운드 ax-local, OpenAI 호환 API).

모든 호출의 토큰·지연시간을 llm_usage 테이블에 기록한다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from .config import settings
from .db import session_scope
from .models import LlmUsage

log = logging.getLogger(__name__)


class LlmError(RuntimeError):
    pass


@dataclass
class LlmResult:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


# 테스트/데모용으로 교체 가능한 백엔드: (messages, max_tokens, temperature, json_mode) -> LlmResult
Backend = Callable[[list[dict[str, str]], int, float, bool], LlmResult]
_backend: Optional[Backend] = None
_client = None


def set_backend(fn: Optional[Backend]) -> None:
    global _backend
    _backend = fn


def _env_backend() -> Optional[Backend]:
    """LLM_BACKEND=모듈:함수 로 시연·검증용 백엔드를 지정할 수 있다(운영에서는 비워 둔다)."""
    spec = os.getenv("LLM_BACKEND", "").strip()
    if not spec or ":" not in spec:
        return None
    import importlib

    mod, _, attr = spec.partition(":")
    return getattr(importlib.import_module(mod), attr)


def _get_client():
    global _client
    if not settings.llm_configured:
        raise LlmError("AI 설정(OPENAI_API_KEY)이 없습니다.")
    if _client is None:
        from openai import OpenAI

        _client = OpenAI(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url or None,
            timeout=settings.llm_timeout_sec,
            max_retries=2,
        )
    return _client


def _openai_backend(messages: list[dict[str, str]], max_tokens: int, temperature: float, json_mode: bool) -> LlmResult:
    _get_client()
    kwargs: dict[str, Any] = dict(model=settings.llm_model, messages=messages, max_tokens=max_tokens,
                                  temperature=temperature)
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    if settings.llm_disable_thinking:
        kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
    resp = None
    for _ in range(3):  # 서버가 지원하지 않는 옵션은 빼고 다시 시도
        try:
            resp = _client.chat.completions.create(**kwargs)
            break
        except Exception as e:
            msg = str(e)
            if "extra_body" in kwargs and ("chat_template_kwargs" in msg or "enable_thinking" in msg):
                kwargs.pop("extra_body")
            elif "response_format" in kwargs and "response_format" in msg:
                kwargs.pop("response_format")
            else:
                raise
    if resp is None:
        raise LlmError("AI 호출 실패")
    choice = resp.choices[0]
    text = choice.message.content or ""
    u = getattr(resp, "usage", None)
    if not text.strip() and choice.finish_reason == "length":
        raise LlmError(f"AI 응답이 출력 한도({max_tokens}토큰)에서 잘려 내용이 비었습니다.")
    return LlmResult(text=text, prompt_tokens=getattr(u, "prompt_tokens", 0) or 0,
                     completion_tokens=getattr(u, "completion_tokens", 0) or 0)


_THINK = re.compile(r"<think>.*?</think>", re.S)


def clean(text: str) -> str:
    text = _THINK.sub("", text)
    if "</think>" in text:  # 여는 태그 없이 추론이 섞여 나온 경우
        text = text.rsplit("</think>", 1)[1]
    elif text.lstrip().startswith("<think>"):  # 추론 도중 잘린 경우
        text = ""
    return text.strip()


def chat(system: str, user: str, *, purpose: str, request_id: Optional[int] = None,
         max_tokens: int = 1500, temperature: float = 0.4, json_mode: bool = False) -> str:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    global _backend
    if _backend is None:
        _backend = _env_backend()
    backend = _backend or _openai_backend
    t0 = time.monotonic()
    ok = True
    res = LlmResult(text="")
    try:
        res = backend(messages, max_tokens, temperature, json_mode)
        return clean(res.text)
    except Exception as e:
        ok = False
        raise LlmError(f"AI 호출 실패: {type(e).__name__}: {str(e)[:200]}") from e
    finally:
        try:
            with session_scope() as s:
                s.add(LlmUsage(
                    request_id=request_id, provider="ax-local", model=settings.llm_model, purpose=purpose,
                    prompt_tokens=res.prompt_tokens, completion_tokens=res.completion_tokens,
                    total_tokens=res.prompt_tokens + res.completion_tokens,
                    latency_ms=int((time.monotonic() - t0) * 1000), success=ok,
                ))
        except Exception:  # noqa: BLE001
            log.exception("usage 기록 실패")


def parse_json(text: str) -> dict[str, Any]:
    t = clean(text)
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t.strip())
    try:
        v = json.loads(t)
        if isinstance(v, dict):
            return v
    except json.JSONDecodeError:
        pass
    start = t.find("{")
    end = t.rfind("}")
    if start >= 0 and end > start:
        v = json.loads(t[start:end + 1])
        if isinstance(v, dict):
            return v
    raise LlmError("AI 응답을 JSON으로 해석하지 못했습니다.")


def chat_json(system: str, user: str, *, purpose: str, request_id: Optional[int] = None,
              max_tokens: int = 2000, temperature: float = 0.3) -> dict[str, Any]:
    last: Exception | None = None
    for attempt in range(2):
        txt = chat(system + "\n\n반드시 JSON 객체 하나만 출력하세요. 설명이나 코드블록 없이.",
                   user, purpose=purpose, request_id=request_id, max_tokens=max_tokens * (1 + attempt),
                   temperature=temperature if attempt == 0 else 0.1, json_mode=True)
        try:
            return parse_json(txt)
        except (LlmError, json.JSONDecodeError) as e:
            last = e
    raise LlmError(f"JSON 응답 실패: {last}")


PROBE_SYSTEM = ("당신은 대학 홍보팀 보조입니다. 요청을 분류해 JSON으로만 답하세요: "
                '{"task": "sns|card|video|summary|qa", "title": "...", "reason": "한 문장"}')
PROBE_USER = "다음 주 해커톤 참가자 모집 인스타그램 게시글을 써 주세요. 12월 20일 공학관 101호."


def probe(variant: str = "plain", max_tokens: int = 800) -> dict[str, Any]:
    """실제 모델의 원문 응답을 그대로 돌려준다(관리자 점검용). variant: plain|nothink|notag|effort|models|text"""
    t0 = time.monotonic()
    try:
        _get_client()
        if variant == "models":
            return {"models": [m.id for m in _client.models.list().data]}
        if variant.startswith("classify:"):  # 실제 분류 경로(양식 예시)로 호출
            from . import classifier, manual

            f = next(x for x in manual.FORMS if x["key"] == variant.split(":", 1)[1])
            r = classifier.classify(f["ex_subject"], f["ex_body"], "", request_id=None)
            return {"variant": variant, "ms": int((time.monotonic() - t0) * 1000), "result": r}
        messages = [{"role": "system", "content": PROBE_SYSTEM}, {"role": "user", "content": PROBE_USER}]
        kw: dict[str, Any] = dict(model=settings.llm_model, messages=messages, max_tokens=max_tokens, temperature=0.3)
        if variant != "text":
            kw["response_format"] = {"type": "json_object"}
        if variant == "nothink":
            kw["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
        elif variant == "notag":
            messages[1]["content"] += " /no_think"
        elif variant == "effort":
            kw["reasoning_effort"] = "low"
        resp = _client.chat.completions.create(**kw)
        ch = resp.choices[0]
        msg = ch.message
        content = msg.content or ""
        extra = getattr(msg, "model_extra", None) or {}
        reasoning = extra.get("reasoning_content") or extra.get("reasoning") or ""
        u = resp.usage
        return {
            "variant": variant, "model": getattr(resp, "model", ""), "finish_reason": ch.finish_reason,
            "ms": int((time.monotonic() - t0) * 1000),
            "usage": {"prompt": getattr(u, "prompt_tokens", 0), "completion": getattr(u, "completion_tokens", 0),
                      "details": str(getattr(u, "completion_tokens_details", ""))[:200]},
            "content_len": len(content), "content_head": content[:900], "content_tail": content[-500:],
            "has_think_open": "<think>" in content, "has_think_close": "</think>" in content,
            "reasoning_len": len(str(reasoning)), "reasoning_head": str(reasoning)[:300],
            "message_extra_keys": list(extra.keys()),
        }
    except Exception as e:  # noqa: BLE001
        return {"variant": variant, "error": f"{type(e).__name__}: {str(e)[:500]}", "ms": int((time.monotonic() - t0) * 1000)}
