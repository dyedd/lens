from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lens_backend.models.backups import (
    ConfigBackupDump,
    ConfigBackupRequestLog,
    ConfigImportResult,
)
from lens_backend.models.settings import SettingItem
from lens_backend.persistence.backup_store.config import (
    load_cronjobs,
    load_gateway_api_keys,
    replace_cronjobs,
    replace_gateway_api_keys,
    replace_settings,
)
from lens_backend.persistence.backup_store.export_import import parse_dump
from lens_backend.persistence.backup_store.groups import load_groups, replace_groups
from lens_backend.persistence.backup_store.logs import (
    export_request_logs,
    replace_request_logs,
)
from lens_backend.persistence.backup_store.prices_stats import (
    load_model_prices,
    load_stats,
    replace_model_prices,
    replace_stats,
)
from lens_backend.persistence.backup_store.sites import load_sites, replace_sites
from lens_backend.persistence.editable_settings import (
    EDITABLE_SETTING_KEYS,
    effective_editable_setting_items,
)
from lens_backend.persistence.entities import (
    ModelGroupAutoCreateExclusionEntity,
    SettingEntity,
)


class BackupStore:
    parse_dump = staticmethod(parse_dump)

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @asynccontextmanager
    async def export_dump(
        self,
        *,
        lens_version: str,
        include_request_logs: bool,
        include_gateway_api_keys: bool,
    ) -> AsyncIterator[
        tuple[ConfigBackupDump, AsyncIterator[list[ConfigBackupRequestLog]]]
    ]:
        """Read a consistent backup snapshot and stream its request logs."""
        async with self._session_factory() as session:
            if session.get_bind().dialect.name == "sqlite":
                await session.execute(text("BEGIN"))
            else:
                await session.connection(
                    execution_options={"isolation_level": "REPEATABLE READ"}
                )
            settings_rows = (
                (
                    await session.execute(
                        select(SettingEntity)
                        .where(SettingEntity.key.in_(EDITABLE_SETTING_KEYS))
                        .order_by(SettingEntity.key.asc())
                    )
                )
                .scalars()
                .all()
            )
            sites = await load_sites(session)
            groups = await load_groups(session)
            auto_create_exclusions = list(
                await session.scalars(
                    select(ModelGroupAutoCreateExclusionEntity.model_name).order_by(
                        ModelGroupAutoCreateExclusionEntity.model_name
                    )
                )
            )
            model_prices = await load_model_prices(session)
            cronjobs = await load_cronjobs(session)
            stats = await load_stats(session)
            gateway_api_keys = (
                await load_gateway_api_keys(session) if include_gateway_api_keys else []
            )

            dump = ConfigBackupDump(
                exported_at=datetime.now(UTC).isoformat(),
                lens_version=lens_version,
                include_request_logs=include_request_logs,
                include_gateway_api_keys=include_gateway_api_keys,
                settings=effective_editable_setting_items(
                    [
                        SettingItem(key=item.key, value=item.value)
                        for item in settings_rows
                    ]
                ),
                sites=sites,
                groups=groups,
                model_group_auto_create_exclusions=auto_create_exclusions,
                model_prices=model_prices,
                cronjobs=cronjobs,
                stats=stats,
                gateway_api_keys=gateway_api_keys,
                request_logs=[],
            )
            yield dump, export_request_logs(session)

    async def import_dump(
        self,
        dump: ConfigBackupDump,
        logs: AsyncIterator[ConfigBackupRequestLog],
    ) -> ConfigImportResult:
        """Replace persisted configuration with a validated backup."""
        async with self._session_factory() as session:
            rows_affected: dict[str, int] = {}

            protocol_config_ids, model_keys = await replace_sites(session, dump.sites)
            rows_affected["sites"] = len(dump.sites)
            rows_affected["site_base_urls"] = sum(
                len(site.base_urls) for site in dump.sites
            )
            rows_affected["site_credentials"] = sum(
                len(site.credentials) for site in dump.sites
            )
            rows_affected["site_protocol_configs"] = sum(
                len(site.protocols) for site in dump.sites
            )
            rows_affected["site_models"] = sum(
                len(protocol.models)
                for site in dump.sites
                for protocol in site.protocols
            )

            await replace_groups(
                session,
                dump.groups,
                available_protocol_config_ids=protocol_config_ids,
                model_keys=model_keys,
            )
            rows_affected["model_groups"] = len(dump.groups)
            rows_affected["model_group_items"] = sum(
                len(group.items) for group in dump.groups
            )
            await session.execute(delete(ModelGroupAutoCreateExclusionEntity))
            auto_create_exclusions = set(dump.model_group_auto_create_exclusions)
            session.add_all(
                ModelGroupAutoCreateExclusionEntity(model_name=name)
                for name in auto_create_exclusions
            )
            rows_affected["model_group_auto_create_exclusions"] = len(
                auto_create_exclusions
            )

            await replace_model_prices(session, dump.model_prices)
            rows_affected["model_prices"] = len(dump.model_prices)

            rows_affected["settings"] = await replace_settings(session, dump.settings)

            await replace_cronjobs(session, dump.cronjobs)
            rows_affected["cronjobs"] = len(dump.cronjobs)

            await replace_stats(session, dump.stats)
            rows_affected["imported_stats_total"] = (
                1 if dump.stats.imported_total is not None else 0
            )
            rows_affected["imported_stats_daily"] = len(dump.stats.imported_daily)
            rows_affected["request_log_daily_stats"] = len(dump.stats.request_daily)
            rows_affected["overview_model_daily_stats"] = len(dump.stats.model_daily)
            rows_affected["overview_attribution_hourly_stats"] = len(
                dump.stats.attribution_hourly
            )

            if dump.include_gateway_api_keys:
                await replace_gateway_api_keys(session, dump.gateway_api_keys)
                rows_affected["gateway_api_keys"] = len(dump.gateway_api_keys)

            if dump.include_request_logs:
                rows_affected["request_logs"] = await replace_request_logs(
                    session, logs
                )
            else:
                async for _ in logs:
                    pass

            await session.commit()

        return ConfigImportResult(rows_affected=rows_affected)
