# HostelHisab: one container running FastAPI + SQLite (demo). Data lives in the /data volume.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATABASE_URL=sqlite:////data/hostel.db \
    UPLOAD_DIR=/data/uploads

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app

# Hosts like Hugging Face run the container as a non-root user: keep the data dir writable.
RUN mkdir -p /data/uploads && chmod -R 777 /data
EXPOSE 8000

# 1) migrate + seed demo data the first time only, 2) start the web server ($PORT is set by Render)
CMD ["sh", "-c", "python -m app.seed --if-empty && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
