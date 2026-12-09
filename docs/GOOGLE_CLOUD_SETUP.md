# Google Cloud 준비물 (Gmail 연동)

메일로AX MVP는 **Gmail API(OAuth)**로 메일을 읽고 같은 대화로 회신합니다.
아래 항목이 준비되면 AX 플레이그라운드 환경변수 4개(`MAIL_TRANSPORT`, `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN`)만 넣으면 됩니다.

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
