from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from graphlib import TopologicalSorter
from typing import Literal

from lens_gateway.core.context_windows import (
    coerce_context_window,
    resolve_channel_model_context_window,
)
from lens_gateway.core.model_group_status import (
    ChannelSnapshot,
    ModelGroupChannelLookup,
    build_model_group_channel_lookups,
    evaluate_model_group_item,
    model_group_item_key,
)
from lens_gateway.core.protocol_reachability import infer_client_protocols
from lens_gateway.core.runtime_channel_ids import (
    protocol_config_id_from_runtime_channel_id,
)
from lens_gateway.models.channels import ChannelConfig
from lens_gateway.models.model_groups import (
    ModelGroupItemInput,
    ModelGroupItemState,
    ModelGroupMemberSource,
    RouteEntry,
)
from lens_gateway.models.protocols import ProtocolKind
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lens_backend.core.model_prices import canonical_model_price_key
from lens_backend.models.model_groups import (
    ModelGroupCandidateItem,
    ModelGroupCandidatesRequest,
    ModelGroupCandidatesResponse,
    ModelGroupCandidateSubitem,
    ModelGroupItemView,
    ModelGroupView,
)
from lens_backend.persistence.entities import (
    ModelGroupEntity,
    ModelGroupItemEntity,
    ModelPriceEntity,
)
from lens_backend.persistence.group_graph import entries_of, route_item
from lens_backend.persistence.group_rule_codec import (
    group_price_kwargs,
    parse_fallback_group_ids,
    parse_headers,
    parse_param_override,
    parse_rule_ids,
)
from lens_backend.persistence.repositories.model_price_repository import PriceQuote


@dataclass(slots=True)
class GroupItemViews:
    members: dict[str, list[ModelGroupItemView]]
    excluded: dict[str, list[ModelGroupItemView]]


@dataclass
class _CandidateAggregate:
    channels: list[ChannelConfig] = field(default_factory=list)
    site_id: str = ""
    channel_name: str = ""
    credential_name: str = ""
    credential_number: int = 0
    credential_mask: str = ""
    rate_source: Literal["none", "sub2api", "newapi"] = "none"
    rate_multiplier: float | None = None
    base_url: str = ""
    model_name: str = ""
    credential_id: str = ""
    protocol_config_id: str = ""


def format_credential_mask(api_key: str) -> str:
    """Return a masked API key that never reveals the full secret."""
    if len(api_key) <= 8:
        return f"…{api_key[-2:]}" if len(api_key) > 2 else "…"
    return f"{api_key[:3]}…{api_key[-4:]}"


def _build_item_view(
    item: ModelGroupItemInput,
    sort_order: int,
    channels_by_id: Mapping[str, ModelGroupChannelLookup],
) -> ModelGroupItemView:
    evaluation = evaluate_model_group_item(item, channels_by_id)
    channel_lookup = channels_by_id.get(item.channel_id)
    channel = channel_lookup.channel if channel_lookup is not None else None
    credential = (
        channel_lookup.credentials_by_id.get(item.credential_id)
        if channel_lookup is not None
        else None
    )
    channel_model = (
        channel_lookup.models_by_key.get((item.credential_id, item.model_name))
        if channel_lookup is not None
        else None
    )
    context = resolve_channel_model_context_window(
        context_window=(
            channel_model.context_window if channel_model is not None else None
        ),
        upstream_context_window=(
            channel_model.upstream_context_window if channel_model is not None else None
        ),
    )
    return ModelGroupItemView(
        channel_id=item.channel_id,
        site_id=channel.site_id if channel is not None else None,
        channel_name=channel.name if channel is not None else "",
        protocol=evaluation.protocol,
        protocol_config_id=evaluation.protocol_config_id,
        credential_id=item.credential_id,
        credential_name=credential.remark if credential is not None else "",
        credential_number=credential.number if credential is not None else 0,
        credential_mask=(
            format_credential_mask(credential.key) if credential is not None else ""
        ),
        base_url=str(channel.base_url) if channel is not None else "",
        rate_source=credential.rate_source if credential is not None else "none",
        rate_multiplier=credential.rate_multiplier if credential is not None else None,
        model_name=item.model_name,
        enabled=item.enabled,
        source=item.source,
        sort_order=sort_order,
        state=evaluation.state,
        reasons=list(evaluation.reasons),
        context_window=context.context_window,
        context_window_source=context.source,
    )


