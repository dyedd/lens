from lens_gateway.models.channels import (
    ChannelConfig,
    ChannelDiscoveredModel,
    ChannelKeyItem,
)
from lens_gateway.models.protocols import (
    ChannelModelSyncStatus,
    ChannelProxyMode,
)
from lens_gateway.models.validation import StrictBaseModel
from pydantic import AwareDatetime, BaseModel, Field, HttpUrl

from lens_backend.models.model_groups import ModelGroupReconcileReport

__all__ = [
    "ChannelConfig",
    "ChannelDiscoveredModel",
    "ChannelKeyItem",
    "ChannelModelSyncRequest",
    "ChannelModelSyncResponse",
    "ChannelModelSyncResultItem",
    "EndpointProbeRequest",
    "EndpointProbeResult",
]


class ChannelModelSyncRequest(StrictBaseModel):
    site_ids: list[str] | None = None
    credential_ids: list[str] | None = None


class ChannelModelSyncResultItem(BaseModel):
    site_id: str
    site_name: str
    protocol_config_id: str
    credential_id: str
    credential_name: str
    status: ChannelModelSyncStatus
    error: str = ""
    missing: list[str] = Field(default_factory=list)


class ChannelModelSyncResponse(StrictBaseModel):
    """One model sync run: per-credential catalog changes, then group changes."""

    id: str = ""
    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None
    items: list[ChannelModelSyncResultItem] = Field(default_factory=list)
    groups: ModelGroupReconcileReport = Field(default_factory=ModelGroupReconcileReport)


class EndpointProbeRequest(StrictBaseModel):
    """One upstream address to time, using the channel's proxy settings."""

    base_url: HttpUrl
    proxy_mode: ChannelProxyMode = ChannelProxyMode.INHERIT
    channel_proxy: str = ""


class EndpointProbeResult(StrictBaseModel):
    """Round-trip timing until the upstream answers with response headers."""

    success: bool
    status_code: int | None = None
    latency_ms: int = Field(default=0, ge=0)
    error_message: str = ""
