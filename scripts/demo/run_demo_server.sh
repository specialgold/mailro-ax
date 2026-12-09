#!/usr/bin/env bash
# 시연 서버 (Docker: FFmpeg·Whisper 포함) → http://localhost:8768/admin/mailbox
#   AI 문구는 시연용 예시 응답(scripts/demo/demo_llm.py). 실제 AI로 하려면 LLM_BACKEND 줄을 지우고
#   OPENAI_BASE_URL / OPENAI_API_KEY 를 넣으세요.
set -euo pipefail
cd "$(dirname "$0")/../.."
docker build -q -t axmail:demo . >/dev/null
docker rm -f axdemo >/dev/null 2>&1 || true
docker run -d --name axdemo -p 8768:8000 -v "$PWD":/src:ro -w /src \
  -e DATABASE_URL=sqlite:////tmp/demo.db -e ADMIN_DEV_MODE=true \
  -e ADMIN_EMAILS="${ADMIN_EMAILS:-bjchoi@g.dongseo.ac.kr}" \
  -e ALLOWED_DOMAINS=dongseo.ac.kr,g.dongseo.ac.kr -e SERVICE_ADDRESS="${SERVICE_ADDRESS:-mailro-ax@example.com}" \
  -e LLM_BACKEND=scripts.demo.demo_llm:backend -e OPENAI_API_KEY=demo \
  -e POLL_INTERVAL_SEC=3 -e PYTHONDONTWRITEBYTECODE=1 \
  axmail:demo uvicorn app.main:app --host 0.0.0.0 --port 8000 >/dev/null
echo "▶ http://localhost:8768/admin/mailbox   (종료: docker rm -f axdemo)"
echo "▶ 시연 영상 녹화: .venv/bin/python scripts/demo/record_demo.py --out demo/메일로AX_시연영상.mp4"
