"""테스트 키트 샘플 파일 생성 (저작권 문제가 없도록 모두 코드로 직접 생성).

Docker 이미지 안에서 실행 (ffmpeg, 나눔폰트, espeak-ng 필요):
  docker run --rm -u root -v "$PWD":/src -w /src axmail sh -c \
    "apt-get update -qq && apt-get install -y -qq espeak-ng && python scripts/make_samples.py app/static/samples"
"""
from __future__ import annotations

import io
import math
import os
import random
import subprocess
import sys
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = sys.argv[1] if len(sys.argv) > 1 else "app/static/samples"
os.makedirs(OUT, exist_ok=True)
random.seed(7)

FB = "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf"
FR = "/usr/share/fonts/truetype/nanum/NanumGothic.ttf"
MONO = "/usr/share/fonts/truetype/nanum/NanumGothicCoding.ttf"


def f(path, size):
    try:
        return ImageFont.truetype(path if os.path.exists(path) else FR, size)
    except OSError:
        return ImageFont.load_default(size=size)


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def save_jpg(img, name):
    img.convert("RGB").save(os.path.join(OUT, name), "JPEG", quality=86, optimize=True)
    print("✓", name)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def vgrad(w, h, top, bottom):
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        d.line([(0, y), (w, y)], fill=lerp(top, bottom, y / h))
    return img


def person(d, x, y, s, color):
    d.ellipse([x - 18 * s, y - 70 * s, x + 18 * s, y - 34 * s], fill=color)
    d.rounded_rectangle([x - 34 * s, y - 30 * s, x + 34 * s, y + 60 * s], radius=int(24 * s), fill=color)


# ------------------------------------------------------------------ 사진 1: 해커톤 현장 (가로)
def photo_hackathon():
    w, h = 1600, 1000
    img = vgrad(w, h, (18, 24, 48), (36, 30, 70))
    d = ImageDraw.Draw(img, "RGBA")
    for i in range(6):  # 천장 조명
        x = 140 + i * 260
        d.polygon([(x - 20, 0), (x + 20, 0), (x + 160, h), (x - 160, h)], fill=(255, 240, 200, 10))
        d.ellipse([x - 26, 18, x + 26, 40], fill=(255, 236, 190, 255))
    d.rounded_rectangle([420, 70, 1180, 170], radius=18, fill=(242, 177, 52, 235))
    t = "HACKATHON 2026"
    ft = f(FB, 64)
    d.text(((w - d.textlength(t, font=ft)) / 2, 88), t, font=ft, fill=(20, 30, 50))
    for row, (y, s) in enumerate([(620, 1.0), (860, 1.35)]):
        for i in range(4 if row == 0 else 3):
            cx = (260 + i * 360) if row == 0 else (300 + i * 500)
            person(d, cx - 40 * s, y - 20 * s, s, (12, 14, 26, 255))
            person(d, cx + 70 * s, y - 10 * s, s * 0.95, (16, 18, 32, 255))
            # 노트북 화면 빛
            d.polygon([(cx - 70 * s, y - 40 * s), (cx + 30 * s, y - 40 * s), (cx + 20 * s, y + 20 * s),
                       (cx - 60 * s, y + 20 * s)], fill=(90, 200, 230, 90))
            d.rectangle([cx - 66 * s, y - 36 * s, cx + 26 * s, y + 16 * s], fill=(30, 60, 90, 255))
            for k in range(5):
                ll = random.randint(20, 70) * s
                d.line([(cx - 60 * s, y - 28 * s + k * 9 * s), (cx - 60 * s + ll, y - 28 * s + k * 9 * s)],
                       fill=random.choice([(120, 220, 160), (240, 200, 100), (140, 180, 255)]), width=max(1, int(3 * s)))
            d.rectangle([cx - 200 * s, y + 20 * s, cx + 220 * s, y + 40 * s], fill=(70, 50, 40, 255))
    img = img.filter(ImageFilter.GaussianBlur(0.6))
    save_jpg(img, "사진_해커톤현장.jpg")


