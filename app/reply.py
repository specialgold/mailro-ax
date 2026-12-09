"""회신 메일 본문(텍스트 + HTML) 작성."""
from __future__ import annotations

import html
from typing import Any, Optional

from .config import settings
from .models import Request, TaskType

Section = tuple[str, str]  # (제목, 본문 텍스트)


def _esc(s: str) -> str:
    return html.escape(s or "").replace("\n", "<br>")


def render(title: str, sections: list[Section], *, ticket: str = "", notice: str = "",
           preformatted: Optional[set[int]] = None) -> tuple[str, str]:
    name = settings.service_name
    pre = preformatted or set()
    # --- text
    t = [f"[{name}] {title}"]
    if ticket:
        t.append(f"접수번호: {ticket}")
    t.append("")
    for head, body in sections:
        if head:
            t.append(f"━━ {head} ━━")
        t.append(body.strip())
        t.append("")
    if notice:
        t.append(f"※ {notice}")
    t.append(f"\n— {name} (자동 회신 메일)")
    text = "\n".join(t)

    # --- html (메일 클라이언트 호환을 위해 인라인 스타일)
    blocks = []
    for i, (head, body) in enumerate(sections):
        h = f'<div style="font-size:13px;font-weight:700;color:#0F4C5C;margin:0 0 8px">{_esc(head)}</div>' if head else ""
        if i in pre:
            b = ('<div style="white-space:pre-wrap;background:#F6F4EE;border-radius:8px;padding:14px 16px;'
                 f'font-size:14px;line-height:1.65;color:#1E293B">{html.escape(body.strip())}</div>')
        else:
            b = f'<div style="font-size:14px;line-height:1.7;color:#1E293B">{_esc(body.strip())}</div>'
        blocks.append(f'<div style="margin:0 0 22px">{h}{b}</div>')
    ticket_html = (f'<div style="font-size:12px;color:#64748B;margin-top:4px">접수번호 {html.escape(ticket)}</div>'
                   if ticket else "")
    notice_html = (f'<div style="font-size:12px;color:#64748B;border-top:1px solid #E2E8F0;padding-top:12px;'
                   f'margin-top:8px">※ {_esc(notice)}</div>' if notice else "")
    body_html = f"""<!doctype html><html><body style="margin:0;padding:0;background:#ffffff">
<div style="max-width:640px;margin:0 auto;padding:24px 20px;font-family:-apple-system,'Apple SD Gothic Neo','Malgun Gothic',sans-serif">
<div style="border-left:4px solid #F2B134;padding-left:12px;margin-bottom:22px">
<div style="font-size:12px;font-weight:700;color:#0F4C5C;letter-spacing:.02em">{html.escape(name)}</div>
<div style="font-size:19px;font-weight:700;color:#0F172A;margin-top:2px">{html.escape(title)}</div>{ticket_html}
</div>
{''.join(blocks)}
{notice_html}
<div style="font-size:11px;color:#94A3B8;margin-top:18px">이 메일은 {html.escape(name)}가 자동으로 보낸 회신입니다. 이 메일에 회신하면 같은 요청으로 이어집니다.</div>
</div></body></html>"""
    return text, body_html


AI_NOTICE = "AI가 작성한 초안입니다. 사실관계(일시·장소·이름 등)를 확인한 뒤 사용해 주세요."

APPROVAL_GUIDE = (
    "· 이대로 확정: 이 메일에 “승인”이라고 회신\n"
    "· 수정 요청: “수정: 고칠 내용”처럼 회신 (예: 수정: 문구를 더 짧게, 해시태그에 #동서대 추가)"
)


