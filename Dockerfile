# syntax=docker/dockerfile:1

ARG NODE_IMAGE=node:22-bookworm-slim
ARG PNPM_VERSION=10.17.1
ARG UV_VERSION=0.11.28

FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS ui-base

WORKDIR /app/front

ARG PNPM_VERSION
ENV PNPM_HOME=/pnpm
ENV PATH=$PNPM_HOME:$PATH

RUN corepack enable pnpm \
    && corepack prepare pnpm@${PNPM_VERSION} --activate

FROM ui-base AS ui-deps

COPY front/pnpm-lock.yaml front/pnpm-workspace.yaml ./
RUN pnpm fetch

COPY front/package.json ./
RUN pnpm install --frozen-lockfile --offline

FROM ui-base AS ui-builder

COPY --from=ui-deps /app/front/node_modules ./node_modules
COPY front ./

ENV NODE_ENV=production

RUN pnpm build

FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv

FROM python:3.14-slim AS runner

LABEL org.opencontainers.image.source="https://github.com/dyedd/lens"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LENS_DATABASE_URL=sqlite+aiosqlite:////app/data/data.db
ENV PATH=/app/.venv/bin:$PATH

WORKDIR /app

RUN apt-get update \
    && apt-get install --yes --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
COPY packages/lens-gateway/pyproject.toml packages/lens-gateway/README.md ./packages/lens-gateway/
COPY backend/pyproject.toml ./backend/
# Resolving workspace metadata reads the dynamic version files.
COPY packages/lens-gateway/src/lens_gateway/VERSION.txt ./packages/lens-gateway/src/lens_gateway/
COPY backend/src/lens_backend/VERSION.txt ./backend/src/lens_backend/
RUN --mount=type=bind,from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-workspace --package lens-backend --link-mode=copy \
    && mkdir -p /app/data

COPY packages/lens-gateway/src ./packages/lens-gateway/src
COPY backend/src ./backend/src
RUN --mount=type=bind,from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable --package lens-backend --link-mode=copy

COPY --chmod=755 scripts/docker/app-entrypoint.sh /usr/local/bin/app-entrypoint
COPY --from=ui-builder /app/front/dist /app/front/dist

EXPOSE 3000

ENTRYPOINT ["app-entrypoint"]
