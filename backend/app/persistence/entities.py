from datetime import UTC, datetime

from sqlalchemy import (
    CheckConstraint,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, validates

from ..core.db import Base
from ..core.model_name_parser import saved_reasoning_effort


def _utc_now() -> datetime:
    """Return naive UTC for timezone-free database columns."""
    return datetime.now(UTC).replace(tzinfo=None)


def enabled_column() -> Mapped[int]:
    return mapped_column(Integer, nullable=False, default=1)


def sort_order_column() -> Mapped[int]:
    return mapped_column(Integer, nullable=False, default=0)


def timestamp_column() -> Mapped[datetime]:
    return mapped_column(default=_utc_now, nullable=False)


def auto_timestamp_column() -> Mapped[datetime]:
    return mapped_column(default=_utc_now, onupdate=_utc_now, nullable=False)


def site_updated_at_column() -> Mapped[datetime]:
    """Timestamp column matching the sites migration's database default."""
    return mapped_column(
        default=_utc_now,
        onupdate=_utc_now,
        nullable=False,
        server_default=text("(CURRENT_TIMESTAMP)"),
    )


class AdminUserEntity(Base):
    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(
        String(80), unique=True, nullable=False, index=True
    )
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    auth_token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = timestamp_column()
    updated_at: Mapped[datetime] = auto_timestamp_column()


class SiteEntity(Base):
    __tablename__ = "sites"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(
        String(120), nullable=False, unique=True, index=True
    )
    enabled: Mapped[int] = enabled_column()
    supports_model_listing: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    tags_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    updated_at: Mapped[datetime] = site_updated_at_column()
    headers_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    proxy_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="inherit", server_default="inherit"
    )
    channel_proxy: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    param_override: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )


class SiteBaseUrlEntity(Base):
    __tablename__ = "site_base_urls"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    site_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    sort_order: Mapped[int] = sort_order_column()
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="default")


class SiteCredentialEntity(Base):
    __tablename__ = "site_credentials"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    site_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    api_key: Mapped[str] = mapped_column(Text, nullable=False)
    sort_order: Mapped[int] = sort_order_column()
    base_url_ids_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class SiteCredentialRateEntity(Base):
    __tablename__ = "site_credential_rates"

    credential_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    protocol_config_id: Mapped[str] = mapped_column(
        String(80), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    group_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    multiplier: Mapped[float | None] = mapped_column(Float, nullable=True)
    observed_at: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_synced_at: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")


class SiteProtocolConfigEntity(Base):
    __tablename__ = "site_protocol_configs"
    __table_args__ = (
        UniqueConstraint("base_url_id", name="uq_site_protocol_configs_base_url_id"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    site_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    base_url_id: Mapped[str] = mapped_column(String(80), nullable=False)
    protocols_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )


class SiteDiscoveredModelEntity(Base):
    __tablename__ = "site_discovered_models"
    __table_args__ = (
        UniqueConstraint(
            "protocol_config_id",
            "credential_id",
            "protocol",
            "model_name",
            name="uq_site_discovered_models_target",
        ),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    protocol_config_id: Mapped[str] = mapped_column(
        String(80), nullable=False, index=True
    )
    credential_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    enabled: Mapped[int] = enabled_column()
    sort_order: Mapped[int] = sort_order_column()
    protocol: Mapped[str | None] = mapped_column(String(40), nullable=True)
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    upstream_context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ModelGroupEntity(Base):
    __tablename__ = "model_groups"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(
        String(120), nullable=False, unique=True, index=True
    )
    strategy: Mapped[str] = mapped_column(
        String(32), nullable=False, default="failover"
    )
    route_entries_json: Mapped[str | None] = mapped_column(Text)
    pricing_group_id: Mapped[str | None] = mapped_column(String(80))
    price_key: Mapped[str | None] = mapped_column(String(200))
    route_group_id: Mapped[str] = mapped_column(
        String(80), nullable=False, default="", index=True
    )
    match_regex: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    match_regex_operator: Mapped[str] = mapped_column(
        String(8), nullable=False, default="or", server_default="or"
    )
    # Legacy shared-rule references retained for old data and API clients.
    match_rule_ids_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    param_override: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    headers_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    fallback_group_ids_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]"
    )
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ModelGroupItemEntity(Base):
    __tablename__ = "model_group_items"
    __table_args__ = (
        CheckConstraint(
            "credential_id <> ''",
            name="ck_model_group_items_credential_id_not_empty",
        ),
        CheckConstraint(
            "source IN ('manual', 'rule', 'placement')",
            name="ck_model_group_items_source",
        ),
        UniqueConstraint(
            "group_id",
            "channel_id",
            "credential_id",
            "model_name",
            name="uq_model_group_items_target",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    channel_id: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    credential_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    enabled: Mapped[int] = enabled_column()
    sort_order: Mapped[int] = sort_order_column()
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual"
    )
    # An excluded row is not a member; it keeps rules and placement out. It
    # is always saved disabled, so a release without exclusions skips it too.
    excluded: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )


class ModelGroupAutoCreateExclusionEntity(Base):
    __tablename__ = "model_group_auto_create_exclusions"

    model_name: Mapped[str] = mapped_column(String(200), primary_key=True)


class ModelSyncRunEntity(Base):
    __tablename__ = "model_sync_runs"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    started_at: Mapped[datetime] = mapped_column(nullable=False, index=True)
    finished_at: Mapped[datetime] = mapped_column(nullable=False)
    report_json: Mapped[str] = mapped_column(Text, nullable=False)


class RegexRuleEntity(Base):
    __tablename__ = "regex_rules"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(
        String(60), nullable=False, unique=True, index=True
    )
    pattern: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )


class SettingEntity(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class GatewayApiKeyEntity(Base):
    __tablename__ = "gateway_api_keys"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    remark: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    api_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    enabled: Mapped[int] = enabled_column()
    allowed_models_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    max_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    spent_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    expires_at: Mapped[datetime | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = timestamp_column()
    updated_at: Mapped[datetime] = auto_timestamp_column()


class RequestLogEntity(Base):
    __tablename__ = "request_logs"
    __table_args__ = (
        Index(
            "ix_request_logs_latency_created_id",
            "latency_ms",
            "created_at",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    protocol: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    user_agent: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    requested_group_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pricing_group_id: Mapped[str | None] = mapped_column(String(80))
    pricing_group_name: Mapped[str | None] = mapped_column(String(120))
    pricing_model_key: Mapped[str | None] = mapped_column(String(200))
    resolved_group_name: Mapped[str | None] = mapped_column(
        String(120), nullable=True, index=True
    )
    upstream_model_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    channel_id: Mapped[str | None] = mapped_column(
        String(160), nullable=True, index=True
    )
    protocol_config_id: Mapped[str | None] = mapped_column(
        String(160), nullable=True, index=True
    )
    channel_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    gateway_key_id: Mapped[str | None] = mapped_column(
        String(80), nullable=True, index=True
    )
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    success: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lifecycle_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="succeeded", index=True
    )
    is_stream: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_token_latency_ms: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    image_input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cache_read_input_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    cache_write_input_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    output_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    rate_multiplier: Mapped[float | None] = mapped_column(Float, nullable=True)
    billing_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="tokens"
    )
    billing_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    privacy_summary_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    privacy_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    request_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    reasoning_effort: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    stats_archived: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    attribution_archived: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    created_at: Mapped[datetime] = mapped_column(
        default=_utc_now, nullable=False, index=True
    )

    @validates("request_content")
    def _index_request_content(self, key: str, content: str | None) -> str | None:
        self.reasoning_effort = saved_reasoning_effort(content)
        return content


class ModelPriceEntity(Base):
    __tablename__ = "model_prices"

    model_key: Mapped[str] = mapped_column(String(200), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    input_price_per_million: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    image_input_price_per_million: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    output_price_per_million: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    cache_read_price_per_million: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    cache_write_price_per_million: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    image_price_per_image: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    pricing_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="free"
    )
    manual_override: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class CronjobEntity(Base):
    __tablename__ = "cronjobs"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    enabled: Mapped[int] = enabled_column()
    schedule_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="interval"
    )
    interval_hours: Mapped[int] = mapped_column(Integer, nullable=False)
    run_at_time: Mapped[str | None] = mapped_column(String(5), nullable=True)
    weekdays_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="idle", index=True
    )
    last_started_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_finished_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    next_run_at: Mapped[datetime | None] = mapped_column(nullable=True, index=True)
    lease_owner: Mapped[str] = mapped_column(
        String(80), nullable=False, default="", index=True
    )
    lease_until: Mapped[datetime | None] = mapped_column(nullable=True, index=True)
    created_at: Mapped[datetime] = timestamp_column()
    updated_at: Mapped[datetime] = auto_timestamp_column()
