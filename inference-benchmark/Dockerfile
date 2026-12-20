# syntax=docker/dockerfile:1

# ---------- build stage: resolve deps with uv (frozen lockfile, no dev tools) ----------
FROM python:3.12-slim AS build

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

WORKDIR /app

# Dependency layer first so code changes don't re-resolve packages.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
RUN uv sync --frozen --no-dev

# ---------- runtime stage ----------
FROM python:3.12-slim AS runtime

RUN useradd --create-home --uid 10001 benchmark \
    && mkdir -p /data \
    && chown benchmark /data

WORKDIR /app

COPY --from=build /app/.venv /app/.venv
COPY --from=build /app /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    DATABASE_URL="sqlite:////data/benchmark.db"

USER benchmark

EXPOSE 5000

# Single worker + threads: SQLite tolerates one writing process best, and
# benchmark runs block a request thread for their duration. Generous timeout
# because long-context runs / sweeps can take many minutes.
CMD ["gunicorn", "--bind", "0.0.0.0:5000", \
     "--workers", "1", "--threads", "8", "--timeout", "900", \
     "--access-logfile", "-", "--error-logfile", "-", \
     "app:app"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request,sys; r=urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=3); sys.exit(0 if r.status==200 else 1)"