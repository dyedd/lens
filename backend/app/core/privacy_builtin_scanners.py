"""Linear-time built-in scanners for credentials and personal identifiers."""

import re
import string
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from time import monotonic

import regex

from app.models.privacy import PrivacyBuiltinRule, PrivacyCategory

EmitSpan = Callable[[int, int, PrivacyCategory, str], None]
CheckBudget = Callable[[str], None]


@dataclass(slots=True)
class _KvAnchorCursor:
    position: int
    anchor: str
    length: int
    is_cjk: bool
    is_key_suffix: bool


_KV_ASCII_ANCHORS = ("key", "token", "secret", "password", "passwd", "pwd")
_KV_CJK_ANCHORS = ("密码", "口令", "密钥", "令牌")
_KV_KEY_PRECEDING_CHARS = frozenset("iste_-")
_KV_SEPARATORS = frozenset(":=：")
_KV_QUOTES = frozenset("\"'")
_KV_IDENTIFIER_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_"
)
_KV_PREFIX_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-"
)
_KV_CAMEL_PREFIX_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")
_URL_SCHEME_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+.-"
)
_ASCII_LETTERS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
_ASCII_LOWER_TABLE = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
_CN_MOBILE_SECOND_DIGITS = "3456789"
_MAX_KV_ENGLISH_KEY_LENGTH = 14
_MAX_PLAIN_CARD_DIGITS = 19
_KV_LARGE_MATCH_BUDGET_STEP = 4096
_KV_ITERATION_BUDGET_STEP = 128

