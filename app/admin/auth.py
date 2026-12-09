"""관리자 인증.

1) AX 플레이그라운드 로그인 헤더(X-Auth-Request-Email) + ADMIN_EMAILS 허용목록  ← 권장
2) ADMIN_PASSWORD 기반 HTTP Basic (로컬/비상용)
3) ADMIN_DEV_MODE=true (로컬 개발 전용)
"""
from __future__ import annotations

import base64
import secrets
from urllib.parse import urlparse

from fastapi import HTTPException, Request

from ..config import settings


def current_admin(request: Request) -> str:
    if settings.admin_dev_mode:
        return "dev"
    email = (request.headers.get("x-auth-request-email") or "").strip().lower()
    if email and settings.admin_emails and email in settings.admin_emails:
        return email
    if settings.admin_password:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("basic "):
            try:
                user, _, pw = base64.b64decode(auth[6:]).decode().partition(":")
            except Exception:  # noqa: BLE001
                user, pw = "", ""
            if secrets.compare_digest(pw, settings.admin_password):
                return user or "admin"
        raise HTTPException(401, "관리자 인증이 필요합니다.", headers={"WWW-Authenticate": 'Basic realm="axmail"'})
    if email:
        raise HTTPException(403, f"{email} 계정은 관리자 권한이 없습니다. (ADMIN_EMAILS 설정 확인)")
    raise HTTPException(403, "관리자 인증 정보가 없습니다. 앱 접근 범위를 로그인 필요로 설정하고 ADMIN_EMAILS를 지정하세요.")


def check_same_origin(request: Request) -> None:
    """POST 요청의 CSRF 방지: Origin/Referer 호스트가 현재 호스트와 같아야 한다."""
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    if urlparse(origin).netloc != host:
        raise HTTPException(403, "잘못된 요청 출처입니다.")
