# 원격(HTTP) 모드용 이미지. 토큰은 이미지에 넣지 않고 실행할 때 JOB_TRACKER_TOKEN으로 넘깁니다.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install . \
    && useradd --system --uid 10001 --home-dir /data app \
    && mkdir -p /data \
    && chown app:app /data

# DB와 백업(DB 옆 backups/)이 모두 /data 볼륨에 쌓입니다.
ENV JOB_TRACKER_DB=/data/tracker.db
USER app
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status == 200 else 1)"

# 컨테이너 안에서는 0.0.0.0이어야 밖에서 닿습니다. 호스트로 열 때 -p 127.0.0.1:8000:8000처럼 루프백에만 연결하세요.
CMD ["job-tracker", "--http", "--host", "0.0.0.0", "--port", "8000"]
