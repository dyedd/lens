from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from types import MappingProxyType

from lens_gateway.core.errors import InvalidInputError, ResourceNotFoundError
from lens_gateway.core.model_group_status import (
    ChannelSnapshot,
    build_model_group_channel_lookups,
)
from lens_gateway.models.channels import ChannelConfig
from sqlalchemy import (
    delete,
    select,
)
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
)

from lens_backend.models.site_import import (
    SiteBatchImportItemResult,
    SiteBatchImportRequest,
    SiteBatchImportResult,
)
from lens_backend.models.site_model_test import SiteModelFetchRequest
from lens_backend.models.sites import (
    SiteConfig,
    SiteCreate,
    SiteCredential,
    SiteEnabledUpdate,
    SiteUpdate,
)
from lens_backend.persistence.channel_store.cleanup import (
    cleanup_deleted_protocol_configs,
    cleanup_invalid_group_items,
)
from lens_backend.persistence.channel_store.import_sites import (
    build_site_batch_import_result,
    prepare_site_batch,
)
from lens_backend.persistence.channel_store.mapping import (
    ensure_site_name_unique,
    flatten_site,
    load_sites,
    site_credential_ids,
    site_name_keys,
    site_protocol_config_ids,
)
from lens_backend.persistence.channel_store.write import (
    bump_channel_config_revision,
    upsert_site_payload,
)
from lens_backend.persistence.entities import (
    SettingEntity,
    SiteBaseUrlEntity,
    SiteCredentialEntity,
    SiteCredentialRateEntity,
    SiteDiscoveredModelEntity,
    SiteEntity,
    SiteProtocolConfigEntity,
)
from lens_backend.persistence.json_columns import load_base_url_ids
from lens_backend.persistence.settings_keys import SETTING_CHANNEL_CONFIG_REVISION
from lens_backend.persistence.site_loader import credential_ids_for_url


class ChannelStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._channels: ChannelSnapshot | None = None
        self._channels_revision: str | None = None
        self._channels_lock = asyncio.Lock()

    async def delete_site(self, site_id: str) -> None:
        async with self._session_factory() as session:
            site = await session.get(SiteEntity, site_id)
            if site is None:
                raise ResourceNotFoundError(site_id)

            protocol_config_ids = await site_protocol_config_ids(session, site_id)
            credential_ids = await site_credential_ids(session, site_id)
            await cleanup_deleted_protocol_configs(session, set(protocol_config_ids))
            if credential_ids:
                await session.execute(
                    delete(SiteCredentialRateEntity).where(
                        SiteCredentialRateEntity.credential_id.in_(credential_ids)
                    )
                )
                await session.execute(
                    delete(SiteCredentialEntity).where(
                        SiteCredentialEntity.id.in_(credential_ids)
                    )
                )
            await session.execute(
                delete(SiteBaseUrlEntity).where(SiteBaseUrlEntity.site_id == site_id)
            )
            await session.delete(site)
            await cleanup_invalid_group_items(session, set(protocol_config_ids))
            await bump_channel_config_revision(session)
            await session.commit()

    def fetch_models_preview(
        self, payload: SiteModelFetchRequest
    ) -> list[dict[str, str]]:
        credentials = [
            SiteCredential(
                id=item.id or str(uuid.uuid4()),
                name=item.name.strip(),
                api_key=item.api_key,
                sort_order=index,
                base_url_ids=item.base_url_ids,
            )
            for index, item in enumerate(payload.credentials)
            if item.name.strip() and item.api_key.strip()
        ]
        credential_map = {item.id: item for item in credentials}
        credential_ids = list(dict.fromkeys(payload.credential_ids))
        if not credential_ids:
            raise InvalidInputError(
                "At least one credential is required for model discovery"
            )

        previews: list[dict[str, str]] = []
        for credential_id in credential_ids:
            credential = credential_map.get(credential_id)
            if credential is None:
                raise InvalidInputError(
                    f"Credential not found for model discovery: {credential_id}"
                )
            if (
                credential.base_url_ids is not None
                and payload.base_url_id not in credential.base_url_ids
            ):
                raise InvalidInputError(
                    f"Credential is not allowed for model discovery: {credential_id}"
                )
            previews.append(
                {
                    "credential_id": credential.id,
                    "credential_name": credential.name,
                }
            )
        return previews

    async def sync_upstream_models(
        self,
        protocol_config_id: str,
        credential_id: str,
        *,
        upstream_names: set[str],
        upstream_context_windows: Mapping[str, int] | None = None,
    ) -> list[str]:
        """Refresh saved models against the catalog, retaining manual settings."""
        reported_context_windows = upstream_context_windows or {}
        async with self._session_factory() as session:
            entity = await session.get(SiteProtocolConfigEntity, protocol_config_id)
            if entity is None:
                raise ResourceNotFoundError(protocol_config_id)
            site = await session.get(SiteEntity, entity.site_id)
            if site is None or not site.enabled or not site.supports_model_listing:
                return []
            credential_rows = (
                (
                    await session.execute(
                        select(SiteCredentialEntity).where(
                            SiteCredentialEntity.site_id == entity.site_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            bound_ids = set(
                credential_ids_for_url(
                    [
                        (row.id, load_base_url_ids(row.base_url_ids_json))
                        for row in credential_rows
                    ],
                    entity.base_url_id,
                )
            )
            if credential_id not in bound_ids:
                raise InvalidInputError(
                    "Credential is not bound to protocol config "
                    f"{protocol_config_id}: {credential_id}"
                )

            credential_models = (
                await session.scalars(
                    select(SiteDiscoveredModelEntity).where(
                        SiteDiscoveredModelEntity.protocol_config_id
                        == protocol_config_id,
                        SiteDiscoveredModelEntity.credential_id == credential_id,
                    )
                )
            ).all()
            removed: set[str] = set()
            has_context_changes = False
            for row in credential_models:
                if row.model_name not in upstream_names:
                    await session.delete(row)
                    removed.add(row.model_name)
                    continue
                reported = reported_context_windows.get(row.model_name)
                if row.upstream_context_window != reported:
                    row.upstream_context_window = reported
                    has_context_changes = True

            if removed or has_context_changes:
                site.updated_at = datetime.now(UTC).replace(tzinfo=None)
                await bump_channel_config_revision(session)
                await session.commit()
            return sorted(removed)

    async def list_channels(self) -> list[ChannelConfig]:
        """Return a read-only snapshot of current channels; edit with model_copy."""
        return list((await self.channel_snapshot()).channels)

    async def channel_snapshot(self) -> ChannelSnapshot:
        revision_query = select(SettingEntity.value).where(
            SettingEntity.key == SETTING_CHANNEL_CONFIG_REVISION
        )
        async with self._session_factory() as session:
            snapshot_revision = await session.scalar(revision_query)
        if self._channels is not None and snapshot_revision == self._channels_revision:
            return self._channels
        async with self._channels_lock, self._session_factory() as session:
            snapshot_revision = await session.scalar(revision_query)
            while (
                self._channels is None or snapshot_revision != self._channels_revision
            ):
                sites = await load_sites(session)
                latest_snapshot_revision = await session.scalar(revision_query)
                if snapshot_revision != latest_snapshot_revision:
                    session.expunge_all()
                    snapshot_revision = latest_snapshot_revision
                    continue
                channels = tuple(
                    sorted(
                        (channel for site in sites for channel in flatten_site(site)),
                        key=lambda item: (item.name.lower(), item.id),
                    )
                )
                self._channels = ChannelSnapshot(
                    channels,
                    MappingProxyType(build_model_group_channel_lookups(channels)),
                )
                self._channels_revision = snapshot_revision
        return self._channels

    async def list_sites(self, tag: str | None = None) -> list[SiteConfig]:
        async with self._session_factory() as session:
            sites = await load_sites(session)
        trimmed_tag = tag.strip() if tag else ""
        if not trimmed_tag:
            return sites
        return [site for site in sites if trimmed_tag in site.tags]

    async def get_site(self, site_id: str) -> SiteConfig:
        async with self._session_factory() as session:
            return await self.get_site_in_session(session, site_id)

    async def get_site_in_session(
        self, session: AsyncSession, site_id: str
    ) -> SiteConfig:
        """Return a site from a caller-owned transaction."""
        sites = await load_sites(session, site_ids=[site_id])
        if not sites:
            raise ResourceNotFoundError(site_id)
        return sites[0]

    async def create_site(self, payload: SiteCreate) -> SiteConfig:
        async with self._session_factory() as session:
            site_id = str(uuid.uuid4())
            await self.save_site_in_session(session, site_id, payload, creating=True)
            await session.commit()
        return await self.get_site(site_id)

    async def save_site_in_session(
        self,
        session: AsyncSession,
        site_id: str,
        payload: SiteCreate | SiteUpdate,
        *,
        creating: bool,
    ) -> None:
        """Create or update a site without committing the caller's transaction."""
        site = await session.get(SiteEntity, site_id)
        if not creating and site is None:
            raise ResourceNotFoundError(site_id)
        if creating and site is not None:
            raise ValueError(f"Site already exists: {site_id}")
        if creating:
            await ensure_site_name_unique(session, payload.name)
            enabled = True
        else:
            await ensure_site_name_unique(
                session, payload.name, exclude_site_id=site_id
            )
            enabled = bool(site.enabled)
        await upsert_site_payload(session, site_id, payload, enabled=enabled)

    async def import_sites(
        self, payload: SiteBatchImportRequest
    ) -> SiteBatchImportResult:
        """Validate and atomically import a batch of site configurations."""
        site_ids: dict[int, str] = {}

        async with self._session_factory() as session:
            existing_names = await site_name_keys(session)
            batch = prepare_site_batch(payload.sites, existing_names)
            for index, prepared_item in batch.sites.items():
                site_id = str(uuid.uuid4())
                site_payload = prepared_item.payload
                await upsert_site_payload(
                    session,
                    site_id,
                    site_payload,
                    enabled=prepared_item.enabled,
                )
                site_ids[index] = site_id
            if site_ids:
                await session.commit()

        if site_ids:
            async with self._session_factory() as session:
                created_sites = await load_sites(
                    session, site_ids=list(site_ids.values())
                )
            sites_by_id = {site.id: site for site in created_sites}
            for index, site_id in site_ids.items():
                site = sites_by_id[site_id]
                batch.item_results[index] = SiteBatchImportItemResult(
                    index=index,
                    name=site.name,
                    status="created",
                    reason="",
                    site=site,
                    errors=[],
                )

        return build_site_batch_import_result(batch.item_results)

    async def update_site(self, site_id: str, payload: SiteUpdate) -> SiteConfig:
        async with self._session_factory() as session:
            await self.save_site_in_session(session, site_id, payload, creating=False)
            await session.commit()
        return await self.get_site(site_id)

    async def update_site_enabled(
        self, site_id: str, payload: SiteEnabledUpdate
    ) -> SiteConfig:
        async with self._session_factory() as session:
            site = await session.get(SiteEntity, site_id)
            if site is None:
                raise ResourceNotFoundError(site_id)
            site.enabled = int(payload.enabled)
            site.updated_at = datetime.now(UTC).replace(tzinfo=None)
            await bump_channel_config_revision(session)
            await session.commit()
        return await self.get_site(site_id)
