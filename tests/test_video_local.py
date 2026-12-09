"""로컬 영상 편집 테스트. FFmpeg가 필요한 테스트는 없으면 건너뛴다(Docker 안에서 실행)."""
from __future__ import annotations

import io
import os
import shutil
import subprocess

import pytest
from sqlalchemy import select

from app.media.render import chunk_subs, to_srt
from app.tasks import shortform

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg 없음")

INV = [
    {"no": 1, "kind": "image", "filename": "a.jpg", "width": 4000, "height": 3000, "duration": 0},
    {"no": 2, "kind": "video", "filename": "b.mp4", "width": 1920, "height": 1080, "duration": 6.0,
     "has_audio": True, "transcript": [[0.5, 3.0, "안녕하세요 해커톤 현장입니다"]]},
    {"no": 3, "kind": "image", "filename": "c.jpg", "width": 1080, "height": 1920, "duration": 0},
    {"no": 4, "kind": "audio", "filename": "bgm.mp3", "duration": 40.0, "has_audio": True},
]


def test_validate_fixes_plan():
    data = {"scenes": [
        {"type": "clip", "media": 2, "start": 5.5, "duration": 8, "caption": "현장"},
        {"type": "photo", "media": 2, "duration": 3},          # 잘못된 참조 → 문구 카드로 (headline 없으면 제외)
        {"type": "photo", "media": 9, "duration": 3, "caption": "없는 사진"},  # → 문구 카드
        {"type": "text", "headline": "참가 신청", "duration": 20},
    ], "aspects": ["9:16", "16:9", "1:1"], "bgm": None}
    c = shortform.validate(data, INV, {"title": "해커톤"})
    clip = c["scenes"][0]
    assert clip["start"] == 5.0 and clip["duration"] == 1.0          # 영상 길이 안으로 보정
    assert c["scenes"][1]["type"] == "text" and c["scenes"][1]["headline"] == "없는 사진"
    assert c["scenes"][2]["duration"] == 5.0                          # 문구 카드 최대 5초
    used = {s.get("media") for s in c["scenes"]}
    assert {1, 3} <= used                                             # 안 쓴 사진은 뒤에 추가
    assert c["aspects"] == ["9:16", "16:9"]
    assert c["bgm"] == 4                                              # 오디오 1개면 자동 배경음악
    assert c["use_speech_subtitles"] is True and c["keep_audio"] is True


def test_validate_length_cap(monkeypatch):
    monkeypatch.setenv("VIDEO_MAX_SEC", "15")
    from app import config

    config.reload_settings()
    data = {"scenes": [{"type": "text", "headline": f"문구{i}", "duration": 5} for i in range(10)]}
    c = shortform.validate(data, [], {})
    assert shortform.estimated_duration(c) <= 15.5


def test_validate_no_media_uses_key_points():
    c = shortform.validate({"scenes": []}, [], {"key_points": ["모집 중", "12월 20일"]})
    assert [s["headline"] for s in c["scenes"]] == ["모집 중", "12월 20일"]


def test_chunk_and_srt():
    subs = chunk_subs("안녕하세요 여러분 오늘은 소프트웨어학과 해커톤 현장에 나와 있습니다", 1.0, 5.0, max_chars=12)
    assert len(subs) >= 3 and subs[0].start == 1.0 and abs(subs[-1].end - 5.0) < 0.05
    srt = to_srt([(0.2, 2.0, "첫 자막"), (2.5, 4.0, "둘째")])
    assert "00:00:00,200 --> 00:00:02,000" in srt and "2\n" in srt


def test_media_attachment_signatures():
    from app.mail.types import MailAttachment
    from app.security import check_attachments

    ok = MailAttachment("v.mp4", "video/mp4", b"\x00\x00\x00\x18ftypmp42" + b"0" * 10)
    bad = MailAttachment("v2.mp4", "video/mp4", b"<html>not video</html>")
    mp3 = MailAttachment("m.mp3", "audio/mpeg", b"ID3\x04" + b"0" * 10)
    res = check_attachments([ok, bad, mp3])
    assert [a.filename for a in res.accepted] == ["v.mp4", "m.mp3"]


