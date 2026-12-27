from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field

import yaml

from lens_backend.models.site_import import ForeignSiteFormat, SiteImportItem

_SUB2API_TYPES = {"sub2api-data", "sub2api-bundle"}

_CLI_PROXY_API_SECTIONS = (
    "openai-compatibility",
    "claude-api-key",
    "gemini-api-key",
    "codex-api-key",
    "xai-api-key",
    "vertex-api-key",
    "interactions-api-key",
)


def as_rows(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def group_rows(
    rows: list[dict[str, object]],
    key: str,
) -> dict[object, list[dict[str, object]]]:
    grouped: dict[object, list[dict[str, object]]] = {}
    for row in rows:
        grouped.setdefault(row.get(key), []).append(row)
    return grouped


@dataclass
class ParsedForeignSites:
    sites: list[SiteImportItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def skip(self, name: str, reason: str) -> None:
        self.skipped.append(f"{name}: {reason}")

    def warn(self, message: str) -> None:
        self.warnings.append(message)


class UnknownForeignFormatError(ValueError):
    """Raised when a dropped file matches none of the supported backup formats."""


def detect_foreign_format(
    raw: bytes,
) -> tuple[ForeignSiteFormat, dict[str, object] | str]:
    """Classify a backup file and return its format id with the decoded content."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UnknownForeignFormatError("Backup file is not UTF-8 text") from exc

    payload = _decode_json_object(text)
    if isinstance(payload, dict):
        payload = _unwrap_response_envelope(payload)
        if _is_lens_backup(payload):
            return "lens", payload
        if _is_metapi_backup(payload):
            return "metapi", payload
        if _is_sub2api_backup(payload):
            return "sub2api", payload
        if _is_all_api_hub_backup(payload):
            return "all_api_hub", payload
        if _is_octopus_backup(payload):
            return "octopus", payload
    if _is_ccload_csv(text):
        return "ccload", text
    payload = _decode_yaml_object(text)
    if isinstance(payload, dict) and any(
        section in payload for section in _CLI_PROXY_API_SECTIONS
    ):
        return "cli_proxy_api", payload
    raise UnknownForeignFormatError("Unrecognized backup file format")


def _decode_json_object(text: str) -> object:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _decode_yaml_object(text: str) -> object:
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return None


def _unwrap_response_envelope(payload: dict[str, object]) -> dict[str, object]:
    data = payload.get("data")
    if isinstance(data, dict) and set(payload) <= {"code", "message", "data"}:
        return data
    return payload


def _is_lens_backup(payload: dict[str, object]) -> bool:
    return isinstance(payload.get("lens_version"), str) and isinstance(
        payload.get("sites"), list
    )


def _is_metapi_backup(payload: dict[str, object]) -> bool:
    accounts = payload.get("accounts")
    return isinstance(accounts, dict) and isinstance(accounts.get("sites"), list)


def _is_sub2api_backup(payload: dict[str, object]) -> bool:
    if payload.get("type") in _SUB2API_TYPES:
        return True
    return "exported_at" in payload and isinstance(payload.get("accounts"), list)


def _is_all_api_hub_backup(payload: dict[str, object]) -> bool:
    if not isinstance(payload.get("version"), str):
        return False
    return "timestamp" in payload and (
        "accounts" in payload or "apiCredentialProfiles" in payload
    )


def _is_octopus_backup(payload: dict[str, object]) -> bool:
    if not isinstance(payload.get("version"), int):
        return False
    return "exported_at" in payload and ("channels" in payload or "groups" in payload)


def _is_ccload_csv(text: str) -> bool:
    first_line = text.splitlines()[:1]
    if not first_line:
        return False
    try:
        headers = next(csv.reader(io.StringIO(first_line[0])))
    except csv.Error, StopIteration:
        return False
    normalized = {header.strip().lower() for header in headers}
    return {"name", "urls", "models"} <= normalized
