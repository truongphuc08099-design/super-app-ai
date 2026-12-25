FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 user

WORKDIR /app

COPY requirements-docker.txt ./
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements-docker.txt

COPY --chown=user:user app ./app
COPY --chown=user:user static ./static
COPY --chown=user:user icm_templates ./icm_templates
COPY --chown=user:user apps ./apps
COPY --chown=user:user AGENTS.md ./AGENTS.md

RUN mkdir -p /app/data/keystore \
    && chown -R user:user /app

USER user

ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH \
    PORT=10000 \
    CLOUD_MODE=1

EXPOSE 10000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
