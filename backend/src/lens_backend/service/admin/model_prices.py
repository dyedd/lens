from __future__ import annotations

from fastapi import Depends, HTTPException

from lens_backend.models.model_prices import (
    ModelPriceItem,
    ModelPriceListResponse,
    ModelPriceUpdate,
)
from lens_backend.persistence.entities import AdminUserEntity
from lens_backend.service.app_state import app_state
from lens_backend.service.auth import get_current_admin
from lens_backend.service.tasks.litellm_sync_tasks import (
    ModelPriceSyncError,
    sync_litellm_metadata,
)


async def list_model_prices(
    _: AdminUserEntity = Depends(get_current_admin),
) -> ModelPriceListResponse:
    return await app_state.model_price_repo.list_model_prices()


async def update_model_price(
    model_key: str,
    payload: ModelPriceUpdate,
    _: AdminUserEntity = Depends(get_current_admin),
) -> ModelPriceItem:
    """Create or update a price used by an execution group or route."""
    return await app_state.model_price_repo.upsert_model_price(model_key, payload)


async def restore_model_price(
    model_key: str, _: AdminUserEntity = Depends(get_current_admin)
) -> ModelPriceListResponse:
    """Restore a manual price from the latest source."""
    try:
        await sync_litellm_metadata(app_state, restore_key=model_key)
    except ModelPriceSyncError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return await app_state.model_price_repo.list_model_prices()


async def sync_model_prices(
    _: AdminUserEntity = Depends(get_current_admin),
) -> ModelPriceListResponse:
    """Refresh model prices and return the resulting list."""
    try:
        await sync_litellm_metadata(app_state)
    except ModelPriceSyncError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return await app_state.model_price_repo.list_model_prices()
