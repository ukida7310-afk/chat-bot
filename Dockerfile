FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    HOST=0.0.0.0 \
    PORT=8000 \
    COOKIE_SECURE=true \
    DATABASE_PATH=/data/ukid_ai.db

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --system --gid 10001 ukid \
    && useradd --system --uid 10001 --gid ukid --create-home ukid \
    && mkdir -p /data \
    && chown -R 10001:10001 /data /app

COPY --chown=10001:10001 app.py ./
COPY --chown=10001:10001 templates ./templates
COPY --chown=10001:10001 static ./static

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/ready', timeout=3).read()" || exit 1

CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-1} --threads 8 --timeout 120 --max-requests 1000 --max-requests-jitter 100 app:app"]
