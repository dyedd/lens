# Lens Repository Guide

## Project Overview

Lens is a multi-provider LLM gateway for authentication, model-group routing, protocol conversion, upstream requests, failover, and request and usage logging. The backend uses Python 3.14+ in a uv workspace. The frontend and documentation site use pnpm.

See the [development setup](docs/development/setup.md), [quick start](docs/guide/quick-start.md), and [configuration reference](docs/reference/configuration.md) for local setup and operation.

## Build and Test Commands

Run backend commands from the repository root with `uv run --no-sync`.

Install the locked backend dependencies with `uv sync --locked`.

When updating `uv.lock`, set the official package index explicitly:

```powershell
$env:UV_DEFAULT_INDEX = "https://pypi.org/simple"
uv lock
```

Check that wheel and source archive URLs in `uv.lock` use `pypi.org` or `files.pythonhosted.org`.

Check backend syntax:

```bash
uv run --no-sync python -m compileall -q backend/app backend/tests scripts
```

Lint and build the frontend from `frontend/`:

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

Format and lint changed frontend files from `frontend/`:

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
- Mock upstream I/O at `app.gateway.service.proxy.proxy_upstream._send_upstream` for proxy-flow tests. Return an HTTP response or stream so authentication, routing, protocol conversion, and request logging remain in the tested path. Mock `app.gateway.service.proxy_routes.proxy_protocol` when testing protocol-endpoint dispatch alone.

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
cd backend
uv run --no-sync python -m alembic check
```

## Pull Request Titles

Write pull request titles in Simplified Chinese. Keep the Conventional Commits type and optional scope in English, followed by a concise Chinese summary, such as `fix(privacy): 修复隐私历史校验并支持模式切换`.

Before finishing, review the full diff against this guide and the applicable coding style guide. Apply its comment rules to every added comment.

Report the checks that ran, any skipped or failed checks and why, and relevant assumptions or unresolved limitations.

Before finishing, run `git diff --check` and `git status --short`.

## Security Considerations

- Never expose `.env` contents or real credentials in source code, logs, responses, or tests.
- Keep existing Alembic migration files unchanged. Add a new revision for schema changes.
- Use an isolated test database for migration checks and tests that modify persistent data.
- Preserve repository history. Commit, push, or rewrite history only when the user explicitly requests it.
