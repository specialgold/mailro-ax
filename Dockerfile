# 메일로AX — AX 플레이그라운드 배포용 (컨테이너 1개: 웹 관리자 + 메일 폴링 워커)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    TZ=Asia/Seoul

# 카드뉴스 한글 렌더링용 폰트
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-nanum tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

RUN useradd --create-home --uid 10001 axmail && chown -R axmail /app
USER axmail

EXPOSE 8000
# 워커가 앱 내부에서 돌기 때문에 uvicorn worker는 1개로 고정
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
