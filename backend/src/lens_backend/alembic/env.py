from __future__ import annotations

from collections.abc import Iterator
from logging.config import fileConfig

from alembic import context
from alembic.runtime.migration import MigrationContext, MigrationStep
from sqlalchemy import engine_from_config, pool
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.sqltypes import DATETIME

from lens_backend.alembic.group_rule_bridge import preserve_group_rules, restore_group_rules
from lens_backend.core.config import settings
from lens_backend.core.db import to_sync_database_url
from lens_backend.persistence import entities

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = entities.Base.metadata


@compiles(DATETIME, "postgresql")
def _compile_postgresql_datetime(type_: DATETIME, compiler, **kwargs):
    return compiler.visit_datetime(type_, **kwargs)


def get_database_url() -> str:
    override_url = config.get_main_option("lens_database_url", "").strip()
    if override_url:
        return to_sync_database_url(override_url)
    return to_sync_database_url(settings.database_url)


def run_migrations_offline() -> None:
    url = get_database_url()
    config.set_main_option("sqlalchemy.url", url)
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        render_as_batch=url.startswith("sqlite"),
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_database_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection)
        migration_fn = context.get_context().opts["fn"]

        def migrations(
            heads: tuple[str, ...], migration_context: MigrationContext
        ) -> Iterator[MigrationStep]:
            yield from preserve_group_rules(
                migration_fn(heads, migration_context), connection
            )

        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            render_as_batch=connection.dialect.name == "sqlite",
            on_version_apply=restore_group_rules,
            fn=migrations,
        )

        with context.begin_transaction():
            context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
