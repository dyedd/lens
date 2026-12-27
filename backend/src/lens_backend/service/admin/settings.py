from __future__ import annotations

import logging

from fastapi import Depends, Response
from lens_gateway.core.privacy_rules import PrivacyError
from packaging import version

from lens_backend import __version__
from lens_backend.core.time_zone import load_time_zone
from lens_backend.models.cronjobs import CronjobItem, CronjobRunResult, CronjobUpdate
from lens_backend.models.gateway_keys import (
    GatewayApiKey,
    GatewayApiKeyCreate,
    GatewayApiKeyUpdate,
)
from lens_backend.models.privacy import PrivacyPreviewRequest, PrivacyPreviewResponse
from lens_backend.models.settings import (
    AppInfo,
    PublicBranding,
    SettingItem,
    SettingsUpdate,
    VersionCheckResult,
)
from lens_backend.persistence.editable_settings import canonicalize_editable_settings
from lens_backend.persistence.entities import AdminUserEntity
from lens_backend.persistence.settings_keys import (
    SETTING_LATEST_VERSION,
    SETTING_LATEST_VERSION_URL,
    SETTING_TIME_ZONE,
    SETTING_VERSION_CHECK_AT,
)
from lens_backend.service.app_state import app_state
from lens_backend.service.auth import get_current_admin
from lens_backend.service.privacy_context import PrivacyContext

logger = logging.getLogger(__name__)


async def list_settings(
    _: AdminUserEntity = Depends(get_current_admin),
) -> list[SettingItem]:
    """List administrative settings."""
    return await app_state.settings_repo.list_editable_settings()


async def update_settings(
    payload: SettingsUpdate, _: AdminUserEntity = Depends(get_current_admin)
) -> list[SettingItem]:
    """Canonicalize and persist administrative settings."""
    canonical_items = canonicalize_editable_settings(payload.items)
    current_time_zone = None
    next_time_zone = None
    if any(item.key == SETTING_TIME_ZONE for item in canonical_items):
        runtime = await app_state.settings_repo.get_runtime_settings()
        current_time_zone = str(runtime["time_zone"])
    for item in canonical_items:
        if item.key == SETTING_TIME_ZONE:
            next_time_zone = load_time_zone(item.value)
    await app_state.settings_repo.upsert_settings(canonical_items)
    app_state.apply_router_settings(
        await app_state.settings_repo.get_runtime_settings()
    )
    if next_time_zone is not None and next_time_zone.key != current_time_zone:
        await app_state.request_log_store.statistics.persist_request_log_stats(
            force=True
        )
        await app_state.cronjob_runner.reschedule_cronjobs(next_time_zone)
    return await app_state.settings_repo.list_editable_settings()


async def preview_privacy(
    payload: PrivacyPreviewRequest, _: AdminUserEntity = Depends(get_current_admin)
) -> PrivacyPreviewResponse:
    config = (
        payload.config
        or (await app_state.settings_repo.get_runtime_settings())["privacy_config"]
    )
    context = PrivacyContext(config)
    blocked = False
    try:
        text = context.mask_text(payload.text)
    except PrivacyError as exc:
        blocked = True
        text = (
            context.mask_text(payload.text, mask_only=True)
            if exc.status == "blocked"
            else payload.text
        )
    return PrivacyPreviewResponse(text=text, hits=context.summary(), blocked=blocked)


def _has_version_update(latest_version: str, current_version: str) -> bool:
    if not latest_version:
        return False
    try:
        return version.parse(latest_version) > version.parse(current_version)
    except version.InvalidVersion:
        logger.warning(
            "Invalid version string when comparing %r vs %r",
            latest_version,
            current_version,
        )
        return False


async def get_public_branding() -> PublicBranding:
    """Return public site branding settings."""
    branding = await app_state.settings_repo.get_branding_settings()
    return PublicBranding(
        site_name=branding["site_name"], logo_url=branding["site_logo_url"]
    )


async def get_app_info(_: AdminUserEntity = Depends(get_current_admin)) -> AppInfo:
    """Return administrative application metadata and capabilities."""
    runtime = await app_state.settings_repo.get_runtime_settings()
    return AppInfo(
        system_version=__version__,
        site_name=str(runtime["site_name"]),
        logo_url=str(runtime["site_logo_url"]),
        time_zone=str(runtime["time_zone"]),
    )


async def check_version(
    _: AdminUserEntity = Depends(get_current_admin),
) -> VersionCheckResult:
    """Return the latest stored application update status."""
    current_version = __version__

    settings = await app_state.settings_repo.list_settings()
    settings_dict = {setting.key: setting.value for setting in settings}

    latest_version = settings_dict.get(SETTING_LATEST_VERSION, "")
    latest_url = settings_dict.get(SETTING_LATEST_VERSION_URL, "")
    checked_at = settings_dict.get(SETTING_VERSION_CHECK_AT, "")

    has_update = _has_version_update(latest_version, current_version)

    return VersionCheckResult(
        current_version=current_version,
        latest_version=latest_version if has_update else "",
        release_url=latest_url if has_update else "",
        has_update=has_update,
        checked_at=checked_at,
    )


async def list_gateway_api_keys(
    _: AdminUserEntity = Depends(get_current_admin),
) -> list[GatewayApiKey]:
    """List gateway API keys."""
    return await app_state.gateway_api_key_repo.list_gateway_api_keys()


async def create_gateway_api_key(
    payload: GatewayApiKeyCreate, _: AdminUserEntity = Depends(get_current_admin)
) -> GatewayApiKey:
    """Create a gateway API key."""
    return await app_state.gateway_api_key_repo.create_gateway_api_key(payload)


async def update_gateway_api_key(
    key_id: str,
    payload: GatewayApiKeyUpdate,
    _: AdminUserEntity = Depends(get_current_admin),
) -> GatewayApiKey:
    """Update a gateway API key."""
    return await app_state.gateway_api_key_repo.update_gateway_api_key(key_id, payload)


async def delete_gateway_api_key(
    key_id: str, _: AdminUserEntity = Depends(get_current_admin)
) -> Response:
    """Delete a gateway API key."""
    await app_state.gateway_api_key_repo.delete_gateway_api_key(key_id)
    return Response(status_code=204)


async def list_cronjobs(
    _: AdminUserEntity = Depends(get_current_admin),
) -> list[CronjobItem]:
    """List registered cron jobs and their schedules."""
    return await app_state.cronjob_runner.ensure_and_list_cronjobs()


async def update_cronjob(
    task_id: str,
    payload: CronjobUpdate,
    _: AdminUserEntity = Depends(get_current_admin),
) -> CronjobItem:
    """Update a cron job schedule."""
    return await app_state.cronjob_runner.update_cronjob(
        task_id,
        enabled=payload.enabled,
        schedule_type=(
            payload.schedule_type.value if payload.schedule_type is not None else None
        ),
        interval_hours=payload.interval_hours,
        run_at_time=payload.run_at_time,
        weekdays=payload.weekdays,
    )


async def run_cronjob(
    task_id: str,
    _: AdminUserEntity = Depends(get_current_admin),
) -> CronjobRunResult:
    """Run a cron job immediately."""
    task = await app_state.cronjob_runner.run_cronjob_now(task_id)
    return CronjobRunResult(cronjob=task)
