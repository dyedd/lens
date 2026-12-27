from __future__ import annotations

import codecs
import json
from collections.abc import Iterator
from io import Reader
from typing import BinaryIO

import ijson
from ijson.common import ObjectBuilder
from lens_gateway.core.errors import InvalidInputError

from lens_backend.models.backups import ConfigBackupDump, ConfigBackupRequestLog


def parse_dump(payload: bytes) -> ConfigBackupDump:
    try:
        return ConfigBackupDump.model_validate(json.loads(payload))
    except ValueError as exc:
        raise InvalidInputError("Invalid backup file") from exc


def _backup_reader(file: BinaryIO) -> Reader[bytes]:
    file.seek(0)
    encoding = json.detect_encoding(file.read(4))
    file.seek(0)
    if encoding == "utf-8":
        return file
    chunks = iter(lambda: file.read(65_536), b"")
    return ijson.from_iter(
        text.encode("utf-8") for text in codecs.iterdecode(chunks, encoding)
    )


def parse_backup_header(file: BinaryIO) -> ConfigBackupDump:
    """Validate backup settings while skipping stored request log values."""
    try:
        events = ijson.parse(_backup_reader(file))
        if next(events, None) != ("", "start_map", None):
            raise InvalidInputError("Invalid backup file")
        builder = ObjectBuilder()
        builder.event("start_map", None)
        seen_logs = False
        for prefix, event, value in events:
            if prefix == "" and event == "map_key" and value == "request_logs":
                if seen_logs or next(events, None) != (
                    "request_logs",
                    "start_array",
                    None,
                ):
                    raise InvalidInputError("Invalid backup file")
                seen_logs = True
                for log_prefix, log_event, _ in events:
                    if log_prefix == "request_logs" and log_event == "end_array":
                        break
            else:
                builder.event(event, value)
        return ConfigBackupDump.model_validate(builder.value)
    except (ijson.JSONError, RecursionError, ValueError, UnicodeError) as exc:
        raise InvalidInputError("Invalid backup file") from exc


def iter_backup_logs(file: BinaryIO) -> Iterator[ConfigBackupRequestLog]:
    """Validate and yield request logs without retaining earlier records."""
    try:
        for value in ijson.items(_backup_reader(file), "request_logs.item"):
            yield ConfigBackupRequestLog.model_validate(value)
    except (ijson.JSONError, RecursionError, ValueError, UnicodeError) as exc:
        raise InvalidInputError("Invalid backup file") from exc
