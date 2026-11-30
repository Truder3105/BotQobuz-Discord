# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    QOBUZPROXY_DATA_DIR=/app/data \
    FFMPEG_PATH=/usr/bin/ffmpeg

# FFmpeg (PCM 48 kHz), libopus0 (requerido por discord.py en Linux),
# nodejs (resolución de firmas JS en yt-dlp desde IPs de nube) y git
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libopus0 nodejs git ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Capa de dependencias (se cachea mientras pyproject.toml no cambie)
COPY pyproject.toml README.md ./
COPY bot/__init__.py bot/__init__.py
RUN pip install --upgrade pip setuptools wheel \
    && pip install .

# Código fuente
COPY bot/ bot/
RUN pip install --no-deps --force-reinstall .

# Usuario sin privilegios
RUN useradd --create-home --uid 1000 botqobuz \
    && mkdir -p /app/data \
    && chown -R botqobuz:botqobuz /app
USER botqobuz

VOLUME ["/app/data"]
EXPOSE 8689

HEALTHCHECK --interval=60s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8689/api/status', timeout=5); sys.exit(0)" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "bot.main"]
