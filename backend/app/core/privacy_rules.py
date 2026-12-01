"""Bounded local detectors for credentials and personal identifiers."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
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
DETECTION_BUDGET_SECONDS = 0.5
REQUEST_BLOCKED_MESSAGE = "Request blocked by privacy rules"
PLACEHOLDER_PATTERN = regex.compile(r"\[\[LENS:[a-z]+:[0-9a-f]{8,16}\]\]")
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


class PrivacyError(ValueError):
    """A privacy failure with a safe message suitable for client responses."""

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
        self.patterns: list[tuple[PrivacyCategory, str, regex.Pattern]] = []
        if "secrets" in config.categories:
            self.patterns.extend(
                ("secrets", kind, regex.compile(pattern, regex.VERSION1))
                for rule_id, kind, pattern in _SECRET_PATTERNS
                if rule_id not in disabled
            )
        if "personal" in config.categories:
            self.patterns.extend(
                ("personal", kind, regex.compile(pattern, regex.VERSION1))
                for rule_id, kind, pattern in _PERSONAL_PATTERNS
                if rule_id not in disabled
            )
        self.patterns.extend(
            ("custom", "custom", regex.compile(rule.pattern, regex.VERSION1))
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
        protected = [match.span() for match in PLACEHOLDER_PATTERN.finditer(text)]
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
        try:
            for category, kind, pattern in self.patterns:
                for match in pattern.finditer(text, timeout=REGEX_TIMEOUT_SECONDS):
                    start, end = match.span()
                    if start == end:
                        raise PrivacyError("Privacy pattern matched empty text")
                    if category == "secrets" and match.groupdict():
                        for group in ("secret", "quoted", "single", "plain"):
                            if match.groupdict().get(group) is not None:
                                start, end = match.span(group)
                                break
                    if category != "personal" or _valid_personal(kind, text[start:end]):
                        spans.append(PrivacySpan(start, end, category, kind))
                    if len(spans) > MAX_PRIVACY_MATCHES:
                        raise PrivacyError("Privacy match limit exceeded")
                if monotonic() - started_at > DETECTION_BUDGET_SECONDS:
                    raise PrivacyError("Privacy detection time limit exceeded")
            for word, category, kind in chain(
                ((word, "custom", "custom") for word in self.config.words), known_values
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
