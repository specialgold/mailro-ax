"""시연 영상 녹화: 메일 작성 → 처리 → 회신 → 영상 열기 → 승인 → 관리자 화면.

사전 조건: 메일로AX 서버가 BASE_URL에서 실행 중(FFmpeg 포함, 예: Docker 이미지).
  .venv/bin/pip install playwright        # 설치된 Google Chrome을 사용
  .venv/bin/python scripts/demo/record_demo.py --base http://localhost:8768 --out demo/메일로AX_시연영상.mp4

실제 AI(ax-local)로 녹화하려면 서버를 LLM_BACKEND 없이(플랫폼 .env 사용) 띄우고 --no-demo-note 를 준다.
"""
from __future__ import annotations

import argparse
import glob
import os
import shutil
import subprocess
import tempfile
import time


ME = "bjchoi@g.dongseo.ac.kr"
SUBJECT = "[영상] 해커톤 현장 스케치 숏폼"
BODY = ("현장 사진과 인터뷰 영상으로 인스타 릴스용 20초 영상 부탁드립니다.\n"
        "행사: 2026 동서 SW 해커톤 / 12월 20일 공학관 101호\n"
        "밝고 경쾌하게, 인터뷰는 음성 자막을 넣어 주세요.\n"
        "마지막 화면: 내년에도 만나요!")
KIT = ["사진_해커톤현장.jpg", "영상_인터뷰_세로_음성.mp4", "영상_코딩화면_가로.mp4", "사진_캠퍼스.jpg", "배경음악_밝은분위기.mp3"]

OVERLAY_JS = r"""
(() => {
  if (window.__demo) return; window.__demo = true;
  const css = `#__cur{position:fixed;left:0;top:0;width:22px;height:22px;z-index:2147483647;pointer-events:none;transform:translate(-3px,-2px);transition:transform .02s}
  #__cur svg{filter:drop-shadow(0 2px 3px rgba(0,0,0,.4))}
  .__rip{position:fixed;width:34px;height:34px;margin:-17px 0 0 -17px;border-radius:50%;border:3px solid #f2b134;z-index:2147483646;pointer-events:none;animation:__r .5s ease-out forwards}
  @keyframes __r{from{transform:scale(.3);opacity:1}to{transform:scale(1.6);opacity:0}}
  #__cap{position:fixed;left:50%;bottom:34px;transform:translateX(-50%);z-index:2147483645;background:rgba(9,30,38,.92);color:#fff;
    font:700 21px/1.4 -apple-system,'Apple SD Gothic Neo','Noto Sans KR',sans-serif;padding:13px 24px;border-radius:14px;max-width:80vw;text-align:center;
    box-shadow:0 10px 30px rgba(0,0,0,.25);opacity:0;transition:opacity .35s;pointer-events:none}
  #__cap.on{opacity:1} #__cap small{display:block;font-weight:500;font-size:15px;color:#f2b134;margin-top:2px}`;
  const add = () => {
    if (document.getElementById('__cur')) return;
    const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);
    const c = document.createElement('div'); c.id = '__cur';
    c.innerHTML = '<svg width="22" height="22" viewBox="0 0 24 24"><path d="M3 2l7 19 2.6-7.4L20 11z" fill="#fff" stroke="#111" stroke-width="1.5" stroke-linejoin="round"/></svg>';
    document.body.appendChild(c);
    const cap = document.createElement('div'); cap.id = '__cap'; document.body.appendChild(cap);
    document.addEventListener('mousemove', e => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; }, true);
    document.addEventListener('mousedown', e => { const r = document.createElement('div'); r.className = '__rip';
      r.style.left = e.clientX + 'px'; r.style.top = e.clientY + 'px'; document.body.appendChild(r); setTimeout(() => r.remove(), 600); }, true);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', add); else add();
  window.__cap = (t, sub) => { add(); const el = document.getElementById('__cap');
    if (!t) { el.classList.remove('on'); return; } el.innerHTML = t + (sub ? '<small>' + sub + '</small>' : ''); el.classList.add('on'); };
})();
"""

