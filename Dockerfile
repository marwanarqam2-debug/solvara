FROM python:3.12-slim
RUN pip install --no-cache-dir "uv==0.5.14"
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN pip install -e ".[dev]" --no-dev && useradd --create-home solvara \
    && mkdir -p /data && chown solvara /data
USER solvara
ENV PATH="/app/.venv/bin:$PATH"
VOLUME /data
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD solvara --db /data/solvara.db status || exit 1
ENTRYPOINT ["solvara", "--db", "/data/solvara.db"]
CMD ["status"]
