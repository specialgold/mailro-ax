"""FFmpeg/ffprobe 실행 래퍼.

외부에서 받은 미디어를 다루므로:
- 입력은 로컬 파일 프로토콜만 허용(-protocol_whitelist file) → 위장 재생목록(m3u8 등)을 통한 외부 접속 차단
- 모든 명령에 시간 제한
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from typing import Optional

from ..config import settings


class FFmpegError(RuntimeError):
    pass


def available() -> bool:
    return shutil.which(settings.ffmpeg_bin) is not None and shutil.which(settings.ffprobe_bin) is not None


def version() -> str:
    try:
        out = subprocess.run([settings.ffmpeg_bin, "-version"], capture_output=True, text=True, timeout=10)
        return out.stdout.splitlines()[0] if out.stdout else ""
    except Exception:  # noqa: BLE001
        return ""


def run(args: list[str], timeout: int = 300) -> None:
    cmd = [settings.ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise FFmpegError(f"ffmpeg 시간 초과({timeout}s)") from e
    if p.returncode != 0:
        raise FFmpegError(f"ffmpeg 실패: {p.stderr.strip()[-800:]}")


def inp(path: str, *pre: str) -> list[str]:
    """안전한 입력 인자."""
    return [*pre, "-protocol_whitelist", "file", "-i", path]


@dataclass
class MediaInfo:
    kind: str           # video | audio | image
    duration: float
    width: int
    height: int
    has_audio: bool
    has_video: bool

    @property
    def orientation(self) -> str:
        if not self.width or not self.height:
            return "-"
        r = self.width / self.height
        return "가로" if r > 1.1 else ("세로" if r < 0.9 else "정사각")


def probe(path: str, timeout: int = 30) -> MediaInfo:
    cmd = [settings.ffprobe_bin, "-v", "error", "-protocol_whitelist", "file", "-print_format", "json",
           "-show_format", "-show_streams", path]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise FFmpegError("ffprobe 시간 초과") from e
    if p.returncode != 0:
        raise FFmpegError(f"미디어 분석 실패: {p.stderr.strip()[-300:]}")
    data = json.loads(p.stdout or "{}")
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    dur = 0.0
    for src in (data.get("format") or {}, v or {}, a or {}):
        try:
            dur = max(dur, float(src.get("duration") or 0))
        except (TypeError, ValueError):
            pass
    w = h = 0
    if v:
        w, h = int(v.get("width") or 0), int(v.get("height") or 0)
        rot = _rotation(v)
        if rot in (90, 270):
            w, h = h, w
    kind = "video" if v and dur > 0.5 else ("audio" if a else "image")
    return MediaInfo(kind=kind, duration=round(dur, 2), width=w, height=h, has_audio=a is not None,
                     has_video=v is not None)


def _rotation(stream: dict) -> int:
    try:
        r = int((stream.get("tags") or {}).get("rotate", 0))
    except ValueError:
        r = 0
    for sd in stream.get("side_data_list") or []:
        if "rotation" in sd:
            try:
                r = int(sd["rotation"])
            except (TypeError, ValueError):
                pass
    return abs(r) % 360


def extract_audio_wav(src: str, dst: str, max_sec: Optional[int] = None) -> None:
    args = inp(src)
    if max_sec:
        args += ["-t", str(max_sec)]
    run(args + ["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", dst], timeout=300)