def test_frames_all_aspects():
    from app.media import frames

    for a in frames.ASPECTS:
        w, h = frames.canvas_size(a, 540)
        assert w % 2 == 0 and h % 2 == 0 and min(w, h) == 540
        assert frames.title_card(w, h, "SW 해커톤 참가자 모집", "부제", tag="소프트웨어학과", info="12월 20일").size == (w, h)
        assert frames.caption_overlay(w, h, "자막이 아주 길어서 두 줄로 넘어가는 경우를 확인합니다", tag="학과").mode == "RGBA"
        assert frames.end_card(w, h, "문의", "학과사무실", [("일시", "12월 20일")]).size == (w, h)


# ---------------------------------------------------------------- FFmpeg 필요

def _make_clip(path: str, seconds: int = 4, size: str = "640x360", audio: bool = True) -> bytes:
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
            f"testsrc2=size={size}:rate=30:duration={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast"]
    if audio:
        args += ["-c:a", "aac", "-shortest"]
    subprocess.run(args + [path], check=True)
    return open(path, "rb").read()


def _make_mp3(path: str) -> bytes:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "sine=frequency=330:duration=10", "-c:a", "libmp3lame", path], check=True)
    return open(path, "rb").read()


def _jpg(color=(40, 120, 160), size=(1200, 900)) -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG")
    return b.getvalue()


@pytest.fixture
def local_video(monkeypatch):
    monkeypatch.setenv("VIDEO_PROVIDER", "local")
    monkeypatch.setenv("VIDEO_RESOLUTION", "360")
    from app import config

    config.reload_settings()


@needs_ffmpeg
def test_render_basic(tmp_path):
    from app.media.render import Scene, Sub, render
    from app.media import ffmpeg, frames

    w, h = frames.canvas_size("9:16", 360)
    clip = str(tmp_path / "c.mp4")
    _make_clip(clip, 3)
    still = str(tmp_path / "s.png")
    frames.title_card(w, h, "제목").save(still)
    plate = str(tmp_path / "p.png")
    frames.photo_plate(_jpg(), w, h).save(plate)
    scenes = [
        Scene(kind="still", duration=2, path=still),
        Scene(kind="photo", duration=2, path=plate, caption="사진 자막", tag="학과"),
        Scene(kind="clip", duration=3, path=clip, keep_audio=True, clip_has_audio=True, clip_fit="blur",
              subs=[Sub(0.2, 1.4, "첫 자막"), Sub(1.5, 2.8, "둘째 자막")], tag="학과"),
    ]
    out = str(tmp_path / "out.mp4")
    res = render(scenes, w, h, out, str(tmp_path), bgm=None)
    info = ffmpeg.probe(out)
    assert (info.width, info.height) == (w, h)
    assert abs(info.duration - (7 - 0.8)) < 0.4 and info.has_audio
    assert res.starts == [0.0, 1.6, 3.2]


@needs_ffmpeg
def test_local_video_flow(fake_llm, local_video, tmp_path):
    from app import worker
    from app.db import session_scope
    from app.mail.local import inject_local_mail
    from app.media import ffmpeg
    from app.models import Artifact, LocalMessage, OutboxMail, Request, RequestStatus as RS, VideoJob

    clip = _make_clip(str(tmp_path / "clip.mp4"), 4)
    mp3 = _make_mp3(str(tmp_path / "bgm.mp3"))
    mid = inject_local_mail(sender="staff@dongseo.ac.kr", subject="[영상] 해커톤 현장 스케치",
                            body="첨부 사진·영상으로 릴스 만들어 주세요. 12월 20일 공학관",
                            attachments=[("photo.jpg", "image/jpeg", _jpg()), ("clip.mp4", "video/mp4", clip),
                                         ("bgm.mp3", "audio/mpeg", mp3)])
    worker.tick()
    with session_scope() as s:
        thread = s.scalar(select(LocalMessage.thread_id).where(LocalMessage.message_id == mid))
        req = s.scalar(select(Request).where(Request.thread_id == thread))
        assert req.status == RS.AWAITING_APPROVAL, req.error
        vids = list(s.scalars(select(Artifact).where(Artifact.request_id == req.id, Artifact.kind == "video")))
        assert len(vids) == 1
        p = str(tmp_path / "result.mp4")
        open(p, "wb").write(vids[0].data)
        info = ffmpeg.probe(p)
        assert (info.width, info.height) == (360, 640) and info.has_audio
        kinds = {a.kind for a in s.scalars(select(Artifact).where(Artifact.request_id == req.id))}
        assert {"video", "thumbnail", "subtitle", "input_media", "input_image"} <= kinds
        mail = s.scalar(select(OutboxMail).where(OutboxMail.request_id == req.id).order_by(OutboxMail.id.desc()))
        assert mail.kind == "draft" and "홍보 영상 시안" in mail.subject + mail.body_text
        assert len(mail.attachment_ids) == 3
        assert s.scalar(select(VideoJob.status).where(VideoJob.request_id == req.id)) == "completed"
        rid = req.id

    # 수정 요청 → 정사각 추가, v2
    inject_local_mail(sender="staff@dongseo.ac.kr", subject="Re: 해커톤", body="수정: 정사각 피드용도 만들어 주세요",
                      thread_id=thread)
    worker.tick()
    with session_scope() as s:
        req = s.get(Request, rid)
        assert req.version == 2 and req.status == RS.AWAITING_APPROVAL
        assert len(list(s.scalars(select(Artifact).where(Artifact.request_id == rid, Artifact.kind == "video")))) == 3

    inject_local_mail(sender="staff@dongseo.ac.kr", subject="Re: 해커톤", body="승인합니다", thread_id=thread)
    worker.tick()
    with session_scope() as s:
        req = s.get(Request, rid)
        assert req.status == RS.COMPLETED
        last = s.scalar(select(OutboxMail).where(OutboxMail.request_id == rid).order_by(OutboxMail.id.desc()))
        assert "영상이 확정" in last.subject + last.body_text


