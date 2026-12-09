#!/usr/bin/env bash
# 메일로AX 로컬 실행 (관리자 화면: http://localhost:8000/admin)
#
#  - 프로젝트 폴더의 .env 를 자동으로 읽습니다 (AX 플레이그라운드 프로젝트 화면의 .env 를 복사해 두면
#    OPENAI_BASE_URL/OPENAI_API_KEY 로 ax-local 을 그대로 쓸 수 있습니다).
#  - DB는 항상 로컬 SQLite(axmail.db)를 씁니다. 플랫폼 DB는 외부에서 접속되지 않기 때문입니다.
#  - 관리자 인증은 끄고(로컬 전용) 실행합니다.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -x .venv/bin/python ]; then
  echo "▶ 가상환경 생성 및 패키지 설치 (최초 1회)"
  python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements-dev.txt
fi

export DATABASE_URL="${LOCAL_DATABASE_URL:-sqlite:///./axmail.db}"
export ADMIN_DEV_MODE=true
export PORT="${PORT:-8000}"

command -v ffmpeg >/dev/null || echo "ℹ ffmpeg 없음: 영상은 편집 계획(텍스트)까지만 만들어집니다. (brew install ffmpeg 로 설치 가능)"
[ -f "${ENV_FILE:-.env}" ] || echo "ℹ .env 없음: AI 처리(분류·생성)가 오류로 기록됩니다. .env.example 을 참고해 .env 를 만드세요."

echo "▶ http://localhost:${PORT}/admin"
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "${PORT}"
