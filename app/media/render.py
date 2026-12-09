"""로컬 숏폼 영상 렌더러 (FFmpeg).

장면마다 같은 규격(해상도·30fps·스테레오)의 구간 MP4를 만든 뒤 전환 효과(xfade)로 이어 붙이고,
배경음악을 섞어 SNS 업로드용으로 압축한다.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Optional

from . import ffmpeg
from .frames import caption_overlay

log = logging.getLogger(__name__)

FPS = 30
TRANSITIONS = ["fade", "slideleft", "fade", "smoothleft", "fade", "circleopen"]


@dataclass
class Sub:
    start: float  # 장면 내 상대 시각
    end: float
    text: str


@dataclass
class Scene:
    kind: str                     # still | photo | clip
    duration: float
    path: str = ""                # still/photo: PNG, clip: 원본 영상
    clip_start: float = 0.0
    keep_audio: bool = False
    caption: str = ""             # 장면 전체 자막
    subs: list[Sub] = field(default_factory=list)  # 시간별 자막(음성 받아쓰기)
    tag: str = ""                 # 좌상단 소속 표시
    pan: int = 1                  # 사진 패닝 방향 1/-1
    clip_has_audio: bool = False
    clip_duration: float = 0.0
    clip_fit: str = "auto"        # auto | cover | blur


@dataclass
class RenderResult:
    path: str
    duration: float
    starts: list[float]           # 최종 영상에서 각 장면 시작 시각


def _enc(crf: int, extra: Optional[list[str]] = None) -> list[str]:
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2", *(extra or [])]


def _render_scene(sc: Scene, w: int, h: int, out: str, workdir: str, idx: int, timeout: int) -> None:
    d = round(sc.duration, 3)
    args: list[str] = []
    fc: list[str] = []
    n_in = 0

    # --- 영상 소스
    if sc.kind in ("still", "photo"):
        args += ffmpeg.inp(sc.path, "-loop", "1", "-framerate", str(FPS), "-t", str(d))
        if sc.kind == "photo":
            x = f"(iw-ow)*t/{d}" if sc.pan > 0 else f"(iw-ow)*(1-t/{d})"
            fc.append(f"[0:v]crop={w}:{h}:x='{x}':y='(ih-oh)/2',setsar=1,fps={FPS},format=yuv420p[v0]")
        else:
            fc.append(f"[0:v]scale={w}:{h},setsar=1,fps={FPS},format=yuv420p[v0]")
        vsrc_audio = None
    else:
        args += ffmpeg.inp(sc.path, "-ss", f"{sc.clip_start:.3f}", "-t", str(d))
        fit = sc.clip_fit
        if fit == "auto":
            fit = "cover"
        base = "[0:v]setpts=PTS-STARTPTS,"
        if fit == "blur":
            fc.append(
                f"{base}split[a][b];"
                f"[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=30:2,eq=brightness=-0.12[bg];"
                f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS},"
                f"tpad=stop_mode=clone:stop_duration={d},trim=duration={d},format=yuv420p[v0]"
            )
        else:
            fc.append(
                f"{base}scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps={FPS},"
                f"tpad=stop_mode=clone:stop_duration={d},trim=duration={d},format=yuv420p[v0]"
            )
        vsrc_audio = "0:a" if (sc.keep_audio and sc.clip_has_audio) else None
    n_in = 1

    # --- 자막/태그 오버레이
    overlays: list[tuple[str, str]] = []  # (png, enable식)
    if sc.subs:
        if sc.tag:
            p = os.path.join(workdir, f"s{idx}_tag.png")
            caption_overlay(w, h, "", tag=sc.tag).save(p)
            overlays.append((p, ""))
        for j, sub in enumerate(sc.subs):
            p = os.path.join(workdir, f"s{idx}_sub{j}.png")
            caption_overlay(w, h, sub.text).save(p)
            overlays.append((p, f"between(t,{sub.start:.2f},{sub.end:.2f})"))
    elif sc.caption or sc.tag:
        p = os.path.join(workdir, f"s{idx}_cap.png")
        caption_overlay(w, h, sc.caption, tag=sc.tag).save(p)
        overlays.append((p, "fade"))
    cur = "v0"
    for j, (png, enable) in enumerate(overlays):
        args += ffmpeg.inp(png, "-loop", "1", "-framerate", str(FPS), "-t", str(d))
        k = n_in
        n_in += 1
        src = f"[{k}:v]format=rgba"
        if enable == "fade":
            src += ",fade=t=in:st=0.15:d=0.35:alpha=1"
        fc.append(f"{src}[o{j}]")
        en = f":enable='{enable}'" if enable and enable != "fade" else ""
        fc.append(f"[{cur}][o{j}]overlay=0:0{en}:format=auto[c{j}]")
        cur = f"c{j}"
    fc.append(f"[{cur}]format=yuv420p[vout]")

    # --- 오디오
    if vsrc_audio:
        fc.append(f"[{vsrc_audio}]aresample=44100,aformat=channel_layouts=stereo,apad,atrim=duration={d},"
                  f"asetpts=PTS-STARTPTS[aout]")
    else:
        args += ["-f", "lavfi", "-t", str(d), "-i", "anullsrc=r=44100:cl=stereo"]
        fc.append(f"[{n_in}:a]atrim=duration={d}[aout]")
        n_in += 1

    ffmpeg.run(args + ["-filter_complex", ";".join(fc), "-map", "[vout]", "-map", "[aout]", "-t", str(d),
                       *_enc(18), out], timeout=timeout)


def _assemble(segs: list[str], durs: list[float], out: str, *, transition: float, bgm: Optional[str],
              bgm_volume: float, timeout: int) -> float:
    args: list[str] = []
    for s in segs:
        args += ffmpeg.inp(s)
    n = len(segs)
    fc: list[str] = []
    for i in range(n):
        fc.append(f"[{i}:v]settb=AVTB,setpts=PTS-STARTPTS,fps={FPS},format=yuv420p[v{i}]")
        fc.append(f"[{i}:a]asetpts=PTS-STARTPTS,aresample=44100[a{i}]")
    if n == 1:
        fc += ["[v0]null[vx]", "[a0]anull[ax]"]
        total = durs[0]
    elif transition > 0:
        offset = 0.0
        vprev, aprev = "v0", "a0"
        for i in range(1, n):
            offset += durs[i - 1] - transition
            tr = TRANSITIONS[(i - 1) % len(TRANSITIONS)]
            fc.append(f"[{vprev}][v{i}]xfade=transition={tr}:duration={transition}:offset={offset:.3f}[vx{i}]")
            fc.append(f"[{aprev}][a{i}]acrossfade=d={transition}:c1=tri:c2=tri[ax{i}]")
            vprev, aprev = f"vx{i}", f"ax{i}"
        fc += [f"[{vprev}]null[vx]", f"[{aprev}]anull[ax]"]
        total = sum(durs) - transition * (n - 1)
    else:
        fc.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vx][ax]")
        total = sum(durs)
    total = round(total, 3)
    if bgm:
        args += ffmpeg.inp(bgm, "-stream_loop", "-1")
        fo = max(total - 1.5, 0)
        fc.append(f"[{n}:a]aresample=44100,aformat=channel_layouts=stereo,atrim=duration={total},"
                  f"volume={bgm_volume},afade=t=in:d=0.6,afade=t=out:st={fo:.2f}:d=1.5[bg]")
        fc.append("[ax][bg]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]")
    else:
        fc.append("[ax]anull[aout]")
    ffmpeg.run(args + ["-filter_complex", ";".join(fc), "-map", "[vx]", "-map", "[aout]", "-t", str(total),
                       *_enc(23, ["-maxrate", "6M", "-bufsize", "12M", "-movflags", "+faststart"]), out],
               timeout=timeout)
    return total


def render(scenes: list[Scene], w: int, h: int, out: str, workdir: str, *, bgm: Optional[str] = None,
           bgm_volume: float = 0.8, transition: float = 0.4, timeout: int = 900) -> RenderResult:
    if not scenes:
        raise ffmpeg.FFmpegError("장면이 없습니다.")
    seg_paths, durs = [], []
    for i, sc in enumerate(scenes):
        sc.duration = max(sc.duration, transition + 0.6)
        p = os.path.join(workdir, f"seg_{i:02d}.mp4")
        _render_scene(sc, w, h, p, workdir, i, timeout)
        seg_paths.append(p)
        durs.append(sc.duration)
    try:
        total = _assemble(seg_paths, durs, out, transition=transition, bgm=bgm, bgm_volume=bgm_volume,
                          timeout=timeout)
        t_used = transition
    except ffmpeg.FFmpegError as e:
        log.warning("전환 효과 합성 실패, 단순 이어붙이기로 재시도: %s", e)
        total = _assemble(seg_paths, durs, out, transition=0, bgm=bgm, bgm_volume=bgm_volume, timeout=timeout)
        t_used = 0.0
    starts, acc = [], 0.0
    for i, d in enumerate(durs):
        starts.append(round(acc, 3))
        acc += d - (t_used if i < len(durs) - 1 else 0)
    return RenderResult(path=out, duration=total, starts=starts)


def chunk_subs(text: str, start: float, end: float, max_chars: int = 22) -> list[Sub]:
    """긴 음성 구간을 읽기 좋은 길이로 나눠 시간을 글자 수 비율로 배분."""
    words = text.split()
    chunks, cur = [], ""
    for wd in words:
        if cur and len(cur) + 1 + len(wd) > max_chars:
            chunks.append(cur)
            cur = wd
        else:
            cur = f"{cur} {wd}".strip()
    if cur:
        chunks.append(cur)
    if not chunks:
        return []
    total_chars = sum(len(c) for c in chunks)
    span = max(end - start, 0.1)
    out, t = [], start
    for c in chunks:
        dt = span * len(c) / total_chars
        out.append(Sub(round(t, 2), round(t + dt, 2), c))
        t += dt
    return out


def to_srt(entries: list[tuple[float, float, str]]) -> str:
    def ts(x: float) -> str:
        ms = int(round(max(x, 0) * 1000))
        hh, ms = divmod(ms, 3600000)
        mm, ms = divmod(ms, 60000)
        ss, ms = divmod(ms, 1000)
        return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"

    items = sorted((a, b, t) for a, b, t in entries if t.strip() and b > a)
    fixed = []
    for i, (a, b, t) in enumerate(items):  # 다음 자막과 겹치지 않게
        if i + 1 < len(items):
            b = min(b, items[i + 1][0] - 0.05)
        if b - a >= 0.3:
            fixed.append((a, b, t))
    return "\n".join(f"{i}\n{ts(a)} --> {ts(b)}\n{t}\n" for i, (a, b, t) in enumerate(fixed, 1))
