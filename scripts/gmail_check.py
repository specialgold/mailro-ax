"""Gmail 연동 점검 (메일을 보내거나 바꾸지 않음).

    .venv/bin/python scripts/gmail_check.py            # .env.gmail 을 읽어 점검
토큰이 유효한지, 처리 대상 검색어로 몇 통이 잡히는지, 미리보기(발신자·제목)를 보여준다.
"""
from __future__ import annotations

import os
import sys

ENV = sys.argv[1] if len(sys.argv) > 1 else ".env.gmail"
os.environ["ENV_FILE"] = ENV
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.config import settings  # noqa: E402  (.env.gmail 로드)

if not settings.gmail_configured:
    raise SystemExit(f"{ENV}에 GMAIL_CLIENT_ID/SECRET/REFRESH_TOKEN이 없습니다. scripts/gmail_auth.py를 먼저 실행하세요.")

from app.mail.gmail import GmailTransport  # noqa: E402

tr = GmailTransport()
svc = tr._svc()
print(f"✓ 토큰 유효 · 연결 계정: {tr.account_address()}")
print(f"✓ 서비스 주소: {settings.service_address or '(미설정 — 계정 주소 사용)'}")
q = f"{settings.gmail_effective_query} -from:me -label:{settings.gmail_processed_label}"
print(f"✓ 처리 대상 검색어: {q}")
ids = [m["id"] for m in svc.users().messages().list(userId="me", q=q, maxResults=10).execute().get("messages", [])]
print(f"✓ 지금 처리 대상: {len(ids)}통" + (" (최대 10통 표시)" if ids else ""))
for mid in ids:
    h = svc.users().messages().get(userId="me", id=mid, format="metadata",
                                  metadataHeaders=["From", "Subject"]).execute()
    hd = {x["name"]: x["value"] for x in h.get("payload", {}).get("headers", [])}
    print(f"   - {hd.get('From', '')} | {hd.get('Subject', '')}")
if "+" not in settings.service_address.split("@")[0] and not settings.gmail_query:
    print("⚠ 서비스 주소가 +주소가 아니어서 받은편지함 전체(최근 3일)가 처리 대상입니다. 개인 메일함이면 --alias 사용을 권장합니다.")
