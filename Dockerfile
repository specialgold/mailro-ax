# 메일로AX — AX 플레이그라운드 배포용
# 컨테이너 1개: 웹 관리자 + 메일 폴링 워커 + 로컬 영상 편집(FFmpeg) + 음성 인식(Whisper)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    TZ=Asia/Seoul \
    HF_HUB_DISABLE_TELEMETRY=1

# 한글 폰트(카드뉴스·영상 자막), FFmpeg(영상 편집)
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-nanum tzdata ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN useradd --create-home --uid 10001 axmail \
    && mkdir -p /opt/whisper && chown axmail /opt/whisper
USER axmail

# 음성 인식 모델을 이미지에 미리 내려받아 둔다(실행 중 외부 통신 불필요).
# 실패해도 빌드는 계속되며, 그 경우 실행 중 처음 사용할 때 다운로드를 시도한다.
ARG WHISPER_MODEL=small
ENV WHISPER_MODEL=${WHISPER_MODEL} \
    WHISPER_MODEL_DIR=/opt/whisper
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('${WHISPER_MODEL}', device='cpu', compute_type='int8', download_root='/opt/whisper')" \
    || echo "[경고] Whisper 모델 사전 다운로드 실패"

COPY --chown=axmail app ./app

EXPOSE 8000
# 워커가 앱 내부에서 돌기 때문에 uvicorn worker는 1개로 고정
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
