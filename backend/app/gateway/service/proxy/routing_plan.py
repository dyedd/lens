from __future__ import annotations

from ....core.errors import RoutingError
from ....core.model_name_parser import ParsedModelName
from ....models.channels import ChannelConfig
from ....models.model_groups import ModelGroupItemState
from ....models.protocols import ProtocolKind
from ....persistence.repositories.groups_repository import ModelGroupRepository
from ...converters import can_reach_protocol
from ...router import RouteTarget
from ..runtime_types import RoutingPlan


async def resolve_routing_plan(
    protocol: ProtocolKind,
    requested_model: str,
    channels: list[ChannelConfig],
    *,
    group_repo: ModelGroupRepository,
    parsed_model: ParsedModelName | None = None,
    group_id: str | None = None,
    requested_group_name: str | None = None,
) -> RoutingPlan:
    groups = await group_repo.resolve_groups_for_routing(
        group_id=group_id, name=requested_model, channels=channels
    )
    if groups is None:
        raise RoutingError(f"No model group matched {requested_model}")
    matched_group, resolved_group = groups
    if protocol not in matched_group.client_protocols:
        raise RoutingError(f"No model group matched {requested_model}")
    if resolved_group is None:
        raise RoutingError(
            f"Route target model group not found: {matched_group.route_group_id}"
        )
    if resolved_group.route_group_id.strip():
        raise RoutingError(
            f"Route target must be an execution group: {resolved_group.name}"
        )
    if protocol not in resolved_group.client_protocols:
        raise RoutingError(f"No model group matched {requested_model}")

    channel_map = {channel.id: channel for channel in channels}
    group_context_window = resolved_group.context_window
    route_targets: list[RouteTarget] = []
    for item in resolved_group.items:
        if (
            item.state != ModelGroupItemState.READY
            or item.protocol is None
            or not can_reach_protocol(item.protocol, protocol)
        ):
            continue
        channel = channel_map.get(item.channel_id)
        if channel is None:
            continue
        route_targets.append(
            RouteTarget(
                channel=channel,
                model_name=item.model_name,
                credential_id=item.credential_id,
                credential_name=item.credential_name or None,
                context_window=(
                    item.context_window
                    if item.context_window is not None
                    else group_context_window
                ),
            )
        )
    return RoutingPlan(
        requested_group_name=requested_group_name or matched_group.name,
        resolved_group_name=resolved_group.name,
        requested_group=matched_group,
        resolved_group=resolved_group,
        strategy=resolved_group.strategy,
        route_targets=route_targets,
        use_model_matching=False,
        cursor_key=f"{protocol.value}:{resolved_group.id}",
        parsed_model=parsed_model,
        fallback_group_ids=list(resolved_group.fallback_group_ids),
    )
