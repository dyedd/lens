"""Bounded local detectors for credentials and personal identifiers."""

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from itertools import chain
from time import monotonic

import regex

from app.core.privacy_builtin_scanners import scan_builtin_rule
from app.models.privacy import (
    REGEX_TIMEOUT_SECONDS,
    PrivacyBuiltinRule,
    PrivacyCategory,
    PrivacyConfig,
    PrivacyStatus,
)

logger = logging.getLogger(__name__)

MAX_PRIVACY_TEXT_LENGTH = 2_000_000
MAX_PRIVACY_MATCHES = 4096
REQUEST_MAPPING_MAX_BYTES = 2_000_000
DETECTION_BUDGET_SECONDS = 0.5
REQUEST_BLOCKED_MESSAGE = "Request blocked by privacy rules"
PLACEHOLDER_PATTERN = re.compile(r"\[\[L[ceijkpsx]\d{9,18}\]\]")
SECRET_FIELD_PATTERN = regex.compile(
    r"(?i)^(?:[a-z0-9_.-]*[_.-]|(?-i:[a-z0-9]+(?=[A-Z])))?(?:api[_-]?key|access[_-]?(?:key|token)|"
    r"client[_-]?secret|secret[_-]?key|private[_-]?key|password|passwd|pwd|"
    r"secret|token|auth(?:orization)?|密码|口令|密钥|令牌)$"
)
_SECRET_BUILTIN_RULES: tuple[PrivacyBuiltinRule, ...] = (
    "private_keys",
    "api_keys",
    "jwt",
    "connection_urls",
    "kv_secrets",
)
_PERSONAL_BUILTIN_RULES: tuple[PrivacyBuiltinRule, ...] = (
    "email",
    "phone",
    "identity",
    "card",
)
_DIGITS = "0123456789"
_DIGIT_PREFILTER_MAX_LENGTH = 4096


@lru_cache(maxsize=256)
def _compile_custom_pattern(pattern: str) -> regex.Pattern[str]:
    return regex.compile(pattern, regex.VERSION1)


def _log_detection_failure(
    rule_source: str,
    failure_kind: str,
    text_length: int,
    started_at: float,
) -> None:
    logger.warning(
        "Privacy detection failed rule=%s failure=%s text_length=%d elapsed_ms=%.2f",
        rule_source,
        failure_kind,
        text_length,
        (monotonic() - started_at) * 1000.0,
    )


class PrivacyError(ValueError):
    def __init__(self, message: str, status: PrivacyStatus = "detection_error") -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True, slots=True)
class PrivacySpan:
    start: int
    end: int
    category: PrivacyCategory
    kind: str