# ------------------------------------------------------------------ 사진 2: 캠퍼스 (세로)
def photo_campus():
    w, h = 1080, 1440
    img = vgrad(w, h, (120, 190, 235), (225, 240, 250))
    d = ImageDraw.Draw(img, "RGBA")
    d.ellipse([760, 140, 920, 300], fill=(255, 230, 150, 255))
    for cx, cy, r in [(220, 260, 70), (300, 240, 90), (390, 270, 60), (640, 380, 50), (700, 360, 70)]:
        d.ellipse([cx - r, cy - r * 0.6, cx + r, cy + r * 0.6], fill=(255, 255, 255, 220))
    d.rectangle([160, 560, 920, 1040], fill=(196, 120, 92))  # 건물
    d.polygon([(130, 560), (540, 430), (950, 560)], fill=(150, 80, 64))
    for r in range(4):
        for c in range(6):
            x, y = 210 + c * 118, 610 + r * 100
            d.rectangle([x, y, x + 70, y + 60], fill=(210, 235, 250))
            d.line([(x + 35, y), (x + 35, y + 60)], fill=(150, 90, 70), width=3)
    d.rectangle([480, 900, 600, 1040], fill=(90, 60, 50))
    d.rectangle([0, 1040, w, h], fill=(120, 170, 90))
    d.polygon([(470, 1040), (610, 1040), (820, h), (260, h)], fill=(214, 200, 170))
    for x in (80, 1000, 150, 930):
        y = 1040 if x in (80, 1000) else 1120
        d.rectangle([x - 10, y - 150, x + 10, y], fill=(100, 70, 50))
        d.ellipse([x - 90, y - 330, x + 90, y - 120], fill=(70, 140, 80))
    for _ in range(14):  # 사람들
        x = random.randint(300, 780)
        y = random.randint(1150, 1380)
        s = 0.5 + (y - 1150) / 400
        person(d, x, y, s, random.choice([(40, 60, 90), (150, 60, 60), (60, 100, 70), (50, 50, 60)]))
    save_jpg(img, "사진_캠퍼스.jpg")


# ------------------------------------------------------------------ 사진 3: 시상식 (가로)
def photo_award():
    w, h = 1600, 1067
    img = vgrad(w, h, (40, 20, 60), (90, 40, 80))
    d = ImageDraw.Draw(img, "RGBA")
    d.polygon([(800, 0), (520, h), (1080, h)], fill=(255, 240, 200, 40))
    colors = [(242, 177, 52), (95, 179, 196), (239, 111, 104), (150, 210, 120), (255, 255, 255)]
    for _ in range(220):
        x, y = random.randint(0, w), random.randint(0, 760)
        a = random.random() * math.pi
        c = random.choice(colors)
        d.polygon([(x, y), (x + 14 * math.cos(a), y + 14 * math.sin(a)),
                   (x + 14 * math.cos(a) + 6, y + 14 * math.sin(a) + 6), (x + 6, y + 6)], fill=(*c, 230))
    for x0, hh, lab in [(560, 180, "2"), (700, 260, "1"), (840, 140, "3")]:
        d.rectangle([x0, 900 - hh, x0 + 140, 900], fill=(230, 230, 240))
        ft = f(FB, 64)
        d.text((x0 + 70 - d.textlength(lab, font=ft) / 2, 900 - hh + 30), lab, font=ft, fill=(60, 40, 80))
    d.rectangle([0, 900, w, h], fill=(60, 30, 50))
    cx = 770  # 트로피
    d.pieslice([cx - 60, 450, cx + 60, 600], 0, 180, fill=(242, 177, 52))
    d.rectangle([cx - 60, 440, cx + 60, 525], fill=(242, 177, 52))
    d.rectangle([cx - 12, 590, cx + 12, 620], fill=(220, 150, 40))
    d.rectangle([cx - 45, 620, cx + 45, 640], fill=(220, 150, 40))
    d.arc([cx - 100, 460, cx - 40, 540], 90, 270, fill=(242, 177, 52), width=10)
    d.arc([cx + 40, 460, cx + 100, 540], 270, 90, fill=(242, 177, 52), width=10)
    for x in (630, 910):
        person(d, x, 640 if x == 630 else 700, 1.2, (20, 14, 30, 255))
    save_jpg(img, "사진_시상식.jpg")


# ------------------------------------------------------------------ 영상 1: 코딩 화면 (가로, 무음)
CODE = """def handle_mail(mail):
    if not allowed(mail.sender):
        return reply_blocked(mail)
    req = classify(mail)
    draft = ai.generate(req)
    send_reply(mail.thread, draft)
    return "완료!"
"""


