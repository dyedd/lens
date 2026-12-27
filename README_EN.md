<p align="center">
  <img src="./front/public/logo.svg" alt="Lens" width="84" height="84">
</p>

<h1 align="center">Lens</h1>

<p align="center"><strong>A self-hosted, multi-protocol LLM gateway with a visual management console.</strong></p>

<p align="center">
  <a href="https://github.com/dyedd/lens/releases"><img src="https://img.shields.io/github/v/release/dyedd/lens" alt="Latest release"></a>
  <a href="https://pypi.org/project/lens-gateway/"><img src="https://img.shields.io/pypi/v/lens-gateway" alt="PyPI"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/github/license/dyedd/lens" alt="MIT License"></a>
  <a href="https://github.com/dyedd/lens/stargazers"><img src="https://img.shields.io/github/stars/dyedd/lens?style=flat" alt="GitHub stars"></a>
</p>

<p align="center">
  <a href="./README.md">简体中文</a> · <a href="https://dyedd.github.io/lens/">Documentation</a> · <a href="#quick-start">Quick start</a> · <a href="./docs/development/architecture.md">Architecture</a>
</p>

Lens centralizes upstream sites, API keys, model catalogs, routing, protocol conversion, privacy rules, and usage accounting. Clients only need a Lens URL, gateway key, and model group name.

## Key capabilities

- Multi-protocol ingress and conversion for OpenAI Chat / Responses / Embeddings / Images, Anthropic Messages, Gemini, and Rerank, plus direct Jev (TypeSafe System One) passthrough.
- Model groups, failover, health scoring, circuit breaking, cooldowns, and multimodal fallback groups.
- Site and credential management, header and parameter overrides, plus migration from Metapi, Sub2API, ccLoad, All API Hub, Octopus, and CLIProxyAPI.
- Request logs, upstream attempt chains, three-dimensional upstream attribution (gateway, provider, and engine), usage and cost accounting, and local privacy rules.

## Interface preview

<table>
  <tr>
    <th width="50%">Usage and attribution</th>
    <th width="50%">Request logs and upstream attempts</th>
  </tr>
  <tr>
    <td align="center" valign="middle"><img src="./docs/public/images/overview.png" alt="Usage and attribution" width="100%"></td>
    <td align="center" valign="middle"><img src="./docs/public/images/request-logs.png" alt="Request logs and upstream attempts" width="100%"></td>
  </tr>
  <tr>
    <th width="50%">Channels and credentials</th>
    <th width="50%">Model groups and routing</th>
  </tr>
  <tr>
    <td align="center" valign="middle"><img src="./docs/public/images/channels.png" alt="Channels and credentials" width="100%"></td>
    <td align="center" valign="middle"><img src="./docs/public/images/model-groups.png" alt="Model groups and routing" width="100%"></td>
  </tr>
</table>

## Quick start

On a Linux or macOS host with Docker and Docker Compose installed:

```bash
mkdir lens && cd lens
curl -fsSLO https://raw.githubusercontent.com/dyedd/lens/main/scripts/docker/deploy.sh
sh deploy.sh
docker compose pull && docker compose up -d
docker compose exec app cat /app/data/admin-password
```

Open `http://127.0.0.1:3000`, sign in as `admin` with the generated password, then change it under **Settings → General** and remove the initial password file.

For 1Panel, PostgreSQL, Windows, upgrade, and security instructions, see the [Quick Start Guide](./docs/guide/quick-start.md).

## Python package (lens-gateway)

If you only need protocol conversion, upstream request building, upstream attribution, model catalog parsing, usage extraction, routing and failover, health scoring, cooldown policies, privacy masking/streaming restoration, and upstream rules in a Python project, install the standalone gateway engine [lens-gateway](https://pypi.org/project/lens-gateway/) (requires Python 3.14+):

```bash
pip install lens-gateway
```

The import name is `lens_gateway`. See [`packages/lens-gateway/README.md`](./packages/lens-gateway/README.md) for the full protocol matrix, module overview, and usage example.

## Documentation

- [Quick Start and Upgrades](./docs/guide/quick-start.md)
- [Sites and Models](./docs/guide/sites.md)
- [Model Groups](./docs/guide/model-groups.md)
- [Client Setup](./docs/guide/clients.md)
- [Monitoring, Privacy, and Troubleshooting](./docs/guide/monitoring.md)
- [Settings, Backups, and Migration](./docs/guide/maintenance.md)
- [System Design and Architecture](./docs/development/architecture.md)
- [Local Development Setup](./docs/development/setup.md)
- [Core Workflows and Release](./docs/development/workflow.md)
- [Source Code and Extension Guide](./docs/development/source-guide.md)

## Repository structure

- `packages/lens-gateway/` is the pure gateway engine, distributed as `lens-gateway`, without database, migration, or CLI dependencies.
- `backend/` is the demo backend with persistence, Alembic migrations, and the `lens` CLI.
- `front/` is the React console.
- `docs/` is the VitePress documentation site.

The stack uses Python 3.14+, FastAPI, SQLAlchemy, SQLite / PostgreSQL, React 19, TypeScript, and Vite.

## Acknowledgments

Thanks to [octopus](https://github.com/bestruirui/octopus), [metapi](https://github.com/cita-777/metapi), [ccLoad](https://github.com/caidaoli/ccLoad), [DEEIX-Chat](https://github.com/DEEIX-AI/DEEIX-Chat), and the [Linux DO community](https://linux.do/) for inspiration and ecosystem support.

## License

Released under the [MIT License](./LICENSE).
