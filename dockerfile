# syntax=docker/dockerfile:1.29@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183

FROM ghcr.io/astral-sh/uv:python3.15-trixie-slim@sha256:864fec3566dc96fed76c6cc5aeb3b7d4f508f857b9ab976f418afcc502baafcf AS builder

ENV GIT_TERMINAL_PROMPT=0 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock README.md ./

RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=github_token,required=true \
    set -eu; \
    github_token="$(cat /run/secrets/github_token)"; \
    git config --global url."https://x-access-token:${github_token}@github.com/".insteadOf "https://github.com/"; \
    uv sync --locked --no-dev --no-install-project; \
    git config --global --unset-all url."https://x-access-token:${github_token}@github.com/".insteadOf

COPY app ./app

FROM python:3.15-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS runtime

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONPATH="/app" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --create-home --shell /usr/sbin/nologin knotum

COPY --from=builder --chown=knotum:knotum /app/.venv ./.venv
COPY --from=builder --chown=knotum:knotum /app/app ./app

# pyproject.toml stays in the runtime image: the app resolves its version from it at
# startup (knotum_core.get_project_version).
COPY --chown=knotum:knotum pyproject.toml ./pyproject.toml

# Migrations + Alembic config so the migrate service can run `alembic upgrade head`.
COPY --chown=knotum:knotum alembic.ini ./alembic.ini
COPY --chown=knotum:knotum migrations ./migrations

RUN mkdir -p /app/logs && chown -R knotum:knotum /app

USER knotum

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2).read()" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
