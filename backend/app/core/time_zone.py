from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_APP_TIME_ZONE = "Asia/Shanghai"


def utc_now() -> datetime:
    """Return naive UTC for timezone-free database columns."""
    return datetime.now(UTC).replace(tzinfo=None)


def format_utc_timestamp(value: datetime | None) -> str | None:
    """Format an optional datetime as an ISO timestamp in UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC).isoformat()
    return value.astimezone(UTC).isoformat()


def validate_time_zone_name(value: str | None) -> str:
    return load_time_zone(value).key


def load_time_zone(value: str | None) -> ZoneInfo:
    time_zone_name = value.strip() if value else ""
    if not time_zone_name:
        time_zone_name = DEFAULT_APP_TIME_ZONE
    try:
        return ZoneInfo(time_zone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Invalid IANA time zone: {time_zone_name}") from exc
