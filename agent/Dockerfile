FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-eng \
        tesseract-ocr-spa \
        tesseract-ocr-deu \
        poppler-utils \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --no-compile -r requirements.txt \
    && find /usr/local/lib/python3.11/site-packages -depth -type d -name tests -exec rm -rf {} +

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data/incoming /data/output /data/reports \
    && chown -R appuser:appuser /data

COPY --chown=appuser:appuser . .

USER appuser

# One image runs every agent role; Docker Compose selects the role per
# container with `command`. Ports: 8000 API gateway, 8100-8106 A2A agents,
# 9101-9105 MCP servers.
EXPOSE 8000 8100-8106 9101-9105

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
