FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install .

# Run as an unprivileged user; config is mounted read-only at
# /etc/qatlas-match/config.yaml (see deploy/docker-compose.example.yaml).
RUN useradd --create-home --uid 10001 qatlas
USER qatlas

EXPOSE 8601
CMD ["uvicorn", "qatlas_match.service.app:app", "--host", "0.0.0.0", "--port", "8601"]