CARD = """<html><body style="margin:0;height:100vh;display:grid;place-items:center;background:linear-gradient(160deg,#0f4c5c,#09303a);
font-family:-apple-system,'Apple SD Gothic Neo','Noto Sans KR',sans-serif;color:#fff;text-align:center">
<div><div style="display:inline-block;background:#f2b134;color:#09303a;font-weight:800;padding:8px 18px;border-radius:999px;font-size:20px">{tag}</div>
<h1 style="font-size:58px;margin:26px 0 12px;letter-spacing:-.02em">{title}</h1>
<p style="font-size:26px;opacity:.9;margin:0">{sub}</p>
<p style="font-size:16px;opacity:.65;margin-top:40px">{note}</p></div></body></html>"""


class Demo:
    def __init__(self, page, base: str):
        self.p, self.base, self.t0, self.marks = page, base, time.monotonic(), {}

    def now(self) -> float:
        return time.monotonic() - self.t0

    def cap(self, text: str = "", sub: str = ""):
        self.p.evaluate("([t, s]) => window.__cap && window.__cap(t, s)", [text, sub])

    def wait(self, ms: int):
        self.p.wait_for_timeout(ms)

    def move_to(self, sel: str):
        loc = self.p.locator(sel).first
        loc.scroll_into_view_if_needed()
        box = loc.bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.p.mouse.move(x, y, steps=18)
        return x, y

    def click(self, sel: str, pause: int = 350):
        x, y = self.move_to(sel)
        self.wait(180)
        self.p.mouse.click(x, y)
        self.wait(pause)

    def type(self, sel: str, text: str, delay: int = 45):
        self.click(sel, 150)
        for line_no, line in enumerate(text.split("\n")):
            if line_no:
                self.p.keyboard.press("Enter")
            self.p.keyboard.type(line, delay=delay)

    def smooth_scroll(self, sel: str, total: int, step: int = 120, ms: int = 110):
        moved = 0
        while moved < total:
            self.p.locator(sel).evaluate(f"e => e.scrollBy({{top: {step}, behavior: 'smooth'}})")
            self.wait(ms)
            moved += step

    def card(self, tag: str, title: str, sub: str, note: str, ms: int):
        self.p.set_content(CARD.format(tag=tag, title=title, sub=sub, note=note))
        self.wait(ms)


