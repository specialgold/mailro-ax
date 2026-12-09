"""Gmail OAuth refresh token 발급 (내 PC에서 1회 실행).

준비: Google Cloud Console에서 OAuth 클라이언트(데스크톱 앱)를 만들고 JSON을 내려받는다.
실행:
    pip install -r requirements-dev.txt
    python scripts/gmail_auth.py client_secret.json
브라우저가 열리면 '서비스용 Gmail 계정'으로 로그인·허용한다.
출력되는 세 값을 AX 플레이그라운드 환경변수에 입력한다. (토큰은 저장소에 올리지 말 것)
"""
from __future__ import annotations

import json
import sys

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


def main() -> None:
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    path = sys.argv[1]
    flow = InstalledAppFlow.from_client_secrets_file(path, SCOPES)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    with open(path, encoding="utf-8") as f:
        info = json.load(f)
    client = info.get("installed") or info.get("web") or {}
    print("\n아래 값을 AX 플레이그라운드 프로젝트 환경변수에 입력하세요:\n")
    print(f"MAIL_TRANSPORT=gmail")
    print(f"GMAIL_CLIENT_ID={client.get('client_id', '')}")
    print(f"GMAIL_CLIENT_SECRET={client.get('client_secret', '')}")
    print(f"GMAIL_REFRESH_TOKEN={creds.refresh_token}")

    from googleapiclient.discovery import build

    prof = build("gmail", "v1", credentials=creds).users().getProfile(userId="me").execute()
    print(f"SERVICE_ADDRESS={prof.get('emailAddress', '')}")


if __name__ == "__main__":
    main()
