"""DB 모델. 모든 시각은 naive UTC로 저장하고 화면에서 KST로 변환한다."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class RequestStatus:
    RECEIVED = "received"              # 접수됨
    PROCESSING = "processing"          # 처리 중
    NEEDS_INFO = "needs_info"          # 보완 요청 발송, 회신 대기
    AWAITING_APPROVAL = "awaiting_approval"  # 시안 회신, 승인 대기
    VIDEO_PROCESSING = "video_processing"    # 영상 생성 중
    COMPLETED = "completed"            # 완료(승인 포함)
    BLOCKED = "blocked"                # 정책 차단
    FAILED = "failed"                  # 오류

    LABELS = {
        RECEIVED: "접수",
        PROCESSING: "처리중",
        NEEDS_INFO: "보완요청",
        AWAITING_APPROVAL: "승인대기",
        VIDEO_PROCESSING: "영상제작중",
        COMPLETED: "완료",
        BLOCKED: "차단",
        FAILED: "오류",
    }
    OPEN = {RECEIVED, PROCESSING, NEEDS_INFO, AWAITING_APPROVAL, VIDEO_PROCESSING}


class TaskType:
    SNS_POST = "sns_post"
    CARD_NEWS = "card_news"
    VIDEO = "video"
    SUMMARY = "summary"
    GENERAL = "general"
    HELP = "help"
    UNKNOWN = "unknown"

    LABELS = {
        SNS_POST: "SNS 게시문구",
        CARD_NEWS: "카드뉴스",
        VIDEO: "홍보영상",
        SUMMARY: "문서요약",
        GENERAL: "일반문의",
        HELP: "사용안내",
        UNKNOWN: "미분류",
    }


class Request(Base):
    __tablename__ = "requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    transport: Mapped[str] = mapped_column(String(16), default="gmail")
    thread_id: Mapped[str] = mapped_column(String(128), index=True)
    first_message_id: Mapped[str] = mapped_column(String(256))
    last_rfc_message_id: Mapped[str] = mapped_column(String(512), default="")
    references: Mapped[str] = mapped_column(Text, default="")
    sender_email: Mapped[str] = mapped_column(String(320), index=True)
    sender_name: Mapped[str] = mapped_column(String(256), default="")
    subject: Mapped[str] = mapped_column(String(998), default="")
    body_masked: Mapped[str] = mapped_column(Text, default="")
    source_text: Mapped[str] = mapped_column(Text, default="")  # 첨부에서 추출한 텍스트(가림 처리 후)
    task_type: Mapped[str] = mapped_column(String(32), default=TaskType.UNKNOWN, index=True)
    status: Mapped[str] = mapped_column(String(32), default=RequestStatus.RECEIVED, index=True)
    block_reason: Mapped[str] = mapped_column(String(512), default="")
    fields: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    pii_types: Mapped[list[str]] = mapped_column(JSON, default=list)
    attachment_names: Mapped[list[str]] = mapped_column(JSON, default=list)
    version: Mapped[int] = mapped_column(Integer, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    processing_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    first_reply_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    outputs: Mapped[list["Output"]] = relationship(back_populates="request", order_by="Output.version")
    events: Mapped[list["Event"]] = relationship(back_populates="request", order_by="Event.id")

    @property
    def status_label(self) -> str:
        return RequestStatus.LABELS.get(self.status, self.status)

    @property
    def task_label(self) -> str:
        return TaskType.LABELS.get(self.task_type, self.task_type)


class InboundMessage(Base):
    """수신 메일 단위 기록. transport 메시지 ID에 UNIQUE를 걸어 중복 처리를 막는다."""

    __tablename__ = "inbound_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(String(256), unique=True, index=True)
    thread_id: Mapped[str] = mapped_column(String(128), index=True)
    request_id: Mapped[Optional[int]] = mapped_column(ForeignKey("requests.id"), nullable=True)
    sender_email: Mapped[str] = mapped_column(String(320), default="")
    subject: Mapped[str] = mapped_column(String(998), default="")
    kind: Mapped[str] = mapped_column(String(32), default="new")  # new|followup|ignored|blocked|error
    note: Mapped[str] = mapped_column(String(512), default="")
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Output(Base):
    """AI 결과물 버전(시안)."""

    __tablename__ = "outputs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("requests.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    task_type: Mapped[str] = mapped_column(String(32))
    content: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    text: Mapped[str] = mapped_column(Text, default="")
    feedback: Mapped[str] = mapped_column(Text, default="")  # 이 버전을 만든 수정 요청
    sent: Mapped[bool] = mapped_column(Boolean, default=False)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_by: Mapped[str] = mapped_column(String(320), default="")
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    request: Mapped[Request] = relationship(back_populates="outputs")


class Artifact(Base):
    """생성 파일(카드뉴스 이미지, 영상, 자막). 컨테이너 파일은 재배포 시 사라지므로 DB에 저장."""

    __tablename__ = "artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("requests.id"), index=True)
    output_id: Mapped[Optional[int]] = mapped_column(ForeignKey("outputs.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(32))  # card|video|subtitle|input_image
    token: Mapped[str] = mapped_column(String(64), default=lambda: uuid.uuid4().hex, index=True)
    filename: Mapped[str] = mapped_column(String(256))
    mime: Mapped[str] = mapped_column(String(128))
    size: Mapped[int] = mapped_column(Integer, default=0)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Event(Base):
    """처리 이력·감사 기록."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[Optional[int]] = mapped_column(ForeignKey("requests.id"), nullable=True, index=True)
    level: Mapped[str] = mapped_column(String(8), default="info")
    code: Mapped[str] = mapped_column(String(64), index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    request: Mapped[Optional[Request]] = relationship(back_populates="events")


class LlmUsage(Base):
    """AI 호출별 토큰·비용 기록 (자원 효율성 심사 대응)."""

    __tablename__ = "llm_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[Optional[int]] = mapped_column(ForeignKey("requests.id"), nullable=True, index=True)
    provider: Mapped[str] = mapped_column(String(32), default="ax-local")
    model: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(64))
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    video_seconds: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class VideoJob(Base):
    __tablename__ = "video_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("requests.id"), index=True)
    output_id: Mapped[Optional[int]] = mapped_column(ForeignKey("outputs.id"), nullable=True)
    provider: Mapped[str] = mapped_column(String(32), default="openai")
    provider_job_id: Mapped[str] = mapped_column(String(128), default="")
    model: Mapped[str] = mapped_column(String(64), default="")
    prompt: Mapped[str] = mapped_column(Text, default="")
    seconds: Mapped[int] = mapped_column(Integer, default=8)
    size: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(32), default="queued")  # queued|in_progress|completed|failed
    progress: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    artifact_id: Mapped[Optional[int]] = mapped_column(ForeignKey("artifacts.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class OutboxMail(Base):
    """발송한 회신 메일 기록. local 전송에서는 이것이 곧 '보낸 메일함'."""

    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[Optional[int]] = mapped_column(ForeignKey("requests.id"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(32))  # ack|need_info|draft|result|approved|blocked|error|help|video
    transport: Mapped[str] = mapped_column(String(16))
    to_email: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(998))
    body_text: Mapped[str] = mapped_column(Text)
    body_html: Mapped[str] = mapped_column(Text, default="")
    thread_id: Mapped[str] = mapped_column(String(128), default="")
    attachment_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    provider_message_id: Mapped[str] = mapped_column(String(256), default="")
    sent_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class LocalMessage(Base):
    """시뮬레이터 수신함 (MAIL_TRANSPORT와 무관하게 관리자 화면에서 테스트 메일 투입)."""

    __tablename__ = "local_inbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(String(256), unique=True)
    thread_id: Mapped[str] = mapped_column(String(128), index=True)
    rfc_message_id: Mapped[str] = mapped_column(String(512))
    in_reply_to: Mapped[str] = mapped_column(String(512), default="")
    sender: Mapped[str] = mapped_column(String(512))
    subject: Mapped[str] = mapped_column(String(998))
    body: Mapped[str] = mapped_column(Text)
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{filename,mime,b64}]
    processed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class KV(Base):
    """워커 상태 등 단순 키-값."""

    __tablename__ = "kv"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
