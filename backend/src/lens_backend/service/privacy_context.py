"""Request-local rule privacy masking and response restoration."""

from __future__ import annotations

import logging
import secrets
from time import monotonic
from typing import Any

from lens_gateway.core.privacy_rules import (
    MAX_PRIVACY_MATCHES,
    PLACEHOLDER_PATTERN,
    REQUEST_BLOCKED_MESSAGE,
    REQUEST_MAPPING_MAX_BYTES,
    PrivacyDetector,
    PrivacyError,
)
from lens_gateway.models.protocols import ProtocolKind

from lens_backend.models.privacy import (
    PrivacyCategory,
    PrivacyConfig,
    PrivacyHit,
    PrivacyHitItem,
    PrivacyStatus,
)
from lens_backend.service.privacy_content import (
    transform_content,
    transform_latest_content,
)

_KIND_TO_CATEGORY: dict[str, PrivacyCategory] = {
    "key": "secrets",
    "jwt": "secrets",
    "secret": "secrets",
    "email": "personal",
    "phone": "personal",
    "id": "personal",
    "card": "personal",
    "custom": "custom",
}
_KIND_TO_TOKEN_CODE = {
    "key": "k",
    "jwt": "j",
    "secret": "s",
    "email": "e",
    "phone": "p",
    "id": "i",
    "card": "c",
    "custom": "x",
}
_TOKEN_CODE_TO_KIND = {code: kind for kind, code in _KIND_TO_TOKEN_CODE.items()}
logger = logging.getLogger(__name__)


def _placeholder_kind(token: str) -> str:
    if token.startswith("[[L") and len(token) > 4:
        return _TOKEN_CODE_TO_KIND.get(token[3], "custom")
    return "custom"


class PrivacyContext:
    def __init__(
        self,
        config: PrivacyConfig,
    ) -> None:
        self.config = config.model_copy(deep=True)
        self.status: PrivacyStatus | None = None if config.enabled else "disabled"
        self.detector = PrivacyDetector(self.config) if self.config.enabled else None
        self.mapping: dict[str, str] = {}
        self.hits: dict[PrivacyCategory, set[str]] = {}
        self.mapping_bytes = 0
        self._placeholder_cache: dict[tuple[PrivacyCategory, str, str], str] = {}
        self._known_values_cache: tuple[tuple[str, PrivacyCategory, str], ...] = ()
        self._known_values_count = -1

    def _known_values(self) -> tuple[tuple[str, PrivacyCategory, str], ...]:
        if self._known_values_count != len(self.mapping):
            self._known_values_cache = tuple(
                (
                    original,
                    _KIND_TO_CATEGORY.get(_placeholder_kind(token), "custom"),
                    _placeholder_kind(token),
                )
                for token, original in self.mapping.items()
            )
            self._known_values_count = len(self.mapping)
        return self._known_values_cache

    def summary(self) -> list[PrivacyHit]:
        return [
            PrivacyHit(
                category=category,
                action=self.config.action,
                count=len(tokens),
                placeholders=sorted(tokens),
                items=[
                    PrivacyHitItem(placeholder=token, original=self.mapping[token])
                    for token in sorted(tokens)
                ],
            )
            for category, tokens in sorted(self.hits.items())
        ]

    def mask_text(
        self, text: str, field_name: str = "", *, mask_only: bool = False
    ) -> str:
        if not self.config.enabled:
            return text
        assert self.detector is not None
        started_at = monotonic()
        try:
            spans = self.detector.spans(
                text,
                field_name=field_name,
                known_values=self._known_values(),
            )
        except PrivacyError:
            raise
        except Exception as exc:
            logger.warning(
                "Privacy detection failed rule=detector failure=%s text_length=%d elapsed_ms=%.2f",
                type(exc).__name__,
                len(text),
                (monotonic() - started_at) * 1000.0,
            )
            raise PrivacyError("Privacy detection failed") from exc
        if not spans:
            return text
        pieces: list[str] = []
        offset = 0
        for span in spans:
            original = text[span.start : span.end]
            cache_key = (span.category, span.kind, original)
            placeholder = self._placeholder_cache.get(cache_key)
            if placeholder is None:
                kind_code = _KIND_TO_TOKEN_CODE.get(span.kind, "x")
                placeholder = f"[[L{kind_code}{secrets.randbelow(10**18):018d}]]"
                while (
                    placeholder in self.mapping
                    and self.mapping[placeholder] != original
                ):
                    placeholder = f"[[L{kind_code}{secrets.randbelow(10**18):018d}]]"
                if not mask_only:
                    self._placeholder_cache[cache_key] = placeholder
            if not mask_only:
                if placeholder not in self.mapping:
                    self.mapping_bytes += len(original.encode())
                    if (
                        len(self.mapping) >= MAX_PRIVACY_MATCHES
                        or self.mapping_bytes > REQUEST_MAPPING_MAX_BYTES
                    ):
                        raise PrivacyError("Privacy mapping limit exceeded")
                    self.mapping[placeholder] = original
                self.hits.setdefault(span.category, set()).add(placeholder)
            pieces.extend((text[offset : span.start], placeholder))
            offset = span.end
        pieces.append(text[offset:])
        if not mask_only and self.config.action == "block":
            raise PrivacyError(REQUEST_BLOCKED_MESSAGE, "blocked")
        return (
            text if not mask_only and self.config.action == "warn" else "".join(pieces)
        )

    def prepare(
        self,
        body: dict[str, Any],
        protocol: ProtocolKind,
    ) -> dict[str, Any]:
        if not self.config.enabled:
            return body
        self.status = "checked"
        return transform_latest_content(body, protocol, self.mask_text)

    def restore_text(self, text: str, field_name: str = "") -> str:
        if not self.mapping or "[[L" not in text:
            return text
        return PLACEHOLDER_PATTERN.sub(
            lambda match: self.mapping.get(match.group(), match.group()), text
        )

    def restore(
        self,
        body: Any,
        protocol: ProtocolKind,
    ) -> Any:
        if not self.config.enabled or not self.mapping:
            return body
        return transform_content(
            body,
            protocol,
            self.restore_text,
            preserve_signed_tokens=tuple(self.mapping),
        )

    def restore_for_log(self, body: Any, protocol: ProtocolKind) -> Any:
        return self.restore(body, protocol)
