"""Bounded local detectors for credentials and personal identifiers."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from itertools import chain
from time import monotonic

import regex

from app.models.privacy import (
    REGEX_TIMEOUT_SECONDS,
    PrivacyBuiltinRule,
    PrivacyCategory,
    PrivacyConfig,
    PrivacyStatus,
)

MAX_PRIVACY_TEXT_LENGTH = 2_000_000
MAX_PRIVACY_MATCHES = 4096
REQUEST_MAPPING_MAX_BYTES = 2_000_000
DETECTION_BUDGET_SECONDS = 0.5
REQUEST_BLOCKED_MESSAGE = "Request blocked by privacy rules"
PLACEHOLDER_PATTERN = re.compile(r"\[\[L[ceijkpsx]\d{9,18}\]\]")
_KV_SECRET_KEYWORDS = (
    "key",
    "token",
    "secret",
    "pass",
    "pwd",
    "密码",
    "口令",
    "密钥",
    "令牌",
)
SECRET_FIELD_PATTERN = regex.compile(
    r"(?i)^(?:[a-z0-9_.-]*[_.-]|(?-i:[a-z0-9]+(?=[A-Z])))?(?:api[_-]?key|access[_-]?(?:key|token)|"
    r"client[_-]?secret|secret[_-]?key|private[_-]?key|password|passwd|pwd|"
    r"secret|token|auth(?:orization)?|密码|口令|密钥|令牌)$"
)

_SECRET_PATTERNS: tuple[tuple[PrivacyBuiltinRule, str, str], ...] = (
    (
        "private_keys",
        "key",
        r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----[\s\S]+?-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----",
    ),
    (
        "api_keys",
        "key",
        r"\b(?:sk-(?:proj-|ant-|svcacct-|or-v1-)?[A-Za-z0-9_-]{16,}|"
        r"(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|AIza[A-Za-z0-9_-]{30,}|"
        r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
        r"glpat-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{20,}|"
        r"gsk_[A-Za-z0-9]{20,}|pplx-[A-Za-z0-9]{32,}|"
        r"xox[baprs]-[A-Za-z0-9-]{16,}|(?:AKIA|ASIA)[A-Z0-9]{16}|"
        r"LTAI[A-Za-z0-9]{12,})\b",
    ),
    (
        "api_keys",
        "key",
        r"(?i)\b(?:Bearer|Basic)\s+(?P<secret>(?=[A-Za-z0-9._~+/=-]*[0-9._~+/=-]|(?-i:(?=[A-Za-z0-9._~+/=-]*[A-Z])(?=[A-Za-z0-9._~+/=-]*[a-z])))[A-Za-z0-9._~+/=-]{8,})",
    ),
    (
        "jwt",
        "jwt",
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
    ),
    (
        "connection_urls",
        "secret",
        r"\b[a-zA-Z][a-zA-Z0-9+.-]*://(?P<secret>[^\s/:@\"'<>]*:[^\s/@\"'<>]+)@[^\s\"'<>]+",
    ),
    (
        "kv_secrets",
        "secret",
        r"""(?ix)(?:["']?(?<![A-Za-z0-9_])(?:[A-Za-z0-9_.-]+[_-]|(?-i:[a-z0-9]+(?=[A-Z])))?(?:api[_-]?key|access[_-]?(?:key|token)|client[_-]?secret|secret[_-]?key|private[_-]?key|password|passwd|pwd|secret|token)["']?|["']?(?:密码|口令|密钥|令牌)["']?)\s*[:=：]\s*(?:"(?P<quoted>(?:\\.|[^"\\\r\n])+)"|'(?P<single>(?:\\.|[^'\\\r\n])+)'|(?P<plain>(?!true\b|false\b|null\b|none\b|undefined\b|string\b|number\b|boolean\b|object\b|unknown\b|\$\{?|<[^>\s]+>)[^\s,;，；}\]"']{4,}))""",
    ),
)
_PERSONAL_PATTERNS: tuple[tuple[PrivacyBuiltinRule, str, str], ...] = (
    ("email", "email", r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"),
    (
        "phone",
        "phone",
        r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d(?:[ -]?\d{4}){2}(?!\d)|(?<!\w)\+[1-9]\d{0,2}[ -]?(?:\d[ -]?){7,12}\d(?!\d)",
    ),
    ("identity", "id", r"(?<!\d)[1-9]\d{16}[\dXx](?!\d)"),
    (
        "card",
        "card",
        r"(?<!\d)(?:\d{13,19}|\d{4}(?: \d{4}){2,3}(?: \d{1,4})?|\d{4}(?:-\d{4}){2,3}(?:-\d{1,4})?)(?!\d)",
    ),
)
_INVALID_CN_MOBILE_PREFIXES = {
    "140",
    "141",
    "142",
    "143",
    "144",
    "154",
    "160",
    "161",
    "163",
    "164",
    "168",
    "169",
    "179",
    "194",
}
_COMPILED_SECRET_PATTERNS: tuple[
    tuple[PrivacyBuiltinRule, PrivacyCategory, str, regex.Pattern[str]], ...
] = tuple(
    (rule_id, "secrets", kind, regex.compile(pattern, regex.VERSION1))
    for rule_id, kind, pattern in _SECRET_PATTERNS
)
_COMPILED_PERSONAL_PATTERNS: tuple[
    tuple[PrivacyBuiltinRule, PrivacyCategory, str, regex.Pattern[str]], ...
] = tuple(
    (rule_id, "personal", kind, regex.compile(pattern, regex.VERSION1))
    for rule_id, kind, pattern in _PERSONAL_PATTERNS
)
_API_KEY_HYPHEN_PREFIXES = (
    "sk-",
    "glpat-",
    "pplx-",
    "xoxb-",
    "xoxa-",
    "xoxp-",
    "xoxr-",
    "xoxs-",
)
_API_KEY_UNDERSCORE_PREFIXES = (
    "sk_",
    "rk_",
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "ghr_",
    "github_pat_",
    "hf_",
    "npm_",
    "gsk_",
)
_DIGITS = "0123456789"


@lru_cache(maxsize=256)
def _compile_custom_pattern(pattern: str) -> regex.Pattern[str]:
    return regex.compile(pattern, regex.VERSION1)


def _has_api_key_prefix(text: str) -> bool:
    return (
        ("-" in text and any(prefix in text for prefix in _API_KEY_HYPHEN_PREFIXES))
        or (
            "_" in text
            and any(prefix in text for prefix in _API_KEY_UNDERSCORE_PREFIXES)
        )
        or ("A" in text and ("AIza" in text or "AKIA" in text or "ASIA" in text))
        or "LTAI" in text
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


def _valid_personal(kind: str, value: str) -> bool:
    digits = "".join(character for character in value if character.isdigit())
    if kind == "phone":
        stripped = value.lstrip()
        if not stripped.startswith("+") or stripped.startswith("+86"):
            local = digits[2:] if stripped.startswith("+86") else digits
            return len(local) == 11 and local[:3] not in _INVALID_CN_MOBILE_PREFIXES
        return 10 <= len(digits) <= 15
    if kind == "id":
        try:
            date(int(value[6:10]), int(value[10:12]), int(value[12:14]))
        except ValueError:
            return False
        weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
        return (
            "10X98765432"[
                sum(int(n) * w for n, w in zip(value[:17], weights, strict=True)) % 11
            ]
            == value[-1].upper()
        )
    if kind == "card":
        if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
            return False
        total = 0
        for index, character in enumerate(reversed(digits)):
            number = int(character) * (2 if index % 2 else 1)
            total += number - 9 if number > 9 else number
        return total % 10 == 0
    return True


class PrivacyDetector:
    def __init__(self, config: PrivacyConfig) -> None:
        self.config = config
        disabled = set(config.disabled_rules)
        self.kv_secrets_enabled = (
            "secrets" in config.categories and "kv_secrets" not in disabled
        )
        self.patterns: list[
            tuple[PrivacyBuiltinRule | None, PrivacyCategory, str, regex.Pattern[str]]
        ] = []
        if "secrets" in config.categories:
            self.patterns.extend(
                entry for entry in _COMPILED_SECRET_PATTERNS if entry[0] not in disabled
            )
        if "personal" in config.categories:
            self.patterns.extend(
                entry
                for entry in _COMPILED_PERSONAL_PATTERNS
                if entry[0] not in disabled
            )
        self.patterns.extend(
            (None, "custom", "custom", _compile_custom_pattern(rule.pattern))
            for rule in config.regex_rules
        )

    def spans(
        self,
        text: str,
        *,
        field_name: str = "",
        known_values: Iterable[tuple[str, PrivacyCategory, str]] = (),
    ) -> list[PrivacySpan]:
        if len(text) > MAX_PRIVACY_TEXT_LENGTH:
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
            spans.append(PrivacySpan(0, len(text), "secrets", "secret"))
        digit_count: int | None = None
        lower_text: str | None = None
        api_key_pattern_index = 0
        try:
            for rule_id, category, kind, pattern in self.patterns:
                if rule_id == "private_keys":
                    if "PRIVATE KEY" not in text:
                        continue
                elif rule_id == "api_keys":
                    is_token_prefix_rule = api_key_pattern_index == 0
                    api_key_pattern_index += 1
                    if is_token_prefix_rule:
                        if not _has_api_key_prefix(text):
                            continue
                    else:
                        if "b" not in text and "B" not in text:
                            continue
                        if lower_text is None:
                            lower_text = text.lower()
                        if "bearer" not in lower_text and "basic" not in lower_text:
                            continue
                elif rule_id == "jwt":
                    if "eyJ" not in text:
                        continue
                elif rule_id == "connection_urls":
                    if "://" not in text:
                        continue
                elif rule_id == "kv_secrets":
                    if ":" not in text and "=" not in text and "：" not in text:
                        continue
                    if lower_text is None:
                        lower_text = text.lower()
                    if not any(
                        keyword in lower_text for keyword in _KV_SECRET_KEYWORDS
                    ):
                        continue
                elif rule_id == "email":
                    if "@" not in text:
                        continue
                elif rule_id in {"phone", "card", "identity"}:
                    if digit_count is None:
                        digit_count = (
                            sum(map(text.count, _DIGITS))
                            if any(digit in text for digit in _DIGITS)
                            else 0
                        )
                    min_digits = (
                        10 if rule_id == "phone" else 13 if rule_id == "card" else 17
                    )
                    if digit_count < min_digits:
                        continue
                for match in pattern.finditer(text, timeout=REGEX_TIMEOUT_SECONDS):
                    start, end = match.span()
                    if start == end:
                        raise PrivacyError("Privacy pattern matched empty text")
                    if category == "secrets":
                        groups = match.groupdict()
                        for group in ("secret", "quoted", "single", "plain"):
                            if groups.get(group) is not None:
                                start, end = match.span(group)
                                break
                    if category != "personal" or _valid_personal(kind, text[start:end]):
                        spans.append(PrivacySpan(start, end, category, kind))
                    if len(spans) > MAX_PRIVACY_MATCHES:
                        raise PrivacyError("Privacy match limit exceeded")
                if monotonic() - started_at > DETECTION_BUDGET_SECONDS:
                    raise PrivacyError("Privacy detection time limit exceeded")
            for term_index, (word, category, kind) in enumerate(
                chain(
                    ((word, "custom", "custom") for word in self.config.words),
                    known_values,
                )
            ):
                offset = 0
                while (position := text.find(word, offset)) >= 0:
                    spans.append(
                        PrivacySpan(position, position + len(word), category, kind)
                    )
                    offset = position + len(word)
                    if len(spans) > MAX_PRIVACY_MATCHES:
                        raise PrivacyError("Privacy match limit exceeded")
                    if monotonic() - started_at > DETECTION_BUDGET_SECONDS:
                        raise PrivacyError("Privacy detection time limit exceeded")
                if (
                    term_index % 32 == 31
                    and monotonic() - started_at > DETECTION_BUDGET_SECONDS
                ):
                    raise PrivacyError("Privacy detection time limit exceeded")
            if monotonic() - started_at > DETECTION_BUDGET_SECONDS:
                raise PrivacyError("Privacy detection time limit exceeded")
        except (TimeoutError, regex.error) as exc:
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
