from dataclasses import dataclass, field
from typing import Literal

from lens_gateway.models.privacy import (
    PrivacyAction,
    PrivacyHit,
    PrivacyStatus,
)
from lens_gateway.models.protocols import (
    ProtocolKind,
    RequestLogLifecycleStatus,
    RequestLogPrivacyFilter,
    RequestLogStatusFilter,
)
from lens_gateway.models.validation import StrictBaseModel
from pydantic import Field


@dataclass(slots=True, kw_only=True)
class RequestLogInput:
    protocol: str
    user_agent: str
    requested_group_name: str | None = None
    pricing_group_id: str | None = None
    pricing_group_name: str | None = None
    pricing_model_key: str | None = None
    resolved_group_name: str | None = None
    upstream_model_name: str | None = None
    channel_id: str | None = None
    channel_name: str | None = None
    gateway_key_id: str | None = None
    status_code: int | None = None
    success: bool = False
    lifecycle_status: RequestLogLifecycleStatus = RequestLogLifecycleStatus.CONNECTING
    is_stream: bool = False
    first_token_latency_ms: int = 0
    latency_ms: int = 0
    input_tokens: int = 0
    image_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    input_cost_usd: float = 0.0
    output_cost_usd: float = 0.0
    total_cost_usd: float = 0.0
    rate_multiplier: float | None = None
    billing_mode: str = "tokens"
    billing_units: int = 0
    request_content: str | None = None
    response_content: str | None = None
    privacy_summary: list[PrivacyHit] = field(default_factory=list)
    privacy_status: PrivacyStatus | None = None
    attempts: list[dict[str, object]] | None = None
    error_message: str | None = None


class RequestLogItem(StrictBaseModel):
    id: int
    protocol: ProtocolKind
    upstream_protocol: ProtocolKind | None = None
    user_agent: str = ""
    upstream_gateway: str | None = None
    upstream_provider: str | None = None
    upstream_engine: str | None = None
    agent: str = "unknown"
    requested_group_name: str | None = None
    pricing_group_id: str | None = None
    pricing_group_name: str | None = None
    pricing_model_key: str | None = None
    resolved_group_name: str | None = None
    upstream_model_name: str | None = None
    channel_id: str | None = None
    channel_name: str | None = None
    credential_id: str | None = None
    credential_name: str = ""
    credential_number: int = Field(default=0, ge=0)
    channel_has_multiple_credentials: bool = False
    gateway_key_id: str | None = None
    gateway_key_remark: str | None = None
    gateway_has_multiple_keys: bool = False
    reasoning_effort: str | None = None
    status_code: int | None = None
    success: bool
    lifecycle_status: RequestLogLifecycleStatus
    can_cancel: bool = False
    is_stream: bool = False
    first_token_latency_ms: int = 0
    latency_ms: int
    input_tokens: int = 0
    image_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    input_cost_usd: float = 0.0
    output_cost_usd: float = 0.0
    total_cost_usd: float = 0.0
    rate_multiplier: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    billing_mode: Literal["free", "tokens", "non_tokens"] = "tokens"
    billing_units: int = Field(default=0, ge=0)
    attempt_count: int = 0
    privacy_action: PrivacyAction | None = None
    privacy_count: int = Field(default=0, ge=0)
    privacy_status: PrivacyStatus | None = None
    error_message: str | None = None
    created_at: str


class RequestLogAttempt(StrictBaseModel):
    channel_id: str
    channel_name: str
    credential_id: str | None = None
    credential_name: str = ""
    credential_number: int = Field(default=0, ge=0)
    channel_has_multiple_credentials: bool = False
    model_name: str | None = None
    upstream_gateway: str | None = None
    upstream_provider: str | None = None
    upstream_engine: str | None = None
    status_code: int | None = None
    success: bool
    duration_ms: int = 0
    upstream_started: bool | None = None
    error_message: str | None = None
    reasoning_effort: str | None = None


class RequestLogDetail(RequestLogItem):
    privacy_summary: list[PrivacyHit] = Field(default_factory=list)
    request_content: str | None = None
    response_content: str | None = None
    attempts: list[RequestLogAttempt] = Field(default_factory=list)


class RequestLogFilterOption(StrictBaseModel):
    id: str
    label: str


class RequestLogFilters(StrictBaseModel):
    days: int = Field(default=0, ge=-1)
    upstream_model: str | None = None
    agent: Literal["codex", "claude_code", "agy", "other", "unknown"] | None = None
    gateway_key_id: str | None = None
    model_prefix: str | None = None
    status: RequestLogStatusFilter | None = None
    protocol: ProtocolKind | None = None
    channel: str | None = None
    keyword: str | None = None
    privacy: RequestLogPrivacyFilter | None = None


class RequestLogDeleteRequest(StrictBaseModel):
    ids: list[int] = Field(min_length=1, max_length=100)


class RequestLogFilterOptions(StrictBaseModel):
    channels: list[RequestLogFilterOption] = Field(default_factory=list)
    gateway_keys: list[RequestLogFilterOption] = Field(default_factory=list)
    model_names: list[str] = Field(default_factory=list)


class RequestLogPage(RequestLogFilterOptions):
    items: list[RequestLogItem] = Field(default_factory=list)
    total: int = 0
    limit: int = 0
    offset: int = 0
    gateway_has_multiple_keys: bool = False
