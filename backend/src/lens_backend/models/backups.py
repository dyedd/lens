from datetime import UTC, datetime
from typing import Annotated, Literal

from lens_gateway.models.privacy import (
    PrivacyHit,
    PrivacyStatus,
)
from lens_gateway.models.protocols import (
    CronjobScheduleType,
    ProtocolKind,
    RequestLogLifecycleStatus,
)
from lens_gateway.models.validation import StrictBaseModel
from pydantic import Field, field_validator, model_validator

from lens_backend.models.cronjobs import (
    validate_cronjob_schedule,
    validate_weekday_list,
)
from lens_backend.models.gateway_keys import GatewayApiKeyBase
from lens_backend.models.model_groups import ModelGroup
from lens_backend.models.model_prices import ModelPriceItem
from lens_backend.models.settings import SettingItem
from lens_backend.models.sites import SiteConfig


class ConfigBackupImportedStatsTotal(StrictBaseModel):
    input_token: int = 0
    output_token: int = 0
    input_cost: float = 0.0
    output_cost: float = 0.0
    wait_time: int = 0
    request_success: int = 0
    request_failed: int = 0


class ConfigBackupImportedStatsDaily(StrictBaseModel):
    date: str
    input_token: int = 0
    output_token: int = 0
    input_cost: float = 0.0
    output_cost: float = 0.0
    wait_time: int = 0
    request_success: int = 0
    request_failed: int = 0


class ConfigBackupRequestLogDailyStat(StrictBaseModel):
    date: str
    request_count: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    wait_time_ms: int = 0
    input_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    input_cost_usd: float = 0.0
    output_cost_usd: float = 0.0
    total_cost_usd: float = 0.0


class ConfigBackupOverviewModelDailyStat(StrictBaseModel):
    date: str
    model: str
    requests: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0


class ConfigBackupOverviewAttributionHourlyStat(StrictBaseModel):
    hour_start: datetime
    upstream_model: str
    channel_id: str
    agent: str = "unknown"
    channel_name: str = ""
    request_count: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    wait_time_ms: int = 0
    input_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    input_cost_usd: float = 0.0
    output_cost_usd: float = 0.0
    total_cost_usd: float = 0.0

    @field_validator("hour_start")
    @classmethod
    def utc_hour_start(cls, value: datetime) -> datetime:
        if value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
        return value


class ConfigBackupStatsSnapshot(StrictBaseModel):
    imported_total: ConfigBackupImportedStatsTotal | None = None
    imported_daily: list[ConfigBackupImportedStatsDaily] = Field(default_factory=list)
    request_daily: list[ConfigBackupRequestLogDailyStat] = Field(default_factory=list)
    model_daily: list[ConfigBackupOverviewModelDailyStat] = Field(default_factory=list)
    attribution_hourly: list[ConfigBackupOverviewAttributionHourlyStat] = Field(
        default_factory=list
    )


class ConfigBackupGatewayApiKey(GatewayApiKeyBase):
    id: str
    api_key: str
    spent_cost_usd: float = 0.0
    created_at: str | None = None
    updated_at: str | None = None


class ConfigBackupCronjob(StrictBaseModel):
    id: str
    enabled: bool = True
    schedule_type: CronjobScheduleType = CronjobScheduleType.INTERVAL
    interval_hours: int = Field(default=1, ge=1)
    run_at_time: str | None = Field(
        default=None, pattern=r"^([01]\d|2[0-3]):([0-5]\d)$"
    )
    weekdays: list[int] = Field(default_factory=list)

    @field_validator("weekdays")
    @classmethod
    def validate_weekdays(cls, value: list[int]) -> list[int]:
        return validate_weekday_list(value)

    @model_validator(mode="after")
    def validate_schedule(self) -> ConfigBackupCronjob:
        validate_cronjob_schedule(self.schedule_type, self.run_at_time, self.weekdays)
        return self


class ConfigBackupRequestLogAttempt(StrictBaseModel):
    channel_id: str
    channel_name: str
    credential_id: str | None = None
    credential_name: str = ""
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


class ConfigBackupRequestLog(StrictBaseModel):
    protocol: ProtocolKind
    user_agent: str = ""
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
    success: bool
    lifecycle_status: RequestLogLifecycleStatus | None = None
    is_stream: bool = False
    first_token_latency_ms: int = 0
    latency_ms: int = 0
    input_tokens: int = 0
    image_input_tokens: int = Field(default=0, ge=0)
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
    error_message: str | None = None
    created_at: str
    stats_archived: bool = False
    attribution_archived: bool = False
    privacy_summary: list[PrivacyHit] = Field(default_factory=list)
    privacy_status: PrivacyStatus | None = None
    request_content: str | None = None
    response_content: str | None = None
    attempts: list[ConfigBackupRequestLogAttempt] = Field(default_factory=list)

    @model_validator(mode="after")
    def infer_lifecycle_status(self) -> ConfigBackupRequestLog:
        if self.lifecycle_status is None:
            self.lifecycle_status = (
                RequestLogLifecycleStatus.SUCCEEDED
                if self.success
                else RequestLogLifecycleStatus.FAILED
            )
        return self


class ConfigBackupDump(StrictBaseModel):
    exported_at: str
    lens_version: str
    include_request_logs: bool = False
    include_gateway_api_keys: bool = False
    settings: list[SettingItem] = Field(default_factory=list)
    sites: list[SiteConfig] = Field(default_factory=list)
    groups: list[ModelGroup] = Field(default_factory=list)
    model_group_auto_create_exclusions: list[
        Annotated[str, Field(min_length=1, max_length=200)]
    ] = Field(default_factory=list)
    model_prices: list[ModelPriceItem] = Field(default_factory=list)
    cronjobs: list[ConfigBackupCronjob] = Field(default_factory=list)
    stats: ConfigBackupStatsSnapshot = Field(default_factory=ConfigBackupStatsSnapshot)
    gateway_api_keys: list[ConfigBackupGatewayApiKey] = Field(default_factory=list)
    request_logs: list[ConfigBackupRequestLog] = Field(default_factory=list)


class ConfigImportResult(StrictBaseModel):
    rows_affected: dict[str, int] = Field(default_factory=dict)
