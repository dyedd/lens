from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from lens_gateway.core.errors import ModelDiscoveryError, ResourceNotFoundError
from lens_gateway.core.model_protocols import ENDPOINT_KIND_PROTOCOLS
from lens_gateway.core.runtime_channel_ids import compose_runtime_channel_id
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.protocols import ChannelModelSyncStatus, ProtocolKind

from lens_backend.models.channels import (
    ChannelModelSyncResponse,
    ChannelModelSyncResultItem,
)
from lens_backend.models.model_groups import ModelGroupReconcileReport
from lens_backend.models.sites import (
    SiteBaseUrl,
    SiteConfig,
    SiteCredential,
    SiteProtocolConfig,
)
from lens_backend.service.tasks.model_discovery import (
    UpstreamModelList,
    fetch_upstream_model_list,
)

if TYPE_CHECKING:
    from lens_backend.service.app_state import AppState

logger = logging.getLogger(__name__)
MAX_CONCURRENT_MODEL_SYNC_FETCHES = 8


@dataclass(frozen=True, kw_only=True, slots=True)
class _SyncTarget:
    site: SiteConfig
    config: SiteProtocolConfig
    credential: SiteCredential
    source: SiteBaseUrl
    item: ChannelModelSyncResultItem
    needs_fetch: bool


type CatalogKey = tuple[str, str, str]
type CatalogResult = UpstreamModelList | ModelDiscoveryError | ValueError


async def sync_channel_models(
    state: AppState,
    *,
    site_ids: list[str] | None = None,
    credential_ids: list[str] | None = None,
) -> ChannelModelSyncResponse:
    """Refresh saved models per credential, update groups, and record the run."""
    started_at = datetime.now(UTC)
    requested_site_ids = set(site_ids) if site_ids is not None else None
    requested_credential_ids = (
        set(credential_ids) if credential_ids is not None else None
    )
    sites = [
        site
        for site in await state.channel_store.list_sites()
        if site.enabled
        and site.supports_model_listing
        and (requested_site_ids is None or site.id in requested_site_ids)
    ]
    targets = _collect_sync_targets(sites, requested_credential_ids)
    catalogs = await _fetch_target_catalogs(targets)
    items: list[ChannelModelSyncResultItem] = []
    for target in targets:
        items.append(target.item)
        if not target.needs_fetch:
            continue
        catalog = catalogs[(target.site.id, target.source.id, target.credential.id)]
        if isinstance(catalog, Exception):
            target.item.status = ChannelModelSyncStatus.FAILED
            target.item.error = str(catalog)
            continue
        try:
            await _apply_catalog_to_target(state, target, catalog)
        except (ModelDiscoveryError, ResourceNotFoundError, ValueError) as exc:
            target.item.status = ChannelModelSyncStatus.FAILED
            target.item.error = str(exc)

    logger.info(
        "Channel model sync: targets=%s updated=%s failed=%s",
        len(items),
        sum(item.status == ChannelModelSyncStatus.UPDATED for item in items),
        sum(item.status == ChannelModelSyncStatus.FAILED for item in items),
    )
    groups = await _reconcile_group_members(state)
    run = ChannelModelSyncResponse(
        started_at=started_at,
        finished_at=datetime.now(UTC),
        items=items,
        groups=groups,
    )
    if not items and not groups.has_changes:
        return run
    return await state.model_sync_run_repo.create_run(run)


async def _reconcile_group_members(state: AppState) -> ModelGroupReconcileReport:
    report = await state.group_repo.reconcile_group_members()
    if report.has_changes or report.pending:
        logger.info(
            "Model group reconcile: added=%s removed=%s created=%s pending=%s",
            len(report.added),
            len(report.removed),
            len(report.created_groups),
            len(report.pending),
        )
    return report


