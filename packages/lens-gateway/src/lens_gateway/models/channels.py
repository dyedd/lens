from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, field_validator

from lens_gateway.core.urls import canonicalize_base_url
from lens_gateway.models.model_groups import ModelGroupReconcileReport
from lens_gateway.models.protocols import (
    ChannelModelSyncStatus,
    ChannelProxyMode,
    ChannelStatus,
    ProtocolKind,
)
from lens_gateway.models.sites import SiteBaseUrlKind
from lens_gateway.models.upstream_rules import HeaderRule, ParamOverrideRule
from lens_gateway.models.validation import ContextWindow, StrictBaseModel


class ChannelKeyItem(StrictBaseModel):
    id: str = ""
    key: str = Field(min_length=1)
    remark: str = ""
    number: int = Field(default=0, ge=0)
    rate_source: Literal["none", "sub2api", "newapi"] = "none"
    rate_multiplier: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class ChannelDiscoveredModel(StrictBaseModel):
    credential_id: str = ""
    model_name: str
    enabled: bool = True
    context_window: ContextWindow | None = None
    upstream_context_window: ContextWindow | None = None


class ChannelConfig(StrictBaseModel):
    id: str
    site_id: str = ""
    name: str
    protocol: ProtocolKind
    base_url: HttpUrl
    endpoint_kind: SiteBaseUrlKind = "default"
    model_list_url: HttpUrl | None = None
    api_key: str = Field(min_length=1)
    status: ChannelStatus = ChannelStatus.ENABLED
    headers: list[HeaderRule] = Field(default_factory=list)
    model_patterns: list[str] = Field(default_factory=list)
    keys: list[ChannelKeyItem] = Field(default_factory=list)
    models: list[ChannelDiscoveredModel] = Field(default_factory=list)
    proxy_mode: ChannelProxyMode = ChannelProxyMode.INHERIT
    channel_proxy: str = ""
    param_override: list[ParamOverrideRule] = Field(default_factory=list)
    _canonicalize_base_url = field_validator("base_url", mode="before")(
        canonicalize_base_url
    )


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
