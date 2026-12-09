"""메일 폴링 워커. FastAPI 프로세스 안에서 백그라운드 루프로 실행된다.

AX 플레이그라운드는 컨테이너 1개 구조이므로 별도 cron 없이 앱 내부 루프로 주기 실행한다.
Postgres advisory lock으로 여러 프로세스가 떠도 폴러는 하나만 동작한다.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any

from sqlalchemy import text

from . import pipeline
from .config import settings
from .db import get_engine, is_postgres, session_scope
from .mail import active_transports, get_transport
from .models import KV, utcnow

log = logging.getLogger(__name__)

LOCK_KEY = 7_302_026  # 임의 상수
_tick_lock = threading.Lock()
_lock_conn = None


def _acquire_leader() -> bool:
    global _lock_conn
    if not is_postgres():
        return True
    if _lock_conn is not None:
        return True
    conn = get_engine().connect()
    got = conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar()
    if got:
        _lock_conn = conn
        return True
    conn.close()
    return False


def _set_kv(key: str, value: dict[str, Any]) -> None:
    with session_scope() as s:
        row = s.get(KV, key)
        if row is None:
            s.add(KV(key=key, value=value))
        else:
            row.value = value
            row.updated_at = utcnow()


def get_kv(key: str) -> dict[str, Any]:
    with session_scope() as s:
        row = s.get(KV, key)
        return dict(row.value) if row else {}


def tick() -> dict[str, Any]:
    """폴링 1회: 새 메일 처리 → 영상 작업 확인 → 실패 재시도."""
    if not _tick_lock.acquire(blocking=False):
        return {"skipped": "이미 실행 중"}
    started = time.monotonic()
    stats: dict[str, Any] = {"at": utcnow().isoformat(), "fetched": 0, "outcomes": {}, "errors": []}
    try:
        pipeline.recover_stuck()
        for name in active_transports():
            try:
                tr = get_transport(name)
                mails = tr.fetch_new(settings.max_messages_per_poll)
            except Exception as e:  # noqa: BLE001
                stats["errors"].append(f"{name}: {type(e).__name__}: {str(e)[:200]}")
                continue
            stats["fetched"] += len(mails)
            for m in mails:
                try:
                    outcome = pipeline.handle_incoming(m)
                except Exception as e:  # noqa: BLE001
                    outcome = "error"
                    stats["errors"].append(f"{m.message_id}: {type(e).__name__}: {str(e)[:200]}")
                    pipeline.log_event(None, "incoming_error", f"{m.sender_email} {m.subject}: {e}", level="error")
                stats["outcomes"][outcome] = stats["outcomes"].get(outcome, 0) + 1
        try:
            pipeline.poll_video_jobs()
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"video: {e}")
        try:
            stats["retried"] = pipeline.retry_failed()
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"retry: {e}")
    finally:
        stats["duration_ms"] = int((time.monotonic() - started) * 1000)
        _tick_lock.release()
    try:
        _set_kv("worker", {**stats, "transports": active_transports(), "interval": settings.poll_interval_sec})
    except Exception:  # noqa: BLE001
        log.exception("worker 상태 기록 실패")
    if stats["errors"]:
        log.warning("tick errors: %s", stats["errors"])
    return stats


async def run_forever(stop: asyncio.Event) -> None:
    log.info("worker 시작 (간격 %ss, 전송 %s)", settings.poll_interval_sec, active_transports())
    while not stop.is_set():
        try:
            if await asyncio.to_thread(_acquire_leader):
                await asyncio.to_thread(tick)
            else:
                _set_kv("worker_standby", {"at": utcnow().isoformat()})
        except Exception:  # noqa: BLE001
            log.exception("worker tick 실패")
        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.poll_interval_sec)
        except asyncio.TimeoutError:
            pass
