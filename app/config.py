"""환경변수 기반 설정.

AX 플레이그라운드가 자동으로 주입하는 값:
  PORT, DATABASE_URL, OPENAI_BASE_URL, OPENAI_API_KEY
프로젝트 설정에서 직접 넣어야 하는 값은 .env.example 참고.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field


def _load_dotenv() -> None:
    """로컬 개발용: .env(또는 ENV_FILE) 값을 읽는다. 이미 설정된 환경변수는 덮어쓰지 않는다.
    배포 환경(플랫폼 환경변수)과 테스트(pytest)에서는 영향이 없다."""
    if "pytest" in sys.modules:
        return
    path = os.getenv("ENV_FILE", ".env")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip().removeprefix("export ").strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            if key and val:
                os.environ.setdefault(key, val)


_load_dotenv()


def _bool(name: str, default: bool = False) -> bool:
    v = os.getenv(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "y", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def _list(name: str) -> list[str]:
    raw = os.getenv(name, "") or ""
    return [x.strip().lower() for x in raw.replace(";", ",").split(",") if x.strip()]


@dataclass
class Settings:
    # --- 서비스 ---
    service_name: str = field(default_factory=lambda: os.getenv("SERVICE_NAME", "메일로AX"))
    service_address: str = field(default_factory=lambda: os.getenv("SERVICE_ADDRESS", "").strip().lower())
    port: int = field(default_factory=lambda: _int("PORT", 8000))
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///./axmail.db"))
    timezone: str = field(default_factory=lambda: os.getenv("TZ_NAME", "Asia/Seoul"))

    # --- 메일 전송 방식: gmail | local(시뮬레이터 전용) ---
    mail_transport: str = field(default_factory=lambda: os.getenv("MAIL_TRANSPORT", "local").strip().lower())
    gmail_client_id: str = field(default_factory=lambda: os.getenv("GMAIL_CLIENT_ID", ""))
    gmail_client_secret: str = field(default_factory=lambda: os.getenv("GMAIL_CLIENT_SECRET", ""))
    gmail_refresh_token: str = field(default_factory=lambda: os.getenv("GMAIL_REFRESH_TOKEN", ""))
    # 비워 두면 자동: SERVICE_ADDRESS가 '+주소'(예: me+ax@gmail.com)면 그 주소로 온 메일만 처리
    gmail_query: str = field(default_factory=lambda: os.getenv("GMAIL_QUERY", "").strip())
    gmail_processed_label: str = field(default_factory=lambda: os.getenv("GMAIL_PROCESSED_LABEL", "AXMAIL-processed"))

    # --- 워커 ---
    worker_enabled: bool = field(default_factory=lambda: _bool("WORKER_ENABLED", True))
    poll_interval_sec: int = field(default_factory=lambda: _int("POLL_INTERVAL_SEC", 60))
    max_messages_per_poll: int = field(default_factory=lambda: _int("MAX_MESSAGES_PER_POLL", 10))
    max_retries: int = field(default_factory=lambda: _int("MAX_RETRIES", 3))

    # --- 접근 통제 ---
    allowed_senders: list[str] = field(default_factory=lambda: _list("ALLOWED_SENDERS"))
    allowed_domains: list[str] = field(default_factory=lambda: _list("ALLOWED_DOMAINS"))
    admin_emails: list[str] = field(default_factory=lambda: _list("ADMIN_EMAILS"))  # 시뮬레이터 기본 발신자 등
    # 관리자 로그인 (운영 시 환경변수로 반드시 변경 권장)
    admin_username: str = field(default_factory=lambda: os.getenv("ADMIN_USERNAME", "admin"))
    admin_password: str = field(default_factory=lambda: os.getenv("ADMIN_PASSWORD", "qwe123"))
    admin_dev_mode: bool = field(default_factory=lambda: _bool("ADMIN_DEV_MODE", False))
    secret_key: str = field(default_factory=lambda: os.getenv("SECRET_KEY", ""))
    session_hours: int = field(default_factory=lambda: _int("SESSION_HOURS", 12))

    # --- 사용량 보호 (공개 체험·외부 발신자 허용 시) ---
    sender_daily_limit: int = field(default_factory=lambda: _int("SENDER_DAILY_LIMIT", 30))
    trial_enabled: bool = field(default_factory=lambda: _bool("TRIAL_ENABLED", True))
    trial_daily_limit: int = field(default_factory=lambda: _int("TRIAL_DAILY_LIMIT", 10))
    trial_ip_daily_limit: int = field(default_factory=lambda: _int("TRIAL_IP_DAILY_LIMIT", 30))
    trial_queue_max: int = field(default_factory=lambda: _int("TRIAL_QUEUE_MAX", 6))
    trial_upload_mb: float = field(default_factory=lambda: _float("TRIAL_UPLOAD_MB", 25))

    # --- 첨부파일 ---
    max_attachment_mb: float = field(default_factory=lambda: _float("MAX_ATTACHMENT_MB", 10))
    max_total_attachment_mb: float = field(default_factory=lambda: _float("MAX_TOTAL_ATTACHMENT_MB", 30))

    # --- 텍스트 AI (AX 플레이그라운드 제공, 교내 H100) ---
    openai_base_url: str = field(default_factory=lambda: os.getenv("OPENAI_BASE_URL", ""))
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "ax-local"))
    llm_timeout_sec: float = field(default_factory=lambda: _float("LLM_TIMEOUT_SEC", 180))
    # ax-local은 답 전에 긴 추론을 생성해 출력 한도를 소진하므로 기본으로 추론을 끈다
    llm_disable_thinking: bool = field(default_factory=lambda: os.getenv("LLM_DISABLE_THINKING", "true").lower() != "false")
    llm_max_input_chars: int = field(default_factory=lambda: _int("LLM_MAX_INPUT_CHARS", 12000))

    # --- 영상: local(FFmpeg 편집, 기본) | openai(Sora, 별도 크레딧 필요) ---
    video_enabled: bool = field(default_factory=lambda: _bool("VIDEO_ENABLED", True))
    video_provider: str = field(default_factory=lambda: os.getenv("VIDEO_PROVIDER", "local").strip().lower())
    video_target_sec: int = field(default_factory=lambda: _int("VIDEO_TARGET_SEC", 20))
    video_max_sec: int = field(default_factory=lambda: _int("VIDEO_MAX_SEC", 60))
    video_resolution: int = field(default_factory=lambda: _int("VIDEO_RESOLUTION", 1080))  # 짧은 변 픽셀
    video_render_timeout_sec: int = field(default_factory=lambda: _int("VIDEO_RENDER_TIMEOUT_SEC", 900))
    max_media_mb: float = field(default_factory=lambda: _float("MAX_MEDIA_MB", 25))
    ffmpeg_bin: str = field(default_factory=lambda: os.getenv("FFMPEG_BIN", "ffmpeg"))
    ffprobe_bin: str = field(default_factory=lambda: os.getenv("FFPROBE_BIN", "ffprobe"))
    # --- 음성 인식 (로컬 Whisper) ---
    whisper_enabled: bool = field(default_factory=lambda: _bool("WHISPER_ENABLED", True))
    whisper_model: str = field(default_factory=lambda: os.getenv("WHISPER_MODEL", "small"))
    whisper_model_dir: str = field(default_factory=lambda: os.getenv("WHISPER_MODEL_DIR", ""))
    whisper_max_sec: int = field(default_factory=lambda: _int("WHISPER_MAX_SEC", 1800))
    # --- (선택) OpenAI Sora ---
    video_api_key: str = field(default_factory=lambda: os.getenv("VIDEO_OPENAI_API_KEY", ""))
    video_base_url: str = field(default_factory=lambda: os.getenv("VIDEO_OPENAI_BASE_URL", ""))
    video_model: str = field(default_factory=lambda: os.getenv("VIDEO_MODEL", "sora-2"))
    video_seconds: str = field(default_factory=lambda: os.getenv("VIDEO_SECONDS", "8"))
    video_size: str = field(default_factory=lambda: os.getenv("VIDEO_SIZE", "720x1280"))
    video_daily_limit: int = field(default_factory=lambda: _int("VIDEO_DAILY_LIMIT", 5))
    video_cost_per_sec_usd: float = field(default_factory=lambda: _float("VIDEO_COST_PER_SEC_USD", 0.10))
    video_max_attach_mb: float = field(default_factory=lambda: _float("VIDEO_MAX_ATTACH_MB", 15))

    # --- 카드뉴스 ---
    card_font_path: str = field(default_factory=lambda: os.getenv("CARD_FONT_PATH", ""))

    # --- 공개 URL (결과물 다운로드 링크 등) ---
    public_base_url: str = field(default_factory=lambda: os.getenv("PUBLIC_BASE_URL", "").rstrip("/"))

    @property
    def llm_configured(self) -> bool:
        return bool(self.openai_api_key)

    @property
    def video_configured(self) -> bool:
        if not self.video_enabled:
            return False
        if self.video_provider == "openai":
            return bool(self.video_api_key)
        import shutil

        return shutil.which(self.ffmpeg_bin) is not None and shutil.which(self.ffprobe_bin) is not None

    @property
    def gmail_effective_query(self) -> str:
        if self.gmail_query:
            return self.gmail_query
        if "+" in self.service_address.split("@")[0]:
            # 개인 메일함과 함께 쓰는 경우: 서비스용 +주소로 받은 메일만 처리
            return f"deliveredto:{self.service_address} newer_than:3d -in:spam -in:trash"
        return "in:inbox newer_than:3d"

    @property
    def video_local(self) -> bool:
        return self.video_provider != "openai"

    @property
    def gmail_configured(self) -> bool:
        return bool(self.gmail_client_id and self.gmail_client_secret and self.gmail_refresh_token)

    @property
    def sqlalchemy_url(self) -> str:
        url = self.database_url
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        return url


settings = Settings()


def reload_settings() -> Settings:
    """테스트용: 환경변수를 다시 읽는다."""
    global settings
    new = Settings()
    settings.__dict__.update(new.__dict__)
    return settings