@needs_ffmpeg
def test_local_video_text_only(fake_llm, local_video):
    from app import worker
    from app.db import session_scope
    from app.mail.local import inject_local_mail
    from app.models import Artifact, Request, RequestStatus as RS

    inject_local_mail(sender="staff@dongseo.ac.kr", subject="[영상] 해커톤 모집",
                      body="해커톤 모집 숏폼 부탁해요. 12월 20일 공학관 101호")
    worker.tick()
    with session_scope() as s:
        req = s.scalar(select(Request).order_by(Request.id.desc()))
        assert req.status == RS.AWAITING_APPROVAL, req.error
        assert s.scalar(select(Artifact.id).where(Artifact.request_id == req.id, Artifact.kind == "video"))


@needs_ffmpeg
def test_corrupt_media_is_skipped(fake_llm, local_video):
    from app import worker
    from app.db import session_scope
    from app.mail.local import inject_local_mail
    from app.models import Event, Request, RequestStatus as RS

    bogus = b"\x00\x00\x00\x18ftypmp42" + os.urandom(2000)  # 시그니처는 맞지만 깨진 파일
    inject_local_mail(sender="staff@dongseo.ac.kr", subject="[영상] 테스트", body="12월 20일 공학관 해커톤",
                      attachments=[("broken.mp4", "video/mp4", bogus)])
    worker.tick()
    with session_scope() as s:
        req = s.scalar(select(Request).order_by(Request.id.desc()))
        assert req.status == RS.AWAITING_APPROVAL, req.error
        assert s.scalar(select(Event.id).where(Event.request_id == req.id, Event.code == "media_invalid"))


@pytest.mark.skipif(not os.getenv("WHISPER_TEST"), reason="WHISPER_TEST=1 일 때만 (모델 필요)")
def test_whisper_korean(tmp_path):
    """WHISPER_TEST_AUDIO에 한국어 음성 파일 경로를 주면 실제 받아쓰기를 확인."""
    os.environ["WHISPER_ENABLED"] = "true"
    from app import config
    from app.media import transcribe

    config.reload_settings()
    segs = transcribe.transcribe(os.environ["WHISPER_TEST_AUDIO"])
    text = transcribe.to_text(segs, with_time=False)
    print("TRANSCRIPT:", text)
    assert "동서" in text or "소프트웨어" in text


def test_poll_ignores_local_render_jobs(fake_llm):
    """로컬 렌더링 중인 작업을 Sora 폴링이 건드리면 안 된다(실제 비동기 환경 회귀 방지)."""
    from app import pipeline
    from app.db import session_scope
    from app.models import Request, VideoJob

    with session_scope() as s:
        r = Request(ticket="AX-T-1", thread_id="t", first_message_id="m", sender_email="a@dongseo.ac.kr",
                    status="video_processing")
        s.add(r)
        s.flush()
        s.add(VideoJob(request_id=r.id, provider="local", model="ffmpeg", status="in_progress"))
    pipeline.poll_video_jobs()
    with session_scope() as s:
        assert s.scalar(select(VideoJob.status)) == "in_progress"
        assert s.scalar(select(Request.status)) == "video_processing"
