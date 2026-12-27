from __future__ import annotations

from dataclasses import dataclass

from lens_gateway.core.context_windows import parse_upstream_model_context_window
from lens_gateway.core.model_protocols import parse_declared_protocols
from lens_gateway.models.protocols import ProtocolKind


@dataclass(frozen=True, slots=True)
class UpstreamModel:
    name: str
    context_window: int | None = None
    # Protocols a NewAPI-style list declares for this model.
    protocols: tuple[ProtocolKind, ...] = ()


@dataclass(frozen=True, slots=True)
class UpstreamModelList:
    protocol: ProtocolKind
    models: list[UpstreamModel]


def parse_model_list(
    payload: dict[str, object], *, protocol: ProtocolKind
) -> list[UpstreamModel]:
    if not isinstance(payload, dict):
        raise ValueError("Model list response must be an object")
    if payload.get("error") or payload.get("success") is False:
        raise ValueError("Upstream model list request failed")
    models: list[UpstreamModel] = []
    seen: set[str] = set()
    if protocol == ProtocolKind.JEV:
        if "models" not in payload:
            raise ValueError("Jev model list response missing models")
        items = payload["models"]
    elif protocol == ProtocolKind.GEMINI:
        if "models" not in payload:
            raise ValueError("Gemini model list response missing models")
        items = payload["models"]
    elif protocol == ProtocolKind.ANTHROPIC:
        if "data" not in payload:
            raise ValueError("Anthropic model list response missing data")
        items = payload["data"]
    elif "data" in payload:
        items = payload["data"]
    elif "models" in payload:
        items = payload["models"]
    else:
        raise ValueError("Model list response missing data/models")
    if not isinstance(items, list):
        raise ValueError("Model list response data/models must be a list")
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Model list entry must be an object")
        methods = item.get("supportedGenerationMethods")
        if (
            protocol == ProtocolKind.GEMINI
            and isinstance(methods, list)
            and not any(
                method in {"generateContent", "streamGenerateContent"}
                for method in methods
            )
        ):
            continue
        value = str(item.get("id") or "").strip()
        if not value:
            # Gemini lists resource names such as "models/gemini-2.5-pro".
            value = str(item.get("name") or "").strip().removeprefix("models/")
        if not value:
            raise ValueError("Model list entry missing id/name")
        if value not in seen:
            seen.add(value)
            models.append(
                UpstreamModel(
                    name=value,
                    context_window=parse_upstream_model_context_window(item),
                    protocols=tuple(parse_declared_protocols(item)),
                )
            )

    return models