def help_mail() -> tuple[str, str]:
    name = settings.service_name
    return render(f"{name} 사용 안내", [
        ("이렇게 요청하세요", "이 주소로 메일을 보내면 AI가 처리해서 같은 메일 대화로 회신합니다.\n"
                         "제목 앞에 아래 태그를 붙이면 더 빠르고 정확하게 처리됩니다."),
        ("요청 유형", "[SNS] 인스타그램·페이스북·X 게시 문구와 해시태그\n"
                  "[카드뉴스] 카드뉴스 문구 + 이미지(PNG) 시안, 사진을 첨부하면 표지 배경으로 사용\n"
                  "[영상] 사진·짧은 영상·배경음악을 첨부하면 SNS 숏폼(세로/정사각/가로)으로 편집, 음성은 자동 자막\n"
                  "[요약] 문서·회의록 요약, 결정사항·후속업무 정리 (회의 녹음 파일도 가능)\n"
                  "[문의] 그 밖의 글쓰기·업무 도움"),
        ("요청 예시", "제목: [카드뉴스] 2026 SW 해커톤 참가자 모집\n"
                  "본문: 일시 12월 20일(토) 10시, 장소 공학관 101호, 대상 재학생, 상금 총 300만원, 문의 학과사무실"),
        ("첨부 가능 파일", "문서: txt, md, csv, pdf, docx, hwpx, pptx, xlsx (파일당 최대 "
                      f"{settings.max_attachment_mb:.0f}MB)\n사진: png, jpg, webp\n"
                      f"영상·음성: mp4, mov, webm, mp3, m4a, wav (파일당 최대 {settings.max_media_mb:.0f}MB, "
                      "메일 전체 25MB 이내)\n실행파일·압축파일·매크로 문서는 보안상 처리하지 않습니다."),
        ("개인정보", "주민등록번호·카드번호·계좌번호가 포함된 요청은 처리하지 않습니다. 휴대전화번호는 자동으로 가립니다."),
    ])


def need_info(req: Request, missing: list[str]) -> tuple[str, str]:
    items = "\n".join(f"· {m}" for m in missing)
    return render("추가 정보가 필요합니다", [
        ("", f"요청을 접수했습니다({req.task_label}). 더 정확한 결과물을 위해 아래 정보를 이 메일에 회신해 주세요."),
        ("필요한 정보", items),
        ("", "정보 없이 진행하려면 “그대로 진행”이라고 회신해 주세요."),
    ], ticket=req.ticket)


def blocked(req: Optional[Request], reason: str, guide: str = "") -> tuple[str, str]:
    secs: list[Section] = [("", f"요청을 처리하지 못했습니다.\n사유: {reason}")]
    if guide:
        secs.append(("조치 방법", guide))
    return render("요청을 처리할 수 없습니다", secs, ticket=req.ticket if req else "")


def attachment_notice(rejected: list[tuple[str, str]]) -> Optional[Section]:
    if not rejected:
        return None
    return ("처리하지 않은 첨부파일", "\n".join(f"· {fn} — {why}" for fn, why in rejected))


def draft(req: Request, task_type: str, body_text: str, version: int, *, extra: list[Section] | None = None,
          attachments_note: str = "", pii_masked: bool = False, video_ready: bool = False) -> tuple[str, str]:
    title = {
        TaskType.SNS_POST: "SNS 게시 문구 시안",
        TaskType.CARD_NEWS: "카드뉴스 시안",
        TaskType.VIDEO: "홍보 영상 시안" if video_ready else "홍보 영상 기획안",
    }.get(task_type, "결과물 시안")
    secs: list[Section] = [(f"시안 v{version}", body_text)]
    if attachments_note:
        secs.append(("첨부", attachments_note))
    secs += extra or []
    if task_type == TaskType.VIDEO and video_ready:
        guide = ("· 이대로 확정: “승인”이라고 회신\n"
                 "· 수정 요청: “수정: 고칠 내용”처럼 회신\n"
                 "  예) 수정: 15초로 줄여 주세요 / 2번 장면 자막을 ‘지금 신청하세요’로 / 가로형(16:9)도 만들어 주세요")
    elif task_type == TaskType.VIDEO:
        guide = ("· 이 기획안으로 영상 제작: “승인”이라고 회신 (AI 영상 생성에는 수 분이 걸립니다)\n"
                 "· 수정 요청: “수정: 고칠 내용”처럼 회신")
    else:
        guide = APPROVAL_GUIDE
    secs.append(("다음 단계", guide))
    if pii_masked:
        secs.append(("개인정보 보호", "요청에 포함된 휴대전화번호 등은 가린 뒤 AI에 전달했습니다."))
    return render(f"{title} (v{version})", secs, ticket=req.ticket, notice=AI_NOTICE, preformatted={0})


