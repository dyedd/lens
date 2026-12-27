from collections.abc import Iterator
from dataclasses import dataclass

from lens_gateway.converters import can_reach_protocol
from lens_gateway.converters.request_compat import apply_reasoning_intent
from lens_gateway.core.model_group_status import ChannelSnapshot
from lens_gateway.core.model_name_parser import ParsedModelName
from lens_gateway.models.model_groups import ModelGroupItemState
from lens_gateway.models.protocols import ProtocolKind, RoutingStrategy
from lens_gateway.router import RouteTarget
from lens_gateway.router.gateway import GatewayRouter

from lens_backend.core.model_prices import canonical_model_price_key
from lens_backend.models.model_groups import (
    ModelGroupItemView,
    ModelGroupView,
)
from lens_backend.persistence.repositories.model_price_repository import (
    BillingSource,
    PriceQuote,
)
from lens_backend.service.runtime_types import RoutingPlan


@dataclass(slots=True, kw_only=True)
class RequestRoutes:
    groups: dict[str, ModelGroupView]
    quotes: dict[str, PriceQuote]
    channels: ChannelSnapshot
    protocol: ProtocolKind
    parsed_model: ParsedModelName
    requested_name: str
    multimodal: bool
    router: GatewayRouter
    start: int | None = None

    def plans(self) -> Iterator[RoutingPlan]:
        if not self.groups:
            return
        root = next(iter(self.groups.values()))
        group = self.groups[root.route_group_id] if root.route_group_id else root
        path = (root, group) if root.route_group_id else (root,)
        if not group.route_entries:
            yield from self._execution_plans(path, None, None)
            return

        models = {item.sort_order: item for item in group.route_models}
        entries = [
            (position, entry)
            for position, entry in enumerate(group.route_entries)
            if entry.enabled
            and (
                any(
                    self._ready(item)
                    for candidate in self._execution_groups(self.groups[entry.group_id])
                    for item in candidate.items
                )
                if entry.kind == "group"
                else self._ready(models[position])
            )
        ]
        if entries and group.strategy == RoutingStrategy.ROUND_ROBIN:
            if self.start is None:
                self.start = self.router.next_group_index(
                    self.protocol, group.id, len(entries)
                )
            entries = entries[self.start :] + entries[: self.start]
        source = self.groups.get(group.pricing_group_id or "")
        for position, entry in entries:
            if entry.kind == "group":
                yield from self._execution_plans(
                    (*path, self.groups[entry.group_id]),
                    entry.billing_model_name,
                    source,
                )
            else:
                yield self._plan(
                    path, [models[position]], entry.billing_model_name, source
                )
        if self.multimodal:
            for group_id in group.fallback_group_ids:
                yield from self._execution_plans(
                    (*path, self.groups[group_id]), None, source
                )

    def _execution_groups(self, group: ModelGroupView) -> Iterator[ModelGroupView]:
        yield group
        if self.multimodal:
            for group_id in group.fallback_group_ids:
                yield self.groups[group_id]

    def _execution_plans(
        self,
        path: tuple[ModelGroupView, ...],
        mapped: str | None,
        source: ModelGroupView | None,
    ) -> Iterator[RoutingPlan]:
        group = path[-1]
        for candidate in self._execution_groups(group):
            ready = [item for item in candidate.items if self._ready(item)]
            if not ready:
                continue
            candidate_path = path
            if candidate is not group:
                candidate_path = (
                    (*path, candidate)
                    if any(node.route_entries for node in path)
                    else (candidate,)
                )
            yield self._plan(
                candidate_path,
                ready,
                mapped,
                source or self.groups.get(candidate.pricing_group_id or "", candidate),
            )

    def _ready(self, item: ModelGroupItemView) -> bool:
        return (
            item.state == ModelGroupItemState.READY
            and item.protocol is not None
            and can_reach_protocol(item.protocol, self.protocol)
            and item.channel_id in self.channels.by_id
        )

    def _plan(
        self,
        path: tuple[ModelGroupView, ...],
        items: list[ModelGroupItemView],
        mapped: str | None,
        source: ModelGroupView | None,
    ) -> RoutingPlan:
        group = path[-1]
        composite = any(node.route_entries for node in path)
        requested = path[0]
        if composite:
            requested = requested.model_copy(
                update={
                    "param_override": [
                        rule for node in reversed(path) for rule in node.param_override
                    ],
                    "headers": [
                        rule for node in reversed(path) for rule in node.headers
                    ],
                }
            )
        if mapped:
            source = None
        key = canonical_model_price_key(
            mapped or (source.price_key if source else items[0].model_name)
        )
        billing = BillingSource(
            source.id if source else None,
            source.name if source else None,
            key,
            self.quotes.get(key),
        )
        return RoutingPlan(
            requested_group_name=self.requested_name,
            resolved_group_name=group.name,
            requested_group=requested,
            resolved_group=group,
            strategy=group.strategy,
            route_targets=[
                RouteTarget(
                    channel=self.channels.by_id[item.channel_id].channel,
                    model_name=item.model_name,
                    credential_id=item.credential_id,
                    credential_name=item.credential_name or None,
                    context_window=item.context_window or group.context_window,
                )
                for item in items
            ],
            use_model_matching=False,
            cursor_key=f"{self.protocol.value}:{group.id}",
            parsed_model=self.parsed_model,
            billing=billing,
            composite=composite,
        )


__all__ = ["RequestRoutes", "apply_reasoning_intent"]
