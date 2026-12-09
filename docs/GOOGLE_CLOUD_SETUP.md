# Gmail 연동 가이드

메일로AX MVP는 **Gmail API(OAuth)**로 메일을 읽고 같은 대화로 회신합니다.

## 빠른 순서 (개인 Gmail 기준, 약 15분)

개인 Gmail을 그대로 쓰는 경우 **+주소**(예: `아이디+ax@gmail.com`)를 서비스 주소로 씁니다.
앱은 이 주소로 온 메일만 처리하고, 나머지 개인 메일은 읽지도 답하지도 않습니다.
회신의 답장 주소(Reply-To)도 +주소로 지정되므로 “승인” 답장이 그대로 이어집니다.

### 1) Google Cloud 콘솔 (https://console.cloud.google.com, 서비스로 쓸 Gmail 계정으로 로그인)

1. 상단 프로젝트 선택 → **새 프로젝트** → 이름 `mailro-ax` → 만들기
2. **API 및 서비스 → 라이브러리** → `Gmail API` 검색 → **사용**
3. **Google 인증 플랫폼(Google Auth Platform) → 시작하기**
   - 앱 이름: `메일로AX`, 사용자 지원 이메일: 본인 Gmail
   - 대상: **외부(External)**
   - 연락처 이메일: 본인 Gmail → 동의 → 만들기
4. **데이터 액세스 → 범위 추가 또는 삭제** → 직접 입력에 `https://www.googleapis.com/auth/gmail.modify` → 추가 → 저장
5. **대상(Audience) → 앱 게시 → 프로덕션으로 푸시** (⚠ 테스트 상태로 두면 토큰이 7일 뒤 만료됨)
   - 검수 없이 본인 계정에서 쓰는 데는 문제 없습니다. 로그인 시 “확인되지 않은 앱” 경고가 뜹니다.
6. **클라이언트 → 클라이언트 만들기** → 애플리케이션 유형 **데스크톱 앱** → 이름 `mailro-ax-desktop` → 만들기 → **JSON 다운로드**

### 2) 토큰 발급 (내 PC, 프로젝트 폴더에서)

```bash
.venv/bin/python scripts/gmail_auth.py ~/Downloads/client_secret_XXXX.json --alias ax
```
브라우저가 열리면 같은 Gmail로 로그인 → “확인되지 않은 앱” 화면에서 **고급 → 메일로AX(으)로 이동** → **허용**.
결과는 화면에 나오지 않고 `.env.gmail` 파일(본인만 읽기 가능, git 제외)에 저장됩니다.

### 3) 점검 (메일을 보내지 않음)

```bash
.venv/bin/python scripts/gmail_check.py
```
토큰 유효 여부, 처리 대상 검색어, 지금 잡히는 메일 수를 보여줍니다.

### 4) 플레이그라운드에 입력

`.env.gmail`의 5줄(`MAIL_TRANSPORT`, `SERVICE_ADDRESS`, `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`)을
프로젝트 환경변수에 넣고 재시작 → 관리자 **시스템** 메뉴에서 “Gmail OAuth 연결됨” 확인.

### 5) 실제 메일 테스트

학교 계정(허용 도메인)에서 `아이디+ax@gmail.com`으로 `[SNS] 테스트` 메일 → 1분 안에 같은 대화로 회신 → “승인” 답장.
서비스 계정 자신이 보낸 메일은 무시하므로 반드시 다른 계정에서 보내세요.

### 주의

- 이 토큰은 **해당 Gmail 전체를 읽고 보낼 수 있는 권한**입니다. `.env.gmail`과 환경변수 값을 외부에 공유하지 마세요.
- 연결을 끊으려면 https://myaccount.google.com/permissions 에서 “메일로AX” 액세스를 삭제하면 즉시 무효가 됩니다.
- 비밀번호를 바꾸면 토큰이 무효화될 수 있습니다 → 2)부터 다시 실행.

---

# 참고: 학교 Workspace 계정을 쓰는 경우

## 체크리스트

| # | 항목 | 위치 | 비고 |
|---|---|---|---|
| 1 | **서비스 전용 Gmail 계정** | — | 요청을 받을 주소. 개인 메일함과 분리 권장 (예: 학교 Workspace의 공용 계정 또는 새 Gmail) |
| 2 | **Google Cloud 프로젝트** | console.cloud.google.com > 프로젝트 만들기 | 이름 예: `mailroax` |
| 3 | **Gmail API 사용 설정** | API 및 서비스 > 라이브러리 > "Gmail API" > 사용 | |
| 4 | **OAuth 동의 화면(Google Auth Platform)** | API 및 서비스 > OAuth 동의 화면 | 아래 "사용자 유형" 참고 |
| 5 | **범위(Scope) 추가** | 동의 화면 > 데이터 액세스 | `https://www.googleapis.com/auth/gmail.modify` 1개 (읽기·라벨·발송) |
| 6 | **테스트 사용자 등록** (External인 경우) | 동의 화면 > 대상 | 1번 서비스 계정 주소 추가 |
| 7 | **OAuth 클라이언트 ID** | API 및 서비스 > 사용자 인증 정보 > 만들기 > OAuth 클라이언트 ID | 유형 **데스크톱 앱**, JSON 다운로드 |
| 8 | **Refresh token 발급** | 내 PC | `python scripts/gmail_auth.py client_secret.json` → 1번 계정으로 로그인 |

## 사용자 유형 — 중요

- **Internal (권장)**: 서비스 계정이 학교 Google Workspace(예: `@g.dongseo.ac.kr`) 소속이면 선택 가능. 검수 불필요, 토큰 만료 문제 없음. Workspace 관리자가 API 접근을 막아두었다면 관리자 허용이 필요할 수 있습니다.
- **External + 테스트 모드**: 개인 Gmail이면 이것만 가능. ⚠️ **테스트 모드에서 발급한 refresh token은 7일 후 만료**됩니다. 시연 기간이 7일을 넘으면 동의 화면을 **"프로덕션으로 게시"**로 바꾼 뒤 토큰을 다시 발급하세요. (`gmail.modify`는 제한된 범위라 미검수 상태에서는 로그인 시 "확인되지 않은 앱" 경고가 뜨지만, 본인 계정 1개 사용에는 지장 없습니다.)

## 네트워크(배포 환경) 확인 사항

AX 플레이그라운드 컨테이너에서 아래 외부 주소로 **나가는(outbound) HTTPS 연결**이 허용돼야 합니다. 가이드상 "학사·개인정보 등급" 앱은 외부 인터넷이 차단되므로, 앱 데이터 등급을 **일반(공개) 등급**으로 등록해야 합니다.

- `oauth2.googleapis.com`, `gmail.googleapis.com`, `www.googleapis.com` (Gmail)
- (선택) `api.openai.com` — `VIDEO_PROVIDER=openai`로 Sora를 쓸 때만. 기본 로컬 영상 편집은 외부 통신이 필요 없습니다.

외부 인바운드 포트·고정 IP·도메인은 필요 없습니다(폴링 방식).

## (선택) 나중에 고려할 것

- **Pub/Sub 푸시 알림**(`users.watch`): 폴링 대신 실시간 수신. 공개 HTTPS 엔드포인트와 Pub/Sub 토픽이 필요하므로 MVP에서는 폴링을 씁니다.
- **서비스 계정 + 도메인 전체 위임**: Workspace 관리자 권한이 있으면 refresh token 없이 운영 가능.
