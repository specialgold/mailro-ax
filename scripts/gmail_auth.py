"""Gmail OAuth refresh token 발급 (내 PC에서 1회 실행).

준비: Google Cloud Console에서 OAuth 클라이언트(데스크톱 앱)를 만들고 JSON을 내려받는다.
실행:
    .venv/bin/python scripts/gmail_auth.py ~/Downloads/client_secret_xxx.json --alias ax
브라우저가 열리면 서비스로 쓸 Gmail 계정으로 로그인·허용한다.

결과는 화면에 출력하지 않고 프로젝트 폴더의 .env.gmail 파일(본인만 읽기 가능)에 저장한다.
그 내용을 AX 플레이그라운드 프로젝트 환경변수에 그대로 붙여 넣는다. (저장소에는 올라가지 않음)

--alias ax : 개인 Gmail과 함께 쓸 때 서비스 주소를 '아이디+ax@gmail.com'으로 만든다.
             이 주소로 온 메일만 처리하므로 다른 개인 메일은 건드리지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


def main() -> None:
    ap = argparse.ArgumentParser(description="메일로AX Gmail 토큰 발급")
    ap.add_argument("client_secret", help="Google Cloud에서 내려받은 OAuth 클라이언트 JSON 경로")
    ap.add_argument("--alias", default="", help="+주소 태그 (예: ax → 아이디+ax@gmail.com)")
    ap.add_argument("--out", default=".env.gmail", help="결과 저장 파일 (기본 .env.gmail)")
    args = ap.parse_args()

    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    flow = InstalledAppFlow.from_client_secrets_file(os.path.expanduser(args.client_secret), SCOPES)
    print("브라우저에서 서비스용 Gmail 계정으로 로그인하고 '허용'을 눌러 주세요...")
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent",
                                  success_message="인증 완료. 이 창을 닫고 터미널로 돌아가세요.")
    if not creds.refresh_token:
        raise SystemExit("refresh token을 받지 못했습니다. 다시 실행해 주세요.")
    with open(os.path.expanduser(args.client_secret), encoding="utf-8") as f:
        info = json.load(f)
    client = info.get("installed") or info.get("web") or {}

    prof = build("gmail", "v1", credentials=creds, cache_discovery=False).users().getProfile(userId="me").execute()
    account = prof.get("emailAddress", "").lower()
    user, _, domain = account.partition("@")
    service = f"{user}+{args.alias}@{domain}" if args.alias else account

    lines = [
        "# 메일로AX Gmail 연동 값 — AX 플레이그라운드 환경변수에 입력 (외부 공유·커밋 금지)",
        "MAIL_TRANSPORT=gmail",
        f"SERVICE_ADDRESS={service}",
        f"GMAIL_CLIENT_ID={client.get('client_id', '')}",
        f"GMAIL_CLIENT_SECRET={client.get('client_secret', '')}",
        f"GMAIL_REFRESH_TOKEN={creds.refresh_token}",
        "",
    ]
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"\n✓ 연결 계정: {account}")
    print(f"✓ 서비스 주소(요청 받는 주소): {service}")
    print(f"✓ 저장: {os.path.abspath(args.out)} (권한 600, 토큰은 화면에 출력하지 않음)")
    print("→ 이 파일 내용을 AX 플레이그라운드 프로젝트 환경변수에 붙여 넣고 재시작하세요.")


if __name__ == "__main__":
    main()
