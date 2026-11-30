# Multi-arch (arm64 + amd64): python:3.12-slim has both.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv/lodgr

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY sim ./sim
COPY packs ./packs

RUN useradd --system --uid 10001 --home /srv/lodgr lodgr && mkdir -p var && chown lodgr var
USER lodgr

EXPOSE 8000
CMD ["python", "-m", "app", "serve"]
