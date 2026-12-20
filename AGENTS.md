# Lens Repository Guide

## Project Overview

Lens is a multi-provider LLM gateway for authentication, model-group routing, protocol conversion, upstream requests, failover, and request and usage logging. The repository is a Python 3.14+ uv workspace with four main components:

- `packages/lens-gateway/`: the pure gateway engine Python package (distribution name `lens-gateway`, import name `lens_gateway`, package version read from `packages/lens-gateway/src/lens_gateway/VERSION.txt` and exposed as `lens_gateway.__version__`). It contains `core/` (`context_windows`, `cooldown_rules`, `errors`, `model_group_matching`, `model_group_status`, `model_name_parser`, `model_names`, `model_prices`, `model_protocols`, `privacy_builtin_scanners`, `privacy_rules`, `protocol_reachability`, `runtime_channel_ids`, `upstream_rules`, and `urls`), `models/` (`channels`, `health`, `model_groups`, `model_prices`, `privacy`, `protocols`, `site_model_test`, `sites`, `upstream_rules`, and `validation`), `converters/`, `router/`, `VERSION.txt`, and `__init__.py`. It has no database, ORM, persistence, Alembic migrations, CLI, or FastAPI dependency; its dependencies are only `httpx`, `pydantic`, and `regex`, and it contains no frontend assets. Only `lens-gateway` is intended for PyPI distribution; `backend/` and `front/` ship only in the container image.
- `backend/`: the in-repository demo FastAPI backend and `lens` CLI (distribution `lens-backend`, import name `lens_backend`, application version read from `backend/src/lens_backend/VERSION.txt` and exposed as `lens_backend.__version__`, source under `backend/src/lens_backend`, tests under `backend/tests`). It depends on `lens-gateway` for converters, router, and pure models, and contains persistence and database access (`persistence/`, `core/{auth,config,db,time_zone,user_agents}.py`, `models/{auth,backups,cronjobs,gateway_keys,overview,request_logs,settings,site_import}.py`), the Alembic environment and migrations (`alembic.ini`, `alembic/`, `migrations.py`, with revisions under `backend/src/lens_backend/alembic/versions/`; historical migrations import `lens_gateway` directly), `api/`, `service/`, `upstream_request.py`, `cronjob_runner.py`, `cli.py`, `main.py`, and `VERSION.txt`. The CLI provides `serve`, `dev`, `migrate`, `setup`, `seed-admin`, and `db upgrade|downgrade|revision|current|history|stamp|check`. The backend API, version check, backup export, and User-Agent use the `lens_backend` application version. It is not published to PyPI.
- `front/`: the React console, built into `front/dist`. It is not published and ships only in the container image.
- `docs/`: the VitePress documentation site.

The `front/` console and `docs/` site use pnpm. Both Python packages derive their build version from their own `VERSION.txt`. `scripts/bump_version.py` increments the unified Release version in `VERSION.txt` and synchronizes `backend/src/lens_backend/VERSION.txt` and `docs/public/version.txt`; only when `--package-changed` is passed does it also update `packages/lens-gateway/src/lens_gateway/VERSION.txt`. `release.yml` compares `packages/lens-gateway` between the latest `v*` tag and `HEAD` to decide whether to pass `--package-changed`: changes limited to `front/` or `backend/` bump the application version, container image, and GitHub Release while the `lens-gateway` package version stays unchanged, and changes to `packages/lens-gateway` bump both to the same version. The bump step outputs `package_changed` and `package_version` for the conditional PyPI publish job.

See the [development setup](docs/development/setup.md), [quick start](docs/guide/quick-start.md), and [configuration reference](docs/reference/configuration.md) for local setup and operation.

## Build and Test Commands

Run backend commands from the repository root with `uv run --no-sync`.

Install the locked workspace dependencies with `uv sync --locked`.

When updating `uv.lock`, set the official package index explicitly:

```powershell
$env:UV_DEFAULT_INDEX = "https://pypi.org/simple"
uv lock
```

Check that wheel and source archive URLs in `uv.lock` use `pypi.org` or `files.pythonhosted.org`.

Check Python syntax across the workspace:

