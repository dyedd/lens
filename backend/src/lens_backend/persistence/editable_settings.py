from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from math import isfinite
from urllib.parse import urlsplit

from lens_gateway.core.errors import InvalidInputError
from lens_gateway.models.privacy import PrivacyConfig
from lens_gateway.models.upstream_rules import (
    serialize_upstream_headers_config_json,
    serialize_upstream_param_override_config_json,
)

from lens_backend.core.time_zone import validate_time_zone_name
from lens_backend.models.settings import (
    SettingItem,
    serialize_cooldown_detection_rules_json,
)
from lens_backend.persistence.settings_keys import (
    SETTING_AUTH_ACCESS_TOKEN_MINUTES,
    SETTING_CIRCUIT_BREAKER_AUTH_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_BACKOFF_MULTIPLIER,
    SETTING_CIRCUIT_BREAKER_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_ESCALATE_THRESHOLD,
    SETTING_CIRCUIT_BREAKER_ESCALATE_WINDOW,
    SETTING_CIRCUIT_BREAKER_FAILURE_WINDOW,
    SETTING_CIRCUIT_BREAKER_MAX_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_NETWORK_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_NETWORK_THRESHOLD,
    SETTING_CIRCUIT_BREAKER_NOT_FOUND_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_RATE_LIMIT_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_THRESHOLD,
    SETTING_CIRCUIT_BREAKER_TIMEOUT_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_TIMEOUT_THRESHOLD,
    SETTING_COOLDOWN_DETECTION_RULES,
    SETTING_CORS_ALLOW_ORIGINS,
    SETTING_FAILOVER_AFFINITY_SECONDS,
    SETTING_FAILOVER_COOLED_WAIT_SECONDS,
    SETTING_FIRST_TOKEN_TIMEOUT_SECONDS,
    SETTING_HEALTH_MIN_SAMPLES,
    SETTING_HEALTH_PENALTY_WEIGHT,
    SETTING_HEALTH_SCORING_ENABLED,
    SETTING_HEALTH_WINDOW_SECONDS,
    SETTING_MAX_REQUEST_BODY_BYTES,
    SETTING_PRIVACY_CONFIG,
    SETTING_PROXY_URL,
    SETTING_RELAY_LOG_BODY_ENABLED,
    SETTING_RELAY_LOG_KEEP_ENABLED,
    SETTING_RELAY_LOG_KEEP_PERIOD,
    SETTING_SITE_LOGO_URL,
    SETTING_SITE_NAME,
    SETTING_STREAM_IDLE_TIMEOUT_SECONDS,
    SETTING_TIME_ZONE,
    SETTING_UPSTREAM_HEADERS_CONFIG,
    SETTING_UPSTREAM_PARAM_OVERRIDE_CONFIG,
)

