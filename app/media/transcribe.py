"""로컬 음성 인식 (faster-whisper). 영상·녹음의 음성을 외부 전송 없이 텍스트로 바꾼다."""
from __future__ import annotations

import logging
import os
import tempfile
import threading
from dataclasses import dataclass
from typing import Optional

from ..config import settings
from . import ffmpeg

log = logging.getLogger(__name__)

_model = None
_lock = threading.Lock()
_load_error: Optional[str] = None


@dataclass
class Segment:
    start: float
    end: float
    text: str


def available() -> bool:
    if not settings.whisper_enabled:
        return False
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return ffmpeg.available()


def status() -> str:
    if not settings.whisper_enabled:
        return "비활성"
    if not available():
        return "미설치"
    if _load_error:
        return f"로드 실패: {_load_error}"
    return f"사용 가능 ({settings.whisper_model}{', 로드됨' if _model else ''})"


def _get_model():
    global _model, _load_error
    if _model is None:
        from faster_whisper import WhisperModel

        kw = dict(device="cpu", compute_type="int8", download_root=settings.whisper_model_dir or None)
        try:
            try:  # 이미지에 미리 받아 둔 모델을 외부 통신 없이 사용(교내망 외부 차단 시 지연 방지)
                _model = WhisperModel(settings.whisper_model, local_files_only=True, **kw)
            except Exception:  # noqa: BLE001 — 캐시에 없으면 내려받기 시도
                _model = WhisperModel(settings.whisper_model, **kw)
            _load_error = None
        except Exception as e:  # noqa: BLE001
            _load_error = str(e)[:200]
            raise
    return _model


def transcribe(path: str, language: str = "ko") -> list[Segment]:
    """미디어 파일의 음성을 구간별 텍스트로. 사용 불가 시 빈 목록."""
    if not available():
        return []
    with tempfile.TemporaryDirectory() as td:
        wav = os.path.join(td, "a.wav")
        ffmpeg.extract_audio_wav(path, wav, max_sec=settings.whisper_max_sec)
        # PyAV 버전 호환 문제를 피하려고 FFmpeg로 만든 16kHz WAV를 직접 배열로 넘긴다
        import wave

        import numpy as np

        with wave.open(wav, "rb") as wf:
            audio = np.frombuffer(wf.readframes(wf.getnframes()), np.int16).astype(np.float32) / 32768.0
        if audio.size < 1600:  # 0.1초 미만
            return []
        with _lock:
            model = _get_model()
            segs, _info = model.transcribe(audio, language=language, beam_size=1, vad_filter=True,
                                           condition_on_previous_text=False)
            out = [Segment(round(s.start, 2), round(s.end, 2), s.text.strip()) for s in segs if s.text.strip()]
    return out


def to_text(segs: list[Segment], with_time: bool = True) -> str:
    if with_time:
        return "\n".join(f"[{s.start:.1f}-{s.end:.1f}] {s.text}" for s in segs)
    return " ".join(s.text for s in segs)
