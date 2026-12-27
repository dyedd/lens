# Lens Repository Guide

## Project Overview

Lens is a multi-provider LLM gateway for authentication, model-group routing, protocol conversion, upstream requests, failover, and request and usage logging. The repository is a Python 3.14+ uv workspace with four main components plus a top-level end-to-end test suite:

- `packages/lens-gateway/`: the pure gateway engine Python package (distribution name `lens-gateway`, import name `lens_gateway`, version read at build time from root `VERSION.txt` via `setup.py` and exposed at runtime via `importlib.metadata.version("lens-gateway")`). It contains `core/` (`context_windows`, `cooldown_rules`, `errors`, `model_catalog`, `model_group_matching`, `model_group_status`, `model_name_parser`, `model_names`, `model_prices`, `model_protocols`, `privacy_builtin_scanners`, `privacy_content`, `privacy_context`, `privacy_rules`, `privacy_stream`, `protocol_reachability`, `runtime_channel_ids`, `upstream_attribution`, `upstream_request`, `upstream_rules`, `usage`, and `urls`), `models/` (`channels`, `health`, `model_groups`, `model_prices`, `privacy`, `protocols`, `site_model_test`, `sites`, `upstream_rules`, and `validation`), `converters/`, `router/`, and `__init__.py`. It has no database, ORM, persistence, Alembic migrations, CLI, or FastAPI dependency; its dependencies are only `httpx`, `pydantic`, and `regex`, and it contains no frontend assets. Only `lens-gateway` is intended for PyPI distribution; `backend/` and `front/` ship only in the container image.
- `backend/`: the in-repository demo FastAPI backend and `lens` CLI (distribution `lens-backend`, import name `lens_backend`, version read at build time from root `VERSION.txt` via `setup.py` and exposed at runtime via `importlib.metadata.version("lens-backend")`, source under `backend/src/lens_backend`). It depends on `lens-gateway` for converters, router, and pure models, and contains persistence and database access (`persistence/`, `core/{auth,config,db,time_zone,user_agents}.py`, `models/{auth,backups,cronjobs,gateway_keys,overview,request_logs,settings,site_import}.py`), the Alembic environment and migrations (`alembic.ini`, `alembic/`, `migrations.py`, with revisions under `backend/src/lens_backend/alembic/versions/`; historical migrations import `lens_gateway` directly), `api/`, `service/`, `upstream_request.py`, `cronjob_runner.py`, `cli.py`, and `main.py`. The CLI provides `serve`, `dev`, `migrate`, `setup`, `seed-admin`, and `db upgrade|downgrade|revision|current|history|stamp|check`. The backend API, version check, backup export, and User-Agent use the `lens_backend` application version. It is not published to PyPI.
- `front/`: the React console, built into `front/dist`. It is not published and ships only in the container image.
- `docs/`: the VitePress documentation site.
- `tests/`: the repository-level end-to-end (E2E) user-journey test suite covering `packages/lens-gateway`, `backend/`, and built `front/dist` together.

The `front/` console, `docs/` site, and root tooling (`package.json`) use pnpm. Repository root `VERSION.txt` is the single version source for both Python packages and releases. `packages/lens-gateway/setup.py` and `backend/setup.py` read `VERSION.txt` at build time (falling back to `PKG-INFO` inside unpacked sdists), and `lens_gateway.__version__` / `lens_backend.__version__` read installed package metadata via `importlib.metadata.version`. `scripts/bump_version.py` updates only root `VERSION.txt`. `release.yml` runs on manual dispatch from `main` (no schedule or dry-run) and compares `packages/lens-gateway` between the latest `v*` tag and `HEAD` to decide `package_changed` for the conditional PyPI publish job.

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
uv run --no-sync python -m compileall -q packages/lens-gateway/src backend/src tests scripts
```

Check backend formatting and lint with the CI paths:

```bash
uv run --no-sync ruff check packages/lens-gateway backend tests scripts
uv run --no-sync ruff format --check packages/lens-gateway backend tests scripts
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

## Testing Instructions

This repository uses end-to-end (E2E) user-journey tests under `tests/` as the sole test suite covering `packages/lens-gateway`, `backend/`, and `front/dist` together.

- **CI runs E2E automatically**: `.github/workflows/build.yml` builds `front/dist` and runs `tests/` serially on push, pull request, and release.
- **Routine development skips new tests and local E2E**: Do not create new test files, unit tests, mock-heavy in-process API tests, source-inspection tests, or one-off verification scripts for routine changes. Rely on static checks (`compileall`, `ruff`, `biome`, `pnpm build`) and direct logic review unless the user explicitly asks to run or update E2E tests, or the change modifies `tests/` itself.
- Obtain user approval before changing existing tests or checks.

### End-to-End Gateway Journey (Workflow / On Request)

When running E2E explicitly or modifying `tests/`, run against a built console (`front/dist`), a fresh migrated SQLite database, a real Lens CLI process, and a loopback HTTP upstream. Configure Lens through public APIs. Verify authentication, routing, usage, logs, backup export, and reuse of the original gateway key after restarting on the same database. Keep Lens internals intact. Fail on missing assets or startup errors. For console interaction changes, exercise the affected flow in a browser and report what was observed.

Build the console from `front/` if `front/dist` is missing or stale, then run the suite serially from the repository root:

```bash
uv run --no-sync python -m pytest tests -q --confcutdir=tests
```

For documentation-only changes, verify local links.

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
