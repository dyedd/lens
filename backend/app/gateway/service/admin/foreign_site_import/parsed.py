from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .....models.site_import import SiteImportItem


def as_rows(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def group_rows(
    rows: list[dict[str, Any]],
    key: str,
) -> dict[Any, list[dict[str, Any]]]:
    grouped: dict[Any, list[dict[str, Any]]] = {}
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
