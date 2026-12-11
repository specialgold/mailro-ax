"""관리자 인증: 아이디·비밀번호 로그인 → 서명된 세션 쿠키.

ADMIN_USERNAME / ADMIN_PASSWORD (기본 admin / qwe123 — 운영 시 환경변수로 변경 권장)
ADMIN_DEV_MODE=true 이면 로그인 생략(로컬 개발 전용).
"""
from __future__ import annotations

import secrets
import threading
import time
from urllib.parse import urlparse

from fastapi import HTTPException, Request

from .. import session
from ..config import settings

COOKIE = "axadmin"


class NotAuthenticated(Exception):
    """main.py의 예외 처리기가 로그인 화면으로 보내거나 401을 돌려준다."""


def current_admin(request: Request) -> str:
    if settings.admin_dev_mode:
        return "dev"
    data = session.verify(request.cookies.get(COOKIE, ""))
    if data and data.get("role") == "admin":
        return str(data.get("u", "admin"))
    raise NotAuthenticated()


def check_password(username: str, password: str) -> bool:
    ok_u = secrets.compare_digest(username.strip().encode(), settings.admin_username.encode())
    ok_p = secrets.compare_digest(password.encode(), settings.admin_password.encode())
    return ok_u and ok_p and bool(settings.admin_password)


def issue(username: str) -> str:
    return session.sign({"role": "admin", "u": username}, settings.session_hours * 3600)


# ---- 로그인 실패 제한 (IP당 10분에 10회)
_fails: dict[str, list[float]] = {}
_flock = threading.Lock()
WINDOW, MAX_FAILS = 600, 10


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "")) or "-"


def locked(ip: str) -> bool:
    now = time.time()
    with _flock:
        arr = [t for t in _fails.get(ip, []) if now - t < WINDOW]
        _fails[ip] = arr
        return len(arr) >= MAX_FAILS


def record_fail(ip: str) -> None:
    with _flock:
        _fails.setdefault(ip, []).append(time.time())


def clear_fails(ip: str) -> None:
    with _flock:
        _fails.pop(ip, None)


def check_same_origin(request: Request) -> None:
    """POST 요청의 CSRF 방지.

    브라우저가 보내는 Sec-Fetch-Site를 우선 사용한다(프록시가 Host를 바꿔도 정확함).
    없으면 Origin/Referer 호스트를 Host · X-Forwarded-Host · PUBLIC_BASE_URL 과 비교한다.
    """
    site = request.headers.get("sec-fetch-site", "").lower()
    if site:
        if site in ("same-origin", "none"):
            return
        raise HTTPException(403, "잘못된 요청 출처입니다.")
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return
    allowed = {request.headers.get("host", "")}
    allowed.update(h.strip() for h in request.headers.get("x-forwarded-host", "").split(","))
    if settings.public_base_url:
        allowed.add(urlparse(settings.public_base_url).netloc)
    if urlparse(origin).netloc not in allowed - {""}:
        raise HTTPException(403, "잘못된 요청 출처입니다.")