EDITABLE_SETTING_DEFAULTS: dict[str, str] = {
    SETTING_AUTH_ACCESS_TOKEN_MINUTES: "720",
    SETTING_PROXY_URL: "",
    SETTING_PRIVACY_CONFIG: PrivacyConfig().model_dump_json(),
    SETTING_CORS_ALLOW_ORIGINS: "*",
    SETTING_RELAY_LOG_BODY_ENABLED: "false",
    SETTING_RELAY_LOG_KEEP_ENABLED: "true",
    SETTING_RELAY_LOG_KEEP_PERIOD: "7",
    SETTING_CIRCUIT_BREAKER_THRESHOLD: "3",
    SETTING_CIRCUIT_BREAKER_FAILURE_WINDOW: "300",
    SETTING_CIRCUIT_BREAKER_TIMEOUT_THRESHOLD: "2",
    SETTING_CIRCUIT_BREAKER_NETWORK_THRESHOLD: "2",
    SETTING_CIRCUIT_BREAKER_COOLDOWN: "60",
    SETTING_CIRCUIT_BREAKER_AUTH_COOLDOWN: "300",
    SETTING_CIRCUIT_BREAKER_NOT_FOUND_COOLDOWN: "300",
    SETTING_CIRCUIT_BREAKER_RATE_LIMIT_COOLDOWN: "60",
    SETTING_CIRCUIT_BREAKER_TIMEOUT_COOLDOWN: "60",
    SETTING_CIRCUIT_BREAKER_NETWORK_COOLDOWN: "60",
    SETTING_CIRCUIT_BREAKER_BACKOFF_MULTIPLIER: "2",
    SETTING_CIRCUIT_BREAKER_MAX_COOLDOWN: "600",
    SETTING_FAILOVER_COOLED_WAIT_SECONDS: "0",
    SETTING_CIRCUIT_BREAKER_ESCALATE_THRESHOLD: "2",
    SETTING_CIRCUIT_BREAKER_ESCALATE_WINDOW: "60",
    SETTING_FAILOVER_AFFINITY_SECONDS: "30",
    SETTING_HEALTH_SCORING_ENABLED: "true",
    SETTING_HEALTH_WINDOW_SECONDS: "300",
    SETTING_HEALTH_PENALTY_WEIGHT: "0.5",
    SETTING_HEALTH_MIN_SAMPLES: "10",
    SETTING_FIRST_TOKEN_TIMEOUT_SECONDS: "180",
    SETTING_STREAM_IDLE_TIMEOUT_SECONDS: "180",
    SETTING_MAX_REQUEST_BODY_BYTES: "32000000",
    SETTING_UPSTREAM_HEADERS_CONFIG: "",
    SETTING_UPSTREAM_PARAM_OVERRIDE_CONFIG: "",
    SETTING_COOLDOWN_DETECTION_RULES: '{"rules":[]}',
    SETTING_SITE_NAME: "Lens",
    SETTING_SITE_LOGO_URL: "",
    SETTING_TIME_ZONE: "Asia/Shanghai",
}
EDITABLE_SETTING_KEYS = tuple(EDITABLE_SETTING_DEFAULTS)

AUTH_ACCESS_TOKEN_MINUTES_MAX = 525_600
RELAY_LOG_KEEP_PERIOD_MAX = 36_500
CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX = 604_800
GATEWAY_TIMEOUT_SECONDS_MAX = 86_400.0

