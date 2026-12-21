from time import monotonic
from unittest.mock import patch

from lens_backend.models.channels import (
    ChannelConfig,
    ChannelDiscoveredModel,
    ChannelKeyItem,
)
from lens_gateway.core.cooldown_rules import ErrorCategory
from lens_gateway.models.protocols import ProtocolKind
from lens_gateway.router.cooldown import CooldownLedger, CooldownPolicy
from lens_gateway.router.gateway import GatewayRouter
from lens_gateway.router.health import HealthTracker
from lens_gateway.router.targets import RouteTarget
from pydantic import HttpUrl


def test_reconciling_removed_model_preserves_same_id_credential_cooldown() -> None:
    channel = ChannelConfig(
        id="channel",
        name="Channel",
        protocol=ProtocolKind.OPENAI_CHAT,
        base_url=HttpUrl("https://channel.example.test"),
        api_key="fake-key",
        keys=[ChannelKeyItem(id="same", key="fake-credential")],
        models=[
            ChannelDiscoveredModel(credential_id="same", model_name="same"),
            ChannelDiscoveredModel(credential_id="same", model_name="remaining"),
        ],
    )
    tracker = HealthTracker(
        health_scoring_enabled=True,
        health_window_seconds=60,
        health_penalty_weight=1,
        health_min_samples=1,
        cooldown_policy=CooldownPolicy(failure_threshold=1),
    )
    tracker.reconcile_channels([channel])
    tracker.record_failure(
        channel.id,
        "Credential rejected",
        category=ErrorCategory.AUTH,
        credential_id="same",
        model_name="same",
        fault_protocol="",
        scope="key",
        cooldown_seconds=60,
    )
    tracker.record_failure(
        channel.id,
        "Model unavailable",
        category=ErrorCategory.SERVER,
        credential_id="same",
        model_name="same",
        fault_protocol="",
        scope="model",
        cooldown_seconds=60,
    )

    updated_channel = channel.model_copy(update={"models": [channel.models[1]]})
    tracker.reconcile_channels([updated_channel])
    target = RouteTarget(
        channel=updated_channel,
        credential_id="same",
        model_name="remaining",
    )

    assert tracker.cooldown_remaining_seconds(target, now=monotonic()) > 0


def test_route_selection_reads_cooldown_once_per_target() -> None:
    ready = ChannelConfig(
        id="ready",
        name="Ready",
        protocol=ProtocolKind.OPENAI_CHAT,
        base_url=HttpUrl("https://channel.example.test"),
        api_key="example-key",
    )
    priority = ready.model_copy(
        update={"id": "priority", "name": "Priority", "endpoint_kind": "openai_chat"}
    )
    sooner = ready.model_copy(update={"id": "sooner", "name": "Sooner"})
    later = ready.model_copy(update={"id": "later", "name": "Later"})
    channels = [later, sooner, priority, ready]
    router = GatewayRouter()
    for channel, cooldown_seconds in ((priority, 240), (later, 180), (sooner, 120)):
        router.record_failure(
            channel.id,
            "Model unavailable",
            category=ErrorCategory.SERVER,
            model_name="model",
            cooldown_seconds=cooldown_seconds,
        )

    with patch.object(
        CooldownLedger,
        "remaining_seconds_for",
        autospec=True,
        side_effect=CooldownLedger.remaining_seconds_for,
    ) as lookup:
        selection = router.select(channels, ready.protocol, requested_model="model")

    assert [target.channel.id for target in selection.ordered()] == [
        "ready",
        "priority",
        "sooner",
        "later",
    ]
    assert lookup.call_count == len(channels)
