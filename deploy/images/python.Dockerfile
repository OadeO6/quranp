# syntax=docker/dockerfile:1
# Our Python programs, one target each. Build from the repository's root:
#   docker build -f deploy/images/python.Dockerfile --target backend --build-arg BUILD=$(git rev-parse HEAD) .
FROM python:3.12.16-slim-trixie AS base
RUN useradd --system --uid 10001 --no-create-home app

FROM base AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY jobline/python jobline/python
COPY contracts/python contracts/python
COPY libraries libraries
COPY engine engine
COPY backend backend
COPY processor processor
COPY cli cli

FROM build AS build-backend
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package quranp-backend

FROM build AS build-pretend-worker
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package jobline-testing

FROM base AS backend
COPY --from=build-backend /app /app
COPY backend/requests/migrations /migrations
ARG BUILD=unknown
ENV PATH=/app/bin:$PATH QURANP_MIGRATIONS=/migrations QURANP_BUILD=$BUILD QURANP_HOST=0.0.0.0
USER app
ENTRYPOINT ["quranp-backend"]
CMD ["serve"]

# Which ffmpeg decodes a recording is part of its audio's identity, so it is one version, 6.1.1
# (quran_engine.audio), the one that Ubuntu 24.04 has; and its Python is the one we use.
FROM ubuntu:24.04 AS ubuntu
RUN apt-get update \
  && apt-get install --yes --no-install-recommends ffmpeg python3 \
  && rm -rf /var/lib/apt/lists/* \
  && ffmpeg -version | grep -q '^ffmpeg version 6\.1\.1' \
  && useradd --system --uid 10001 --no-create-home app

FROM ubuntu AS build-extract-worker
COPY --from=build /usr/local/bin/uv /usr/local/bin/uv
COPY --from=build /src /src
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never UV_PYTHON=/usr/bin/python3
ENV UV_PROJECT_ENVIRONMENT=/app
WORKDIR /src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package quranp-extract-worker

FROM ubuntu AS extract-worker
COPY --from=build-extract-worker /app /app
# The only place it writes to. A volume that is mounted here takes over the owner.
RUN install --directory --owner app /scratch
ARG BUILD=unknown
ENV PATH=/app/bin:$PATH QURANP_BUILD=$BUILD QURANP_SCRATCH=/scratch
USER app
ENTRYPOINT ["quranp-extract-worker"]

FROM build-extract-worker AS build-cpu-agent
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package quranp-cpu-agent --extra engine

# Without the models: their folder is mounted, and QURANP_BUNDLE names it.
FROM ubuntu AS cpu-agent
# At its first start an engine compiles its main model, which is faster from then on. What it made
# stays in the scratch folder. PyTorch needs a compiler for it, the program openssl and Python's headers.
RUN apt-get update \
  && apt-get install --yes --no-install-recommends g++ openssl python3-dev \
  && rm -rf /var/lib/apt/lists/* \
  && install --directory --owner app /scratch
COPY --from=build-cpu-agent /app /app
ARG BUILD=unknown
ENV PATH=/app/bin:$PATH QURANP_BUILD=$BUILD QURANP_SCRATCH=/scratch QURANP_SLOTS=2
USER app
ENTRYPOINT ["quranp-cpu-agent"]

# Only for local work and tests.
FROM base AS pretend-worker
COPY --from=build-pretend-worker /app /app
ENV PATH=/app/bin:$PATH
USER app
ENTRYPOINT ["jobline-pretend-worker"]
CMD ["--pool", "echo"]
