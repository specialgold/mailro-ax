"""사용 설명서 콘텐츠: 요청 양식, 예시 주제글, 회신 명령어, 테스트 키트.

메인 화면(/)과 관리자 시뮬레이터가 같은 내용을 쓴다.
"""
from __future__ import annotations

import io
import os
import zipfile
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

SAMPLES_DIR = Path(__file__).resolve().parent / "static" / "samples"

# 요청 유형별 빈 양식 + 예시
FORMS: list[dict] = [
    {
        "key": "sns",
        "name": "SNS 게시 문구",
        "tag": "[SNS]",
        "result": "인스타그램·페이스북·X 등 채널별 게시 문구, 해시태그, 썸네일 문구 시안",
        "attach": "선택 — 행사 안내문(docx·pdf·hwpx) 첨부 시 내용을 읽어서 반영",
        "subject": "[SNS] (행사명 또는 소식 제목)",
        "body": "행사명:\n일시:\n장소:\n대상:\n주요 내용:\n신청 방법:\n문의:\n게시 채널: 인스타그램, 페이스북, X (카카오톡 채널, 블로그, 홈페이지 중 선택)\n원하는 분위기: (예: 친근하게 / 공식적으로)",
        "ex_subject": "[SNS] 2026 동서 SW 해커톤 참가자 모집",
        "ex_body": "행사명: 2026 동서 SW 해커톤\n일시: 2026년 12월 20일(토) 10:00 ~ 21일(일) 10:00\n장소: 공학관 101호\n대상: 소프트웨어학과 재학생 (2~4인 팀)\n주요 내용: 24시간 동안 캠퍼스 생활을 편리하게 만드는 AI 서비스 개발, 식사·간식 제공\n시상: 대상 1팀, 최우수상 1팀, 우수상 2팀\n신청 방법: 12월 15일(월)까지 학과 홈페이지 신청서 제출\n문의: 소프트웨어학과 사무실\n게시 채널: 인스타그램, 페이스북, X\n원하는 분위기: 밝고 친근하게",
        "ex_files": ["문서_해커톤안내.docx"],
    },
    {
        "key": "card",
        "name": "카드뉴스",
        "tag": "[카드뉴스]",
        "result": "장별 문구 + 1080×1350 카드뉴스 이미지(PNG) 4~7장 + 게시 본문",
        "attach": "선택 — 사진 1장을 첨부하면 표지 배경으로 사용",
        "subject": "[카드뉴스] (주제)",
        "body": "주제:\n일시:\n장소:\n대상:\n전달할 핵심 내용 (3~5개):\n- \n- \n- \n문의:\n원하는 장수: (예: 5장)",
        "ex_subject": "[카드뉴스] 컴퓨터공학부 학생팀 AI 경진대회 최우수상 수상",
        "ex_body": "주제: 학생팀 수상 소식\n대회: 2026 대학생 AI 경진대회\n수상: 최우수상 (팀명: 메일봇)\n작품: 이메일 기반 업무 자동화 서비스\n시상일: 12월 5일\n전달할 핵심 내용:\n- 전국 120개 팀 중 최우수상\n- 교내 홍보 업무를 이메일로 자동화하는 아이디어\n- 지도교수와 함께 1학기 동안 개발\n원하는 장수: 5장",
        "ex_files": ["사진_시상식.jpg"],
    },
    {
        "key": "video",
        "name": "SNS 숏폼 영상",
        "tag": "[영상]",
        "result": "릴스·쇼츠용 MP4 (세로/정사각/가로), 썸네일, 자막 파일(SRT). 영상 속 말소리는 자동 자막",
        "attach": "사진 여러 장, 짧은 영상(mp4·mov), 배경음악(mp3, 저작권 없는 음원) — 메일 전체 25MB 이하",
        "subject": "[영상] (주제)",
        "body": "주제:\n길이: 20초 (15~60초)\n비율: 세로(릴스·쇼츠) / 정사각(피드) / 가로(유튜브) 중 선택, 최대 2개\n분위기: (예: 밝고 경쾌하게)\n꼭 넣을 문구:\n마지막 화면 문구:\n일시·장소·문의: (선택)",
        "ex_subject": "[영상] 해커톤 현장 스케치 숏폼",
        "ex_body": "주제: 2026 동서 SW 해커톤 현장 스케치\n길이: 20초\n비율: 세로(릴스), 정사각(피드)\n분위기: 밝고 경쾌하게\n꼭 넣을 문구: 24시간 동안 아이디어를 서비스로\n마지막 화면 문구: 내년에도 만나요!\n일시·장소: 12월 20일, 공학관 101호\n첨부한 사진·영상을 모두 써 주시고, 인터뷰 영상은 음성 자막을 넣어 주세요.",
        "ex_files": ["사진_해커톤현장.jpg", "사진_캠퍼스.jpg", "영상_인터뷰_세로_음성.mp4", "영상_코딩화면_가로.mp4",
                     "배경음악_밝은분위기.mp3"],
    },
    {
        "key": "summary",
        "name": "문서·회의록 요약",
        "tag": "[요약]",
        "result": "핵심 요약, 결정 사항, 담당자별 후속 업무(기한 포함)",
        "attach": "요약할 문서(txt·pdf·docx·hwpx·pptx·xlsx) 또는 회의 녹음(mp3·m4a·wav)",
        "subject": "[요약] (문서/회의 이름)",
        "body": "요약할 내용: (본문에 붙여넣거나 파일 첨부)\n원하는 형식: 회의록 / 3줄 요약 / 할 일 목록\n특히 정리할 부분: (선택)",
        "ex_subject": "[요약] 12월 학과 회의 정리",
        "ex_body": "첨부한 회의 메모를 회의록 형식으로 정리해 주세요.\n담당자별 할 일과 기한을 꼭 뽑아 주세요.",
        "ex_files": ["문서_회의메모.txt"],
    },
    {
        "key": "qa",
        "name": "일반 문의·글쓰기",
        "tag": "[문의]",
        "result": "요청한 글 초안 또는 답변",
        "attach": "선택 — 참고 자료",
        "subject": "[문의] (요청 내용)",
        "body": "요청 내용:\n참고할 내용:\n원하는 분량·형식:",
        "ex_subject": "[문의] 해커톤 수상팀 축하 메일 문안",
        "ex_body": "요청 내용: 해커톤 대상 수상팀에게 보낼 학과장 명의 축하 메일 문안\n참고할 내용: 팀명 '캠퍼스봇', 작품은 AI 기반 강의실 예약 서비스\n원하는 분량·형식: 5문장 내외, 공식적이지만 따뜻하게",
        "ex_files": [],
    },
]

