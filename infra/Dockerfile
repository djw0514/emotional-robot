# Review and pin an image digest before a real release.
FROM python:3.12-slim-bookworm

ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml requirements.lock ./
COPY services/api/src/ ./services/api/src/
# The constraint file pins dependencies; install only runtime requirements.
# Local semantic embeddings are deliberately not part of this initial image.
RUN python -m pip install --no-cache-dir --constraint requirements.lock . \
    && groupadd --gid 10001 robot \
    && useradd --uid 10001 --gid robot --no-create-home robot \
    && mkdir -p /var/lib/robot \
    && chown robot:robot /var/lib/robot \
    && chmod 0700 /var/lib/robot

USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "emotional_robot.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--no-proxy-headers"]
