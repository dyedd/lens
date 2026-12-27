from __future__ import annotations

from fastapi import Depends, Query, Response
from lens_gateway.core.errors import ResourceConflictError
from lens_gateway.models.protocols import RequestLogSortMode

from lens_backend.models.request_logs import (
    RequestLogDeleteRequest,
    RequestLogDetail,
    RequestLogFilterOptions,
    RequestLogFilters,
    RequestLogPage,
)
from lens_backend.persistence.entities import AdminUserEntity
from lens_backend.service.app_state import app_state
from lens_backend.service.auth import get_current_admin


async def list_request_logs(
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    filters: RequestLogFilters = Depends(),
    sort: RequestLogSortMode = RequestLogSortMode.LATEST,
    include_filter_options: bool = True,
    _: AdminUserEntity = Depends(get_current_admin),
) -> RequestLogPage:
    """Return a filtered page of request logs."""
    page = await app_state.request_log_store.queries.list_request_log_page(
        limit=limit,
        offset=offset,
        filters=filters,
        sort=sort,
        include_filter_options=include_filter_options,
    )
    for item in page.items:
        cancellation = app_state.active_requests.get(item.id)
        item.can_cancel = cancellation is not None and not cancellation.is_cancelled
    return page


async def list_request_log_filter_options(
    filters: RequestLogFilters = Depends(),
    _: AdminUserEntity = Depends(get_current_admin),
) -> RequestLogFilterOptions:
    return await app_state.request_log_store.queries.list_request_log_filter_options(
        filters
    )


async def clear_request_logs(
    _: AdminUserEntity = Depends(get_current_admin),
) -> Response:
    """Delete all request logs."""
    await app_state.request_log_store.maintenance.clear_request_logs()
    return Response(status_code=204)


async def delete_request_logs(
    payload: RequestLogDeleteRequest,
    _: AdminUserEntity = Depends(get_current_admin),
) -> Response:
    await app_state.request_log_store.maintenance.delete_request_logs(payload.ids)
    return Response(status_code=204)


async def get_request_log_detail(
    log_id: int, _: AdminUserEntity = Depends(get_current_admin)
) -> RequestLogDetail:
    """Return one request log with its payload and attempts."""
    detail = await app_state.request_log_store.queries.get_request_log(log_id)
    cancellation = app_state.active_requests.get(log_id)
    detail.can_cancel = cancellation is not None and not cancellation.is_cancelled
    return detail


async def cancel_request(
    log_id: int, _: AdminUserEntity = Depends(get_current_admin)
) -> Response:
    cancellation = app_state.active_requests.get(log_id)
    if cancellation is None:
        await app_state.request_log_store.queries.get_request_log(log_id)
        raise ResourceConflictError("Request is no longer active on this instance")
    cancellation.cancel()
    return Response(status_code=204)