REPLY_COMMANDS: list[dict] = [
    {"text": "승인", "desc": "받은 시안을 그대로 확정"},
    {"text": "수정: ", "desc": "고칠 내용을 적어 회신 → 새 시안(v2, v3…)", "example": "수정: 문구를 더 짧게, 해시태그에 #동서대 추가"},
    {"text": "수정: 15초로 줄이고 정사각 피드용도 만들어 주세요", "desc": "영상 수정 예시"},
    {"text": "그대로 진행", "desc": "보완 요청을 받았을 때 추가 정보 없이 진행"},
    {"text": "도움말", "desc": "새 메일 제목에 쓰면 사용법을 회신"},
]

SAMPLE_INFO: dict[str, str] = {
    "사진_해커톤현장.jpg": "가로 사진 · 카드뉴스 배경/영상 소재",
    "사진_캠퍼스.jpg": "세로 사진 · 영상 소재",
    "사진_시상식.jpg": "가로 사진 · 수상 소식 카드뉴스",
    "영상_인터뷰_세로_음성.mp4": "세로 영상 13초 · 합성 음성 → 자동 자막 확인",
    "영상_코딩화면_가로.mp4": "가로 영상 6초 · 무음 → 비율 변환 확인",
    "배경음악_밝은분위기.mp3": "직접 합성한 배경음악 17초",
    "문서_해커톤안내.docx": "행사 안내문 · SNS/카드뉴스 첨부용",
    "문서_회의메모.txt": "가상 회의 메모 · 요약 테스트용",
}


def sample_files() -> list[dict]:
    out = []
    if not SAMPLES_DIR.is_dir():
        return out
    for name in SAMPLE_INFO:
        p = SAMPLES_DIR / name
        if p.is_file():
            ext = p.suffix.lower()
            kind = ("사진" if ext in {".jpg", ".png"} else "영상" if ext == ".mp4" else
                    "음악" if ext == ".mp3" else "문서")
            poster = SAMPLES_DIR / "posters" / (p.stem + ".jpg")
            out.append({"name": name, "desc": SAMPLE_INFO[name], "size": p.stat().st_size, "kind": kind,
                        "url": "/static/samples/" + quote(name),
                        "poster": "/static/samples/posters/" + quote(poster.name) if poster.is_file() else ""})
    return out


def sample_path(name: str) -> Path | None:
    """화이트리스트에 있는 샘플만 반환(경로 조작 방지)."""
    if name not in SAMPLE_INFO:
        return None
    p = SAMPLES_DIR / name
    return p if p.is_file() else None


@lru_cache(maxsize=1)
def kit_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sample_files():
            z.write(SAMPLES_DIR / f["name"], arcname=f["name"])
        guide = ["메일로AX 테스트 키트 (모든 파일은 테스트용으로 직접 생성한 가상 자료입니다)", ""]
        for form in FORMS:
            guide += [f"■ {form['name']}", f"제목: {form['ex_subject']}", form["ex_body"]]
            if form["ex_files"]:
                guide.append("첨부: " + ", ".join(form["ex_files"]))
            guide.append("")
        z.writestr("예시_메일_본문.txt", "\n".join(guide))
    return buf.getvalue()


def mail_links(address: str, subject: str, body: str) -> dict[str, str]:
    if not address:
        return {"mailto": "", "gmail": ""}
    return {
        "mailto": f"mailto:{address}?subject={quote(subject)}&body={quote(body.replace(chr(10), chr(13) + chr(10)))}",
        "gmail": (f"https://mail.google.com/mail/?view=cm&fs=1&to={quote(address)}&su={quote(subject)}"
                  f"&body={quote(body)}"),
    }


def forms_with_links(address: str) -> list[dict]:
    out = []
    for f in FORMS:
        out.append({**f, "links": mail_links(address, f["subject"], f["body"]),
                    "ex_links": mail_links(address, f["ex_subject"], f["ex_body"])})
    return out
