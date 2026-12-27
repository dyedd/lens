from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC

from lens_gateway.core.runtime_channel_ids import (
    protocol_config_id_from_runtime_channel_id,
)
from lens_gateway.models.privacy import PrivacyHit
from lens_gateway.models.protocols import RequestLogLifecycleStatus
from pydantic import TypeAdapter
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from lens_backend.models.backups import ConfigBackupRequestLog
from lens_backend.persistence.backup_store.serialize import (
    parse_attempts,
    parse_backup_datetime,
)
from lens_backend.persistence.entities import RequestLogEntity
from lens_backend.persistence.json_columns import load_json_column

_PRIVACY_HITS = TypeAdapter(list[PrivacyHit])


async def export_request_logs(
    session: AsyncSession,
) -> AsyncIterator[list[ConfigBackupRequestLog]]:
    rows = await session.stream_scalars(
        select(RequestLogEntity)
        .order_by(
            RequestLogEntity.created_at.asc(),
            RequestLogEntity.id.asc(),
        )
        .execution_options(yield_per=2)
    )
    async for batch in rows.partitions():
        yield [_export_log(row) for row in batch]


def _export_log(row: RequestLogEntity) -> ConfigBackupRequestLog:
    return ConfigBackupRequestLog(
        protocol=row.protocol,
        user_agent=row.user_agent,
        requested_group_name=row.requested_group_name,
        resolved_group_name=row.resolved_group_name,
        pricing_group_id=row.pricing_group_id,
        pricing_group_name=row.pricing_group_name,
        pricing_model_key=row.pricing_model_key,
        upstream_model_name=row.upstream_model_name,
        channel_id=row.channel_id,
        channel_name=row.channel_name,
        gateway_key_id=row.gateway_key_id,
        status_code=row.status_code,
        success=bool(row.success),
        lifecycle_status=RequestLogLifecycleStatus(row.lifecycle_status).value,
        is_stream=bool(row.is_stream),
        first_token_latency_ms=row.first_token_latency_ms,
        latency_ms=row.latency_ms,
        input_tokens=row.input_tokens,
        image_input_tokens=row.image_input_tokens,
        cache_read_input_tokens=row.cache_read_input_tokens,
        cache_write_input_tokens=row.cache_write_input_tokens,
        output_tokens=row.output_tokens,
        total_tokens=row.total_tokens,
        input_cost_usd=row.input_cost_usd,
        output_cost_usd=row.output_cost_usd,
        total_cost_usd=row.total_cost_usd,
        rate_multiplier=row.rate_multiplier,
        billing_mode=row.billing_mode,
        billing_units=row.billing_units,
        error_message=row.error_message,
        created_at=row.created_at.replace(tzinfo=UTC).isoformat(),
        stats_archived=bool(row.stats_archived),
        attribution_archived=bool(row.attribution_archived),
        request_content=row.request_content,
        privacy_summary=load_json_column(
            row.privacy_summary_json, _PRIVACY_HITS, "privacy_summary_json"
        ),
        privacy_status=row.privacy_status,
        response_content=row.response_content,
        attempts=parse_attempts(row.attempts_json),
    )


async def replace_request_logs(
    session: AsyncSession, request_logs: AsyncIterator[ConfigBackupRequestLog]
) -> int:
    await session.execute(
        delete(RequestLogEntity).execution_options(synchronize_session=False)
    )
    count = 0
    async for item in request_logs:
        session.add(
            RequestLogEntity(
                protocol=item.protocol.value,
                user_agent=item.user_agent.strip()[:300],
                requested_group_name=item.requested_group_name,
                resolved_group_name=item.resolved_group_name,
                pricing_group_id=item.pricing_group_id,
                pricing_group_name=item.pricing_group_name,
                pricing_model_key=item.pricing_model_key,
                upstream_model_name=item.upstream_model_name,
                channel_id=item.channel_id,
                protocol_config_id=(
                    protocol_config_id_from_runtime_channel_id(item.channel_id)
                    if item.channel_id
                    else None
                ),
                channel_name=item.channel_name,
                gateway_key_id=item.gateway_key_id,
                status_code=item.status_code,
                success=1 if item.success else 0,
                lifecycle_status=(
                    item.lifecycle_status or RequestLogLifecycleStatus.FAILED
                ).value,
                is_stream=1 if item.is_stream else 0,
                first_token_latency_ms=max(item.first_token_latency_ms, 0),
                latency_ms=max(item.latency_ms, 0),
                input_tokens=max(item.input_tokens, 0),
                image_input_tokens=max(item.image_input_tokens, 0),
                cache_read_input_tokens=max(item.cache_read_input_tokens, 0),
                cache_write_input_tokens=max(item.cache_write_input_tokens, 0),
                output_tokens=max(item.output_tokens, 0),
                total_tokens=max(item.total_tokens, 0),
                input_cost_usd=max(item.input_cost_usd, 0.0),
                output_cost_usd=max(item.output_cost_usd, 0.0),
                total_cost_usd=max(item.total_cost_usd, 0.0),
                rate_multiplier=(
                    max(float(item.rate_multiplier), 0.0)
                    if item.rate_multiplier is not None
                    else None
                ),
                billing_mode=item.billing_mode,
                billing_units=max(item.billing_units, 0),
                request_content=item.request_content,
                privacy_summary_json=json.dumps(
                    [hit.model_dump(mode="json") for hit in item.privacy_summary]
                ),
                privacy_status=item.privacy_status,
                response_content=item.response_content,
                attempts_json=json.dumps(
                    [attempt.model_dump(mode="json") for attempt in item.attempts],
                    ensure_ascii=True,
                ),
                error_message=item.error_message,
                stats_archived=1 if item.stats_archived else 0,
                attribution_archived=1 if item.attribution_archived else 0,
                created_at=parse_backup_datetime(item.created_at),
            )
        )
        count += 1
        if count % 16 == 0:
            await session.flush()
    return count