def list_ready_channel_items(
    channels: list[ChannelConfig], model_names: set[str] | None = None
) -> list[ModelGroupItemView]:
    """Return READY channel model members in channel order."""
    channels_by_id = build_model_group_channel_lookups(channels)
    items: list[ModelGroupItemView] = []
    for channel in channels:
        for model in channel.models:
            if model_names is not None and model.model_name not in model_names:
                continue
            item_view = _build_item_view(
                ModelGroupItemInput(
                    channel_id=channel.id,
                    credential_id=model.credential_id,
                    model_name=model.model_name,
                ),
                0,
                channels_by_id,
            )
            if item_view.state == ModelGroupItemState.READY:
                items.append(item_view)
    return items


def build_group_candidates(
    payload: ModelGroupCandidatesRequest, all_channels: list[ChannelConfig]
) -> ModelGroupCandidatesResponse:
    channels_by_id = build_model_group_channel_lookups(all_channels)
    selected_item_keys = {model_group_item_key(item) for item in payload.items}
    candidate_aggregates: dict[tuple[str, str, str], _CandidateAggregate] = {}

    for channel in all_channels:
        for model in channel.models:
            item = ModelGroupItemInput(
                channel_id=channel.id,
                credential_id=model.credential_id,
                model_name=model.model_name,
                enabled=True,
            )
            evaluation = evaluate_model_group_item(
                item,
                channels_by_id,
            )
            if evaluation.state != ModelGroupItemState.READY:
                continue

            model_key = (
                channel.site_id or evaluation.protocol_config_id,
                model.credential_id,
                model.model_name,
            )
            credential = channels_by_id[channel.id].credentials_by_id[
                model.credential_id
            ]
            if model_key not in candidate_aggregates:
                candidate_aggregates[model_key] = _CandidateAggregate(
                    protocol_config_id=evaluation.protocol_config_id,
                    site_id=channel.site_id,
                    credential_id=model.credential_id,
                    credential_name=credential.remark,
                    credential_number=credential.number,
                    credential_mask=format_credential_mask(credential.key),
                    rate_source=credential.rate_source,
                    rate_multiplier=credential.rate_multiplier,
                    model_name=model.model_name,
                    channel_name=channel.name,
                    base_url=str(channel.base_url),
                )
            aggregate = candidate_aggregates[model_key]
            aggregate.channels.append(channel)

    candidates: list[ModelGroupCandidateItem] = []
    for aggregate in candidate_aggregates.values():
        recommended_items = _recommended_candidate_items(
            aggregate,
        )
        remaining_items = [
            item
            for item in recommended_items
            if model_group_item_key(item) not in selected_item_keys
        ]
        if not remaining_items:
            continue

        candidates.append(
            ModelGroupCandidateItem(
                site_id=aggregate.site_id,
                channel_name=aggregate.channel_name,
                credential_id=aggregate.credential_id,
                credential_name=aggregate.credential_name,
                credential_number=aggregate.credential_number,
                credential_mask=aggregate.credential_mask,
                rate_source=aggregate.rate_source,
                rate_multiplier=aggregate.rate_multiplier,
                base_url=aggregate.base_url,
                model_name=aggregate.model_name,
                protocol_config_id=aggregate.protocol_config_id,
                protocols=sorted(
                    {channel.protocol for channel in aggregate.channels},
                    key=lambda protocol: protocol.value,
                ),
                items=[
                    ModelGroupCandidateSubitem(
                        channel_id=item.channel_id,
                        protocol_config_id=protocol_config_id_from_runtime_channel_id(
                            item.channel_id
                        ),
                        protocol=channels_by_id[item.channel_id].channel.protocol,
                        credential_id=item.credential_id,
                        model_name=item.model_name,
                        enabled=item.enabled,
                    )
                    for item in remaining_items
                ],
            )
        )

    candidates.sort(
        key=lambda candidate: (candidate.channel_name, candidate.model_name)
    )
    evaluated_items = [
        _build_item_view(item, index, channels_by_id)
        for index, item in enumerate(payload.items)
    ]
    return ModelGroupCandidatesResponse(
        candidates=candidates,
        evaluated_items=evaluated_items,
    )


