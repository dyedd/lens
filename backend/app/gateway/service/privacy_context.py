"""Request-owned privacy mappings and bounded authenticated history references."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from copy import deepcopy
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from app.core.privacy_rules import (
    MAX_PRIVACY_MATCHES,
    PLACEHOLDER_PATTERN,
    REQUEST_BLOCKED_MESSAGE,
    REQUEST_MAPPING_MAX_BYTES,
    PrivacyDetector,
    PrivacyError,
)
from app.gateway.converters.responses_common import is_reasoning_envelope
from app.gateway.converters.signatures import FOREIGN_THINKING_SIGNATURE
from app.gateway.converters.spoke_gemini import DUMMY_THOUGHT_SIGNATURE
from app.models.privacy import PrivacyCategory, PrivacyConfig, PrivacyHit, PrivacyStatus
from app.models.protocols import ProtocolKind
from app.persistence.privacy_history import (
    HISTORY_MAX_BYTES,
    PrivacyHistory,
    PrivacyHistoryKind,
    PrivacyHistoryLimitError,
    PrivacyHistorySnapshot,
    PrivacyHistoryUnavailableError,
)

from .privacy_content import (
    SIGNATURE_FIELDS,
    signed_nodes,
    transform_business,
    transform_content,
)

PLACEHOLDER_CANDIDATE = re.compile(r"\[\[LENS:[a-z]+:[0-9a-f]{8,16}\]\]")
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
_SIGNED_NODE_IGNORED_FIELDS = frozenset({"cache_control", "status", "index"})
MAX_SIGNED_NODE_VARIANTS = 4


def _placeholder_kind(token: str) -> str:
    return token.split(":", 2)[1]


def _is_synthetic_signature(signature: str) -> bool:
    return signature in {
        FOREIGN_THINKING_SIGNATURE,
        DUMMY_THOUGHT_SIGNATURE,
    } or is_reasoning_envelope(signature)


def _normalize_signed_node(node: dict[str, Any], *, drop_id: bool) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for key, value in node.items():
        if key in _SIGNED_NODE_IGNORED_FIELDS:
            continue
        if drop_id and key == "id":
            continue
        if key in {"text", "thinking"} and value == "":
            continue
        if key in {"summary", "content"} and (value is None or value == []):
            continue
        if key == "thought" and value is False:
            continue
        normalized[key] = value
    return normalized


def _signed_node_matches(node: dict[str, Any], candidate: dict[str, Any]) -> bool:
    drop_id = not node.get("id") or not candidate.get("id")
    return _normalize_signed_node(node, drop_id=drop_id) == _normalize_signed_node(
        candidate, drop_id=drop_id
    )


class PrivacyContext:
    def __init__(
        self,
        config: PrivacyConfig,
        secret_key: str,
        *,
        gateway_key_id: str = "preview",
        history: PrivacyHistory | None = None,
        session_id: str | None = None,
    ) -> None:
        self.config = config.model_copy(deep=True)
        self.status: PrivacyStatus | None = None if config.enabled else "disabled"
        self.detector = PrivacyDetector(self.config)
        self.secret_key = secret_key.encode()
        self.gateway_key_id = gateway_key_id
        self.history = history
        self.session_id = session_id
        scope_source = session_id or secrets.token_hex(16)
        self.scope = hmac.new(
            self.secret_key,
            f"lens/privacy/scope/v1\0{gateway_key_id}\0{scope_source}".encode(),
            hashlib.sha256,
        ).hexdigest()
        self.mapping: dict[str, str] = {}
        self.sealed: dict[str, list[dict[str, Any]]] = {}
        self.hits: dict[PrivacyCategory, set[str]] = {}
        self.pending_references: dict[tuple[PrivacyHistoryKind, str], str | None] = {}
        self.mapping_bytes = 0
        self.sealed_bytes = 0
        self.history_loaded = False
        self.persisted_mapping_count = 0
        self.persisted_placeholders: set[str] = set()
        self._placeholder_cache: dict[tuple[PrivacyCategory, str, str], str] = {}
        self._known_values_cache: tuple[tuple[str, PrivacyCategory, str], ...] = ()
        self._known_values_count = -1
        self._verified_signed: dict[tuple[ProtocolKind, str], int] = {}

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

    def _load(self, snapshot: PrivacyHistorySnapshot) -> None:
        if snapshot.mapping is None:
            return
        self.mapping.update(snapshot.mapping)
        for (kind, reference), node_json in snapshot.references.items():
            if kind != "signature" or node_json is None:
                continue
            try:
                variants = json.loads(node_json)
            except ValueError as exc:
                raise PrivacyError(
                    "Privacy history is unavailable; resend complete unsigned history",
                    "history_error",
                ) from exc
            if (
                not isinstance(variants, list)
                or not 1 <= len(variants) <= MAX_SIGNED_NODE_VARIANTS
                or any(not isinstance(node, dict) for node in variants)
            ):
                raise PrivacyError(
                    "Privacy history is unavailable; resend complete unsigned history",
                    "history_error",
                )
            self.sealed[reference] = variants
            self.sealed_bytes += len(node_json)
        self.mapping_bytes = sum(len(value.encode()) for value in self.mapping.values())
        if (
            self.mapping_bytes > REQUEST_MAPPING_MAX_BYTES
            or len(self.mapping) > MAX_PRIVACY_MATCHES
            or len(self.sealed) > MAX_PRIVACY_MATCHES
            or self.sealed_bytes > HISTORY_MAX_BYTES
        ):
            raise PrivacyError("Privacy mapping limit exceeded", "history_error")

    async def load_references(self, body: dict[str, Any]) -> None:
        if not self.config.enabled:
            return
        if self.session_id and len(self.session_id) > 256:
            raise PrivacyError("Privacy session reference is too long", "history_error")
        references: list[tuple[PrivacyHistoryKind, str]] = []
        previous = body.get("previous_response_id")
        if isinstance(previous, str) and previous:
            references.append(("response", previous))
        for node in signed_nodes(body):
            references.extend(
                ("signature", node[name])
                for name in SIGNATURE_FIELDS
                if isinstance(node.get(name), str)
                and node[name]
                and not _is_synthetic_signature(node[name])
            )
        references = list(dict.fromkeys(references))
        if len(references) > MAX_PRIVACY_MATCHES:
            raise PrivacyError("Privacy signed history limit exceeded", "history_error")
        if self.history is None:
            if references:
                raise PrivacyError(
                    "Privacy history is unavailable; resend complete unsigned history",
                    "history_error",
                )
            return
        try:
            snapshot = await self.history.load(
                self.gateway_key_id,
                self.scope if self.session_id else None,
                references,
            )
        except (PrivacyHistoryUnavailableError, SQLAlchemyError) as exc:
            raise PrivacyError(
                "Privacy history is unavailable; resend complete unsigned history",
                "history_error",
            ) from exc
        if len(snapshot.references) != len(references):
            raise PrivacyError(
                "Privacy history is unavailable; resend complete unsigned history",
                "history_error",
            )
        reference_scopes = set(snapshot.reference_scopes.values())
        if self.session_id:
            if any(scope != self.scope for scope in reference_scopes):
                raise PrivacyError(
                    "Privacy history belongs to another session", "history_error"
                )
        elif len(reference_scopes) > 1:
            raise PrivacyError(
                "Privacy history belongs to another session", "history_error"
            )
        elif reference_scopes:
            self.scope = next(iter(reference_scopes))
        if references and snapshot.mapping is None:
            raise PrivacyError(
                "Privacy history is unavailable; resend complete unsigned history",
                "history_error",
            )
        self.history_loaded = snapshot.mapping is not None or bool(references)
        self._load(snapshot)
        self.persisted_mapping_count = len(self.mapping)
        self.persisted_placeholders = set(self.mapping)

    def summary(self) -> list[PrivacyHit]:
        return [
            PrivacyHit(
                category=category,
                action=self.config.action,
                count=len(tokens),
                placeholders=sorted(tokens),
            )
            for category, tokens in sorted(self.hits.items())
        ]

    def mask_text(
        self, text: str, field_name: str = "", *, log_only: bool = False
    ) -> str:
        if not self.config.enabled:
            return text
        try:
            spans = self.detector.spans(
                text,
                field_name=field_name,
                known_values=self._known_values(),
            )
        except PrivacyError:
            raise
        except Exception as exc:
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
                digest = hmac.new(
                    self.secret_key,
                    json.dumps(
                        [
                            "lens/privacy/v1",
                            self.gateway_key_id,
                            self.scope,
                            span.category,
                            span.kind,
                            original,
                        ],
                        ensure_ascii=True,
                    ).encode(),
                    hashlib.sha256,
                ).hexdigest()
                digest_length = 10
                placeholder = f"[[LENS:{span.kind}:{digest[:digest_length]}]]"
                while (
                    placeholder in self.mapping
                    and self.mapping[placeholder] != original
                    and digest_length < 16
                ):
                    digest_length += 2
                    placeholder = f"[[LENS:{span.kind}:{digest[:digest_length]}]]"
                if not log_only:
                    self._placeholder_cache[cache_key] = placeholder
            if not log_only:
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
        if not log_only and self.config.action == "block":
            raise PrivacyError(REQUEST_BLOCKED_MESSAGE, "blocked")
        return (
            text if not log_only and self.config.action == "warn" else "".join(pieces)
        )

    def prepare(
        self,
        body: dict[str, Any],
        protocol: ProtocolKind,
        *,
        verify_signed: bool = True,
    ) -> dict[str, Any]:
        if not self.config.enabled:
            return body

        def replay(node: dict[str, Any]) -> dict[str, Any]:
            if not verify_signed:
                return transform_content(node, protocol, self.mask_text)
            for name in SIGNATURE_FIELDS:
                signature = node.get(name)
                if (
                    not isinstance(signature, str)
                    or not signature
                    or _is_synthetic_signature(signature)
                ):
                    continue
                cache_key = (protocol, signature)
                verified_mapping_count = self._verified_signed.get(cache_key)
                if verified_mapping_count == len(self.mapping):
                    for stored in self.sealed.get(signature, []):
                        if _signed_node_matches(node, stored):
                            replayed = deepcopy(stored)
                            if (
                                "cache_control" in node
                                and "cache_control" not in replayed
                            ):
                                replayed["cache_control"] = deepcopy(
                                    node["cache_control"]
                                )
                            return replayed
                restored: dict[str, Any] | None = None
                for stored in self.sealed.get(signature, []):
                    if _signed_node_matches(node, stored):
                        restored = (
                            transform_content(stored, protocol, self.restore_text)
                            if self.mapping
                            else stored
                        )
                        break
                    if self.mapping:
                        candidate_restored = transform_content(
                            stored, protocol, self.restore_text
                        )
                        if _signed_node_matches(node, candidate_restored):
                            restored = candidate_restored
                            break
                else:
                    raise PrivacyError(
                        "Privacy signed content does not match its history",
                        "history_error",
                    )
                checked = transform_content(restored, protocol, self.mask_text)
                if checked != stored:
                    raise PrivacyError(
                        "Privacy rules require changes to signed content; resend unsigned history",
                        "history_error",
                    )
                self._verified_signed[cache_key] = len(self.mapping)
                replayed = deepcopy(stored)
                if "cache_control" in node and "cache_control" not in replayed:
                    replayed["cache_control"] = deepcopy(node["cache_control"])
                return replayed
            return transform_content(node, protocol, self.mask_text)

        prepared = transform_content(body, protocol, self.mask_text, replay)
        self.status = "checked"
        return prepared

    def validate_restoration(self, text: str) -> None:
        for match in PLACEHOLDER_CANDIDATE.finditer(text):
            candidate = match.group()
            if PLACEHOLDER_PATTERN.fullmatch(candidate):
                continue
            if any(
                placeholder.startswith(candidate.rstrip("]"))
                for placeholder in self.mapping
            ):
                raise PrivacyError(
                    "Incomplete privacy placeholder in upstream response",
                    "restoration_error",
                )

    def restore_text(self, text: str, field_name: str = "") -> str:
        if not self.mapping or "[[LENS:" not in text:
            return text
        self.validate_restoration(text)
        return PLACEHOLDER_PATTERN.sub(
            lambda match: self.mapping.get(match.group(), match.group()), text
        )

    def restore(self, body: Any, protocol: ProtocolKind) -> Any:
        if not self.config.enabled:
            return body

        def remember(node: dict[str, Any]) -> dict[str, Any]:
            restored = transform_content(node, protocol, self.restore_text)
            for name in SIGNATURE_FIELDS:
                signature = node.get(name)
                if (
                    isinstance(signature, str)
                    and signature
                    and not _is_synthetic_signature(signature)
                ):
                    variants = self.sealed.setdefault(signature, [])
                    previous_size = (
                        len(json.dumps(variants, ensure_ascii=True)) if variants else 0
                    )
                    if node not in variants:
                        if len(variants) >= MAX_SIGNED_NODE_VARIANTS:
                            raise PrivacyError(
                                "Privacy signed history limit exceeded", "history_error"
                            )
                        variants.append(deepcopy(node))
                    node_json = json.dumps(variants, ensure_ascii=True)
                    self.sealed_bytes += len(node_json) - previous_size
                    if (
                        len(self.sealed) > MAX_PRIVACY_MATCHES
                        or self.sealed_bytes > HISTORY_MAX_BYTES
                    ):
                        raise PrivacyError(
                            "Privacy signed history limit exceeded", "history_error"
                        )
                    self.pending_references[("signature", signature)] = node_json
            return restored

        try:
            restored = transform_content(body, protocol, self.restore_text, remember)
        except PrivacyError as exc:
            if exc.status != "history_error":
                exc.status = "restoration_error"
                self.status = "restoration_error"
            raise
        response_id = body.get("id") if isinstance(body, dict) else None
        if (
            protocol == ProtocolKind.OPENAI_RESPONSES
            and isinstance(body, dict)
            and isinstance(body.get("output"), list)
            and isinstance(response_id, str)
            and response_id
        ):
            self.pending_references[("response", response_id)] = None
        return restored

    async def persist_history(self, *, only_changes: bool = False) -> None:
        if (
            not self.config.enabled
            or self.history is None
            or (
                not self.session_id
                and not self.pending_references
                and not self.history_loaded
            )
            or (
                only_changes
                and self.history_loaded
                and len(self.mapping) == self.persisted_mapping_count
                and not self.pending_references
            )
        ):
            return
        try:
            await self.history.save(
                self.gateway_key_id,
                self.scope,
                self.mapping,
                self.pending_references,
                known_placeholders=self.persisted_placeholders,
            )
        except (PrivacyHistoryUnavailableError, SQLAlchemyError) as exc:
            raise PrivacyError(
                "Privacy history is unavailable; resend complete unsigned history",
                "history_error",
            ) from exc
        except PrivacyHistoryLimitError as exc:
            raise PrivacyError(
                "Privacy history limit exceeded", "history_error"
            ) from exc
        self.pending_references.clear()
        self.history_loaded = True
        self.persisted_mapping_count = len(self.mapping)
        self.persisted_placeholders = set(self.mapping)

    def clean_log(
        self, text: str | None, *, collect_values: bool = False
    ) -> str | None:
        if text is None or not self.config.enabled:
            return text
        replacements = {
            original: placeholder
            for placeholder, original in sorted(
                self.mapping.items(), key=lambda pair: -len(pair[1])
            )
        }
        pattern = (
            re.compile(
                PLACEHOLDER_PATTERN.pattern
                + "|"
                + "|".join(re.escape(original) for original in replacements)
            )
            if replacements
            else None
        )

        def clean(value: str, field_name: str) -> str:
            if pattern is not None:
                value = pattern.sub(
                    lambda match: replacements.get(match.group(), match.group()), value
                )
            return self.mask_text(value, field_name, log_only=not collect_values)

        try:
            try:
                parsed = json.loads(text)
            except ValueError:
                return clean(text, "")
            return json.dumps(transform_business(parsed, clean), ensure_ascii=True)
        except (PrivacyError, RecursionError):
            return "[privacy content unavailable]"
