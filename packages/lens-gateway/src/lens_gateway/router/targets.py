from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from lens_gateway.converters import can_reach_protocol
from lens_gateway.core.model_group_status import (
    ChannelSnapshot,
    build_model_group_channel_lookups,
    evaluate_model_group_item,
)
from lens_gateway.core.model_names import matches_model_pattern
from lens_gateway.core.model_protocols import ENDPOINT_KIND_PROTOCOLS
from lens_gateway.models.channels import ChannelConfig, ChannelKeyItem
from lens_gateway.models.model_groups import ModelGroupItemInput, ModelGroupItemState
from lens_gateway.models.protocols import ChannelStatus, ProtocolKind
from lens_gateway.router.cooldown import ClaimDecision, CooldownScope, ErrorCategory


@dataclass(slots=True)
class RouteTarget:
    channel: ChannelConfig
    model_name: str | None = None
    credential_id: str | None = None
    credential_name: str | None = None
    rate_multiplier: float | None = None
    context_window: int | None = None
    fault_protocol: str = ""


def endpoint_priority(channel: ChannelConfig, requested_protocol: ProtocolKind) -> int:
    """Prefer a matching protocol endpoint, then the China endpoint, then the default endpoint."""
    endpoint_protocol = _endpoint_protocol(channel)
    if endpoint_protocol is not None:
        return int(requested_protocol == endpoint_protocol) * 2
    return {"default": 0, "china": 1, "models": -1}.get(channel.endpoint_kind, 0)


def endpoint_supports_protocol(
    channel: ChannelConfig, requested_protocol: ProtocolKind
) -> bool:
    endpoint_protocol = _endpoint_protocol(channel)
    return endpoint_protocol is None or endpoint_protocol == requested_protocol


def _endpoint_protocol(channel: ChannelConfig) -> ProtocolKind | None:
    if channel.endpoint_kind == "protocol":
        return channel.protocol
    return ENDPOINT_KIND_PROTOCOLS.get(channel.endpoint_kind)


@dataclass(frozen=True, slots=True)
class TargetKey:
    channel_id: str
    credential_id: str | None
    model_name: str | None
    fault_protocol: str


def target_key(target: RouteTarget) -> TargetKey:
    return TargetKey(
        target.channel.id,
        target.credential_id,
        target.model_name,
        target.fault_protocol,
    )


def _matches_model(channel: ChannelConfig, requested_model: str | None) -> bool:
    if not requested_model:
        return True

    if channel.model_patterns:
        return any(
            matches_model_pattern(pattern, requested_model)
            for pattern in channel.model_patterns
        )

    return True


def _find_credential(
    channel: ChannelConfig, credential_id: str
) -> ChannelKeyItem | None:
    for key in channel.keys:
        if key.id == credential_id:
            return key
    return None


def _candidate_credentials(
    channel: ChannelConfig, model_name: str | None
) -> list[ChannelKeyItem]:
    if not model_name or not channel.models:
        return list(channel.keys)

    credential_ids = {
        item.credential_id
        for item in channel.models
        if item.enabled and matches_model_pattern(item.model_name, model_name)
    }
    return [key for key in channel.keys if key.id in credential_ids]


def _expand_target_credentials(target: RouteTarget) -> list[RouteTarget]:
    if target.credential_id:
        key = _find_credential(target.channel, target.credential_id)
        if key is None:
            return []
        return [
            replace(
                target,
                credential_id=key.id,
                credential_name=target.credential_name or key.remark,
                rate_multiplier=key.rate_multiplier,
            )
        ]

    if not target.channel.keys:
        return [target]

    return [
        replace(
            target,
            credential_id=key.id,
            credential_name=key.remark,
            rate_multiplier=key.rate_multiplier,
        )
        for key in _candidate_credentials(target.channel, target.model_name)
    ]


