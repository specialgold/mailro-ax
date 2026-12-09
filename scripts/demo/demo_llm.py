"""시연용 AI 응답 (LLM_BACKEND=scripts.demo.demo_llm:backend).

교내 ax-local에 접속할 수 없는 환경에서 시연 영상을 녹화할 때만 쓴다.
AI가 쓰는 문구(분류·편집 계획·게시 문구)만 미리 작성한 예시로 대체하고,
나머지(보안 점검·영상 편집·음성 인식·회신·승인)는 실제로 동작한다.
"""
from __future__ import annotations

import json
import re

from app.llm import LlmResult


def _purpose(sys_p: str) -> str:
    for key, p in [("접수 담당자", "classify"), ("SNS 홍보 담당자", "sns"), ("카드뉴스 기획자", "card"),
                   ("숏폼 영상 편집자", "video_edit"), ("숏폼 영상 기획자", "video_plan"),
                   ("행정 문서를 정리", "summary"), ("의도를 분류", "intent")]:
        if key in sys_p:
            return p
    return "general"


def _classify(user: str) -> dict:
    t = "general"
    for tag, tt in [("[카드뉴스]", "card_news"), ("[SNS]", "sns_post"), ("[영상]", "video"), ("[요약]", "summary")]:
        if tag in user:
            t = tt
    m = re.search(r"업무 유형을 '(\w+)'로 지정", user)
    if m:
        t = m.group(1)
    hack = "해커톤" in user
    return {
        "task_type": t,
        "title": "2026 동서 SW 해커톤" if hack else "학과 소식",
        "purpose": "해커톤 현장 분위기를 SNS로 알리기" if hack else "학과 소식 홍보",
        "event_date": "2026년 12월 20일(토)" if "12월 20일" in user else "",
        "location": "공학관 101호" if "공학관" in user else "",
        "target": "소프트웨어학과 재학생" if "재학생" in user else "",
        "organizer": "소프트웨어학과",
        "contact": "",
        "key_points": ["24시간 동안 아이디어를 서비스로", "팀별 AI 서비스 개발", "내년에도 계속되는 해커톤"],
        "channels": ["instagram"], "tone": "밝고 경쾌하게", "missing": [],
    }


def _video_edit(user: str) -> dict:
    inv = {name: int(no) for no, kind, name in re.findall(r"^(\d+)\. (사진|영상|오디오) — (\S+)", user, re.M)}
    def no(prefix: str):
        return next((v for k, v in inv.items() if k.startswith(prefix)), None)
    scenes = []
    if no("사진_해커톤"):
        scenes.append({"type": "photo", "media": no("사진_해커톤"), "duration": 3.5, "caption": "24시간, 아이디어가 서비스가 되는 곳"})
    if no("영상_인터뷰"):
        scenes.append({"type": "clip", "media": no("영상_인터뷰"), "start": 0, "duration": 8.5, "caption": ""})
    if no("영상_코딩"):
        scenes.append({"type": "clip", "media": no("영상_코딩"), "start": 0.5, "duration": 4, "caption": "밤새 이어진 코딩"})
    if no("사진_캠퍼스"):
        scenes.append({"type": "photo", "media": no("사진_캠퍼스"), "duration": 3, "caption": "동서대학교 소프트웨어학과"})
    scenes.append({"type": "text", "headline": "내년에도 만나요!", "body": "2027 해커톤에서 기다릴게요", "duration": 2.5})
    return {
        "concept": "현장 사진과 인터뷰로 해커톤의 열기를 20초 안에 전하는 세로형 릴스",
        "title": "2026 동서 SW 해커톤", "subtitle": "24시간의 기록",
        "scenes": scenes,
        "ending": {"title": "내년에도 만나요!", "body": "소프트웨어학과 해커톤"},
        "bgm": no("배경음악"), "keep_audio": True, "use_speech_subtitles": True, "aspects": ["9:16"],
        "upload_caption": "24시간 동안 아이디어를 서비스로! 2026 동서 SW 해커톤 현장을 전합니다. 참가한 모든 팀 수고 많으셨습니다 👏",
        "hashtags": ["#동서대학교", "#소프트웨어학과", "#해커톤", "#SW해커톤", "#대학생활"],
    }


