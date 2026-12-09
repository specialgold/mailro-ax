"""관리자 대시보드 통계."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Event, LlmUsage, Output, Request, RequestStatus as RS, TaskType, VideoJob
from ..timeutil import local_day_start_utc, to_local

GROUPS = {
    "완료": {RS.COMPLETED},
    "진행": {RS.RECEIVED, RS.PROCESSING, RS.NEEDS_INFO, RS.AWAITING_APPROVAL, RS.VIDEO_PROCESSING},
    "차단": {RS.BLOCKED},
    "오류": {RS.FAILED},
}


def _group(status: str) -> str:
    for g, ss in GROUPS.items():
        if status in ss:
            return g
    return "진행"


def dashboard(s: Session, days: int = 14) -> dict[str, Any]:
    since = local_day_start_utc(days - 1)
    today = local_day_start_utc(0)

    total = s.scalar(select(func.count(Request.id))) or 0
    rows = s.execute(select(Request.created_at, Request.status, Request.task_type, Request.sender_email,
                            Request.processing_ms, Request.first_reply_at, Request.version)
                     .where(Request.created_at >= since)).all()
    by_status_all = dict(s.execute(select(Request.status, func.count(Request.id)).group_by(Request.status)).all())

    # 일별 추이
    day_keys = [(to_local(since + timedelta(days=i)) or since).strftime("%m/%d") for i in range(days)]
    daily: dict[str, Counter] = {k: Counter() for k in day_keys}
    by_type: Counter = Counter()
    senders: Counter = Counter()
    proc_ms: list[int] = []
    first_reply_s: list[float] = []
    versions: list[int] = []
    today_count = 0
    for created, status, ttype, sender, pms, fr, ver in rows:
        k = (to_local(created) or created).strftime("%m/%d")
        if k in daily:
            daily[k][_group(status)] += 1
        by_type[ttype] += 1
        senders[sender] += 1
        if created >= today:
            today_count += 1
        if status == RS.COMPLETED and pms:
            proc_ms.append(pms)
        if fr:
            first_reply_s.append((fr - created).total_seconds())
        if ttype in (TaskType.SNS_POST, TaskType.CARD_NEWS, TaskType.VIDEO) and ver:
            versions.append(ver)
    max_day = max([sum(c.values()) for c in daily.values()] + [1])

    # 승인율 (홍보 유형 중 승인된 요청 비율)
    promo_with_output = s.scalar(select(func.count(func.distinct(Output.request_id))).where(
        Output.task_type.in_([TaskType.SNS_POST, TaskType.CARD_NEWS, TaskType.VIDEO]))) or 0
    approved = s.scalar(select(func.count(func.distinct(Output.request_id))).where(Output.approved.is_(True))) or 0

    # 토큰/비용
    usage = s.execute(select(
        func.coalesce(func.sum(LlmUsage.prompt_tokens), 0), func.coalesce(func.sum(LlmUsage.completion_tokens), 0),
        func.count(LlmUsage.id), func.coalesce(func.sum(LlmUsage.cost_usd), 0.0),
        func.coalesce(func.sum(LlmUsage.video_seconds), 0), func.coalesce(func.avg(LlmUsage.latency_ms), 0),
    ).where(LlmUsage.created_at >= since)).one()
    tokens_today = s.scalar(select(func.coalesce(func.sum(LlmUsage.total_tokens), 0))
                            .where(LlmUsage.created_at >= today)) or 0
    by_purpose = s.execute(select(LlmUsage.purpose, func.count(LlmUsage.id), func.sum(LlmUsage.total_tokens),
                                  func.avg(LlmUsage.latency_ms), func.sum(LlmUsage.cost_usd))
                           .where(LlmUsage.created_at >= since).group_by(LlmUsage.purpose)
                           .order_by(func.sum(LlmUsage.total_tokens).desc())).all()
    llm_fail = s.scalar(select(func.count(LlmUsage.id)).where(LlmUsage.created_at >= since,
                                                               LlmUsage.success.is_(False))) or 0
    completed_14 = sum(1 for r in rows if r[1] == RS.COMPLETED)
    tok_per_req = int((usage[0] + usage[1]) / completed_14) if completed_14 else 0

    video_active = s.scalar(select(func.count(VideoJob.id)).where(VideoJob.status.in_(["queued", "in_progress"]))) or 0

    recent_issues = list(s.scalars(select(Event).where(Event.level.in_(["warn", "error"]))
                                   .order_by(Event.id.desc()).limit(8)))
    recent = list(s.scalars(select(Request).order_by(Request.id.desc()).limit(10)))

    blocked = by_status_all.get(RS.BLOCKED, 0)
    failed = by_status_all.get(RS.FAILED, 0)
    open_count = sum(by_status_all.get(x, 0) for x in RS.OPEN)
    return {
        "days": days,
        "kpi": {
            "total": total,
            "today": today_count,
            "open": open_count,
            "completed": by_status_all.get(RS.COMPLETED, 0),
            "blocked": blocked,
            "failed": failed,
            "awaiting": by_status_all.get(RS.AWAITING_APPROVAL, 0),
            "avg_proc_s": round(sum(proc_ms) / len(proc_ms) / 1000, 1) if proc_ms else None,
            "avg_first_reply_s": round(sum(first_reply_s) / len(first_reply_s), 1) if first_reply_s else None,
            "approval_rate": round(100 * approved / promo_with_output) if promo_with_output else None,
            "avg_versions": round(sum(versions) / len(versions), 2) if versions else None,
            "tokens_today": int(tokens_today),
            "tokens_period": int(usage[0] + usage[1]),
            "prompt_tokens": int(usage[0]),
            "completion_tokens": int(usage[1]),
            "llm_calls": int(usage[2]),
            "llm_fail": llm_fail,
            "cost_usd": round(float(usage[3]), 2),
            "video_seconds": int(usage[4]),
            "avg_latency_ms": int(usage[5] or 0),
            "tok_per_req": tok_per_req,
            "video_active": video_active,
        },
        "daily": [{"day": k, "groups": dict(daily[k]), "total": sum(daily[k].values())} for k in day_keys],
        "max_day": max_day,
        "by_type": [(TaskType.LABELS.get(t, t), n) for t, n in by_type.most_common()],
        "by_status": [(RS.LABELS.get(st, st), n, st) for st, n in sorted(by_status_all.items(), key=lambda x: -x[1])],
        "top_senders": senders.most_common(5),
        "by_purpose": [{"purpose": p, "calls": c, "tokens": int(t or 0), "latency": int(l or 0),
                        "cost": round(float(cost or 0), 2)} for p, c, t, l, cost in by_purpose],
        "recent_issues": recent_issues,
        "recent": recent,
        "groups": list(GROUPS.keys()),
    }


def usage_daily(s: Session, days: int = 30) -> list[dict[str, Any]]:
    since = local_day_start_utc(days - 1)
    rows = s.execute(select(LlmUsage.created_at, LlmUsage.total_tokens, LlmUsage.cost_usd, LlmUsage.provider)
                     .where(LlmUsage.created_at >= since)).all()
    agg: dict[str, dict[str, Any]] = defaultdict(lambda: {"tokens": 0, "calls": 0, "cost": 0.0, "video": 0})
    for created, tok, cost, prov in rows:
        k = (to_local(created) or created).strftime("%Y-%m-%d")
        agg[k]["tokens"] += tok or 0
        agg[k]["calls"] += 1
        agg[k]["cost"] += cost or 0
        if prov in ("openai-video", "local-ffmpeg"):
            agg[k]["video"] += 1
    return [{"day": k, **v} for k, v in sorted(agg.items(), reverse=True)]
