"""문서·회의록 요약 및 일반 문의."""
from __future__ import annotations

from typing import Any

from .. import llm
from .common import brief, revision_block, sanitize, system


def generate(fields: dict[str, Any], body: str, source_text: str, *, request_id: int,
             previous: str = "", feedback: str = "") -> dict[str, Any]:
    sys = system("당신은 대학 행정 문서를 정리하는 비서입니다. 자료를 요약하고 결정사항과 후속 업무를 정리합니다.") + """

출력 JSON:
{"summary": "핵심 요약 3~6문장",
 "key_points": ["주요 내용"],
 "decisions": ["결정 사항(없으면 빈 배열)"],
 "action_items": [{"owner": "담당(자료에 없으면 '미정')", "task": "할 일", "due": "기한(없으면 빈 문자열)"}]}"""
    user = brief(fields, body, source_text, source_limit=9000) + revision_block(previous, feedback)
    data = llm.chat_json(sys, user, purpose="summary", request_id=request_id, max_tokens=2000)
    items = []
    for a in data.get("action_items") or []:
        if isinstance(a, dict) and a.get("task"):
            items.append({"owner": sanitize(str(a.get("owner") or "미정")), "task": sanitize(str(a["task"])),
                          "due": sanitize(str(a.get("due") or ""))})
    content = {
        "summary": sanitize(str(data.get("summary", ""))),
        "key_points": [sanitize(str(x)) for x in data.get("key_points") or []][:10],
        "decisions": [sanitize(str(x)) for x in data.get("decisions") or []][:10],
        "action_items": items[:15],
    }
    if not content["summary"]:
        raise llm.LlmError("요약 결과가 비어 있습니다.")
    return content


def to_text(c: dict[str, Any]) -> str:
    out = ["■ 요약", c["summary"]]
    if c["key_points"]:
        out += ["", "■ 주요 내용"] + [f"- {x}" for x in c["key_points"]]
    if c["decisions"]:
        out += ["", "■ 결정 사항"] + [f"- {x}" for x in c["decisions"]]
    if c["action_items"]:
        out += ["", "■ 후속 업무"] + [
            f"- [{a['owner']}] {a['task']}" + (f" (기한: {a['due']})" if a["due"] else "") for a in c["action_items"]
        ]
    return "\n".join(out)


def answer(fields: dict[str, Any], body: str, source_text: str, *, request_id: int,
           previous: str = "", feedback: str = "") -> dict[str, Any]:
    sys = system("당신은 대학 교직원의 업무를 돕는 AI 비서입니다. 요청에 간결하고 정확하게 답합니다. "
                 "학교 규정 등 확인이 필요한 사실은 단정하지 말고 확인이 필요하다고 안내합니다.")
    user = brief(fields, body, source_text) + revision_block(previous, feedback)
    text = llm.chat(sys, user, purpose="general", request_id=request_id, max_tokens=1800)
    text = sanitize(text)
    if not text:
        raise llm.LlmError("답변이 비어 있습니다.")
    return {"answer": text}
