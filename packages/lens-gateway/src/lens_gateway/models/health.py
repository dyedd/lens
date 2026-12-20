from pydantic import Field

from lens_gateway.models.protocols import ProtocolKind
from lens_gateway.models.validation import StrictBaseModel


def health_tier(total_count: int, success_count: int) -> str:
    """Sole grading vocabulary for request health, shared with the admin UI."""
    if not total_count:
        return "no-data"
    if success_count == total_count:
        return "healthy"
    if not success_count:
        return "all-failed"
    rate = success_count / total_count
    if rate >= 0.99:
        return "mostly-healthy"
    if rate >= 0.9:
        return "partial"
    return "major"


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


class ChannelCredentialHealth(StrictBaseModel):
    credential_id: str
    consecutive_failures: int = 0
    cooled_until: float = 0.0
    cooldown_remaining_seconds: int = 0
    last_cooldown_seconds: int = 0
    available: bool = True


class ModelHealth(StrictBaseModel):
    model_name: str | None = None
    consecutive_failures: int = 0
    last_error: str | None = None
    last_error_category: str | None = None
    cooled_until: float = 0.0
    cooldown_remaining_seconds: int = 0
    last_cooldown_seconds: int = 0
    score: float = 1.0
    available: bool = True


class ChannelHealth(StrictBaseModel):
    channel_id: str
    consecutive_failures: int = 0
    last_error: str | None = None
    last_error_category: str | None = None
    opened_until: float = 0.0
    cooldown_remaining_seconds: int = 0
    last_cooldown_seconds: int = 0
    score: float = 1.0
    available: bool = True
    available_key_count: int = 0
    cooled_key_count: int = 0
    available_model_count: int = 0
    cooled_model_count: int = 0
    credential_health: list[ChannelCredentialHealth] = Field(default_factory=list)
    model_health: list[ModelHealth] = Field(default_factory=list)


class RouteState(StrictBaseModel):
    protocol: ProtocolKind
    next_channel_id: str | None = None
    channel_ids: list[str] = Field(default_factory=list)
    available_channel_ids: list[str] = Field(default_factory=list)
    cooldown_channel_ids: list[str] = Field(default_factory=list)


class RouterSnapshot(StrictBaseModel):
    routes: list[RouteState]
    health: list[ChannelHealth]
