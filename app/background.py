"""무거운 작업(영상 렌더링·음성 인식)을 메일 폴링 루프와 분리해 1개 스레드에서 순차 실행."""
from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

log = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="axmail-bg")
_running: dict[str, Future] = {}
_lock = threading.Lock()


def _sync() -> bool:
    """테스트에서는 즉시(동기) 실행."""
    return os.getenv("BACKGROUND_SYNC", "").lower() in {"1", "true", "yes"}


def submit(key: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> bool:
    with _lock:
        f = _running.get(key)
        if f is not None and not f.done():
            return False
    if _sync():
        fn(*args, **kwargs)
        return True

    def wrapped():
        try:
            fn(*args, **kwargs)
        except Exception:  # noqa: BLE001
            log.exception("background 작업 실패: %s", key)

    with _lock:
        _running[key] = _executor.submit(wrapped)
    return True


def is_running(key: str) -> bool:
    with _lock:
        f = _running.get(key)
        return f is not None and not f.done()


def pending() -> int:
    with _lock:
        for k in [k for k, f in _running.items() if f.done()]:
            _running.pop(k, None)
        return len(_running)
