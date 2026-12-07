"""Resolve default and candidate protocols for upstream models."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from urllib.parse import urlsplit

from ..models.protocols import ProtocolKind
from .protocol_reachability import CHAT_PROTOCOLS

ENDPOINT_KIND_PROTOCOLS: dict[str, ProtocolKind] = {
    "openai_chat": ProtocolKind.OPENAI_CHAT,
    "openai_responses": ProtocolKind.OPENAI_RESPONSES,
    "openai_embedding": ProtocolKind.OPENAI_EMBEDDING,
    "openai_image": ProtocolKind.OPENAI_IMAGE,
    "anthropic": ProtocolKind.ANTHROPIC,
    "gemini": ProtocolKind.GEMINI,
    "rerank": ProtocolKind.RERANK,
}

NON_CHAT_PROTOCOL_ORDER: tuple[ProtocolKind, ...] = (
    ProtocolKind.OPENAI_IMAGE,
    ProtocolKind.OPENAI_EMBEDDING,
    ProtocolKind.RERANK,
)

_DEFAULT_CHAT_ORDER: tuple[ProtocolKind, ...] = (
    ProtocolKind.OPENAI_CHAT,
    ProtocolKind.OPENAI_RESPONSES,
    ProtocolKind.ANTHROPIC,
    ProtocolKind.GEMINI,
)

_RERANK_NAME_RE = re.compile(r"rerank")
_EMBEDDING_NAME_RE = re.compile(r"embed|^(?:bge|gte|m3e|voyage)-")
_IMAGE_NAME_RE = re.compile(
    r"gpt-image|dall-e|imagen|flux|seedream|cogview|kolors|hidream"
    r"|stable-diffusion|sdxl|wanx|qwen-image|grok-imagine-image"
)
_OPENAI_REASONING_NAME_RE = re.compile(r"^o[1-9](?:-|$)")

_DECLARED_ENDPOINT_PROTOCOLS: dict[str, ProtocolKind] = {
    "openai": ProtocolKind.OPENAI_CHAT,
    "openai_chat": ProtocolKind.OPENAI_CHAT,
    "openai-chat": ProtocolKind.OPENAI_CHAT,
    "chat": ProtocolKind.OPENAI_CHAT,
    "chat/completions": ProtocolKind.OPENAI_CHAT,
    "/v1/chat/completions": ProtocolKind.OPENAI_CHAT,
    "openai-response": ProtocolKind.OPENAI_RESPONSES,
    "openai-response-compact": ProtocolKind.OPENAI_RESPONSES,
    "openai_responses": ProtocolKind.OPENAI_RESPONSES,
    "openai-responses": ProtocolKind.OPENAI_RESPONSES,
    "responses": ProtocolKind.OPENAI_RESPONSES,
    "/v1/responses": ProtocolKind.OPENAI_RESPONSES,
    "/v1/responses/compact": ProtocolKind.OPENAI_RESPONSES,
    "anthropic": ProtocolKind.ANTHROPIC,
    "anthropic-messages": ProtocolKind.ANTHROPIC,
    "anthropic_messages": ProtocolKind.ANTHROPIC,
    "messages": ProtocolKind.ANTHROPIC,
    "/v1/messages": ProtocolKind.ANTHROPIC,
    "embeddings": ProtocolKind.OPENAI_EMBEDDING,
    "/v1/embeddings": ProtocolKind.OPENAI_EMBEDDING,
    "jina-rerank": ProtocolKind.RERANK,
    "rerank": ProtocolKind.RERANK,
    "/v1/rerank": ProtocolKind.RERANK,
    "image-generation": ProtocolKind.OPENAI_IMAGE,
    "/v1/images/generations": ProtocolKind.OPENAI_IMAGE,
    "/v1/images/edits": ProtocolKind.OPENAI_IMAGE,
    "gemini": ProtocolKind.GEMINI,
    "generatecontent": ProtocolKind.GEMINI,
    "streamgeneratecontent": ProtocolKind.GEMINI,
}


def parse_declared_protocols(entry: Mapping[str, object]) -> list[ProtocolKind]:
    """Extract declared upstream protocols from a model catalog entry."""
    protocols: list[ProtocolKind] = []
    for field_name in ("supported_endpoint_types", "supported_endpoints"):
        declared = entry.get(field_name)
        if not isinstance(declared, list):
            continue
        for raw_endpoint in declared:
            try:
                endpoint = urlsplit(str(raw_endpoint).strip().lower()).path.rstrip("/")
            except ValueError:
                continue
            protocol = _DECLARED_ENDPOINT_PROTOCOLS.get(endpoint)
            if protocol is None and endpoint.startswith("/"):
                protocol = _DECLARED_ENDPOINT_PROTOCOLS.get(f"/v1{endpoint}")
            if protocol is None and endpoint.rsplit(":", 1)[-1] in {
                "generatecontent",
                "streamgeneratecontent",
            }:
                protocol = ProtocolKind.GEMINI
            if protocol is not None and protocol not in protocols:
                protocols.append(protocol)
    return protocols


def non_chat_model_protocol(model_name: str) -> ProtocolKind | None:
    """Infer a non-chat protocol from well-known rerank, embedding, or image names."""
    normalized_name = model_name.strip().lower().rsplit("/", 1)[-1]
    for pattern, protocol in (
        (_RERANK_NAME_RE, ProtocolKind.RERANK),
        (_EMBEDDING_NAME_RE, ProtocolKind.OPENAI_EMBEDDING),
        (_IMAGE_NAME_RE, ProtocolKind.OPENAI_IMAGE),
    ):
        if pattern.search(normalized_name):
            return protocol
    return None


def chat_probe_order(
    model_name: str,
    *,
    declared: Iterable[ProtocolKind] = (),
    native_listing: ProtocolKind | None = None,
) -> tuple[ProtocolKind, ...]:
    """Return deduplicated chat protocols ordered for active upstream probing."""
    normalized_name = model_name.strip().lower().rsplit("/", 1)[-1]
    if normalized_name.startswith("claude"):
        family_protocol: ProtocolKind | None = ProtocolKind.ANTHROPIC
    elif normalized_name.startswith(("gemini", "gemma", "nano-banana")):
        family_protocol = ProtocolKind.GEMINI
    elif normalized_name.startswith(
        ("gpt-", "chatgpt-", "codex")
    ) or _OPENAI_REASONING_NAME_RE.match(normalized_name):
        family_protocol = ProtocolKind.OPENAI_RESPONSES
    else:
        family_protocol = None

    candidates: list[ProtocolKind] = [
        protocol for protocol in declared if protocol in CHAT_PROTOCOLS
    ]
    for hint in (native_listing, family_protocol):
        if hint is not None and hint in CHAT_PROTOCOLS:
            candidates.append(hint)
    candidates.extend(_DEFAULT_CHAT_ORDER)
    return tuple(dict.fromkeys(candidates))


def resolve_declared_protocols(
    model_name: str,
    *,
    pinned: ProtocolKind | None = None,
    declared: Iterable[ProtocolKind] = (),
) -> tuple[ProtocolKind, ...]:
    """Resolve protocols from explicit metadata without chat model-name assumptions."""
    if pinned is not None:
        return (pinned,)
    unique_declared = tuple(dict.fromkeys(declared))
    non_chat_declared = tuple(
        protocol for protocol in NON_CHAT_PROTOCOL_ORDER if protocol in unique_declared
    )
    if non_chat_declared:
        return non_chat_declared
    non_chat_protocol = non_chat_model_protocol(model_name)
    if non_chat_protocol is not None:
        return (non_chat_protocol,)
    return tuple(protocol for protocol in unique_declared if protocol in CHAT_PROTOCOLS)