def _recommended_candidate_items(
    aggregate: _CandidateAggregate,
) -> list[ModelGroupItemInput]:
    return [
        ModelGroupItemInput(
            channel_id=channel.id,
            credential_id=aggregate.credential_id,
            model_name=aggregate.model_name,
            enabled=True,
        )
        for channel in sorted(
            aggregate.channels, key=lambda channel: channel.protocol.value
        )
    ]


async def hydrate_groups(
    session: AsyncSession,
    entities: list[ModelGroupEntity],
    channels: list[ChannelConfig] | ChannelSnapshot,
    *,
    include_route_groups: bool = False,
    quotes: dict[str, PriceQuote] | None = None,
) -> list[ModelGroupView]:
    if not entities:
        return []
    requested_ids = {item.id for item in entities}
    graph = TopologicalSorter[str]()
    loaded = set(requested_ids)
    batch = list(entities)
    entries: dict[str, list[RouteEntry]] = {}
    price_keys: set[str] = set()
    while batch:
        missing: set[str] = set()
        for group in batch:
            routes = entries_of(group)
            entries[group.id] = routes
            price_keys.add(canonical_model_price_key(group.price_key or group.name))
            dependencies = {
                key for key in (group.route_group_id, group.pricing_group_id) if key
            }
            for entry in routes:
                if entry.kind == "group":
                    dependencies.add(entry.group_id)
                else:
                    price_keys.add(canonical_model_price_key(entry.model_name))
                if entry.billing_model_name:
                    price_keys.add(canonical_model_price_key(entry.billing_model_name))
            graph.add(group.id, *dependencies)
            missing.update(dependencies)
            if include_route_groups:
                missing.update(parse_fallback_group_ids(group.fallback_group_ids_json))
        missing.difference_update(loaded)
        if not missing:
            break
        batch = list(
            await session.scalars(
                select(ModelGroupEntity).where(ModelGroupEntity.id.in_(missing))
            )
        )
        entities = [*entities, *batch]
        loaded.update(missing)
    item_views = await load_group_items(
        session,
        [item.id for item in entities],
        channels,
    )
    items_by_group = item_views.members
    rows = {item.id: item for item in entities}
    prices = await _load_model_prices_by_keys(session, list(price_keys))
    if quotes is not None:
        for key, price in prices.items():
            quotes[key] = PriceQuote(
                price.pricing_mode,
                price.input_price_per_million,
                price.image_input_price_per_million,
                price.output_price_per_million,
                price.cache_read_price_per_million,
                price.cache_write_price_per_million,
                price.image_price_per_image,
            )
    lookups = (
        channels.by_id
        if isinstance(channels, ChannelSnapshot)
        else build_model_group_channel_lookups(channels)
    )
    views: dict[str, ModelGroupView] = {}
    for group_id in graph.static_order():
        row = rows[group_id]
        source = views.get(row.route_group_id or row.pricing_group_id or "")
        key = (
            source.price_key
            if source
            else canonical_model_price_key(row.price_key or row.name)
        )
        members = items_by_group.get(group_id, [])
        protocols = infer_client_protocols(item.protocol for item in members)
        missing_keys = {key} if key and key not in prices else set()
        routes = entries[group_id]
        models: list[ModelGroupItemView] = []
        if row.route_group_id and source:
            protocols = source.client_protocols
            missing_keys = set(source.missing_price_keys)
        elif routes:
            reachable: set[ProtocolKind] = set()
            missing_keys.clear()
            for position, entry in enumerate(routes):
                mapped = canonical_model_price_key(entry.billing_model_name) or (
                    key if source else None
                )
                if entry.kind == "group":
                    child = views[entry.group_id]
                    if entry.enabled:
                        reachable.update(child.client_protocols)
                    if not mapped:
                        missing_keys.update(child.missing_price_keys)
                else:
                    model = _build_item_view(route_item(entry), position, lookups)
                    models.append(model)
                    if model.state == ModelGroupItemState.READY:
                        reachable.update(infer_client_protocols([model.protocol]))
                    mapped = mapped or canonical_model_price_key(entry.model_name)
                if mapped and mapped not in prices:
                    missing_keys.add(mapped)
            protocols = sorted(reachable)
        view = _to_group(
            row,
            members,
            item_views.excluded.get(group_id, []),
            protocols,
            prices.get(key or ""),
            rows[row.route_group_id].name if row.route_group_id else "",
        )
        view.route_entries = routes or None
        view.route_models = models
        view.pricing_group_id = row.pricing_group_id
        view.price_key = key
        view.missing_price_keys = sorted(missing_keys)
        views[group_id] = view
    return [
        views[item.id]
        for item in entities
        if include_route_groups or item.id in requested_ids
    ]


