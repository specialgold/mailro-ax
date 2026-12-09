# 메일로AX — 이메일 기반 AX 지원 서비스

> DSU AI 챌린지 2026 · B트랙(교원·개발형)

전용 메일 주소로 요청을 보내면 AI가 처리한 결과를 **같은 메일 대화로 회신**하는 서비스입니다.
새 웹 화면을 배울 필요 없이, 이미 익숙한 이메일로 학과 홍보·문서 업무를 AI에 맡깁니다.

```
메일 수신 → 발신자·권한 확인 → 첨부파일 보안점검 → 요청 분류·개인정보 점검 → AI 처리·출력 검증 → 요청자에게 회신
```

## 기능 (MVP)

| 기능 | 내용 |
|---|---|
| 이메일 접수 | Gmail 폴링, 접수번호(`AX-YYYYMMDD-NNNN`) 발급, 같은 대화(thread)로 회신 |
| 요청 분류·보완 | 제목 태그 `[SNS] [카드뉴스] [영상] [요약] [문의]` 또는 AI 분류. 필수 정보 누락 시 **보완 요청 메일** |
| 첨부 분석 | txt·md·csv·pdf·docx·**hwpx**·pptx·xlsx 텍스트 추출, 사진은 카드뉴스·영상 소재, 영상·녹음은 **로컬 Whisper**로 받아쓰기 |
| SNS 게시 문구 | 인스타그램·페이스북·X·카카오·블로그·홈페이지별 길이·해시태그 규칙 적용 |
| 카드뉴스 | AI 문구 + 템플릿 렌더링으로 1080×1350 PNG 4~7장 생성·첨부 |
| SNS 영상 편집 (로컬) | 첨부 사진·영상·배경음악 → AI 편집 계획 → **FFmpeg로 직접 합성**: 표지·마무리 카드, 사진 패닝, 영상 구간 자르기, 비율 변환(흐린 배경 채움), 한글 자막(음성 자동 자막 포함), 장면 전환, 배경음악 → 9:16·1:1·4:5·16:9 MP4 + 썸네일 + SRT를 시안으로 회신. 외부 AI 비용 0 |
| 문서·회의록 요약 | 요약·결정사항·담당자별 후속업무 정리 (회의 녹음 파일 첨부 시 받아쓰기 후 요약) |
| 검토·승인 | 시안 회신 → “승인” 또는 “수정: …” 회신 → 버전 관리(v1, v2…) + 승인자·시각 기록 |
| 보안 | 허용 도메인·발신자, DMARC/DKIM/SPF 위조 차단, 자동응답 루프 차단, 실행파일·압축·매크로·확장자 위장 차단, 주민번호·카드·계좌·여권 포함 시 차단, 휴대폰 번호 자동 가림, 프롬프트 인젝션 방어 문구, 출력 재검증 |
| 장애·중복 방지 | 메시지 ID UNIQUE, 처리 라벨, 실패 자동 재시도(지수 백오프), 미발송 시안 재발송(재생성 안 함), 중단 요청 복구 |
| 관리자 화면 | 대시보드(KPI·일별 추이·유형·요청자·경고), 요청 목록/상세(시안·첨부·회신 메일·감사 기록), **AI 토큰·영상 비용 통계**, 메일 시뮬레이터, 시스템 상태 |

SNS 자동 게시(공식 API 연동)는 이후 단계입니다. OpenAI Sora 영상 생성은 `VIDEO_PROVIDER=openai`로 선택적으로 쓸 수 있습니다.

## 구조

```
app/
  main.py          FastAPI 앱 + 워커 시작
  worker.py        메일 폴링 루프 (Postgres advisory lock으로 1개만 동작)
  pipeline.py      접수 → 점검 → 분류 → 처리 → 회신, 승인·수정·영상 작업·재시도
  mail/            gmail.py(Gmail API), local.py(시뮬레이터), parser.py(MIME)
  security.py      발신자·첨부·개인정보 점검
  extract.py       첨부 텍스트 추출
  classifier.py    요청 분류·정보 추출
  llm.py           ax-local 호출 래퍼 + 토큰 기록
  tasks/           sns.py, cardnews.py(렌더링), shortform.py(로컬 영상 편집 계획), video.py(Sora·선택), summary.py
  media/           ffmpeg.py(실행·분석), render.py(장면 합성·전환·배경음악), frames.py(카드·자막 이미지), transcribe.py(Whisper)
  background.py    영상 렌더링·음성 인식을 메일 폴링과 분리해 순차 실행
  reply.py         회신 메일 템플릿(HTML + 텍스트)
  admin/           관리자 화면 라우트·통계·인증
scripts/gmail_auth.py   Gmail refresh token 발급
docs/GOOGLE_CLOUD_SETUP.md   Google Cloud 준비물
```