async def run_model_group_reconcile(
    state: AppState, *, should_raise: bool = False
) -> None:
    """Join same-named members, place uncovered models, and retire missing ones.

    Callers run this after their own change is committed, so a reconcile
    failure is logged instead of turning a saved change into an error.
    Startup raises instead: a group created before its channel models exist
    has no saved members until the first reconcile, so serving without one
    would route those groups nowhere.
    """
    try:
        await _reconcile_group_members(state)
    except Exception:
        if should_raise:
            raise
        logger.exception("Model group reconcile failed")


def _collect_sync_targets(
    sites: list[SiteConfig],
    requested_credential_ids: set[str] | None,
) -> list[_SyncTarget]:
    targets: list[_SyncTarget] = []
    for site in sites:
        credentials = {credential.id: credential for credential in site.credentials}
        base_urls = {url.id: url for url in site.base_urls}
        for config in site.protocols:
            address = base_urls[config.base_url_id]
            if address.kind == "models":
                continue
            model_credential_ids = {model.credential_id for model in config.models}
            for credential_id in config.credential_ids:
                if (
                    requested_credential_ids is not None
                    and credential_id not in requested_credential_ids
                ):
                    continue
                credential = credentials[credential_id]
                source = next(
                    (
                        url
                        for url in site.base_urls
                        if url.kind == "models"
                        and (
                            credential.base_url_ids is None
                            or url.id in credential.base_url_ids
                        )
                    ),
                    address,
                )
                targets.append(
                    _SyncTarget(
                        site=site,
                        config=config,
                        credential=credential,
                        source=source,
                        item=ChannelModelSyncResultItem(
                            site_id=site.id,
                            site_name=site.name,
                            protocol_config_id=config.id,
                            credential_id=credential_id,
                            credential_name=credential.name,
                            status=ChannelModelSyncStatus.UNCHANGED,
                        ),
                        needs_fetch=credential_id in model_credential_ids,
                    )
                )
    return targets


async def _fetch_target_catalogs(
    targets: list[_SyncTarget],
) -> dict[CatalogKey, CatalogResult]:
    fetch_requests: dict[CatalogKey, _SyncTarget] = {}
    for target in targets:
        if not target.needs_fetch:
            continue
        key = (target.site.id, target.source.id, target.credential.id)
        fetch_requests.setdefault(key, target)
    if not fetch_requests:
        return {}

    semaphore = asyncio.Semaphore(MAX_CONCURRENT_MODEL_SYNC_FETCHES)

    async def fetch_one(target: _SyncTarget) -> CatalogResult:
        try:
            listing_protocol = ENDPOINT_KIND_PROTOCOLS.get(
                target.source.kind, ProtocolKind.OPENAI_CHAT
            )
            channel = ChannelConfig(
                id=compose_runtime_channel_id(target.config.id, listing_protocol),
                site_id=target.site.id,
                name=target.site.name,
                protocol=listing_protocol,
                base_url=target.source.url,
                endpoint_kind=target.source.kind,
                model_list_url=(
                    target.source.url if target.source.kind == "models" else None
                ),
                api_key=target.credential.api_key,
                keys=[
                    {
                        "id": target.credential.id,
                        "key": target.credential.api_key,
                        "remark": target.credential.name,
                    }
                ],
                headers=target.site.headers,
                proxy_mode=target.site.proxy_mode,
                channel_proxy=target.site.channel_proxy,
            )
            async with semaphore:
                return await fetch_upstream_model_list(channel)
        except (ModelDiscoveryError, ValueError) as exc:
            return exc

    keys = list(fetch_requests.keys())
    results = await asyncio.gather(
        *(fetch_one(fetch_requests[key]) for key in keys),
    )
    return dict(zip(keys, results, strict=True))


async def _apply_catalog_to_target(
    state: AppState,
    target: _SyncTarget,
    catalog: UpstreamModelList,
) -> None:
    missing = await state.channel_store.sync_upstream_models(
        target.config.id,
        target.credential.id,
        upstream_names={model.name for model in catalog.models},
        upstream_context_windows={
            model.name: model.context_window
            for model in catalog.models
            if model.context_window is not None
        },
    )
    target.item.missing = missing
    if missing:
        target.item.status = ChannelModelSyncStatus.UPDATED