def video_coding():
    w, h, fps, secs = 1280, 720, 30, 6
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                          "-preset", "medium", "-crf", "26", os.path.join(OUT, "영상_코딩화면_가로.mp4")],
                         stdin=subprocess.PIPE)
    fm = f(MONO, 34)
    total = len(CODE)
    for i in range(fps * secs):
        img = Image.new("RGB", (w, h), (24, 28, 38))
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, w, 44], fill=(36, 41, 54))
        for k, c in enumerate([(239, 111, 104), (242, 177, 52), (120, 200, 120)]):
            d.ellipse([20 + k * 28, 14, 36 + k * 28, 30], fill=c)
        d.text((120, 8), "mailro_ax.py", font=f(FR, 24), fill=(160, 170, 185))
        n = min(total, int(total * i / (fps * (secs - 1.2))))
        y = 80
        for ln_no, line in enumerate(CODE[:n].split("\n"), 1):
            d.text((30, y), f"{ln_no:>2}", font=fm, fill=(90, 100, 120))
            col = (130, 200, 255) if line.strip().startswith(("def", "return", "if")) else (220, 225, 235)
            d.text((100, y), line, font=fm, fill=col)
            y += 48
        if (i // 15) % 2 == 0:
            last = CODE[:n].split("\n")[-1]
            x = 100 + d.textlength(last, font=fm)
            d.rectangle([x + 2, y - 46, x + 6, y - 12], fill=(242, 177, 52))
        p.stdin.write(img.tobytes())
    p.stdin.close()
    p.wait()
    print("✓ 영상_코딩화면_가로.mp4")


# ------------------------------------------------------------------ 영상 2: 인터뷰 (세로, 합성 음성)
SPEECH = "안녕하세요. 동서대학교 소프트웨어학과 해커톤 현장입니다. 학생들이 스물네 시간 동안 서비스를 만들고 있습니다."


def video_interview():
    wav = "/tmp/speech.wav"
    subprocess.run(["espeak-ng", "-v", "ko", "-s", "140", "-p", "45", "-w", wav, SPEECH], check=True)
    with wave.open(wav) as wf:
        secs = wf.getnframes() / wf.getframerate() + 0.8
    w, h, fps = 720, 1280, 30
    frames = int(secs * fps)
    raw = "/tmp/interview_v.mp4"
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                          "-preset", "medium", "-crf", "27", raw], stdin=subprocess.PIPE)
    for i in range(frames):
        t = i / fps
        img = vgrad(w, h, (15, 76, 92), (9, 40, 50))
        d = ImageDraw.Draw(img, "RGBA")
        for k in range(3):  # 말하는 듯한 파동
            r = 150 + 40 * k + 18 * math.sin(t * 6 + k)
            d.ellipse([w / 2 - r, 560 - r, w / 2 + r, 560 + r], outline=(242, 177, 52, 120 - k * 30), width=6)
        d.ellipse([w / 2 - 110, 450, w / 2 + 110, 670], fill=(242, 177, 52))
        d.rounded_rectangle([w / 2 - 30, 500, w / 2 + 30, 590], radius=30, fill=(15, 60, 72))
        d.arc([w / 2 - 50, 540, w / 2 + 50, 620], 0, 180, fill=(15, 60, 72), width=8)
        d.rectangle([w / 2 - 4, 620, w / 2 + 4, 640], fill=(15, 60, 72))
        ft = f(FB, 44)
        for j, line in enumerate(["현장 인터뷰", "(합성 음성 샘플)"]):
            fnt = ft if j == 0 else f(FR, 30)
            d.text(((w - d.textlength(line, font=fnt)) / 2, 260 + j * 64), line, font=fnt, fill=(255, 255, 255))
        p.stdin.write(img.tobytes())
    p.stdin.close()
    p.wait()
    ffmpeg("-i", raw, "-i", wav, "-c:v", "copy", "-c:a", "aac", "-b:a", "96k", "-af", "apad", "-shortest",
           os.path.join(OUT, "영상_인터뷰_세로_음성.mp4"))
    print("✓ 영상_인터뷰_세로_음성.mp4")


