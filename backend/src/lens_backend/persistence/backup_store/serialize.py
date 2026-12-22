from __future__ import annotations

from datetime import UTC, datetime

from lens_gateway.core.errors import InvalidInputError
from pydantic import TypeAdapter

from lens_backend.models.backups import ConfigBackupRequestLogAttempt
from lens_backend.persistence.cronjob_store import decode_weekdays
from lens_backend.persistence.json_columns import load_json_column

_ATTEMPTS = TypeAdapter(list[ConfigBackupRequestLogAttempt])


def parse_backup_datetime(value: str) -> datetime:
    """Parse a backup timestamp into a naive UTC datetime."""
    trimmed_value = value.strip()
    try:
        parsed = datetime.fromisoformat(trimmed_value)
    except ValueError as exc:
        raise InvalidInputError("Invalid backup file") from exc
    if parsed.tzinfo is None:
        return parsed
    return parsed.astimezone(UTC).replace(tzinfo=None)


def parse_optional_datetime(value: str | None) -> datetime | None:
    """Parse an optional backup timestamp."""
    if value is None or not value.strip():
        return None
    return parse_backup_datetime(value)


def parse_weekdays(raw_value: str | None) -> list[int]:
    """Load canonical/sorted cron job weekdays from stored JSON."""
    return list(decode_weekdays(raw_value))


def parse_attempts(raw_value: str | None) -> list[ConfigBackupRequestLogAttempt]:
    return load_json_column(raw_value or "[]", _ATTEMPTS, "attempts_json")