_BOOLEAN_SETTING_KEYS = {
    SETTING_RELAY_LOG_BODY_ENABLED,
    SETTING_RELAY_LOG_KEEP_ENABLED,
    SETTING_HEALTH_SCORING_ENABLED,
}
_POSITIVE_INTEGER_SETTING_KEYS = {
    SETTING_AUTH_ACCESS_TOKEN_MINUTES,
    SETTING_RELAY_LOG_KEEP_PERIOD,
    SETTING_CIRCUIT_BREAKER_THRESHOLD,
    SETTING_CIRCUIT_BREAKER_FAILURE_WINDOW,
    SETTING_CIRCUIT_BREAKER_TIMEOUT_THRESHOLD,
    SETTING_CIRCUIT_BREAKER_NETWORK_THRESHOLD,
    SETTING_HEALTH_WINDOW_SECONDS,
    SETTING_HEALTH_MIN_SAMPLES,
}
_NONNEGATIVE_INTEGER_SETTING_KEYS = {
    SETTING_CIRCUIT_BREAKER_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_AUTH_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_NOT_FOUND_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_RATE_LIMIT_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_TIMEOUT_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_NETWORK_COOLDOWN,
    SETTING_CIRCUIT_BREAKER_MAX_COOLDOWN,
    SETTING_MAX_REQUEST_BODY_BYTES,
    SETTING_FAILOVER_COOLED_WAIT_SECONDS,
    SETTING_CIRCUIT_BREAKER_ESCALATE_THRESHOLD,
    SETTING_CIRCUIT_BREAKER_ESCALATE_WINDOW,
    SETTING_FAILOVER_AFFINITY_SECONDS,
}
_NONNEGATIVE_FLOAT_SETTING_KEYS = {
    SETTING_HEALTH_PENALTY_WEIGHT,
    SETTING_CIRCUIT_BREAKER_BACKOFF_MULTIPLIER,
    SETTING_FIRST_TOKEN_TIMEOUT_SECONDS,
    SETTING_STREAM_IDLE_TIMEOUT_SECONDS,
}
_INTEGER_SETTING_MAXIMUMS = {
    SETTING_AUTH_ACCESS_TOKEN_MINUTES: AUTH_ACCESS_TOKEN_MINUTES_MAX,
    SETTING_RELAY_LOG_KEEP_PERIOD: RELAY_LOG_KEEP_PERIOD_MAX,
    SETTING_CIRCUIT_BREAKER_FAILURE_WINDOW: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
    SETTING_CIRCUIT_BREAKER_COOLDOWN: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
    SETTING_CIRCUIT_BREAKER_AUTH_COOLDOWN: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
    SETTING_CIRCUIT_BREAKER_NOT_FOUND_COOLDOWN: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
    SETTING_CIRCUIT_BREAKER_RATE_LIMIT_COOLDOWN: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
    SETTING_CIRCUIT_BREAKER_TIMEOUT_COOLDOWN: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
    SETTING_CIRCUIT_BREAKER_NETWORK_COOLDOWN: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
    SETTING_CIRCUIT_BREAKER_MAX_COOLDOWN: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
    SETTING_FAILOVER_COOLED_WAIT_SECONDS: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
    SETTING_CIRCUIT_BREAKER_ESCALATE_THRESHOLD: 100,
    SETTING_CIRCUIT_BREAKER_ESCALATE_WINDOW: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
    SETTING_FAILOVER_AFFINITY_SECONDS: 3600,
    SETTING_HEALTH_WINDOW_SECONDS: CIRCUIT_BREAKER_COOLDOWN_SECONDS_MAX,
}
_FLOAT_SETTING_MAXIMUMS = {
    SETTING_FIRST_TOKEN_TIMEOUT_SECONDS: GATEWAY_TIMEOUT_SECONDS_MAX,
    SETTING_STREAM_IDLE_TIMEOUT_SECONDS: GATEWAY_TIMEOUT_SECONDS_MAX,
    SETTING_HEALTH_PENALTY_WEIGHT: 1.0,
    SETTING_CIRCUIT_BREAKER_BACKOFF_MULTIPLIER: 10.0,
}


def canonicalize_editable_settings(items: Iterable[SettingItem]) -> list[SettingItem]:
    canonical_items: list[SettingItem] = []
    seen: set[str] = set()
    for item in items:
        if item.key in seen:
            raise InvalidInputError(f"Duplicate setting key: {item.key}")
        seen.add(item.key)
        canonical_items.append(
            SettingItem(
                key=item.key, value=canonicalize_editable_setting(item.key, item.value)
            )
        )
    return canonical_items


def effective_editable_setting_items(items: Iterable[SettingItem]) -> list[SettingItem]:
    stored = {
        item.key: item.value for item in items if item.key in EDITABLE_SETTING_DEFAULTS
    }
    effective: list[SettingItem] = []
    for key, default in EDITABLE_SETTING_DEFAULTS.items():
        value = resolve_effective_setting(key, stored.get(key, default), default)
        effective.append(SettingItem(key=key, value=value))
    return effective


