# lens-gateway

Gateway engine for Lens: protocol conversion, routing and failover, privacy rules, pricing, and upstream rules.

The library has no database, web framework, or CLI dependencies; the repository's `backend/` demo service provides persistence, HTTP endpoints, migrations, and the `lens` command.

The distribution is published on PyPI as `lens-gateway` (import name `lens_gateway`) when a release changes this package. Build the wheel or sdist from the repository root with `uv build --package lens-gateway`.

After publication, install it with `pip install lens-gateway`.

See the [Lens repository](https://github.com/dyedd/lens) and [documentation](https://dyedd.github.io/lens/) for setup, architecture, and the demo backend and web console.
