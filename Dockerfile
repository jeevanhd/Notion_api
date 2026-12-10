FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY --chown=10001:10001 notion_api.py notion_config.py notion_service.py ./
USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=4s --start-period=10s \
    CMD ["python", "-c", "from http.client import HTTPConnection; conn = HTTPConnection('127.0.0.1', 8000, timeout=3); conn.request('GET', '/health'); raise SystemExit(conn.getresponse().status != 200)"]
CMD ["python", "-m", "uvicorn", "notion_api:app", "--host", "0.0.0.0", "--port", "8000", "--limit-concurrency", "32", "--timeout-graceful-shutdown", "15"]
