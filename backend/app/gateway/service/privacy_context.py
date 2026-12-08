"""Request-owned privacy mappings and bounded authenticated history references."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import zlib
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
from app.models.privacy import (
    PrivacyCategory,
    PrivacyConfig,
    PrivacyHit,
    PrivacyHitItem,
    PrivacyStatus,
)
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
    transform_content,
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
_SIGNED_NODE_IGNORED_FIELDS = frozenset({"cache_control", "status", "index"})
MAX_SIGNED_NODE_VARIANTS = 4
_SEALED_COMPRESS_MIN_BYTES = 512
_COMPACT_DIGEST_MODULUS = 10**18
_COMPACT_MIN_DIGITS = 9
_COMPACT_MAX_DIGITS = 18
_COMPACT_DIGIT_STEP = 3


def _placeholder_kind(token: str) -> str:
    if token.startswith("[[L") and len(token) > 4:
        return _TOKEN_CODE_TO_KIND.get(token[3], "custom")
    return "custom"


def _pack_sealed_variants(node_json: str) -> bytes:
    raw = node_json.encode("utf-8")
    if len(raw) >= _SEALED_COMPRESS_MIN_BYTES:
        return b"\x01" + zlib.compress(raw, level=1)
    return b"\x00" + raw


def _unpack_sealed_variants(packed: bytes) -> bytes:
    if not packed:
        raise ValueError("Empty sealed payload")
    if packed[0] == 1:
        return zlib.decompress(packed[1:])
    return packed[1:]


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
        self.detector = PrivacyDetector(self.config) if self.config.enabled else None
        self.secret_key = secret_key.encode() if self.config.enabled else b""
        self.gateway_key_id = gateway_key_id
        self.history = history
        self.session_id = session_id
        if self.config.enabled:
            scope_source = session_id or secrets.token_hex(16)
            self.scope = hmac.new(
                self.secret_key,
                f"lens/privacy/scope/v1\0{gateway_key_id}\0{scope_source}".encode(),
                hashlib.sha256,
            ).hexdigest()
        else:
            self.scope = ""
        self.mapping: dict[str, str] = {}
        self.sealed: dict[str, bytes] = {}
        self._sealed_sizes: dict[str, int] = {}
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
            known_values: list[tuple[str, PrivacyCategory, str]] = []
            for token, original in self.mapping.items():
                kind = _placeholder_kind(token)
                category = _KIND_TO_CATEGORY.get(kind, "custom")
                known_values.append((original, category, kind))
            self._known_values_cache = tuple(known_values)
            self._known_values_count = len(self.mapping)
        return self._known_values_cache

    def _sealed_variants(self, signature: str) -> list[dict[str, Any]]:
        packed = self.sealed.get(signature)
        if packed is None:
            return []
        try:
            variants = json.loads(_unpack_sealed_variants(packed))
        except (ValueError, zlib.error) as exc:
            raise PrivacyError(
                "Privacy history is unavailable; resend complete unsigned history",
                "history_error",
            ) from exc
        if (
            not isinstance(variants, list)
            or not 1 <= len(variants) <= MAX_SIGNED_NODE_VARIANTS
            or any(not isinstance(stored, dict) for stored in variants)
        ):
            raise PrivacyError(
                "Privacy history is unavailable; resend complete unsigned history",
                "history_error",
            )
        return variants

    def _load(self, snapshot: PrivacyHistorySnapshot) -> None:
        if snapshot.mapping is None:
            return
        self.mapping.update(snapshot.mapping)
        for (kind, reference), node_json in snapshot.references.items():
            if kind != "signature" or node_json is None:
                continue
            self.sealed[reference] = _pack_sealed_variants(node_json)
            node_size = len(node_json)
            self._sealed_sizes[reference] = node_size
            self.sealed_bytes += node_size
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
        hits: list[PrivacyHit] = []
        for category, tokens in sorted(self.hits.items()):
            ordered_tokens = sorted(tokens)
            hits.append(
                PrivacyHit(
                    category=category,
                    action=self.config.action,
                    count=len(ordered_tokens),
                    placeholders=ordered_tokens,
                    items=[
                        PrivacyHitItem(
                            placeholder=token,
                            original=self.mapping[token],
                        )
                        for token in ordered_tokens
                        if token in self.mapping
                    ],
                )
            )
        return hits

    def mask_text(
        self, text: str, field_name: str = "", *, mask_only: bool = False
    ) -> str:
        if not self.config.enabled:
            return text
        assert self.detector is not None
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
                ).digest()
                decimal_digits = f"{int.from_bytes(digest[:16], 'big') % _COMPACT_DIGEST_MODULUS:018d}"
                kind_code = _KIND_TO_TOKEN_CODE.get(span.kind, "x")
                digit_length = _COMPACT_MIN_DIGITS
                placeholder = f"[[L{kind_code}{decimal_digits[:digit_length]}]]"
                while (
                    placeholder in self.mapping
                    and self.mapping[placeholder] != original
                    and digit_length < _COMPACT_MAX_DIGITS
                ):
                    digit_length += _COMPACT_DIGIT_STEP
                    placeholder = f"[[L{kind_code}{decimal_digits[:digit_length]}]]"
                if (
                    placeholder in self.mapping
                    and self.mapping[placeholder] != original
                ):
                    raise PrivacyError("Privacy placeholder collision")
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
                stored_variants = self._sealed_variants(signature)
                verified_mapping_count = self._verified_signed.get(cache_key)
                if verified_mapping_count == len(self.mapping):
                    for stored in stored_variants:
                        if _signed_node_matches(node, stored):
                            if (
                                "cache_control" in node
                                and "cache_control" not in stored
                            ):
                                stored["cache_control"] = deepcopy(
                                    node["cache_control"]
                                )
                            return stored
                restored: dict[str, Any] | None = None
                matched_stored: dict[str, Any] | None = None
                for stored in stored_variants:
                    if _signed_node_matches(node, stored):
                        restored = (
                            transform_content(stored, protocol, self.restore_text)
                            if self.mapping
                            else stored
                        )
                        matched_stored = stored
                        break
                    if self.mapping:
                        candidate_restored = transform_content(
                            stored, protocol, self.restore_text
                        )
                        if _signed_node_matches(node, candidate_restored):
                            restored = candidate_restored
                            matched_stored = stored
                            break
                else:
                    raise PrivacyError(
                        "Privacy signed content does not match its history",
                        "history_error",
                    )
                assert matched_stored is not None
                checked = transform_content(restored, protocol, self.mask_text)
                if checked != matched_stored:
                    raise PrivacyError(
                        "Privacy rules require changes to signed content; resend unsigned history",
                        "history_error",
                    )
                self._verified_signed[cache_key] = len(self.mapping)
                if "cache_control" in node and "cache_control" not in matched_stored:
                    matched_stored["cache_control"] = deepcopy(node["cache_control"])
                return matched_stored
            return transform_content(node, protocol, self.mask_text)

        prepared = transform_content(body, protocol, self.mask_text, replay)
        self.status = "checked"
        return prepared

    def restore_text(self, text: str, field_name: str = "") -> str:
        if not self.mapping or "[[L" not in text:
            return text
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
                    previous_size = self._sealed_sizes.get(signature, 0)
                    variants = self._sealed_variants(signature)
                    if node not in variants:
                        if len(variants) >= MAX_SIGNED_NODE_VARIANTS:
                            raise PrivacyError(
                                "Privacy signed history limit exceeded", "history_error"
                            )
                        variants.append(node)
                    node_json = json.dumps(variants, ensure_ascii=True)
                    self.sealed[signature] = _pack_sealed_variants(node_json)
                    node_size = len(node_json)
                    self._sealed_sizes[signature] = node_size
                    self.sealed_bytes += node_size - previous_size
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

    def restore_for_log(self, body: Any, protocol: ProtocolKind) -> Any:
        if not self.config.enabled or not self.mapping:
            return body
        return transform_content(body, protocol, self.restore_text)
