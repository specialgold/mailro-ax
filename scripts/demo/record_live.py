"""실서버(AX 플레이그라운드) 기본 시나리오 테스트 녹화.

메인 화면(로그인 없음) → 양식에서 체험 메일함 열기 → 예시·샘플 첨부로 영상 요청 → 교내 AI 실제 처리 →
회신 확인 → 결과 영상 재생 → "승인" 답장 → 관리자 로그인 → 요청 이력·대시보드

  .venv/bin/python scripts/demo/record_live.py --base https://mailro-ax.ax.dongseo.ac.kr \
      --out demo/메일로AX_실서버_테스트.mp4
관리자 계정은 ADMIN_USERNAME / ADMIN_PASSWORD 환경변수(기본 admin / qwe123).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import record_demo as rd  # noqa: E402

FORM = "video"


def record(base: str, out_dir: str, user: str, pw: str) -> dict:
    from playwright.sync_api import sync_playwright

    host = base.split("//", 1)[-1]
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True, args=["--autoplay-policy=no-user-gesture-required"])
        ctx = browser.new_context(viewport={"width": 1600, "height": 900}, record_video_dir=out_dir,
                                  record_video_size={"width": 1600, "height": 900}, locale="ko-KR")
        ctx.add_init_script(rd.OVERLAY_JS)
        page = ctx.new_page()
        d = rd.Demo(page, base)
        d.card("AX 플레이그라운드 실서버 테스트", "메일로AX 기본 시나리오", host,
               "교내 AI(ax-local) 실제 처리 · 로그인 없이 체험 메일함 사용 · 처리 대기 구간은 빨리감기", 4000)

        # ① 메인 화면(로그인 없음)
        page.goto(base + "/")
        page.wait_for_load_state("networkidle")
        d.cap("① 로그인 없이 메인 화면에 접속합니다", "받는 주소 · 메일 양식 · 예시 주제글 · 테스트용 사진/영상 안내")
        d.wait(2200)
        d.move_to(".try-box a.btn")
        d.wait(1200)
        page.locator(f"#tab-{FORM}").scroll_into_view_if_needed()
        page.evaluate("window.scrollBy({top: -120, behavior: 'smooth'})")
        d.wait(800)
        d.cap("② 업무별 메일 양식 · 예시 주제글 · 복사 버튼", "영상 제작 양식을 선택")
        d.click(f"#tab-{FORM}", 900)
        d.click(f'#panel-{FORM} [data-mode="ex"]', 1600)
        target = f'#panel-{FORM} a[href="/try?form={FORM}"]'
        d.cap("③ “체험 메일함에서 보내기”", "이메일 계정·권한 없이 바로 체험")
        d.wait(1000)
        d.click(target, 400)

        # ② 체험 메일함 · 미리 채워진 요청 메일
        page.wait_for_selector("#c-send")
        page.evaluate(rd.OVERLAY_JS)
        d.wait(700)
        d.cap("④ 예시 본문과 샘플 사진·영상·배경음악이 채워진 새 메일", "받는 사람: 메일로AX 전용 주소")
        d.move_to("#c-subject")
        d.wait(1400)
        d.move_to("#c-body")
        page.locator("#c-body").evaluate("e => e.scrollTo({top: e.scrollHeight, behavior: 'smooth'})")
        d.wait(1600)
        d.move_to('[data-kit][aria-pressed="true"]')
        d.wait(1300)
        d.cap("⑤ 보내기", "")
        d.click("#c-send", 900)

        # ③ 처리 대기(빨리감기 구간)
        d.marks["wait_start"] = d.now()
        d.cap("⑥ 메일로AX가 처리 중", "보안 점검 → 교내 AI 요청 분류 → 편집 계획 → FFmpeg 영상 편집 · Whisper 음성 자막")
        page.wait_for_selector("article.mail iframe", timeout=600_000)
        d.marks["wait_end"] = d.now()
        d.wait(1800)

        # ④ 회신 확인
        d.cap("⑦ 같은 메일 대화로 영상 시안이 회신됩니다", "접수번호 · 편집 구성 · 업로드 문구 · MP4/썸네일/자막 첨부")
        d.wait(1500)
        d.smooth_scroll("#reader", 1500, 100, 120)
        d.wait(1000)

        # ⑤ 결과 영상
        d.cap("⑧ 첨부된 결과 영상을 열어 확인합니다", "")
        d.click("article.mail:last-of-type .att[data-kind=video]", 600)
        page.wait_for_selector("#viewer-body video")
        dur = page.evaluate("""() => new Promise(r => { const v = document.querySelector('#viewer-body video');
            const go = () => { v.play().catch(()=>{}); r(v.duration || 20); };
            v.readyState >= 1 ? go() : v.addEventListener('loadedmetadata', go, {once: true}); })""")
        d.cap("")
        d.wait(int(min(dur, 24) * 1000) + 400)
        d.click("#viewer-close", 600)

        # ⑥ 승인 답장
        d.cap("⑨ “승인” 답장으로 최종 확정", "수정이 필요하면 “수정: …”으로 답장 → 새 시안")
        d.smooth_scroll("#reader", 800, 160, 90)
        d.click('[data-quick="승인합니다."]', 500)
        d.click("#reply-send", 800)
        d.marks["wait2_start"] = d.now()
        page.wait_for_function("() => document.querySelectorAll('article.mail').length >= 4", timeout=180_000)
        d.marks["wait2_end"] = d.now()
        d.wait(1200)
        page.locator("#reader").evaluate("e => e.scrollTo({top: e.scrollHeight, behavior: 'smooth'})")
        d.wait(1000)
        page.locator("article.mail").last.scroll_into_view_if_needed()
        d.wait(2400)

        # ⑦ 관리자 로그인 → 이력 → 대시보드
        page.goto(base + "/admin")
        page.wait_for_selector("#username")
        page.evaluate(rd.OVERLAY_JS)
        d.cap("⑩ 관리자는 아이디·비밀번호로 로그인", "")
        d.wait(900)
        d.type("#username", user, 70)
        d.type("#password", pw, 70)
        d.wait(400)
        d.click('button[type="submit"]', 300)
        page.wait_for_load_state("networkidle")
        page.goto(base + "/admin/requests")
        page.evaluate(rd.OVERLAY_JS)
        d.cap("⑪ 모든 요청의 처리 상태·처리 시간", "")
        d.wait(2000)
        d.click("td.mono a", 1200)
        page.evaluate(rd.OVERLAY_JS)
        d.cap("⑪ 요청별 처리 이력·감사 기록·AI 사용량", "")
        d.wait(1200)
        page.mouse.wheel(0, 450)
        d.wait(1500)
        page.mouse.wheel(0, 550)
        d.wait(1700)
        page.goto(base + "/admin")
        page.evaluate(rd.OVERLAY_JS)
        d.cap("⑫ 대시보드: 처리 현황·처리 시간·교내 AI 토큰 사용량", "")
        d.wait(3500)
        d.cap("")
        d.card("테스트 완료", "메일 한 통으로 요청 → 회신 → 승인", host,
               "도메인·이메일 권한 없이 체험 가능 · 관리자 화면에서 이력과 사용량 확인", 3000)
        d.marks["end"] = d.now()
        ctx.close()
        browser.close()
    return d.marks


def post(webm: str, marks: dict, out: str, bgm: str | None) -> float:
    """두 대기 구간을 각각 약 5초로 빨리감기하고 배경음악을 깐다."""
    cuts = []
    for a_key, b_key in (("wait_start", "wait_end"), ("wait2_start", "wait2_end")):
        a, b = marks[a_key] + 1.2, marks[b_key] - 0.3
        if b - a > 2:
            cuts.append((a, b, max(1.0, (b - a) / 5.0)))
    parts, t, fc = [], 0.0, "[0:v]fps=30,split=%d" % (2 * len(cuts) + 1)
    fc += "".join(f"[s{i}]" for i in range(2 * len(cuts) + 1)) + ";"
    i = 0
    total = 0.0
    for a, b, sp in cuts:
        fc += f"[s{i}]trim={t:.2f}:{a:.2f},setpts=PTS-STARTPTS[p{i}];"
        parts.append(f"[p{i}]"); total += a - t; i += 1
        fc += f"[s{i}]trim={a:.2f}:{b:.2f},setpts=(PTS-STARTPTS)/{sp:.3f}[p{i}];"
        parts.append(f"[p{i}]"); total += (b - a) / sp; i += 1
        t = b
    fc += f"[s{i}]trim=start={t:.2f},setpts=PTS-STARTPTS[p{i}];"
    parts.append(f"[p{i}]"); total += marks["end"] - t
    fc += "".join(parts) + f"concat=n={len(parts)}:v=1:a=0,scale=1920:1080:flags=lanczos,unsharp=5:5:0.4,format=yuv420p[v]"
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", webm]
    if bgm:
        args += ["-stream_loop", "-1", "-i", bgm]
        fc += (f";[1:a]volume=0.3,atrim=0:{total:.2f},afade=t=in:d=1,afade=t=out:st={max(total - 3, 0):.2f}:d=3[a]")
    args += ["-filter_complex", fc, "-map", "[v]"]
    if bgm:
        args += ["-map", "[a]", "-c:a", "aac", "-b:a", "128k"]
    args += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-movflags", "+faststart", "-t", f"{total:.2f}", out]
    subprocess.run(args, check=True)
    return total


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="https://mailro-ax.ax.dongseo.ac.kr")
    ap.add_argument("--out", default="demo/메일로AX_실서버_테스트.mp4")
    ap.add_argument("--ffmpeg-docker", default="axmail:prod")
    args = ap.parse_args()
    user, pw = os.getenv("ADMIN_USERNAME", "admin"), os.getenv("ADMIN_PASSWORD", "qwe123")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="axlive-")
    marks = record(args.base.rstrip("/"), tmp, user, pw)
    webm = glob.glob(os.path.join(tmp, "*.webm"))[0]
    print("녹화 완료", {k: round(v, 1) for k, v in marks.items()})
    bgm = os.path.join(os.path.dirname(__file__), "..", "..", "app", "static", "samples", "배경음악_밝은분위기.mp3")
    bgm = bgm if os.path.exists(bgm) else None
    if shutil.which("ffmpeg"):
        total = post(webm, marks, args.out, bgm)
    else:
        work = os.path.abspath(os.path.dirname(args.out))
        shutil.copy(webm, os.path.join(work, "_raw.webm"))
        if bgm:
            shutil.copy(bgm, os.path.join(work, "_bgm.mp3"))
        code = ("import json,sys;sys.path.insert(0,'/scripts');from record_live import post;"
                f"print(round(post('/w/_raw.webm', json.loads({json.dumps(json.dumps(marks))}), "
                f"'/w/{os.path.basename(args.out)}', {repr('/w/_bgm.mp3') if bgm else None}),1))")
        r = subprocess.run(["docker", "run", "--rm", "-u", "root", "-v", f"{work}:/w",
                            "-v", f"{os.path.abspath(os.path.dirname(__file__))}:/scripts:ro", args.ffmpeg_docker,
                            "python", "-c", code], check=True, capture_output=True, text=True)
        total = float(r.stdout.strip().splitlines()[-1])
        for f in ("_raw.webm", "_bgm.mp3"):
            if os.path.exists(os.path.join(work, f)):
                os.remove(os.path.join(work, f))
    print(f"완성: {os.path.abspath(args.out)} ({total:.1f}초)")


if __name__ == "__main__":
    main()