def record(base: str, out_webm_dir: str, demo_note: bool) -> dict:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True, args=["--autoplay-policy=no-user-gesture-required"])
        # Playwright 녹화는 확대하지 않으므로 화면 크기 그대로 녹화하고, 후처리에서 1080p로 확대한다
        ctx = browser.new_context(viewport={"width": 1600, "height": 900},
                                  record_video_dir=out_webm_dir, record_video_size={"width": 1600, "height": 900},
                                  locale="ko-KR")
        ctx.add_init_script(OVERLAY_JS)
        page = ctx.new_page()
        d = Demo(page, base)
        note = ("로컬 시연 환경 · AI 문구는 시연용 예시 응답 · 영상 편집·음성 자막·회신·승인은 실제 처리"
                if demo_note else "AX 플레이그라운드 · 교내 AI(ax-local) 실제 처리")
        d.card("DSU AI 챌린지 2026 · B트랙", "메일로AX 시연", "메일 한 통으로 SNS 숏폼 영상 만들기", note, 4200)

        # ① 메일 작성
        page.goto(f"{base}/admin/mailbox?user={ME}")
        page.wait_for_selector("#compose-btn")
        page.evaluate(OVERLAY_JS)
        d.wait(600)
        d.cap("① 전용 주소로 요청 메일을 씁니다", "새 시스템 없이, 평소 쓰는 메일로")
        d.wait(1200)
        d.click("#compose-btn", 600)
        d.type("#c-subject", SUBJECT, 55)
        d.wait(300)
        d.type("#c-body", BODY, 22)
        d.wait(500)
        d.cap("사진 2장 · 인터뷰 영상 · 현장 영상 · 배경음악 첨부")
        for k in KIT:
            d.click(f'[data-kit="{k}"]', 380)
        d.wait(900)
        d.cap("② 보내기", "")
        d.click("#c-send", 900)

        # ② 처리 대기
        d.marks["wait_start"] = d.now()
        d.cap("② 메일로AX가 처리 중", "보안 점검 → 요청 분류 → 편집 계획 → FFmpeg 영상 편집 · Whisper 음성 자막")
        page.wait_for_selector("article.mail iframe", timeout=300_000)
        d.marks["wait_end"] = d.now()
        d.wait(1800)

        # ③ 회신 확인
        d.cap("③ 같은 메일 대화로 영상 시안이 회신됩니다", "접수번호 · 편집 구성 · 업로드 문구 · MP4/썸네일/자막 첨부")
        d.wait(1500)
        d.smooth_scroll("#reader", 1500, 100, 120)
        d.wait(1200)

        # ④ 결과 영상 열기
        d.cap("④ 첨부된 영상을 열어 확인합니다", "세로 9:16 · 표지/마무리 카드 · 음성 자동 자막 · 배경음악")
        vid = "article.mail:last-of-type .att[data-kind=video]"
        d.click(vid, 600)
        page.wait_for_selector("#viewer-body video")
        dur = page.evaluate("""() => new Promise(r => { const v = document.querySelector('#viewer-body video');
            const go = () => { v.play().catch(()=>{}); r(v.duration || 20); };
            v.readyState >= 1 ? go() : v.addEventListener('loadedmetadata', go, {once: true}); })""")
        d.cap("")
        d.wait(int(min(dur, 30) * 1000) + 500)
        d.click("#viewer-close", 600)

        # ⑤ 승인 답장
        d.cap("⑤ “승인” 답장으로 최종 확정", "수정이 필요하면 “수정: …”으로 답장 → 새 시안")
        d.smooth_scroll("#reader", 800, 160, 90)
        d.click('[data-quick="승인합니다."]', 500)
        d.click("#reply-send", 800)
        page.wait_for_function("() => document.querySelectorAll('article.mail').length >= 4", timeout=60_000)
        d.wait(1500)
        page.locator("#reader").evaluate("e => e.scrollTo({top: e.scrollHeight, behavior: 'smooth'})")
        d.wait(1200)
        page.locator("article.mail").last.scroll_into_view_if_needed()
        d.wait(2600)

        # ⑥ 관리자 화면
        page.goto(f"{base}/admin/requests")
        page.evaluate(OVERLAY_JS)
        d.cap("⑥ 관리자 화면: 모든 요청의 처리 이력과 결과물", "")
        d.wait(1800)
        d.click("table a.mono, td.mono a", 1200)
        page.evaluate(OVERLAY_JS)
        d.cap("⑥ 관리자 화면: 처리 이력·감사 기록·AI 사용량", "")
        d.wait(1200)
        d.p.mouse.wheel(0, 400)
        d.wait(1500)
        d.p.mouse.wheel(0, 500)
        d.wait(1800)
        page.goto(f"{base}/admin")
        page.evaluate(OVERLAY_JS)
        d.cap("⑥ 대시보드: 처리 현황·처리 시간·토큰 사용량", "")
        d.wait(3500)
        d.cap("")
        d.marks["end"] = d.now()
        ctx.close()
        browser.close()
    return d.marks


ARCH_HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "architecture.html")
MAX_TOTAL = 120.0


