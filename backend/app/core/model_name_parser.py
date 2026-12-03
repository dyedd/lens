from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

_REASONING_SUFFIXES = frozenset(
    {"none", "auto", "minimal", "low", "medium", "high", "xhigh", "max"}
)
_MODEL_SUFFIX_RE = re.compile(r"^(?P<base>.+?)\s*\((?P<suffix>[^()]*)\)$")


@dataclass(frozen=True, slots=True)
class ParsedModelName:
    base_model: str
    reasoning_effort: str | None = None
    reasoning_budget: int | None = None
    reasoning_explicit: bool = False


def parse_model_name(value: str) -> ParsedModelName:
    """Parse a model name and its supported trailing reasoning suffix.

    A parenthesized suffix is part of the routing contract. Any parenthesized
    suffix that is not one of the supported effort names or a positive integer
    is rejected instead of being sent to an upstream provider.
    """
    if not isinstance(value, str):
        raise ValueError("Model name must be a string")
    model_name = value.strip()
    if not model_name:
        raise ValueError("Model name must not be empty")

    match = _MODEL_SUFFIX_RE.fullmatch(model_name)
    if match is None:
        if model_name.endswith(")") or "(" in model_name or ")" in model_name:
            raise ValueError(f"Invalid reasoning suffix in model name: {model_name}")
        return ParsedModelName(base_model=model_name)

    base_model = match.group("base").strip()
    suffix = match.group("suffix").strip().casefold()
    if not base_model or not suffix:
        raise ValueError(f"Invalid reasoning suffix in model name: {model_name}")
    if suffix in _REASONING_SUFFIXES:
        return ParsedModelName(
            base_model=base_model,
            reasoning_effort=suffix,
            reasoning_explicit=True,
        )
    if suffix.isdecimal():
        budget = int(suffix)
        if budget <= 0:
            raise ValueError("Reasoning budget must be greater than zero")
        return ParsedModelName(
            base_model=base_model,
            reasoning_budget=budget,
            reasoning_explicit=True,
        )
    raise ValueError(f"Invalid reasoning suffix in model name: {model_name}")


def clean_reasoning_effort(value: Any) -> str | None:
    if isinstance(value, int) and value > 0:
        return str(value)
    if not isinstance(value, str):
        return None
    trimmed_value = value.strip()
    if not trimmed_value or len(trimmed_value) > 32:
        return None
    if any(char.isspace() for char in trimmed_value):
        return None
    return trimmed_value


def saved_reasoning_effort(content: str | None) -> str | None:
    if not content:
        return None
    try:
        body = json.loads(content)
        return (
            extract_request_reasoning_effort(body) if isinstance(body, dict) else None
        )
    except (ValueError, RecursionError):
        return None


def extract_request_reasoning_effort(
    *bodies: Mapping[str, Any] | None,
) -> str | None:
    """按请求体顺序读取首个有效的思考强度。"""
    for body in bodies:
        if body is None:
            continue

        generation = body.get("generationConfig")
        thinking_config = (
            generation.get("thinkingConfig")
            if isinstance(generation, Mapping)
            else None
        )
        if isinstance(thinking_config, Mapping):
            level = clean_reasoning_effort(thinking_config.get("thinkingLevel"))
            if level:
                return level.lower()
            budget = thinking_config.get("thinkingBudget")
            if budget == 0:
                return "none"
            effort = clean_reasoning_effort(budget)
            if effort:
                return effort

        for key in (
            "reasoning_effort",
            "reasoningEffort",
            "model_reasoning_effort",
            "modelReasoningEffort",
            "effort",
            "effortLevel",
        ):
            effort = clean_reasoning_effort(body.get(key))
            if effort:
                return effort

        reasoning = body.get("reasoning")
        if isinstance(reasoning, Mapping):
            effort = clean_reasoning_effort(reasoning.get("effort"))
            if effort:
                return effort
        else:
            effort = clean_reasoning_effort(reasoning)
            if effort:
                return effort

        thinking = body.get("thinking")
        if isinstance(thinking, Mapping):
            effort = clean_reasoning_effort(thinking.get("effort"))
            if effort:
                return effort

        output_config = body.get("output_config")
        if isinstance(output_config, Mapping):
            effort = clean_reasoning_effort(output_config.get("effort"))
            if effort:
                return effort

        extra_body = body.get("extra_body")
        if isinstance(extra_body, Mapping):
            effort = extract_request_reasoning_effort(extra_body)
            if effort:
                return effort

    return None


__all__ = [
    "ParsedModelName",
    "parse_model_name",
    "clean_reasoning_effort",
    "extract_request_reasoning_effort",
]