- **텍스트 AI**: AX 플레이그라운드 제공 `ax-local`(교내 H100, OpenAI 호환 API). 업무 자료를 외부 AI로 보내지 않습니다.
- **영상**: 컨테이너 안의 FFmpeg로 직접 편집합니다(외부 전송·비용 없음). 렌더링은 CPU로 20초 영상 기준 약 10~30초 걸립니다.
- **음성 인식**: faster-whisper `small` 모델을 이미지에 포함해 오프라인으로 동작합니다. Docker 이미지는 약 2.5GB입니다.
- **저장소**: 모든 상태·생성물은 `DATABASE_URL`(PostgreSQL)에 저장합니다(컨테이너 파일은 재배포 시 사라지므로).

## 접근 방식

| 화면 | 주소 | 권한 |
|---|---|---|
| 사용 안내·요청 양식·테스트 키트 | `/` | 누구나 (로그인 없음) |
| 체험 메일함 | `/try` | 누구나 — 브라우저마다 체험 주소 자동 발급, 자기 메일만 보임, 1인 하루 10건 등 한도 |
| 관리자 (대시보드·요청·사용량·시스템) | `/admin` | 아이디·비밀번호 로그인 (`ADMIN_USERNAME` / `ADMIN_PASSWORD`, 기본 admin / qwe123 — 변경 권장) |

실제 메일 요청은 `ALLOWED_DOMAINS`를 비워 두면 외부 계정(심사위원 등)도 보낼 수 있고, 발신자당 하루 `SENDER_DAILY_LIMIT`건으로 보호됩니다.

## AX 플레이그라운드 배포

1. 이 저장소를 GitHub에 올립니다.
2. https://ax.dongseo.ac.kr/projects/new 에서 **Git 저장소 주소**를 입력합니다. 저장소 루트에 `Dockerfile`이 있어 그대로 빌드됩니다(포트는 `PORT`, 기본 8000).
3. 프로젝트 설정:
   - **접근 범위**: “누구나(로그인 없음)” — 메인·체험은 공개, 관리자는 앱 자체 로그인으로 보호됩니다.
   - **데이터 등급**: Gmail API로 나가는 통신이 필요하므로 외부 통신이 허용되는 등급으로 설정합니다.
   - **환경변수**: `.env.example` 참고. 최소 `ADMIN_PASSWORD`(변경), `PUBLIC_BASE_URL`.
4. 배포 후 `https://<이름>.ax.dongseo.ac.kr/admin` → **메일 시뮬레이터**로 바로 시연할 수 있습니다(Gmail 설정 전에도 동작).
5. Gmail 준비가 끝나면 `MAIL_TRANSPORT=gmail`과 `GMAIL_*` 값을 넣고 재시작합니다 → [docs/GOOGLE_CLOUD_SETUP.md](docs/GOOGLE_CLOUD_SETUP.md)
6. 영상 편집은 별도 설정 없이 동작합니다(이미지에 FFmpeg·Whisper 포함). 서버가 느리면 `VIDEO_RESOLUTION=720`.

> 프로젝트는 30일 후 자동 중지되므로 플랫폼에서 “연장”을 눌러야 합니다.

## 로컬 개발

테스트 단계별 안내와 시연 시나리오: [docs/TESTING.md](docs/TESTING.md)


```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q                       # 가짜 AI로 전체 흐름 테스트 (FFmpeg 없으면 영상 테스트는 건너뜀)
# 영상 포함 전체 테스트는 Docker 안에서:
docker build -t axmail . && docker run --rm -u root -v "$PWD":/src:ro axmail \
  sh -c "pip install -q pytest httpx && cp -r /src /tmp/w && cd /tmp/w && pytest -q"
scripts/run_local.sh                      # .env 자동 로드, http://localhost:8000/admin
```

## 사용 예시 (요청 메일)

```
제목: [카드뉴스] 2026 SW 해커톤 참가자 모집
본문: 일시 12월 20일(토) 10시, 장소 공학관 101호, 대상 재학생, 시상 대상 1팀, 문의 학과사무실
첨부: 행사사진.jpg
```
→ 카드뉴스 시안(PNG 5장 + 게시 본문) 회신 → “승인” 또는 “수정: 표지 문구를 더 짧게” 회신.
“도움말”이라고 보내면 사용법을 회신합니다(AI 토큰 사용 없음).

```
제목: [영상] 해커톤 현장 스케치
본문: 첨부 사진·영상으로 릴스용 20초 영상 부탁해요. 정사각 피드용도요. 마지막에 '내년에도 만나요'.
첨부: 현장1.jpg, 현장2.jpg, 인터뷰.mp4, bgm.mp3
```
→ 9:16·1:1 MP4(인터뷰 음성은 자동 자막) + 썸네일 + SRT 회신 → “수정: 15초로 줄여 주세요” 또는 “승인”.
배경음악은 저작권 문제가 없는 파일만 첨부하세요.