_PRIVATE_KEY_BEGIN_PATTERN = regex.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----",
    regex.VERSION1,
)
_PRIVATE_KEY_END_PATTERN = regex.compile(
    r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----",
    regex.VERSION1,
)
_API_KEY_HYPHEN_PATTERNS: tuple[tuple[str, regex.Pattern[str]], ...] = tuple(
    (prefix, regex.compile(pattern, regex.VERSION1))
    for prefix, pattern in (
        ("sk-", r"\bsk-(?:proj-|ant-|svcacct-|or-v1-)?[A-Za-z0-9_-]{16,}\b"),
        ("glpat-", r"\bglpat-[A-Za-z0-9_-]{20,}\b"),
        ("pplx-", r"\bpplx-[A-Za-z0-9]{32,}\b"),
    )
)
_API_KEY_XOX_PATTERN = regex.compile(
    r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b", regex.VERSION1
)
_API_KEY_UNDERSCORE_PATTERNS: tuple[tuple[str, regex.Pattern[str]], ...] = tuple(
    (prefix, regex.compile(pattern, regex.VERSION1))
    for prefix, pattern in (
        ("sk_", r"\bsk_(?:live|test)_[A-Za-z0-9]{16,}\b"),
        ("rk_", r"\brk_(?:live|test)_[A-Za-z0-9]{16,}\b"),
        ("github_pat_", r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
        ("hf_", r"\bhf_[A-Za-z0-9]{20,}\b"),
        ("npm_", r"\bnpm_[A-Za-z0-9]{20,}\b"),
        ("gsk_", r"\bgsk_[A-Za-z0-9]{20,}\b"),
    )
)
_API_KEY_GH_PREFIXES = ("ghp_", "gho_", "ghu_", "ghs_", "ghr_")
_API_KEY_GH_PATTERN = regex.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b", regex.VERSION1)
_API_KEY_UPPER_A_PATTERNS: tuple[tuple[str, regex.Pattern[str]], ...] = tuple(
    (prefix, regex.compile(pattern, regex.VERSION1))
    for prefix, pattern in (
        ("AIza", r"\bAIza[A-Za-z0-9_-]{30,}\b"),
        ("AKIA", r"\bAKIA[A-Z0-9]{16}\b"),
        ("ASIA", r"\bASIA[A-Z0-9]{16}\b"),
        ("LTAI", r"\bLTAI[A-Za-z0-9]{12,}\b"),
    )
)
_BEARER_ANCHORS = ("bearer", "basic")
_BEARER_SECRET_PATTERN = re.compile(r"[A-Za-z0-9._~+/=-]{8,}", re.ASCII)
_JWT_AT_POSITION_PATTERN = regex.compile(
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
    regex.VERSION1,
)
_CONNECTION_URL_BODY_PATTERN = regex.compile(
    r"://(?P<secret>[^\s/:@\"'<>]*:[^\s/@\"'<>]+)@[^\s\"'<>]+",
    regex.VERSION1,
)
_KV_ENGLISH_KEY_SUFFIX_PATTERN = regex.compile(
    r"(?i)(?:api[_-]?key|access[_-]?(?:key|token)|client[_-]?secret|"
    r"secret[_-]?key|private[_-]?key|password|passwd|pwd|secret|token)$",
    regex.VERSION1,
)
_KV_VALUE_PATTERN = regex.compile(
    r"""(?ix)\s*(?:"(?P<quoted>(?:\\.|[^"\\\r\n])+)"|'(?P<single>(?:\\.|[^'\\\r\n])+)'|(?P<plain>(?!true\b|false\b|null\b|none\b|undefined\b|string\b|number\b|boolean\b|object\b|unknown\b|\$\{?|<[^>\s]+>)[^\s,;，；}\]"']{4,}))""",
    regex.VERSION1,
)
_EMAIL_DOMAIN_PATTERN = regex.compile(r"@[\w-]+(?:\.[\w-]+)+\b", regex.VERSION1)
_EMAIL_LOCAL_REVERSE_PATTERN = regex.compile(r"(?r)[\w.+-]+", regex.VERSION1)
_NON_ASCII_WORD_CHAR_PATTERN = regex.compile(r"\w", regex.VERSION1)
_CN_PHONE_PATTERN = regex.compile(
    r"(?<![0-9])(?:\+?86[ -]?)?1[3-9][0-9](?:[ -]?[0-9]{4}){2}(?![0-9])",
    regex.VERSION1,
)
_INTL_PHONE_PATTERN = regex.compile(
    r"(?<!\w)\+[1-9][0-9]{0,2}[ -]?(?:[0-9][ -]?){7,12}[0-9](?![0-9])",
    regex.VERSION1,
)
_IDENTITY_DIGITS_PATTERN = regex.compile(r"[0-9]{17,}", regex.VERSION1)
_CARD_CONTIGUOUS_PATTERN = regex.compile(r"[0-9]{13,}", regex.VERSION1)
_CARD_GROUPED_PATTERN = regex.compile(
    r"(?<![0-9])[0-9]{4}(?:(?: [0-9]{4}){2,3}(?: [0-9]{1,4})?|(?:-[0-9]{4}){2,3}(?:-[0-9]{1,4})?)(?![0-9])",
    regex.VERSION1,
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


def _ascii_lower(text: str) -> str:
    if text.isascii():
        return text.lower()
    return text.translate(_ASCII_LOWER_TABLE)


def _remaining_timeout(
    started_at: float,
    budget_seconds: float,
    check_budget: CheckBudget,
    rule_source: str,
) -> float:
    remaining = budget_seconds - (monotonic() - started_at)
    if remaining <= 0:
        check_budget(rule_source)
    return remaining


def _is_word_char(character: str) -> bool:
    if ord(character) < 128:
        return character in _KV_IDENTIFIER_CHARS
    return _NON_ASCII_WORD_CHAR_PATTERN.fullmatch(character) is not None


def _has_valid_url_scheme(text: str, scheme_end: int) -> bool:
    position = scheme_end
    while position > 0 and text[position - 1] in _URL_SCHEME_CHARS:
        position -= 1
    for candidate_start in range(position, scheme_end):
        if text[candidate_start] in _ASCII_LETTERS and (
            candidate_start == 0 or not _is_word_char(text[candidate_start - 1])
        ):
            return True
    return False


def _has_valid_kv_prefix(text: str, key_start: int) -> bool:
    if key_start == 0 or text[key_start - 1] not in _KV_IDENTIFIER_CHARS:
        return True
    if (
        key_start >= 2
        and text[key_start - 1] == "_"
        and text[key_start - 2] in _KV_PREFIX_CHARS
    ):
        return True
    if "A" <= text[key_start] <= "Z" and text[key_start - 1] in _KV_CAMEL_PREFIX_CHARS:
        prefix_start = key_start - 1
        while prefix_start > 0 and text[prefix_start - 1] in _KV_CAMEL_PREFIX_CHARS:
            prefix_start -= 1
        return prefix_start == 0 or text[prefix_start - 1] not in _KV_IDENTIFIER_CHARS
    return False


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
    raise ValueError(f"Unknown personal scan kind: {kind}")


def _scan_private_keys(
    text: str,
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> None:
    if (
        "PRIVATE KEY" not in text
        or "-----BEGIN " not in text
        or "-----END " not in text
    ):
        return
    position = 0
    text_length = len(text)
    while position < text_length:
        begin_match = _PRIVATE_KEY_BEGIN_PATTERN.search(
            text,
            position,
            timeout=_remaining_timeout(
                started_at, budget_seconds, check_budget, "builtin:private_keys"
            ),
        )
        if begin_match is None:
            return
        end_match = _PRIVATE_KEY_END_PATTERN.search(
            text,
            begin_match.end() + 1,
            timeout=_remaining_timeout(
                started_at, budget_seconds, check_budget, "builtin:private_keys"
            ),
        )
        if end_match is None:
            return
        emit(begin_match.start(), end_match.end(), "secrets", "key")
        position = end_match.end()


def _scan_prefixed_keys(
    text: str,
    prefix: str,
    pattern: regex.Pattern[str],
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> None:
    if prefix not in text:
        return
    for match in pattern.finditer(
        text,
        timeout=_remaining_timeout(
            started_at, budget_seconds, check_budget, "builtin:api_keys"
        ),
    ):
        emit(match.start(), match.end(), "secrets", "key")


def _scan_api_keys(
    text: str,
    lower_text: str | None,
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> str | None:
    if "-" in text:
        for prefix, pattern in _API_KEY_HYPHEN_PATTERNS:
            _scan_prefixed_keys(
                text, prefix, pattern, emit, check_budget, started_at, budget_seconds
            )
        _scan_prefixed_keys(
            text,
            "xox",
            _API_KEY_XOX_PATTERN,
            emit,
            check_budget,
            started_at,
            budget_seconds,
        )
    if "_" in text:
        for prefix, pattern in _API_KEY_UNDERSCORE_PATTERNS:
            _scan_prefixed_keys(
                text, prefix, pattern, emit, check_budget, started_at, budget_seconds
            )
        if any(prefix in text for prefix in _API_KEY_GH_PREFIXES):
            for match in _API_KEY_GH_PATTERN.finditer(
                text,
                timeout=_remaining_timeout(
                    started_at, budget_seconds, check_budget, "builtin:api_keys"
                ),
            ):
                emit(match.start(), match.end(), "secrets", "key")
    if "A" in text:
        for prefix, pattern in _API_KEY_UPPER_A_PATTERNS:
            _scan_prefixed_keys(
                text, prefix, pattern, emit, check_budget, started_at, budget_seconds
            )
    if "b" in text or "B" in text:
        if lower_text is None:
            lower_text = _ascii_lower(text)
        text_length = len(text)
        iterations = 0
        for anchor in _BEARER_ANCHORS:
            if anchor not in lower_text:
                continue
            anchor_length = len(anchor)
            position = 0
            while (position := lower_text.find(anchor, position)) >= 0:
                iterations += 1
                if iterations % _KV_ITERATION_BUDGET_STEP == 0:
                    check_budget("builtin:api_keys")
                anchor_end = position + anchor_length
                if position > 0 and _is_word_char(text[position - 1]):
                    position = anchor_end
                    continue
                cursor = anchor_end
                while cursor < text_length and text[cursor].isspace():
                    cursor += 1
                if cursor == anchor_end or cursor >= text_length:
                    position = anchor_end
                    continue
                secret_match = _BEARER_SECRET_PATTERN.match(text, cursor)
                if secret_match is None:
                    position = cursor
                    continue
                secret = secret_match.group()
                if not secret.isalpha() or (
                    not secret.islower() and not secret.isupper()
                ):
                    emit(secret_match.start(), secret_match.end(), "secrets", "key")
                    position = secret_match.end()
                else:
                    position = cursor
                check_budget("builtin:api_keys")
    return lower_text


def _scan_jwt(
    text: str,
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> None:
    if "eyJ" not in text or "." not in text:
        return
    position = 0
    iterations = 0
    while (position := text.find("eyJ", position)) >= 0:
        iterations += 1
        if iterations % _KV_ITERATION_BUDGET_STEP == 0:
            check_budget("builtin:jwt")
        if position > 0 and _is_word_char(text[position - 1]):
            position += 3
            continue
        match = _JWT_AT_POSITION_PATTERN.match(
            text,
            position,
            timeout=_remaining_timeout(
                started_at, budget_seconds, check_budget, "builtin:jwt"
            ),
        )
        if match is None:
            position += 3
            continue
        emit(match.start(), match.end(), "secrets", "jwt")
        position = match.end()
        check_budget("builtin:jwt")


def _scan_connection_urls(
    text: str,
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> None:
    if "://" not in text or "@" not in text:
        return
    for match in _CONNECTION_URL_BODY_PATTERN.finditer(
        text,
        timeout=_remaining_timeout(
            started_at, budget_seconds, check_budget, "builtin:connection_urls"
        ),
    ):
        if not _has_valid_url_scheme(text, match.start()):
            continue
        secret_start, secret_end = match.span("secret")
        emit(secret_start, secret_end, "secrets", "secret")


def _scan_kv_secrets(
    text: str,
    lower_text: str | None,
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> str | None:
    if ":" not in text and "=" not in text and "：" not in text:
        return lower_text
    if lower_text is None:
        lower_text = _ascii_lower(text)
    anchors = (
        _KV_ASCII_ANCHORS if text.isascii() else (*_KV_ASCII_ANCHORS, *_KV_CJK_ANCHORS)
    )
    cursors: list[_KvAnchorCursor] = []
    for anchor in anchors:
        first_position = lower_text.find(anchor)
        if first_position >= 0:
            cursors.append(
                _KvAnchorCursor(
                    position=first_position,
                    anchor=anchor,
                    length=len(anchor),
                    is_cjk=ord(anchor[0]) > 127,
                    is_key_suffix=anchor == "key",
                )
            )
    text_length = len(text)
    scan_floor = 0
    iterations = 0
    while cursors:
        earliest_index = 0
        earliest = cursors[0]
        for index in range(1, len(cursors)):
            if cursors[index].position < earliest.position:
                earliest = cursors[index]
                earliest_index = index
        iterations += 1
        if iterations % _KV_ITERATION_BUDGET_STEP == 0:
            check_budget("builtin:kv_secrets")
        position = earliest.position
        if position < scan_floor:
            next_position = lower_text.find(earliest.anchor, scan_floor)
            if next_position < 0:
                cursors.pop(earliest_index)
            else:
                earliest.position = next_position
            continue
        anchor_end = position + earliest.length
        next_search_from = anchor_end
        if not (
            earliest.is_key_suffix
            and (
                position < 3 or lower_text[position - 1] not in _KV_KEY_PRECEDING_CHARS
            )
        ):
            cursor = anchor_end
            if cursor < text_length and text[cursor] in _KV_QUOTES:
                cursor += 1
            while cursor < text_length and text[cursor].isspace():
                cursor += 1
            if cursor < text_length and text[cursor] in _KV_SEPARATORS:
                key_valid = earliest.is_cjk
                if not key_valid:
                    window_start = max(
                        scan_floor, anchor_end - _MAX_KV_ENGLISH_KEY_LENGTH
                    )
                    key_match = _KV_ENGLISH_KEY_SUFFIX_PATTERN.search(
                        text, window_start, anchor_end
                    )
                    if key_match is not None:
                        key_start = key_match.start()
                        while True:
                            if _has_valid_kv_prefix(text, key_start):
                                key_valid = True
                                break
                            shorter_match = _KV_ENGLISH_KEY_SUFFIX_PATTERN.search(
                                text, key_start + 1, anchor_end
                            )
                            if shorter_match is None:
                                break
                            key_start = shorter_match.start()
                if key_valid:
                    value_match = _KV_VALUE_PATTERN.match(
                        text,
                        cursor + 1,
                        timeout=_remaining_timeout(
                            started_at,
                            budget_seconds,
                            check_budget,
                            "builtin:kv_secrets",
                        ),
                    )
                    if value_match is not None:
                        for group in ("quoted", "single", "plain"):
                            if value_match.group(group) is not None:
                                value_start, value_end = value_match.span(group)
                                emit(value_start, value_end, "secrets", "secret")
                                break
                        scan_floor = value_match.end()
                        next_search_from = scan_floor
                        if scan_floor - cursor >= _KV_LARGE_MATCH_BUDGET_STEP:
                            check_budget("builtin:kv_secrets")
        next_position = lower_text.find(earliest.anchor, next_search_from)
        if next_position < 0:
            cursors.pop(earliest_index)
        else:
            earliest.position = next_position
    return lower_text


def _scan_emails(
    text: str,
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> None:
    if "@" not in text or "." not in text:
        return
    for match in _EMAIL_DOMAIN_PATTERN.finditer(
        text,
        timeout=_remaining_timeout(
            started_at, budget_seconds, check_budget, "builtin:email"
        ),
    ):
        at_position = match.start()
        if at_position == 0:
            continue
        local_match = _EMAIL_LOCAL_REVERSE_PATTERN.match(
            text,
            0,
            at_position,
            timeout=_remaining_timeout(
                started_at, budget_seconds, check_budget, "builtin:email"
            ),
        )
        if local_match is not None:
            emit(local_match.start(), match.end(), "personal", "email")


def _scan_phones(
    text: str,
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> None:
    if "1" in text and any(digit in text for digit in _CN_MOBILE_SECOND_DIGITS):
        for match in _CN_PHONE_PATTERN.finditer(
            text,
            timeout=_remaining_timeout(
                started_at, budget_seconds, check_budget, "builtin:phone"
            ),
        ):
            match_start, match_end = match.span()
            if _valid_personal("phone", text[match_start:match_end]):
                emit(match_start, match_end, "personal", "phone")
    if "+" in text:
        for match in _INTL_PHONE_PATTERN.finditer(
            text,
            timeout=_remaining_timeout(
                started_at, budget_seconds, check_budget, "builtin:phone"
            ),
        ):
            match_start, match_end = match.span()
            if _valid_personal("phone", text[match_start:match_end]):
                emit(match_start, match_end, "personal", "phone")


def _scan_identities(
    text: str,
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> None:
    text_length = len(text)
    for match in _IDENTITY_DIGITS_PATTERN.finditer(
        text,
        timeout=_remaining_timeout(
            started_at, budget_seconds, check_budget, "builtin:identity"
        ),
    ):
        match_start, match_end = match.span()
        if text[match_start] == "0":
            continue
        digit_length = match_end - match_start
        if digit_length == 18:
            candidate_end = match_end
        elif (
            digit_length == 17
            and match_end < text_length
            and text[match_end] in "Xx"
            and (match_end + 1 == text_length or not text[match_end + 1].isdigit())
        ):
            candidate_end = match_end + 1
        else:
            continue
        if _valid_personal("id", text[match_start:candidate_end]):
            emit(match_start, candidate_end, "personal", "id")


def _scan_cards(
    text: str,
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> None:
    for match in _CARD_CONTIGUOUS_PATTERN.finditer(
        text,
        timeout=_remaining_timeout(
            started_at, budget_seconds, check_budget, "builtin:card"
        ),
    ):
        match_start, match_end = match.span()
        if match_end - match_start <= _MAX_PLAIN_CARD_DIGITS and _valid_personal(
            "card", text[match_start:match_end]
        ):
            emit(match_start, match_end, "personal", "card")
    if " " in text or "-" in text:
        for match in _CARD_GROUPED_PATTERN.finditer(
            text,
            timeout=_remaining_timeout(
                started_at, budget_seconds, check_budget, "builtin:card"
            ),
        ):
            match_start, match_end = match.span()
            if _valid_personal("card", text[match_start:match_end]):
                emit(match_start, match_end, "personal", "card")


def scan_builtin_rule(
    rule_id: PrivacyBuiltinRule,
    text: str,
    lower_text: str | None,
    *,
    emit: EmitSpan,
    check_budget: CheckBudget,
    started_at: float,
    budget_seconds: float,
) -> str | None:
    """Run one built-in rule scanner and return cached lowercased text if computed."""
    if rule_id == "private_keys":
        _scan_private_keys(text, emit, check_budget, started_at, budget_seconds)
    elif rule_id == "api_keys":
        return _scan_api_keys(
            text, lower_text, emit, check_budget, started_at, budget_seconds
        )
    elif rule_id == "jwt":
        _scan_jwt(text, emit, check_budget, started_at, budget_seconds)
    elif rule_id == "connection_urls":
        _scan_connection_urls(text, emit, check_budget, started_at, budget_seconds)
    elif rule_id == "kv_secrets":
        return _scan_kv_secrets(
            text, lower_text, emit, check_budget, started_at, budget_seconds
        )
    elif rule_id == "email":
        _scan_emails(text, emit, check_budget, started_at, budget_seconds)
    elif rule_id == "phone":
        _scan_phones(text, emit, check_budget, started_at, budget_seconds)
    elif rule_id == "identity":
        _scan_identities(text, emit, check_budget, started_at, budget_seconds)
    elif rule_id == "card":
        _scan_cards(text, emit, check_budget, started_at, budget_seconds)
    return lower_text
