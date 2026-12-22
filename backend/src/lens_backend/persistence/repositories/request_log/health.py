"""Request health by model group or site within a sliding UTC window."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from lens_gateway.models.health import health_tier
from lens_gateway.models.protocols import RequestLogLifecycleStatus
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from lens_backend.models.health import (
    HealthBucket,
    HealthItem,
    HealthSummary,
)
from lens_backend.persistence.entities import (
    ModelGroupEntity,
    RequestLogEntity,
    SiteEntity,
    SiteProtocolConfigEntity,
)
from lens_backend.persistence.repositories.request_log.types import (
    REQUEST_LOG_HEALTH_STATUSES,
)

_HEALTH_SUMMARY_BUCKET_COUNT = 60


async def list_model_health(
    session: AsyncSession,
    *,
    hours: int,
    mode: Literal["model", "channel"],
    query: str = "",
    limit: int = 24,
    offset: int = 0,
) -> HealthSummary:
    bucket_count = _HEALTH_SUMMARY_BUCKET_COUNT
    bucket_seconds = hours * 3600 // bucket_count
    ended_at = datetime.now(UTC)
    started_at = ended_at - timedelta(hours=hours)
    bucket_ranges = [
        (
            started_at + timedelta(seconds=bucket_seconds * index),
            started_at + timedelta(seconds=bucket_seconds * (index + 1)),
        )
        for index in range(bucket_count)
    ]
    trimmed_query = query.strip()
    bounded_limit = min(max(limit, 1), 100)
    bounded_offset = max(offset, 0)
    if mode == "model":
        item_name = ModelGroupEntity.name
        log_key = RequestLogEntity.resolved_group_name
        item_stmt = select(
            ModelGroupEntity.id.label("id"),
            item_name.label("key"),
            item_name.label("name"),
        ).where(ModelGroupEntity.route_group_id == "")
    else:
        item_name = SiteEntity.name
        log_key = SiteProtocolConfigEntity.site_id
        item_stmt = select(
            SiteEntity.id.label("id"),
            SiteEntity.id.label("key"),
            item_name.label("name"),
        ).where(SiteEntity.enabled == 1)
    if trimmed_query:
        item_stmt = item_stmt.where(item_name.ilike(f"%{trimmed_query}%"))
    item_rows = await session.execute(
        item_stmt.order_by(func.lower(item_name), item_name)
        .offset(bounded_offset)
        .limit(bounded_limit + 1)
    )
    rows = item_rows.all()
    has_next_page = len(rows) > bounded_limit
    rows = rows[:bounded_limit]
    items = {
        str(row.key).strip(): row
        for row in rows
        if str(row.key).strip() and str(row.name).strip()
    }
    counts_by_bucket: dict[tuple[str, int], tuple[int, int]] = {}
    if items:
        bucket_index = case(
            *[
                (RequestLogEntity.created_at < end.replace(tzinfo=None), index)
                for index, (_, end) in enumerate(bucket_ranges[:-1])
            ],
            else_=bucket_count - 1,
        )
        request_logs_stmt = (
            select(
                log_key.label("key"),
                bucket_index.label("bucket_index"),
                func.count().label("total_count"),
                func.sum(
                    case(
                        (
                            RequestLogEntity.lifecycle_status
                            == RequestLogLifecycleStatus.SUCCEEDED.value,
                            1,
                        ),
                        else_=0,
                    )
                ).label("success_count"),
            )
            .select_from(RequestLogEntity)
            .group_by(log_key, "bucket_index")
        )
        if mode == "channel":
            request_logs_stmt = request_logs_stmt.join(
                SiteProtocolConfigEntity,
                SiteProtocolConfigEntity.id == RequestLogEntity.protocol_config_id,
            )
        request_logs_stmt = request_logs_stmt.where(
            RequestLogEntity.lifecycle_status.in_(REQUEST_LOG_HEALTH_STATUSES),
            RequestLogEntity.created_at >= started_at.replace(tzinfo=None),
            RequestLogEntity.created_at < ended_at.replace(tzinfo=None),
            log_key.in_(items),
        )
        request_rows = await session.execute(request_logs_stmt)
        for row in request_rows:
            counts_by_bucket[str(row.key).strip(), row.bucket_index] = (
                row.total_count,
                row.success_count,
            )
    health_items = []
    for key, row in sorted(
        items.items(), key=lambda item: item[1].name.strip().casefold()
    ):
        buckets = []
        for index, (start, end) in enumerate(bucket_ranges):
            total, successes = counts_by_bucket.get((key, index), (0, 0))
            buckets.append(
                HealthBucket(
                    started_at=start.isoformat(),
                    ended_at=end.isoformat(),
                    success_count=successes,
                    total_count=total,
                    tier=health_tier(total, successes),
                )
            )
        total = sum(bucket.total_count for bucket in buckets)
        successes = sum(bucket.success_count for bucket in buckets)
        health_items.append(
            HealthItem(
                id=row.id,
                name=row.name.strip(),
                total_count=total,
                success_count=successes,
                tier=health_tier(total, successes),
                buckets=buckets,
            )
        )
    return HealthSummary(
        started_at=started_at.isoformat(),
        ended_at=ended_at.isoformat(),
        next_offset=bounded_offset + bounded_limit if has_next_page else None,
        items=health_items,
    )