```bash
uv run --no-sync python -m compileall -q packages/lens-gateway/src backend/src backend/tests scripts
```

Check backend formatting and lint with the CI paths:

```bash
uv run --no-sync ruff check packages/lens-gateway backend scripts
uv run --no-sync ruff format --check packages/lens-gateway backend scripts
```

The root `pyproject.toml` defines the uv workspace (`packages/lens-gateway` and `backend`), the `dev` dependency group, and the Ruff (`target-version = "py314"`) and pytest configuration.

Build the core package distribution with `uv build --package lens-gateway` from the repository root (or `packages/lens-gateway/src`):

```bash
uv build --package lens-gateway
```

Lint and build the console from `front/`:

```bash
pnpm lint
pnpm build
```

Build the documentation site from `docs/`:

```bash
pnpm build
```

## Code Style Guidelines

Follow the [backend coding style](.agents/BACKEND-CODING-STYLE.md) for Python and the [frontend coding style](.agents/FRONTEND-CODING-STYLE.md) for TypeScript and React. Follow [DESIGN.md](.agents/DESIGN.md) for frontend visual decisions.

Format and lint only the changed backend files:

```bash
uv run --no-sync ruff format <paths>
uv run --no-sync ruff check --fix <paths>
```

Format and lint changed frontend files from `front/`:

```bash
pnpm exec biome check --write <paths>
```

## Testing Instructions

Add tests only when requested, required by repository guidance, or needed to verify specific behavior that existing tests do not cover. Run relevant existing tests and checks, and verify that the requested behavior works as intended.

Choose the applicable commands below according to the changed component.

### Backend HTTP tests

- Put API tests in `backend/tests/api/test_<area>_api.py` and send requests through the `client` fixture so they exercise the actual routes and middleware.
- Prioritize successful workflows through core endpoints. An admin CRUD test may cover listing, creation, retrieval, update, and deletion. Test gateway requests and responses through the corresponding public protocol endpoints.
- Prepare state through public endpoints or shared fixtures from `backend/tests/conftest.py`. Reuse `admin_headers`, `create_site`, `create_model_group`, `create_gateway_key`, and `create_site_group_and_key`.
- Use the temporary SQLite database provided by `app_state`. Its default setup skips the application lifespan. Follow `backend/tests/api/test_lifecycle_api.py` when a test needs real startup or shutdown behavior.
- Mock upstream I/O at `lens_backend.service.proxy.proxy_upstream._send_upstream` for proxy-flow tests. Return an HTTP response or stream so authentication, routing, protocol conversion, and request logging remain in the tested path. Mock `lens_backend.service.proxy_routes.proxy_protocol` when testing protocol-endpoint dispatch alone.

For documentation-only changes, verify local links.

Run the backend API suite from the repository root:

```bash
uv run --no-sync python -m pytest backend/tests/api -q --confcutdir=backend/tests -n auto --dist worksteal
```

Run one API test module during focused debugging:

```bash
uv run --no-sync python -m pytest backend/tests/api/test_<area>_api.py -q --confcutdir=backend/tests
```

For database migration changes, set `LENS_DATABASE_URL` to an isolated test database before running migration checks:

```bash
uv run --no-sync lens db upgrade
uv run --no-sync lens db check
uv run --no-sync lens db current
```

## Pull Request Titles

Write pull request titles in Simplified Chinese. Keep the Conventional Commits type and optional scope in English, followed by a concise Chinese summary, such as `fix(privacy): 修复隐私历史校验并支持模式切换`.

Before finishing, review the full diff against this guide and the applicable coding style guide. Apply its comment rules to every added comment.

Report the checks that ran, any skipped or failed checks and why, and relevant assumptions or unresolved limitations.

Before finishing, run `git diff --check` and `git status --short`.

## Security Considerations

- Never expose `.env` contents or real credentials in source code, logs, responses, or tests.
- Keep existing Alembic migration files under `backend/src/lens_backend/alembic/versions/` unchanged. Add a new revision for schema changes.
- Use an isolated test database for migration checks and tests that modify persistent data.
- Preserve repository history. Commit, push, or rewrite history only when the user explicitly requests it.