def build_route_targets(
    channels: list[ChannelConfig] | ChannelSnapshot,
    protocol: ProtocolKind,
    requested_model: str | None,
    allowed_channel_ids: set[str] | None,
    use_model_matching: bool,
    route_targets: list[RouteTarget] | None,
) -> list[RouteTarget]:
    if route_targets is not None:
        channel_lookups = (
            channels.by_id
            if isinstance(channels, ChannelSnapshot)
            else build_model_group_channel_lookups(channels)
        )
        active: list[RouteTarget] = []
        for target in route_targets:
            if target.credential_id and target.model_name:
                evaluation = evaluate_model_group_item(
                    ModelGroupItemInput(
                        channel_id=target.channel.id,
                        credential_id=target.credential_id,
                        model_name=target.model_name,
                        enabled=True,
                    ),
                    channel_lookups,
                )
                if (
                    evaluation.state != ModelGroupItemState.READY
                    or not can_reach_protocol(target.channel.protocol, protocol)
                ):
                    continue
            elif (
                target.channel.status != ChannelStatus.ENABLED
                or not can_reach_protocol(target.channel.protocol, protocol)
            ):
                continue
            if (
                allowed_channel_ids is not None
                and target.channel.id not in allowed_channel_ids
            ):
                continue
            active.extend(_expand_target_credentials(target))
        return active

    active: list[RouteTarget] = []
    for channel in sorted(
        channels.channels if isinstance(channels, ChannelSnapshot) else channels,
        key=lambda item: item.name,
    ):
        if channel.status != ChannelStatus.ENABLED or not can_reach_protocol(
            channel.protocol, protocol
        ):
            continue
        if allowed_channel_ids is not None and channel.id not in allowed_channel_ids:
            continue
        if use_model_matching and not _matches_model(channel, requested_model):
            continue
        active.extend(
            _expand_target_credentials(
                RouteTarget(channel=channel, model_name=requested_model)
            )
        )
    return active


class RetryAction(StrEnum):
    RETRY_KEY = "retry_key"
    RETRY_CHANNEL = "retry_channel"
    TERMINAL = "terminal"


@dataclass(frozen=True, slots=True)
class FailurePolicy:
    category: ErrorCategory
    scope: CooldownScope
    action: RetryAction


_ACTIONS: dict[ErrorCategory, RetryAction] = {
    ErrorCategory.AUTH: RetryAction.RETRY_KEY,
    ErrorCategory.RATE_LIMIT: RetryAction.RETRY_KEY,
    ErrorCategory.NOT_FOUND: RetryAction.RETRY_CHANNEL,
    ErrorCategory.SERVER: RetryAction.RETRY_CHANNEL,
    ErrorCategory.TIMEOUT: RetryAction.RETRY_CHANNEL,
    ErrorCategory.NETWORK: RetryAction.RETRY_CHANNEL,
}


def policy_for(
    category: ErrorCategory,
    scope: CooldownScope,
    action: str | RetryAction | None = None,
) -> FailurePolicy:
    return FailurePolicy(
        category=category,
        scope=scope,
        action=RetryAction(action) if action is not None else _ACTIONS[category],
    )


def _ordered_tiers(
    remaining: Sequence[RouteTarget],
    failed: RouteTarget | None,
    action: RetryAction,
) -> list[list[RouteTarget]]:
    if failed is None:
        return [list(remaining)]
    if action is RetryAction.RETRY_KEY:
        preferred = [
            target
            for target in remaining
            if target.channel.id == failed.channel.id
            and target.model_name == failed.model_name
        ]
    else:
        preferred = [
            target for target in remaining if target.channel.id != failed.channel.id
        ]
    preferred_keys = {target_key(target) for target in preferred}
    rest = [target for target in remaining if target_key(target) not in preferred_keys]
    return [preferred, rest]


def next_candidate(
    ordered: Sequence[RouteTarget],
    *,
    failed: RouteTarget | None,
    tried: set[TargetKey],
    action: RetryAction,
    claim: Callable[[RouteTarget], ClaimDecision],
) -> tuple[RouteTarget, bool] | None:
    """Return the next claimable target and whether it acts as a recovery probe.

    ``claim`` both filters unavailable targets and leases the single recovery
    probe of a cooling target, so it must be called exactly once per candidate.
    """
    if action is RetryAction.TERMINAL:
        return None
    remaining = [target for target in ordered if target_key(target) not in tried]
    for tier in _ordered_tiers(remaining, failed, action):
        for target in tier:
            decision = claim(target)
            if decision.allowed:
                return target, decision.is_probe
    return None


__all__ = [
    "FailurePolicy",
    "RetryAction",
    "RouteTarget",
    "TargetKey",
    "build_route_targets",
    "endpoint_priority",
    "endpoint_supports_protocol",
    "next_candidate",
    "policy_for",
    "target_key",
]
