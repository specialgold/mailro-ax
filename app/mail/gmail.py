"""Gmail API 전송계층 (Google Cloud Console OAuth 클라이언트 + refresh token).

필요 범위: https://www.googleapis.com/auth/gmail.modify  (읽기·라벨·발송)
"""
from __future__ import annotations

import base64
import io
import logging
import threading

from ..config import settings
from .parser import build_mime, parse_raw
from .types import IncomingMail, OutgoingMail

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]


class GmailTransport:
    name = "gmail"

    def __init__(self) -> None:
        self._service = None
        self._label_id: str | None = None
        self._address: str = ""
        self._account: str = ""
        self._lock = threading.Lock()

    # --- 내부 ---
    def _svc(self):
        if self._service is None:
            if not settings.gmail_configured:
                raise RuntimeError("Gmail OAuth 환경변수(GMAIL_CLIENT_ID/SECRET/REFRESH_TOKEN)가 설정되지 않았습니다.")
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build

            creds = Credentials(
                token=None,
                refresh_token=settings.gmail_refresh_token,
                client_id=settings.gmail_client_id,
                client_secret=settings.gmail_client_secret,
                token_uri="https://oauth2.googleapis.com/token",
                scopes=SCOPES,
            )
            self._service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        return self._service

    def _ensure_label(self) -> str:
        if self._label_id:
            return self._label_id
        svc = self._svc()
        name = settings.gmail_processed_label
        labels = svc.users().labels().list(userId="me").execute().get("labels", [])
        for lb in labels:
            if lb.get("name") == name:
                self._label_id = lb["id"]
                return self._label_id
        created = svc.users().labels().create(
            userId="me",
            body={"name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
        ).execute()
        self._label_id = created["id"]
        return self._label_id

    def account_address(self) -> str:
        """OAuth로 연결된 실제 Gmail 계정 주소."""
        if not self._account:
            prof = self._svc().users().getProfile(userId="me").execute()
            self._account = prof.get("emailAddress", "").lower()
        return self._account

    # --- 인터페이스 ---
    def own_address(self) -> str:
        if not self._address:
            if settings.service_address:
                self._address = settings.service_address
            else:
                prof = self._svc().users().getProfile(userId="me").execute()
                self._address = prof.get("emailAddress", "").lower()
        return self._address

    def fetch_new(self, limit: int) -> list[IncomingMail]:
        with self._lock:
            svc = self._svc()
            self._ensure_label()
            q = f"{settings.gmail_effective_query} -from:me -label:{settings.gmail_processed_label}"
            resp = svc.users().messages().list(userId="me", q=q, maxResults=limit).execute()
            ids = [m["id"] for m in resp.get("messages", [])]
            out: list[IncomingMail] = []
            # 오래된 메일부터 처리
            for mid in reversed(ids):
                raw_msg = svc.users().messages().get(userId="me", id=mid, format="raw").execute()
                raw = base64.urlsafe_b64decode(raw_msg["raw"].encode())
                out.append(parse_raw(raw, transport=self.name, message_id=mid, thread_id=raw_msg.get("threadId", mid)))
            return out

    def mark_processed(self, mail: IncomingMail) -> None:
        with self._lock:
            label = self._ensure_label()
            self._svc().users().messages().modify(
                userId="me", id=mail.message_id,
                body={"addLabelIds": [label], "removeLabelIds": ["UNREAD"]},
            ).execute()

    def send(self, mail: OutgoingMail) -> str:
        from googleapiclient.http import MediaIoBaseUpload

        with self._lock:
            # 보내는 주소는 실제 계정, 답장은 서비스 주소(+주소)로 오도록 Reply-To 지정
            if settings.service_address and not mail.reply_to:
                mail.reply_to = settings.service_address
            mime = build_mime(mail, from_addr=self.account_address(), from_name=settings.service_name)
            raw_bytes = mime.as_bytes()
            body = {"threadId": mail.thread_id} if mail.thread_id else {}
            # 첨부(영상 등)로 커질 수 있으므로 업로드 방식으로 발송 (최대 35MB)
            media = MediaIoBaseUpload(io.BytesIO(raw_bytes), mimetype="message/rfc822", resumable=True)
            sent = self._svc().users().messages().send(userId="me", body=body, media_body=media).execute()
            return sent.get("id", "")

    def health(self) -> dict:
        try:
            addr = self._svc().users().getProfile(userId="me").execute().get("emailAddress", "")
            label = self._ensure_label()
            return {"ok": True, "address": addr, "label": bool(label)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)[:300]}
