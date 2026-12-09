from __future__ import annotations

from typing import Any

from ..classifier import GUARD
from ..security import mask_pii

FIELD_LABELS = [
    ("title", "제목/행사명"), ("purpose", "목적"), ("event_date", "일시"), ("location", "장소"),
    ("target", "대상"), ("organizer", "주최"), ("contact", "문의처"), ("tone", "어조"),
]

STYLE = (
    "대학 학과의 공식 홍보물입니다. 정확하고 친근한 한국어로 쓰고, 자료에 없는 사실(날짜·수치·상금·인원 등)을 "
    "지어내지 마세요. 과장 표현과 이모지 남용을 피하고, 이모지는 채널 특성에 맞게 최소한으로 사용합니다."
)


def brief(fields: dict[str, Any], body: str, source_text: str, *, body_limit: int = 3000,
          source_limit: int = 5000) -> str:
    lines = ["[요청 정보]"]
    for k, label in FIELD_LABELS:
        if fields.get(k):
            lines.append(f"- {label}: {fields[k]}")
    if fields.get("key_points"):
        lines.append("- 핵심 내용:")
        lines += [f"  · {p}" for p in fields["key_points"]]
    lines.append(f"\n[요청 메일 본문]\n{body[:body_limit]}")
    if source_text:
        lines.append(f"\n[첨부 자료 발췌]\n{source_text[:source_limit]}")
    return "\n".join(lines)


def revision_block(previous: str, feedback: str) -> str:
    if not feedback:
        return ""
    return f"\n\n[이전 시안]\n{previous[:4000]}\n\n[요청자의 수정 요청 — 반드시 반영]\n{feedback[:2000]}"


def system(role: str) -> str:
    return f"{role}\n{STYLE}\n{GUARD}"


def sanitize(text: str) -> str:
    """출력 검증: 결과물에 개인정보가 섞여 나가지 않도록 다시 가린다."""
    return mask_pii(text or "").strip()
