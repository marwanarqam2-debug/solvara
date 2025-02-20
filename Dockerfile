# Solvara container image: two targets from one definition.
#
#   runtime (default in compose.yaml) -- the CLI only, no dev tools,
#     database on the /data volume, runs as the unprivileged
#     `solvara` user.
#   dev -- runtime plus the locked dev extra (pytest, ruff, mypy),
#     git and make, for the compose `dev` profile and the
#     devcontainer. Its virtualenv lives in /opt/venv, outside
#     /app, so bind-mounting the checkout over /app does not hide
#     the installed toolchain.
#
# Build one explicitly with:
#   docker build --target runtime -t solvara:local .
#   docker build --target dev -t solvara:dev .

FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_LINK_MODE=copy
# uv is pinned to the version CI installs, so a container build and
# a CI run resolve the lockfile with the same tool.
RUN pip install --no-cache-dir "uv==0.5.14" \
    && useradd --create-home solvara
WORKDIR /app

FROM base AS dev
RUN apt-get update \
    && apt-get install -y --no-install-recommends git make \
    && rm -rf /var/lib/apt/lists/*
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    SOLVARA_DB=/data/solvara.db
COPY pyproject.toml uv.lock README.md Makefile ./
COPY src ./src
COPY tests ./tests
COPY tools ./tools
RUN pip install -e ".[dev]" \
    && mkdir -p /data \
    && chown -R solvara /opt/venv /data
USER solvara
VOLUME /data
CMD ["sleep", "infinity"]

# Runtime is last so a bare `docker build .` (as the release
# workflow runs) produces the CLI image, not the dev image.
FROM base AS runtime
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN pip install -e ".[dev]" --no-dev \
    && mkdir -p /data && chown solvara /data
USER solvara
ENV PATH="/app/.venv/bin:$PATH"
VOLUME /data
# `status` opens (creating if needed) the database and reports the
# schema, so a healthy container is one whose volume is writable
# and whose database migrates cleanly -- not just a live process.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD solvara --db /data/solvara.db status || exit 1
ENTRYPOINT ["solvara", "--db", "/data/solvara.db"]
CMD ["status"]

