from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Literal

MatchRegexOperator = Literal["and", "or"]
MAX_MATCH_REGEX_LENGTH = 10_240


def combine_model_group_patterns(patterns: Sequence[str]) -> str:
    active = [pattern for pattern in patterns if pattern]
    if len(active) < 2:
        combined = active[0] if active else ""
    else:
        branches = []
        for pattern in active:
            try:
                flags = re.compile(pattern).flags
            except re.error as exc:
                raise ValueError(f"Invalid model group regex: {exc}") from exc
            body = pattern
            prefix = r"\(\?[aiLmsux]+\)|\(\?#(?:\\.|[^)])*\)"
            if flags & re.VERBOSE:
                prefix += r"|\s+|\#[^\n]*(?:\n|$)"
            while match := re.match(prefix, body):
                body = body[match.end() :]
            scoped_flags = "".join(
                letter
                for letter, flag in (
                    ("a", re.ASCII),
                    ("i", re.IGNORECASE),
                    ("m", re.MULTILINE),
                    ("s", re.DOTALL),
                    ("x", re.VERBOSE),
                )
                if flags & flag
            )
            # Scope global flags to each branch; the trailing newline keeps VERBOSE
            # comments from swallowing the closing parenthesis.
            if flags & re.VERBOSE:
                body += "\n"
            branches.append(f"(?{scoped_flags}:{body})")
        combined = "|".join(branches)
    if len(combined) > MAX_MATCH_REGEX_LENGTH:
        raise ValueError(
            f"Model group match regex must be at most {MAX_MATCH_REGEX_LENGTH} characters"
        )
    try:
        re.compile(combined)
    except re.error as exc:
        raise ValueError(f"Cannot combine model group regexes: {exc}") from exc
    return combined


def compile_model_group_pattern(pattern: str) -> re.Pattern[str] | None:
    if not pattern.strip():
        return None
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error:
        return None


def matches_model_group(
    group_name: str,
    model_name: str,
    patterns: Sequence[re.Pattern[str]] = (),
    operator: MatchRegexOperator = "or",
) -> bool:
    name_matches = bool(group_name.strip()) and (
        group_name.casefold() in model_name.casefold()
    )
    if not patterns:
        return name_matches
    regex_matches = any(pattern.search(model_name) for pattern in patterns)
    return (
        name_matches and regex_matches
        if operator == "and"
        else name_matches or regex_matches
    )


def matching_groups_by_model(
    rules: Iterable[tuple[str, str, Sequence[re.Pattern[str]], MatchRegexOperator]],
    model_names: Iterable[str],
) -> dict[str, set[str]]:
    """Index literal group names by length and evaluate regexes on original names."""
    names: dict[int, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    patterns_by_id = {}
    for group_id, name, patterns, operator in rules:
        if name.strip():
            key = name.casefold()
            names[len(key)][key].append(group_id)
        if patterns:
            patterns_by_id[group_id] = (patterns, operator)
    result: dict[str, set[str]] = {}
    for model in dict.fromkeys(model_names):
        folded = model.casefold()
        matches = {
            group_id
            for length, groups in names.items()
            for start in range(len(folded) - length + 1)
            for group_id in groups.get(folded[start : start + length], ())
        }
        for group_id, (patterns, operator) in patterns_by_id.items():
            if (
                operator == "and"
                and group_id in matches
                and not any(pattern.search(model) for pattern in patterns)
            ):
                matches.remove(group_id)
            elif (
                operator == "or"
                and group_id not in matches
                and any(pattern.search(model) for pattern in patterns)
            ):
                matches.add(group_id)
        result[model] = matches
    return result