def canonicalize_editable_setting(key: str, raw_value: str) -> str:
    if key not in EDITABLE_SETTING_DEFAULTS:
        raise InvalidInputError(f"Unknown setting key: {key}")

    value = raw_value.strip()
    if key in _BOOLEAN_SETTING_KEYS:
        return "true" if _parse_boolean(key, value) else "false"
    if key in _POSITIVE_INTEGER_SETTING_KEYS:
        parsed = _parse_integer(key, value)
        if parsed <= 0:
            raise InvalidInputError(f"Setting must be greater than zero: {key}")
        _validate_maximum(key, parsed, _INTEGER_SETTING_MAXIMUMS)
        return str(parsed)
    if key in _NONNEGATIVE_INTEGER_SETTING_KEYS:
        parsed = _parse_integer(key, value)
        if parsed < 0:
            raise InvalidInputError(f"Setting must not be negative: {key}")
        _validate_maximum(key, parsed, _INTEGER_SETTING_MAXIMUMS)
        return str(parsed)
    if key in _NONNEGATIVE_FLOAT_SETTING_KEYS:
        parsed = _parse_float(key, value)
        if parsed < 0:
            raise InvalidInputError(f"Setting must not be negative: {key}")
        if key == SETTING_CIRCUIT_BREAKER_BACKOFF_MULTIPLIER and parsed < 1:
            raise InvalidInputError(f"Setting must be at least one: {key}")
        _validate_maximum(key, parsed, _FLOAT_SETTING_MAXIMUMS)
        return str(parsed)
    if key == SETTING_PRIVACY_CONFIG:
        try:
            return PrivacyConfig.model_validate_json(value).model_dump_json()
        except ValueError as exc:
            raise InvalidInputError("Invalid privacy config") from exc
    if key == SETTING_PROXY_URL:
        return validate_proxy_url(value)
    if key == SETTING_TIME_ZONE:
        try:
            return validate_time_zone_name(value)
        except ValueError as exc:
            raise InvalidInputError("Invalid IANA time zone") from exc
    if key == SETTING_UPSTREAM_HEADERS_CONFIG:
        try:
            return serialize_upstream_headers_config_json(value)
        except ValueError as exc:
            raise InvalidInputError("Invalid upstream headers config") from exc
    if key == SETTING_UPSTREAM_PARAM_OVERRIDE_CONFIG:
        try:
            return serialize_upstream_param_override_config_json(value)
        except ValueError as exc:
            raise InvalidInputError(
                "Invalid upstream parameter override config"
            ) from exc
    if key == SETTING_COOLDOWN_DETECTION_RULES:
        try:
            return serialize_cooldown_detection_rules_json(value)
        except ValueError as exc:
            raise InvalidInputError("Invalid cooldown detection rules") from exc
    if key == SETTING_SITE_NAME:
        return value or "Lens"
    if key == SETTING_CORS_ALLOW_ORIGINS:
        return value or "*"
    return value


def _parse_boolean(key: str, value: str) -> bool:
    lower_value = value.lower()
    if lower_value in {"1", "true", "yes", "on"}:
        return True
    if lower_value in {"0", "false", "no", "off"}:
        return False
    raise InvalidInputError(f"Invalid boolean setting: {key}")


def _parse_integer(key: str, value: str) -> int:
    try:
        return int(value)
    except ValueError as exc:
        raise InvalidInputError(f"Invalid integer setting: {key}") from exc


def _parse_float(key: str, value: str) -> float:
    try:
        parsed = float(value)
    except ValueError as exc:
        raise InvalidInputError(f"Invalid numeric setting: {key}") from exc
    if not isfinite(parsed):
        raise InvalidInputError(f"Invalid numeric setting: {key}")
    return parsed


def validate_proxy_url(value: str) -> str:
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise InvalidInputError("Invalid HTTP proxy URL") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or port == 0
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise InvalidInputError("Invalid HTTP proxy URL")
    return value


def resolve_effective_setting(key: str, raw_value: str, default: str) -> str:
    try:
        return canonicalize_editable_setting(key, raw_value)
    except ValueError:
        if key == SETTING_PRIVACY_CONFIG:
            raise InvalidInputError("Invalid persisted privacy config")
        logging.getLogger(__name__).warning(
            "Invalid persisted setting %s; using its default", key
        )
        return canonicalize_editable_setting(key, default)


def _validate_maximum(
    key: str,
    value: int | float,
    maximums: Mapping[str, int | float],
) -> None:
    maximum = maximums.get(key)
    if maximum is not None and value > maximum:
        raise InvalidInputError(f"Setting must not exceed {maximum:g}: {key}")
