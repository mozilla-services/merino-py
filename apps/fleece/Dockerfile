ARG PYTHON_VERSION=3.14

FROM python:${PYTHON_VERSION}-slim AS app_base

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Set environment variables
ENV PYTHONUNBUFFERED=True
ENV UV_COMPILE_BYTECODE=1
ENV APP_HOME=/app

# Set working directory
WORKDIR $APP_HOME

RUN groupadd --gid 10001 app \
  && useradd -m -g app --uid 10001 -s /usr/sbin/nologin app

# uv needs every workspace manifest, but only this service and its shared package.
COPY pyproject.toml uv.lock LICENSE version.json ./
COPY apps/fleece ./apps/fleece
COPY packages/merino-common ./packages/merino-common
COPY apps/merino/pyproject.toml ./apps/merino/pyproject.toml
COPY apps/hook-eye/pyproject.toml ./apps/hook-eye/pyproject.toml
COPY packages/merino-ext/pyproject.toml ./packages/merino-ext/pyproject.toml
COPY tools/load-tests/pyproject.toml ./tools/load-tests/pyproject.toml

# Install app dependencies. Clean up build tools after.
# `en_core_web_md` is also installed by default (see DISCO-4606).
RUN apt-get update && \
    apt-get install --yes build-essential && \
    uv sync --frozen --no-cache --no-dev --package merino-common --package merino-fleece && \
    uv run --no-project -- spacy download en_core_web_md && \
    apt-get remove --yes build-essential && \
    apt-get -q --yes autoremove && \
    apt-get clean && \
    rm -rf /root/.cache && \
    rm -rf /var/lib/apt/lists/*

# Set the PATH environment variable
ENV PATH="$APP_HOME/.venv/bin:$PATH"

# Now create the final context that runs the web api
FROM app_base AS web_api

EXPOSE 8000

USER app

ENTRYPOINT ["uv", "run", "--no-project", "fastapi", "run"]
# Note:
#   * `--proxy-headers` is used as Merino will be running behind an load balancer.
#   * Only use one Uvicorn worker process per container. Replication and container
#     management will be handled by container orchestration.
CMD ["apps/fleece/merino_fleece/main.py", "--proxy-headers", "--host", "0.0.0.0", "--port", "8000"]
