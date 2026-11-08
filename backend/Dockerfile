FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    TMPDIR=/tmp/university-copilot
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home copilot \
    && mkdir -p /tmp/university-copilot \
    && chown copilot:copilot /tmp/university-copilot
COPY requirements-backend.txt ./
COPY backend/requirements-staging.txt ./backend/
RUN pip install -r requirements-backend.txt -r backend/requirements-staging.txt
COPY backend ./backend
COPY ai_contracts ./ai_contracts
USER copilot
CMD ["python", "-m", "backend.railway_runtime", "serve"]
