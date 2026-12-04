# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

# merino-ext is a Rust crate that `uv sync` compiles. The toolchain is mounted into that one
# step only, so it stays out of the image. As in embroidery's image, the root rust-toolchain.toml
# selects the compiler, so the image and CI can't drift apart; the base image only provides rustup.
FROM rust:1-slim-trixie AS rust_toolchain
WORKDIR /src
COPY rust-toolchain.toml ./
RUN rustup toolchain install

FROM python:3.14-slim-bookworm

LABEL maintainer="Content Discovery Services (DISCO) Team <disco-team@mozilla.com>"

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Copy over app dependencies
# rust-toolchain.toml makes rustup pick the pinned toolchain when uv sync builds merino-ext.
COPY ./pyproject.toml ./uv.lock ./rust-toolchain.toml ./

# Copy application files (this needs to be done prior to `uv sync` below)
COPY ./dev ./dev
COPY ./apps/merino ./apps/merino
COPY ./apps/fleece/pyproject.toml ./apps/fleece/pyproject.toml
COPY ./apps/hook-eye/pyproject.toml ./apps/hook-eye/pyproject.toml
COPY ./packages/merino-common ./packages/merino-common
COPY ./packages/merino-ext ./packages/merino-ext
COPY ./tools/load-tests/pyproject.toml ./tools/load-tests/pyproject.toml

# Add gcc since there are no wheels for some packages for arm64/aarch64
# (g++/make for gevent on pypy)
# The Rust toolchain is mounted for this step only. merino-ext's target/ (Cargo build output) goes
# to tmpfs, which keeps it out of the layer. Not a cache mount: BuildKit shares those across
# images, and Cargo would reuse build scripts linked against another base image's glibc.
RUN --mount=type=bind,from=rust_toolchain,source=/usr/local/rustup,target=/usr/local/rustup,rw \
    --mount=type=bind,from=rust_toolchain,source=/usr/local/cargo,target=/usr/local/cargo,rw \
    --mount=type=tmpfs,target=/app/packages/merino-ext/target \
    apt-get update && \
    apt-get install -y --no-install-recommends git build-essential libxml2-dev libxslt-dev libzmq3-dev python3-dev libffi-dev && \
    PATH="/usr/local/cargo/bin:$PATH" RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/usr/local/cargo \
      uv sync --frozen --no-cache --no-dev --package merino-load-tests && \
    apt-get remove --yes build-essential libxml2-dev libxslt-dev python3-dev libffi-dev libzmq3-dev && \
    apt-get clean && \
    rm -rf /root/.cache && \
    rm -rf /var/lib/apt/lists/*

ENV LANG=C.UTF-8
ENV PYTHONUNBUFFERED=1
ENV PYTHON_VENV=/app/.venv
ENV PATH="${PYTHON_VENV}/bin:${PATH}"
ENV PYTHONPATH="/home/locust/tools/load-tests"

# Add locust as a non-root user
RUN useradd --create-home locust
WORKDIR /home/locust
RUN ln -s /app/dev dev && \
    ln -s /app/apps/merino/merino merino && \
    ln -s /app/packages/merino-common merino-common

COPY ./tools/load-tests/common ./tools/load-tests/common
COPY ./tools/load-tests/data ./tools/load-tests/data
COPY ./tools/load-tests/locustfiles ./tools/load-tests/locustfiles


# Expose ports for the web UI and the locust master
EXPOSE 8089 5557

USER locust
ENTRYPOINT ["uv", "run", "--no-project", "locust", "-f", "tools/load-tests/locustfiles/"]
