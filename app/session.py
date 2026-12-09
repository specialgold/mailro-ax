"""서명된 쿠키 토큰 (관리자 로그인, 체험 사용자 식별)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from typing import Any, Optional

from .config import settings

_secret: Optional[bytes] = None
_lock = threading.Lock()


def secret() -> bytes:
    """SECRET_KEY 환경변수, 없으면 DB(kv)에 한 번 만들어 둔 값을 쓴다(재시작해도 로그인 유지)."""
    global _secret
    if _secret is None:
        with _lock:
            if _secret is None:
                if settings.secret_key:
                    _secret = settings.secret_key.encode()
                else:
                    from .db import session_scope
                    from .models import KV

                    with session_scope() as s:
                        row = s.get(KV, "secret")
                        if row is None or not (row.value or {}).get("key"):
                            key = secrets.token_hex(32)
                            if row is None:
                                s.add(KV(key="secret", value={"key": key}))
                            else:
                                row.value = {"key": key}
                        else:
                            key = row.value["key"]
                    _secret = key.encode()
    return _secret


def reset() -> None:
    """테스트용."""
    global _secret
    _secret = None


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign(data: dict[str, Any], ttl_sec: int) -> str:
    payload = dict(data, exp=int(time.time()) + ttl_sec)
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    mac = _b64(hmac.new(secret(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{mac}"


def verify(token: str) -> Optional[dict[str, Any]]:
    try:
        body, mac = token.split(".", 1)
        good = _b64(hmac.new(secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(mac, good):
            return None
        data = json.loads(_unb64(body))
        if int(data.get("exp", 0)) < time.time():
            return None
        return data
    except Exception:  # noqa: BLE001
        return None


def is_https(request) -> bool:
    return (request.headers.get("x-forwarded-proto") or request.url.scheme) == "https"