class PrivacyDetector:
    def __init__(self, config: PrivacyConfig) -> None:
        self.config = config
        disabled = set(config.disabled_rules)
        self.kv_secrets_enabled = (
            "secrets" in config.categories and "kv_secrets" not in disabled
        )
        self.builtin_rules: list[PrivacyBuiltinRule] = []
        if "secrets" in config.categories:
            self.builtin_rules.extend(
                rule_id for rule_id in _SECRET_BUILTIN_RULES if rule_id not in disabled
            )
        if "personal" in config.categories:
            self.builtin_rules.extend(
                rule_id
                for rule_id in _PERSONAL_BUILTIN_RULES
                if rule_id not in disabled
            )
        self.custom_patterns: list[regex.Pattern[str]] = [
            _compile_custom_pattern(rule.pattern) for rule in config.regex_rules
        ]

    def spans(
        self,
        text: str,
        *,
        field_name: str = "",
        known_values: Iterable[tuple[str, PrivacyCategory, str]] = (),
    ) -> list[PrivacySpan]:
        text_length = len(text)
        if text_length > MAX_PRIVACY_TEXT_LENGTH:
            raise PrivacyError("Privacy text limit exceeded")
        started_at = monotonic()
        spans: list[PrivacySpan] = []
        protected = (
            [match.span() for match in PLACEHOLDER_PATTERN.finditer(text)]
            if "[[L" in text
            else []
        )
        if len(protected) > MAX_PRIVACY_MATCHES:
            raise PrivacyError("Privacy match limit exceeded")
        for exception in self.config.exceptions:
            offset = 0
            while (position := text.find(exception, offset)) >= 0:
                protected.append((position, position + len(exception)))
                offset = position + len(exception)
                if len(protected) > MAX_PRIVACY_MATCHES:
                    raise PrivacyError("Privacy match limit exceeded")
        if (
            self.kv_secrets_enabled
            and text
            and SECRET_FIELD_PATTERN.fullmatch(field_name)
        ):
            spans.append(PrivacySpan(0, text_length, "secrets", "secret"))

        def emit(start: int, end: int, category: PrivacyCategory, kind: str) -> None:
            spans.append(PrivacySpan(start, end, category, kind))
            if len(spans) > MAX_PRIVACY_MATCHES:
                raise PrivacyError("Privacy match limit exceeded")

        def check_budget(rule_source: str) -> None:
            if monotonic() - started_at >= DETECTION_BUDGET_SECONDS:
                _log_detection_failure(
                    rule_source, "budget_exceeded", text_length, started_at
                )
                raise PrivacyError("Privacy detection time limit exceeded")

        digit_count: int | None = None
        lower_text: str | None = None
        active_rule_source = "builtin:unknown"
        try:
            for rule_id in self.builtin_rules:
                active_rule_source = f"builtin:{rule_id}"
                if rule_id in {"phone", "card", "identity"}:
                    if digit_count is None:
                        if not any(digit in text for digit in _DIGITS):
                            digit_count = 0
                        elif text_length <= _DIGIT_PREFILTER_MAX_LENGTH:
                            digit_count = sum(map(text.count, _DIGITS))
                        else:
                            digit_count = 17
                    min_digits = (
                        10 if rule_id == "phone" else 13 if rule_id == "card" else 17
                    )
                    if digit_count < min_digits:
                        continue
                lower_text = scan_builtin_rule(
                    rule_id,
                    text,
                    lower_text,
                    emit=emit,
                    check_budget=check_budget,
                    started_at=started_at,
                    budget_seconds=DETECTION_BUDGET_SECONDS,
                )
                check_budget(active_rule_source)
            for custom_index, pattern in enumerate(self.custom_patterns):
                active_rule_source = f"custom:{custom_index}"
                for match in pattern.finditer(text, timeout=REGEX_TIMEOUT_SECONDS):
                    start, end = match.span()
                    if start == end:
                        raise PrivacyError("Privacy pattern matched empty text")
                    emit(start, end, "custom", "custom")
                check_budget(active_rule_source)
            active_rule_source = "custom:words"
            for term_index, (word, category, kind) in enumerate(
                chain(
                    ((word, "custom", "custom") for word in self.config.words),
                    known_values,
                )
            ):
                offset = 0
                while (position := text.find(word, offset)) >= 0:
                    emit(position, position + len(word), category, kind)
                    offset = position + len(word)
                    check_budget(active_rule_source)
                if term_index % 32 == 31:
                    check_budget(active_rule_source)
            check_budget(active_rule_source)
        except (TimeoutError, regex.error) as exc:
            failure_kind = "timeout" if isinstance(exc, TimeoutError) else "regex_error"
            _log_detection_failure(
                active_rule_source, failure_kind, text_length, started_at
            )
            raise PrivacyError("Privacy detection failed") from exc
        accepted: list[PrivacySpan] = []
        for span in sorted(
            spans, key=lambda span: (span.start, -(span.end - span.start))
        ):
            if any(start <= span.start and span.end <= end for start, end in protected):
                continue
            if accepted and span.start < accepted[-1].end:
                continue
            accepted.append(span)
        return accepted