async def _load_model_prices_by_keys(
    session: AsyncSession, keys: list[str]
) -> dict[str, ModelPriceEntity]:
    canonical_keys = [key for key in dict.fromkeys(keys) if key]
    if not canonical_keys:
        return {}

    rows = (
        (
            await session.execute(
                select(ModelPriceEntity).where(
                    ModelPriceEntity.model_key.in_(canonical_keys)
                )
            )
        )
        .scalars()
        .all()
    )
    return {row.model_key: row for row in rows}


async def load_group_items(
    session: AsyncSession,
    group_ids: list[str],
    channels: list[ChannelConfig] | ChannelSnapshot,
) -> GroupItemViews:
    item_views = GroupItemViews(
        members={group_id: [] for group_id in group_ids}, excluded={}
    )
    if not group_ids:
        return item_views

    rows = (
        (
            await session.execute(
                select(ModelGroupItemEntity)
                .where(ModelGroupItemEntity.group_id.in_(group_ids))
                .order_by(
                    ModelGroupItemEntity.group_id.asc(),
                    ModelGroupItemEntity.sort_order.asc(),
                    ModelGroupItemEntity.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )

    if isinstance(channels, ChannelSnapshot):
        channels_by_id = channels.by_id
    else:
        channel_ids = {row.channel_id for row in rows}
        channels_by_id = build_model_group_channel_lookups(
            channel for channel in channels if channel.id in channel_ids
        )
    for row in rows:
        item = ModelGroupItemInput(
            channel_id=row.channel_id,
            credential_id=row.credential_id,
            model_name=row.model_name,
            enabled=bool(row.enabled),
            source=ModelGroupMemberSource(row.source),
        )
        views = item_views.excluded if row.excluded else item_views.members
        views.setdefault(row.group_id, []).append(
            _build_item_view(item, row.sort_order, channels_by_id)
        )
    return item_views


def _to_group(
    entity: ModelGroupEntity,
    items: list[ModelGroupItemView],
    excluded_items: list[ModelGroupItemView],
    client_protocols: list[ProtocolKind],
    price: ModelPriceEntity | None = None,
    route_group_name: str = "",
) -> ModelGroupView:
    return ModelGroupView(
        id=entity.id,
        name=entity.name,
        client_protocols=client_protocols,
        strategy=entity.strategy,
        route_group_id=entity.route_group_id,
        route_group_name=route_group_name,
        match_regex=entity.match_regex,
        match_regex_operator=(
            entity.match_regex_operator
            if entity.match_regex_operator in {"and", "or"}
            else "or"
        ),
        match_rule_ids=parse_rule_ids(entity.match_rule_ids_json),
        param_override=parse_param_override(entity.param_override),
        headers=parse_headers(entity.headers_json),
        fallback_group_ids=parse_fallback_group_ids(entity.fallback_group_ids_json),
        context_window=coerce_context_window(entity.context_window),
        **group_price_kwargs(price),
        items=items,
        excluded_items=excluded_items,
    )
