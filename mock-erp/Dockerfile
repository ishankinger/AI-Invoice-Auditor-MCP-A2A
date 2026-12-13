FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

RUN useradd --create-home --uid 10002 appuser
COPY --chown=appuser:appuser app ./app
COPY --chown=appuser:appuser main.py ./main.py

USER appuser
EXPOSE 8000

CMD ["sh", "-c", "python -m app.seed_erp_data && uvicorn main:app --host 0.0.0.0 --port 8000"]
