# ДЗ-6: API IP-калькулятора.
# Multi-stage, непривилегированный пользователь (uid 10001), healthcheck.
FROM python:3.12-slim AS builder
WORKDIR /build
COPY requirements.txt ./
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.12-slim
RUN groupadd --gid 10001 api \
    && useradd --uid 10001 --gid api --create-home --home-dir /home/api api \
    && mkdir -p /data \
    && chown api:api /data
WORKDIR /app
COPY --from=builder /install /usr/local
COPY app.py ./
USER api
EXPOSE 8080
ENV IPCALC_DB_PATH=/data/ipcalc.db
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)" || exit 1
# 1 worker (SQLite без конкурентных писателей) + потоки; БД — на PVC /data
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "8", "--timeout", "30", "app:app"]