def _sns(user: str) -> dict:
    return {"posts": [
        {"channel": "instagram", "title": "", "text": "24시간 동안 아이디어를 서비스로! 🚀\n2026 동서 SW 해커톤 참가자를 모집합니다.\n\n📅 12월 20일(토) 10:00\n📍 공학관 101호\n👥 소프트웨어학과 재학생 2~4인 팀\n\n신청은 12월 15일까지 학과 홈페이지에서!", "hashtags": ["#동서대학교", "#해커톤", "#소프트웨어학과", "#코딩", "#대학생"]},
        {"channel": "facebook", "title": "", "text": "[소프트웨어학과] 2026 동서 SW 해커톤 참가자 모집\n\n· 일시: 12월 20일(토) 10:00 ~ 21일(일) 10:00\n· 장소: 공학관 101호\n· 대상: 소프트웨어학과 재학생(2~4인 팀)\n· 신청: 12월 15일(월)까지 학과 홈페이지\n· 문의: 소프트웨어학과 사무실", "hashtags": ["#동서대학교", "#해커톤"]},
        {"channel": "x", "title": "", "text": "24시간 동안 아이디어를 서비스로! 2026 동서 SW 해커톤 참가자 모집, 12/20 공학관 101호. 신청은 12/15까지", "hashtags": ["#해커톤"]},
    ], "thumbnail_text": "SW 해커톤 모집", "check_points": ["신청 마감일(12/15)이 맞는지 확인"]}


def _card(user: str) -> dict:
    return {"cover": {"title": "2026 동서 SW 해커톤", "subtitle": "24시간, 아이디어를 서비스로"},
            "slides": [{"title": "무엇을 하나요?", "body": "팀별로 캠퍼스 생활을 편리하게\n만드는 AI 서비스를 개발합니다."},
                       {"title": "누가 참가하나요?", "body": "소프트웨어학과 재학생\n2~4인 팀으로 신청"},
                       {"title": "무엇을 받나요?", "body": "대상·최우수상·우수상 시상\n식사와 간식 제공"}],
            "closing": {"title": "지금 신청하세요", "body": "12월 15일(월)까지 학과 홈페이지"},
            "caption": "2026 동서 SW 해커톤 참가자를 모집합니다.", "hashtags": ["#동서대학교", "#해커톤", "#소프트웨어학과"]}


def _summary(user: str) -> dict:
    return {"summary": "12월 학과 회의에서 졸업작품 전시회, 신입생 OT, 실습실 PC 교체 일정을 확정했습니다.",
            "key_points": ["졸업작품 전시회 12/18 공학관 로비", "신입생 OT 2/24 예정", "실습실 PC 1월 교체"],
            "decisions": ["실습실 PC 교체 예산 승인"],
            "action_items": [{"owner": "김교수", "task": "전시회 포스터 시안 공유", "due": "12/12"},
                             {"owner": "박조교", "task": "OT 조교 지원자 모집", "due": ""},
                             {"owner": "행정실 최선생", "task": "PC 설치 업체 일정 조율", "due": "1월"}]}


def backend(messages, max_tokens, temperature, json_mode):
    sys_p, user = messages[0]["content"], messages[1]["content"]
    p = _purpose(sys_p)
    if p == "general":
        text = "요청하신 문안입니다.\n\n(시연용 예시 응답)"
    elif p == "intent":
        text = json.dumps({"intent": "revise" if re.search(r"수정|바꿔|줄여", user) else "other"})
    else:
        data = {"classify": _classify, "video_edit": _video_edit, "sns": _sns, "card": _card,
                "summary": _summary}.get(p, _summary)(user)
        text = json.dumps(data, ensure_ascii=False)
    return LlmResult(text=text, prompt_tokens=len(sys_p + user) // 2, completion_tokens=len(text) // 2)
