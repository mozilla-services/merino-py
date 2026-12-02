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
COPY apps/merino ./apps/merino
COPY packages/merino-common ./packages/merino-common
COPY apps/fleece/pyproject.toml ./apps/fleece/pyproject.toml
COPY apps/hook-eye/pyproject.toml ./apps/hook-eye/pyproject.toml
COPY tools/load-tests/pyproject.toml ./tools/load-tests/pyproject.toml
COPY dev ./dev

# Install maxmind db and app dependencies. Clean up build tools after
RUN apt-get update && \
    apt-get install --yes build-essential libxml2-dev libxslt-dev python3-dev libffi-dev libmaxminddb0 libmaxminddb-dev && \
    uv sync --frozen --no-cache --no-dev --package merino --package merino-common && \
    apt-get remove --yes build-essential libxml2-dev libxslt-dev python3-dev libffi-dev && \
    apt-get -q --yes autoremove && \
    apt-get clean && \
    rm -rf /root/.cache && \
    rm -rf /var/lib/apt/lists/*

# Set the PATH environment variable
ENV PATH="$APP_HOME/.venv/bin:$PATH"

# Create a build context that can be used for running merino jobs
FROM app_base AS job_runner

USER app

# Set entrypoint to use uv
ENTRYPOINT ["uv", "run", "--no-project", "python", "-m", "merino.jobs.cli"]

# Create a build context that can be used for running the framed widgets promoter job
# Largely a copy of the job-runner target, but with a little customization
FROM app_base AS framed_widgets_promoter

RUN apt-get update && \
    apt-get install --yes curl && \
    apt-get -q --yes autoremove && \
    apt-get clean && \
    rm -rf /root/.cache && \
    rm -rf /var/lib/apt/lists/*

# download the Wiz CLI and make it executable
RUN curl -fsSLo /usr/local/bin/wizcli https://downloads.wiz.io/v1/wizcli/latest/wizcli-linux-amd64 && chmod +x /usr/local/bin/wizcli

USER app

# Set entrypoint to use uv
ENTRYPOINT ["uv", "run", "--no-project", "python", "-m", "merino.jobs.cli"]

# Now create the final context that runs the web api
FROM app_base AS web_api

EXPOSE 8000

USER app

ENTRYPOINT ["uv", "run", "--no-project", "fastapi", "run"]
# Note:
#   * `--proxy-headers` is used as Merino will be running behind an load balancer.
#   * Only use one Uvicorn worker process per container. Replication and container
#     management will be handled by container orchestration.
CMD ["apps/merino/merino/main.py", "--proxy-headers", "--host", "0.0.0.0", "--port", "8000"]
