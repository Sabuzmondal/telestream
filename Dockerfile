FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

# Install ffmpeg for lightweight live audio-only transcoding (AC3/DD5.1/EAC3/DTS -> stereo AAC)
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && (pip install --no-cache-dir cryptg || echo "cryptg optional install skipped")

COPY app ./app
COPY static ./static
COPY login.py .

RUN mkdir -p /app/data

EXPOSE 8000

# Respect dynamic $PORT provided by Render / cloud hosts and honor HTTPS proxy headers
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
