ARG PYTHON_VERSION=3.14

# merino-ext is a Rust crate that `uv sync` compiles. The toolchain is mounted into that one
# step only, so it stays out of the image. As in embroidery's image, the root rust-toolchain.toml
# selects the compiler, so the image and CI can't drift apart; the base image only provides rustup.
FROM rust:1-slim-trixie AS rust_toolchain
WORKDIR /src
COPY rust-toolchain.toml ./
RUN rustup toolchain install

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
# rust-toolchain.toml makes rustup pick the pinned toolchain when uv sync builds merino-ext.
COPY pyproject.toml uv.lock LICENSE version.json rust-toolchain.toml ./
COPY apps/merino ./apps/merino
COPY packages/merino-common ./packages/merino-common
COPY packages/merino-ext ./packages/merino-ext
COPY apps/fleece/pyproject.toml ./apps/fleece/pyproject.toml
COPY apps/hook-eye/pyproject.toml ./apps/hook-eye/pyproject.toml
COPY tools/load-tests/pyproject.toml ./tools/load-tests/pyproject.toml
COPY dev ./dev

# Install maxmind db and app dependencies. Clean up build tools after
# The Rust toolchain is mounted for this step only. merino-ext's target/ (Cargo build output) goes
# to tmpfs, which keeps it out of the layer. Not a cache mount: BuildKit shares those across
# images, and Cargo would reuse build scripts linked against another base image's glibc.
RUN --mount=type=bind,from=rust_toolchain,source=/usr/local/rustup,target=/usr/local/rustup,rw \
    --mount=type=bind,from=rust_toolchain,source=/usr/local/cargo,target=/usr/local/cargo,rw \
    --mount=type=tmpfs,target=/app/packages/merino-ext/target \
    apt-get update && \
    apt-get install --yes build-essential libxml2-dev libxslt-dev python3-dev libffi-dev libmaxminddb0 libmaxminddb-dev && \
    PATH="/usr/local/cargo/bin:$PATH" RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/usr/local/cargo \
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

# latest as of 2026-12-02
ARG WIZCLI_VERSION=1.87.0

# download the Wiz CLI and make it executable
ADD --chmod=755 \
    https://downloads.wiz.io/v1/wizcli/${WIZCLI_VERSION}/wizcli-linux-amd64 \
    /usr/local/bin/wizcli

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
