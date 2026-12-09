from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setenv("MAIL_TRANSPORT", "local")
    monkeypatch.setenv("WORKER_ENABLED", "false")
    monkeypatch.setenv("ADMIN_DEV_MODE", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("VIDEO_OPENAI_API_KEY", "test-video")
    monkeypatch.setenv("ALLOWED_DOMAINS", "dongseo.ac.kr")
    monkeypatch.setenv("VIDEO_DAILY_LIMIT", "2")
    monkeypatch.setenv("BACKGROUND_SYNC", "true")
    monkeypatch.setenv("VIDEO_PROVIDER", "openai")
    monkeypatch.setenv("WHISPER_ENABLED", "false")
    from app import config, db, session

    config.reload_settings()
    db.reset_engine()
    session.reset()
    db.init_db()
    yield
    db.reset_engine()


class FakeLLM:
    def __init__(self):
        self.calls: list[str] = []
        self.fail_next = 0

    def __call__(self, messages, max_tokens, temperature, json_mode):
        from app.llm import LlmResult

        if self.fail_next:
            self.fail_next -= 1
            raise RuntimeError("fake outage")
        sys_p, user = messages[0]["content"], messages[1]["content"]
        purpose = self._purpose(sys_p)
        self.calls.append(purpose)
        out = getattr(self, "_" + purpose)(user)
        text = out if isinstance(out, str) else "<think>hmm</think>```json\n" + json.dumps(out, ensure_ascii=False) + "\n```"
        return LlmResult(text=text, prompt_tokens=len(sys_p + user) // 2, completion_tokens=len(text) // 2)

    @staticmethod
    def _purpose(sys_p: str) -> str:
        for key, p in [("접수 담당자", "classify"), ("SNS 홍보 담당자", "sns"), ("카드뉴스 기획자", "card"),
                       ("숏폼 영상 편집자", "video_edit"),
                       ("숏폼 영상 기획자", "video"), ("행정 문서를 정리", "summary"), ("의도를 분류", "intent")]:
            if key in sys_p:
                return p
        return "general"

    def _classify(self, user):
        t = "general"
        for tag, tt in [("[카드뉴스]", "card_news"), ("[SNS]", "sns_post"), ("[영상]", "video"), ("[요약]", "summary")]:
            if tag in user:
                t = tt
        forced = re.search(r"업무 유형을 '(\w+)'로 지정", user)
        if forced:
            t = forced.group(1)
        missing = []
        if "특강" in user and "일시" not in user and "12월 18일" not in user:
            missing = ["행사 일시", "장소"]
        return {"task_type": t, "title": "SW 해커톤" if "해커톤" in user else "학과 소식", "purpose": "홍보",
                "event_date": "12월 20일" if "20일" in user else ("12월 18일" if "18일" in user else ""),
                "location": "공학관 101호" if "공학관" in user else "", "target": "재학생", "organizer": "소프트웨어학과",
                "contact": "", "key_points": ["핵심1", "핵심2"], "channels": ["instagram", "x"], "tone": "",
                "missing": missing}

    def _sns(self, user):
        return {"posts": [
            {"channel": "instagram", "title": "", "text": "해커톤에 참가하세요! 연락처 010-1234-5678", "hashtags": ["#해커톤", "동서대"]},
            {"channel": "x", "title": "", "text": "가" * 300, "hashtags": ["#SW"]},
        ], "thumbnail_text": "해커톤 모집", "check_points": ["일시 확인"]}

    def _card(self, user):
        return {"cover": {"title": "2026 SW 해커톤", "subtitle": "아이디어를 코드로"},
                "slides": [{"title": "무엇을?", "body": "24시간 동안 팀으로 서비스를 만듭니다."},
                           {"title": "누가?", "body": "소프트웨어학과 재학생\n2~4인 팀"},
                           {"title": "어떻게?", "body": "학과 홈페이지에서 신청"}],
                "closing": {"title": "지금 신청하세요", "body": "12월 15일까지"},
                "caption": "해커톤 참가자 모집", "hashtags": ["#해커톤"]}

    def _video(self, user):
        return {"concept": "밝은 캠퍼스", "scenes": [{"start": 0, "end": 4, "visual": "캠퍼스", "caption": "코딩캠프"},
                                                     {"start": 4, "end": 8, "visual": "노트북", "caption": "지금 신청"}],
                "sora_prompt": "A bright modern university campus in winter, students coding on laptops.",
                "upload_caption": "코딩캠프 모집", "hashtags": ["#코딩캠프"]}

    def _video_edit(self, user):
        import re as _re

        nums = [int(n) for n in _re.findall(r"^(\d+)\. (?:사진|영상)", user, _re.M)]
        audio = [int(n) for n in _re.findall(r"^(\d+)\. 오디오", user, _re.M)]
        scenes = []
        for n in nums:
            kind = "clip" if f"{n}. 영상" in user else "photo"
            scenes.append({"type": kind, "media": n, "start": 0, "duration": 2.5, "caption": f"장면 {n}"})
        scenes.append({"type": "text", "headline": "내년에도 만나요", "body": "", "duration": 2})
        aspects = ["9:16", "1:1"] if "정사각" in user else ["9:16"]
        if "15초" in user:
            scenes = scenes[:2]
        return {"concept": "현장 스케치", "title": "SW 해커톤", "subtitle": "24시간의 기록", "scenes": scenes,
                "ending": {"title": "내년에도 만나요", "body": "소프트웨어학과"}, "bgm": audio[0] if audio else None,
                "keep_audio": True, "use_speech_subtitles": True, "aspects": aspects,
                "upload_caption": "해커톤 현장", "hashtags": ["#해커톤"]}

    def _summary(self, user):
        return {"summary": "학과 회의 요약입니다.", "key_points": ["전시회"], "decisions": ["예산 승인"],
                "action_items": [{"owner": "김교수", "task": "포스터 제작", "due": "12/12"}]}

    def _intent(self, user):
        return {"intent": "revise" if "바꿔" in user else "other"}

    def _general(self, user):
        return "답변입니다."


class FakeVideo:
    def __init__(self):
        self.jobs = {}
        self.fail = False

    def submit(self, prompt, seconds, size, model):
        jid = f"video_{len(self.jobs) + 1}"
        self.jobs[jid] = "in_progress"
        return jid

    def status(self, job_id):
        st = self.jobs[job_id]
        if st == "in_progress":
            self.jobs[job_id] = "failed" if self.fail else "completed"
        return st, 50, ""

    def download(self, job_id):
        return b"\x00\x00\x00\x18ftypmp42" + b"0" * 1000


@pytest.fixture
def fake_llm():
    from app import llm

    f = FakeLLM()
    llm.set_backend(f)
    yield f
    llm.set_backend(None)


@pytest.fixture
def fake_video():
    from app.tasks import video

    f = FakeVideo()
    old = video.provider()
    video.set_provider(f)
    yield f
    video.set_provider(old)