def result(req: Request, title: str, body_text: str, *, extra: list[Section] | None = None,
           pii_masked: bool = False) -> tuple[str, str]:
    secs: list[Section] = [("", body_text)]
    secs += extra or []
    secs.append(("추가 요청", "보완이 필요하면 “수정: 내용”으로 회신해 주세요."))
    if pii_masked:
        secs.append(("개인정보 보호", "요청에 포함된 휴대전화번호 등은 가린 뒤 AI에 전달했습니다."))
    return render(title, secs, ticket=req.ticket, notice=AI_NOTICE, preformatted={0})


def approved(req: Request, version: int, video: bool = False) -> tuple[str, str]:
    if video:
        return render("영상이 확정되었습니다", [
            ("", f"영상 시안 v{version}을 최종본으로 확정했습니다. 이전 메일에 첨부된 MP4를 그대로 게시하시면 됩니다."),
            ("게시 팁", "자막 파일(SRT)은 유튜브 등에서 자막으로 올릴 수 있고, 썸네일(JPG)은 커버 이미지로 쓰세요."),
        ], ticket=req.ticket)
    return render("시안이 확정되었습니다", [
        ("", f"시안 v{version}을 최종본으로 확정했습니다. 처리 이력에 승인자와 시각이 기록되었습니다."),
        ("안내", "SNS 자동 게시는 공식 API 연동 계정 등록 후 제공될 예정입니다. 현재는 확정본을 직접 게시해 주세요."),
    ], ticket=req.ticket)


def video_started(req: Request, seconds: int) -> tuple[str, str]:
    return render("영상 제작을 시작했습니다", [
        ("", f"승인된 기획안으로 {seconds}초 영상을 제작 중입니다. 보통 2~10분 정도 걸리며, 완료되면 이 메일 대화로 보내드립니다."),
    ], ticket=req.ticket)


def video_done(req: Request, *, attached: bool, link: str = "") -> tuple[str, str]:
    if attached:
        body = "완성된 영상(MP4)과 자막 파일(SRT)을 첨부했습니다.\n자막은 SNS 업로드 시 자막 파일로 올리거나 편집 도구에서 사용하세요."
    else:
        body = f"영상 용량이 커서 첨부 대신 내려받기 링크로 보내드립니다.\n{link}\n자막 파일(SRT)은 첨부했습니다."
    return render("홍보 영상이 완성되었습니다", [("", body)], ticket=req.ticket, notice=AI_NOTICE)


def video_failed(req: Request, reason: str) -> tuple[str, str]:
    return render("영상 제작에 실패했습니다", [
        ("", f"사유: {reason}\n기획안을 수정해 다시 요청하시려면 “수정: 내용”으로 회신해 주세요. 담당자에게도 알림이 기록되었습니다."),
    ], ticket=req.ticket)


def video_unavailable(req: Request, reason: str) -> tuple[str, str]:
    return render("영상 제작을 진행할 수 없습니다", [
        ("", f"{reason}\n기획안(장면 구성·자막)은 승인 상태로 저장되었습니다."),
    ], ticket=req.ticket)


def status(req: Request) -> tuple[str, str]:
    return render("요청을 처리하고 있습니다", [
        ("", f"현재 상태: {req.status_label}\n완료되면 이 메일 대화로 알려드리겠습니다."),
    ], ticket=req.ticket)


def failure(req: Request) -> tuple[str, str]:
    return render("처리 중 오류가 발생했습니다", [
        ("", "일시적인 오류로 요청을 완료하지 못했습니다. 담당자에게 알림이 기록되었으며, 잠시 후 같은 메일을 다시 보내주시면 재처리됩니다."),
    ], ticket=req.ticket)


def summarize_fields(fields: dict[str, Any]) -> str:
    rows = [(lbl, fields.get(k)) for k, lbl in
            (("title", "제목"), ("event_date", "일시"), ("location", "장소"), ("target", "대상"), ("contact", "문의"))
            if fields.get(k)]
    return "\n".join(f"{a}: {b}" for a, b in rows)