# ------------------------------------------------------------------ 배경음악 (직접 합성)
def bgm():
    sr, bpm = 44100, 112
    beat = 60 / bpm
    chords = [[60, 64, 67], [67, 71, 74], [69, 72, 76], [65, 69, 72]]  # C G Am F
    bars = 8
    total = int(sr * beat * 4 * bars)
    out = np.zeros(total)
    hz = lambda m: 440 * 2 ** ((m - 69) / 12)  # noqa: E731
    t_note = np.arange(int(sr * beat / 2)) / sr
    env = np.exp(-t_note * 6)
    for b in range(bars):
        ch = chords[b % 4]
        for step in range(8):  # 8분음표 아르페지오
            m = ch[[0, 1, 2, 1, 0, 2, 1, 2][step]] + 12
            tone = (np.sin(2 * np.pi * hz(m) * t_note) + 0.3 * np.sin(4 * np.pi * hz(m) * t_note)) * env * 0.22
            s = int(sr * (b * 4 * beat + step * beat / 2))
            out[s:s + len(tone)] += tone[: max(0, total - s)]
        tb = np.arange(int(sr * beat * 4)) / sr  # 패드
        pad = sum(np.sin(2 * np.pi * hz(m) * tb) for m in ch) * 0.05 * np.minimum(1, tb * 4) * np.minimum(1, (tb[-1] - tb) * 4)
        s = int(sr * b * 4 * beat)
        out[s:s + len(pad)] += pad[: total - s]
        for k in range(4):  # 부드러운 킥
            tk = np.arange(int(sr * 0.25)) / sr
            kick = np.sin(2 * np.pi * (90 * np.exp(-tk * 20) + 40) * tk) * np.exp(-tk * 18) * 0.35
            s2 = int(sr * (b * 4 + k) * beat)
            out[s2:s2 + len(kick)] += kick[: total - s2]
    out = out / max(1e-6, np.max(np.abs(out))) * 0.8
    pcm = (out * 32767).astype(np.int16)
    wav = "/tmp/bgm.wav"
    with wave.open(wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    ffmpeg("-i", wav, "-ac", "2", "-c:a", "libmp3lame", "-b:a", "128k", os.path.join(OUT, "배경음악_밝은분위기.mp3"))
    print("✓ 배경음악_밝은분위기.mp3")


# ------------------------------------------------------------------ 문서
MEMO = """12월 학과 회의 메모 (가상 데이터)

일시: 2026년 12월 8일(월) 15:00 / 장소: 공학관 세미나실
참석: 학과장, 김교수, 이교수, 박조교, 행정실 최선생

1. 졸업작품 전시회
 - 12월 18일(목) 공학관 1층 로비에서 개최
 - 포스터 제작은 김교수 담당, 12월 12일까지 시안 공유
 - 작품 설명 카드는 각 팀이 12월 16일까지 제출

2. 2027 신입생 OT
 - 2월 24일(화) 예정, 장소는 미정 (대강당 또는 공학관 101호)
 - 조교 2명 배정 필요 → 박조교가 지원자 모집

3. 실습실 PC 교체
 - 예산 승인 완료, 1월 중 설치
 - 행정실 최선생이 업체 일정 조율

4. 기타
 - 해커톤 결과 홍보: SNS 카드뉴스 + 숏폼 영상 제작 (메일로AX 활용)
 - 다음 회의: 2027년 1월 8일(목) 15:00
"""


def docs():
    with open(os.path.join(OUT, "문서_회의메모.txt"), "w", encoding="utf-8") as fp:
        fp.write(MEMO)
    print("✓ 문서_회의메모.txt")
    import docx

    d = docx.Document()
    d.add_heading("2026 동서 SW 해커톤 참가자 모집 안내 (가상)", level=1)
    for line in [
        "소프트웨어학과에서 24시간 동안 아이디어를 서비스로 만드는 해커톤을 개최합니다.",
        "일시: 2026년 12월 20일(토) 10:00 ~ 12월 21일(일) 10:00",
        "장소: 공학관 101호",
        "대상: 소프트웨어학과 재학생 (2~4인 팀)",
        "주제: 캠퍼스 생활을 편리하게 만드는 AI 서비스",
        "시상: 대상 1팀, 최우수상 1팀, 우수상 2팀 (상장 및 부상)",
        "신청: 12월 15일(월)까지 학과 홈페이지 신청서 제출",
        "문의: 소프트웨어학과 사무실 (내선 0000)",
        "※ 식사와 간식이 제공됩니다. 노트북은 개인 지참입니다.",
    ]:
        d.add_paragraph(line)
    d.save(os.path.join(OUT, "문서_해커톤안내.docx"))
    print("✓ 문서_해커톤안내.docx")


def posters():
    os.makedirs(os.path.join(OUT, "posters"), exist_ok=True)
    for name, t in (("영상_인터뷰_세로_음성.mp4", 3), ("영상_코딩화면_가로.mp4", 4.5)):
        ffmpeg("-ss", str(t), "-i", os.path.join(OUT, name), "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4",
               os.path.join(OUT, "posters", name.replace(".mp4", ".jpg")))
    print("✓ posters")


if __name__ == "__main__":
    photo_hackathon()
    photo_campus()
    photo_award()
    video_coding()
    video_interview()
    bgm()
    docs()
    posters()
