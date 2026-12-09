from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from .config import settings


def tz() -> ZoneInfo:
    return ZoneInfo(settings.timezone)


def to_local(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc).astimezone(tz())


def fmt(dt: Optional[datetime], pattern: str = "%Y-%m-%d %H:%M") -> str:
    d = to_local(dt)
    return d.strftime(pattern) if d else "-"


def local_day_start_utc(days_ago: int = 0) -> datetime:
    """현지 기준 n일 전 00:00을 naive UTC로."""
    now = datetime.now(tz())
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)
    return start.astimezone(timezone.utc).replace(tzinfo=None)


def local_date_str() -> str:
    return datetime.now(tz()).strftime("%Y%m%d")
