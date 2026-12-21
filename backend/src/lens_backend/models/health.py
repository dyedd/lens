from lens_gateway.models.health import (
    ChannelCredentialHealth,
    ChannelHealth,
    ModelHealth,
    RouterSnapshot,
    RouteState,
    health_tier,
)
from lens_gateway.models.validation import StrictBaseModel
from pydantic import Field

__all__ = [
    "ChannelCredentialHealth",
    "ChannelHealth",
    "HealthBucket",
    "HealthItem",
    "HealthSummary",
    "ModelHealth",
    "RouteState",
    "RouterSnapshot",
    "health_tier",
]


class HealthBucket(StrictBaseModel):
    started_at: str
    ended_at: str
    success_count: int = 0
    total_count: int = 0
    tier: str = "no-data"


class HealthItem(StrictBaseModel):
    id: str
    name: str
    cooldown_remaining_seconds: int = 0
    success_count: int = 0
    total_count: int = 0
    tier: str = "no-data"
    buckets: list[HealthBucket] = Field(default_factory=list)


class HealthSummary(StrictBaseModel):
    started_at: str
    ended_at: str
    items: list[HealthItem] = Field(default_factory=list)
    next_offset: int | None = None
