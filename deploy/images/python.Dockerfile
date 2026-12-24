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
COPY backend/requests backend/requests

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

# Only for local work and tests.
FROM base AS pretend-worker
COPY --from=build-pretend-worker /app /app
ENV PATH=/app/bin:$PATH
USER app
ENTRYPOINT ["jobline-pretend-worker"]
CMD ["--pool", "echo"]