def record_arch(out_dir: str) -> float:
    """아키텍처·확장 구조 애니메이션(architecture.html)을 1080p로 녹화."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, record_video_dir=out_dir,
                                  record_video_size={"width": 1920, "height": 1080})
        page = ctx.new_page()
        page.goto("file://" + ARCH_HTML)
        page.wait_for_timeout(400)
        dur = page.evaluate("window.__start()")
        page.wait_for_timeout(int(dur * 1000) + 300)
        lead = 0.4 + 0.1  # 페이지 로드 대기 + 시작 지연(녹화 시작 시점 기준)
        ctx.close()
        browser.close()
    return float(dur), lead


def post(webm: str, marks: dict, out: str, bgm: str | None, speed: float = 4.0,
         arch: str | None = None, arch_dur: float = 0.0, arch_lead: float = 0.0) -> float:
    """처리 대기 구간을 빨리감기하고, 아키텍처 파트를 이어 붙이고, 배경음악을 깔아 MP4로 만든다."""
    a, b = marks["wait_start"] + 1.2, marks["wait_end"] - 0.3
    main_dur = marks["end"] - (b - a) * (1 - 1 / speed)
    fade = 0.5
    fc = (f"[0:v]fps=30,split=3[s0][s1][s2];"
          f"[s0]trim=0:{a:.2f},setpts=PTS-STARTPTS[p0];"
          f"[s1]trim={a:.2f}:{b:.2f},setpts=(PTS-STARTPTS)/{speed}[p1];"
          f"[s2]trim=start={b:.2f},setpts=PTS-STARTPTS[p2];"
          f"[p0][p1][p2]concat=n=3:v=1:a=0,scale=1920:1080:flags=lanczos,unsharp=5:5:0.4,format=yuv420p,"
          f"trim=0:{main_dur:.2f},setpts=PTS-STARTPTS,settb=AVTB,fps=30[m]")
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", webm]
    n_in = 1
    if arch:
        args += ["-i", arch]
        fc += (f";[1:v]fps=30,trim={arch_lead:.2f}:{arch_lead + arch_dur:.2f},setpts=PTS-STARTPTS,"
               f"scale=1920:1080,format=yuv420p,settb=AVTB,fps=30[ar];"
               f"[m][ar]xfade=transition=fade:duration={fade}:offset={main_dur - fade:.2f}[v]")
        total = main_dur + arch_dur - fade
        n_in = 2
    else:
        fc += ";[m]null[v]"
        total = main_dur
    if total > MAX_TOTAL:
        raise SystemExit(f"전체 길이 {total:.1f}초 — {MAX_TOTAL:.0f}초를 넘습니다.")
    if bgm:
        args += ["-stream_loop", "-1", "-i", bgm]
        fc += (f";[{n_in}:a]volume=0.35,atrim=0:{total:.2f},afade=t=in:d=1,"
               f"afade=t=out:st={max(total - 3, 0):.2f}:d=3[a]")
    args += ["-filter_complex", fc, "-map", "[v]"]
    if bgm:
        args += ["-map", "[a]", "-c:a", "aac", "-b:a", "128k"]
    args += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-movflags", "+faststart", "-t", f"{total:.2f}", out]
    subprocess.run(args, check=True)
    return total


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8768")
    ap.add_argument("--out", default="demo/메일로AX_시연영상.mp4")
    ap.add_argument("--no-demo-note", action="store_true")
    ap.add_argument("--ffmpeg-docker", default="axmail:test", help="로컬에 ffmpeg가 없으면 이 Docker 이미지로 후처리")
    args = ap.parse_args()
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="axrec-")
    marks = record(args.base, tmp, not args.no_demo_note)
    webm = glob.glob(os.path.join(tmp, "*.webm"))[0]
    print("녹화 완료", {k: round(v, 1) for k, v in marks.items()})
    tmp2 = tempfile.mkdtemp(prefix="axarch-")
    arch_dur, arch_lead = record_arch(tmp2)
    arch = glob.glob(os.path.join(tmp2, "*.webm"))[0]
    print("아키텍처 녹화 완료", round(arch_dur, 1))
    bgm = os.path.join(os.path.dirname(__file__), "..", "..", "app", "static", "samples", "배경음악_밝은분위기.mp3")
    if shutil.which("ffmpeg"):
        post(webm, marks, args.out, bgm if os.path.exists(bgm) else None, arch=arch, arch_dur=arch_dur,
             arch_lead=arch_lead)
    else:  # Docker 안의 ffmpeg로 후처리
        work = os.path.abspath(os.path.dirname(args.out))
        shutil.copy(webm, os.path.join(work, "_raw.webm"))
        shutil.copy(arch, os.path.join(work, "_arch.webm"))
        shutil.copy(bgm, os.path.join(work, "_bgm.mp3"))
        import json

        code = ("import json,sys;sys.path.insert(0,'/scripts');from record_demo import post;"
                f"t=post('/w/_raw.webm', json.loads({json.dumps(json.dumps(marks))}), '/w/{os.path.basename(args.out)}', "
                f"'/w/_bgm.mp3', arch='/w/_arch.webm', arch_dur={arch_dur}, arch_lead={arch_lead});print('총 길이', round(t,1), '초')")
        subprocess.run(["docker", "run", "--rm", "-u", "root", "-v", f"{work}:/w",
                        "-v", f"{os.path.abspath(os.path.dirname(__file__))}:/scripts:ro", args.ffmpeg_docker,
                        "python", "-c", code], check=True)
        for f in ("_raw.webm", "_arch.webm", "_bgm.mp3"):
            os.remove(os.path.join(work, f))
    print("완성:", os.path.abspath(args.out))


if __name__ == "__main__":
    main()
