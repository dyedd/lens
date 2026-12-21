import json
from typing import Literal, Self, TypedDict

from lens_gateway.core.cooldown_rules import CompiledCooldownDetectionRule
from lens_gateway.models.upstream_rules import (
    UpstreamHeadersConfig,
    UpstreamParamOverrideConfig,
)
from lens_gateway.models.validation import StrictBaseModel, validate_regex_pattern
from pydantic import Field, field_validator, model_validator

from lens_backend.models.privacy import PrivacyConfig

_MAX_COOLDOWN_BODY_REGEX_LENGTH = 1_000


class SettingItem(StrictBaseModel):
    key: str
    value: str


class SettingsUpdate(StrictBaseModel):
    items: list[SettingItem]


class RuntimeSettings(TypedDict):
    privacy_config: PrivacyConfig
    proxy_url: str
    auth_access_token_minutes: int
    first_token_timeout_seconds: float
    stream_idle_timeout_seconds: float
    max_request_body_bytes: int
    time_zone: str
    cors_allow_origins: list[str]
    relay_log_body_enabled: bool
    relay_log_keep_enabled: bool
    relay_log_keep_period: int
    circuit_breaker_threshold: int
    circuit_breaker_failure_window_seconds: int
    circuit_breaker_timeout_threshold: int
    circuit_breaker_network_threshold: int
    circuit_breaker_cooldown: int
    circuit_breaker_auth_cooldown: int
    circuit_breaker_not_found_cooldown: int
    circuit_breaker_rate_limit_cooldown: int
    circuit_breaker_timeout_cooldown: int
    circuit_breaker_network_cooldown: int
    circuit_breaker_backoff_multiplier: float
    circuit_breaker_max_cooldown: int
    failover_cooled_wait_seconds: int
    circuit_breaker_escalate_threshold: int
    circuit_breaker_escalate_window_seconds: int
    failover_affinity_seconds: int
    health_scoring_enabled: bool
    health_window_seconds: int
    health_penalty_weight: float
    health_min_samples: int
    upstream_headers_config: UpstreamHeadersConfig
    upstream_param_override_config: UpstreamParamOverrideConfig
    cooldown_detection_rules: tuple[CompiledCooldownDetectionRule, ...]
    site_name: str
    site_logo_url: str


class CooldownDetectionRule(StrictBaseModel):
    """A validated body/status rule for upstream cooldown classification."""

    name: str = Field(min_length=1, max_length=100)
    status_code: int | None = Field(default=None, ge=100, le=599)
    body_regex: str | None = Field(
        default=None, max_length=_MAX_COOLDOWN_BODY_REGEX_LENGTH
    )
    scope: Literal["key", "model", "channel"] = "model"
    action: Literal["retry_key", "retry_channel", "terminal"] | None = None
    category: Literal["auth", "not_found", "rate_limit", "server", "timeout", "network"]
    cooldown_seconds: int = Field(default=0, ge=0, le=604800)
    priority: int = Field(default=0, ge=-10000, le=10000)

    @field_validator("name", "body_regex")
    @classmethod
    def reject_control_characters(cls, value: str | None) -> str | None:
        if value is not None and any(ord(char) < 32 for char in value):
            raise ValueError("Rule values must not contain control characters")
        return value

    @field_validator("body_regex")
    @classmethod
    def validate_body_regex(cls, value: str | None) -> str | None:
        if value:
            validate_regex_pattern(value, error_label="cooldown body regex")
        return value

    @model_validator(mode="after")
    def require_match_condition(self) -> Self:
        if self.status_code is None and not self.body_regex:
            raise ValueError("Cooldown rule requires status_code or body_regex")
        return self


class CooldownDetectionRulesConfig(StrictBaseModel):
    rules: list[CooldownDetectionRule] = Field(default_factory=list, max_length=100)


def serialize_cooldown_detection_rules_json(value: str) -> str:
    raw_value = value.strip()
    payload: object = json.loads(raw_value) if raw_value else {}
    config = CooldownDetectionRulesConfig.model_validate(payload)
    return json.dumps(config.model_dump(mode="json"), ensure_ascii=True)


class PublicBranding(StrictBaseModel):
    site_name: str
    logo_url: str = ""


class AppInfo(StrictBaseModel):
    system_version: str
    site_name: str
    logo_url: str = ""
    time_zone: str


class VersionCheckResult(StrictBaseModel):
    current_version: str
    latest_version: str
    release_url: str
    has_update: bool
    checked_at: str
