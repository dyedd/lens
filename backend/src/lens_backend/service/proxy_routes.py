from __future__ import annotations

import json

from fastapi import Depends, HTTPException, Request, Response
from lens_gateway.converters import can_reach_protocol
from lens_gateway.core.errors import InvalidInputError
from lens_gateway.models.model_groups import ModelGroupItemState
from lens_gateway.models.protocols import ProtocolKind
from starlette.datastructures import UploadFile

from lens_backend.models.gateway_keys import GatewayApiKey
from lens_backend.models.model_groups import ModelGroupView
from lens_backend.service.app_state import app_state
from lens_backend.service.auth import (
    gateway_key_allows_model,
    get_current_gateway_key,
)
from lens_backend.service.proxy.proxy_flow import proxy_protocol

ALL_MODEL_LIST_PROTOCOLS: frozenset[ProtocolKind] = frozenset(ProtocolKind)


async def _read_json_object(request: Request, body_name: str) -> dict[str, object]:
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(
            status_code=400,
            detail=f"{body_name} request body must be a JSON object",
        )
    return body


def _strip_jev_stream(body: dict[str, object]) -> dict[str, object]:
    stream = body.pop("stream", None)
    if stream:
        raise HTTPException(
            status_code=400, detail="Jev requests do not support streaming"
        )
    return body


def _parse_jev_multipart_request(raw_request: object) -> dict[str, object]:
    if not isinstance(raw_request, str):
        raise HTTPException(
            status_code=400,
            detail="Jev multipart request must include a JSON request part",
        )
    try:
        body = json.loads(raw_request)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=400,
            detail="Jev multipart request part must be valid JSON",
        ) from exc
    if not isinstance(body, dict):
        raise HTTPException(
            status_code=400, detail="Jev request body must be a JSON object"
        )
    return _strip_jev_stream(body)


def _validate_jev_multipart_assets(
    body: dict[str, object], file_names: list[str]
) -> None:
    if not file_names:
        raise HTTPException(
            status_code=400,
            detail="Jev multipart request requires at least one image part",
        )
    assets = body.get("assets")
    if not isinstance(assets, dict):
        raise HTTPException(
            status_code=400,
            detail="Jev multipart request requires assets for image parts",
        )
    referenced: list[str] = []
    for asset in assets.values():
        if not isinstance(asset, dict):
            raise HTTPException(status_code=400, detail="Jev assets must be objects")
        part = asset.get("part")
        if part is None:
            continue
        if not isinstance(part, str) or not part.strip():
            raise HTTPException(
                status_code=400,
                detail="Jev asset part must be a non-empty string",
            )
        referenced.append(part.strip())
    if sorted(referenced) != sorted(file_names) or len(set(referenced)) != len(
        referenced
    ):
        raise HTTPException(
            status_code=400,
            detail="Jev image parts must match asset part references one-to-one",
        )


async def _read_jev_multipart(
    request: Request,
) -> tuple[dict[str, object], list[tuple[str, tuple[str, bytes, str]]]]:
    async with request.form() as form:
        items = list(form.multi_items())
        if not items or items[0][0] != "request" or isinstance(items[0][1], UploadFile):
            raise HTTPException(
                status_code=400,
                detail="Jev multipart request must start with a JSON request part",
            )
        body = _parse_jev_multipart_request(items[0][1])
        files: list[tuple[str, tuple[str, bytes, str]]] = []
        file_names: list[str] = []
        seen: set[str] = set()
        for name, value in items[1:]:
            if not isinstance(value, UploadFile):
                raise HTTPException(
                    status_code=400,
                    detail=f"Unexpected Jev multipart field: {name}",
                )
            clean_name = name.strip()
            if not clean_name:
                raise HTTPException(
                    status_code=400,
                    detail="Jev multipart image part name cannot be empty",
                )
            if clean_name in seen:
                raise HTTPException(
                    status_code=400,
                    detail=f"Duplicate Jev multipart image part: {clean_name}",
                )
            seen.add(clean_name)
            file_names.append(clean_name)
            files.append(
                (
                    clean_name,
                    (
                        value.filename or clean_name,
                        await value.read(),
                        value.content_type or "application/octet-stream",
                    ),
                )
            )
    _validate_jev_multipart_assets(body, file_names)
    return body, files


async def _proxy_json_request(
    request: Request,
    gateway_key: GatewayApiKey,
    *,
    protocol: ProtocolKind,
    body_name: str,
    strip_stream: bool = False,
    path_suffix: str | None = None,
) -> Response:
    body = await _read_json_object(request, body_name)
    if strip_stream:
        body.pop("stream", None)
    return await proxy_protocol(
        protocol,
        body,
        gateway_key,
        request.headers.get("user-agent"),
        request.headers,
        path_suffix=path_suffix,
    )


def _promote_anthropic_system_messages(body: dict[str, object]) -> dict[str, object]:
    messages = body.get("messages")
    if not isinstance(messages, list):
        raise InvalidInputError("Anthropic request messages must be an array")

    system_blocks: list[object] | None = None
    messages_without_system: list[object] = []
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "system":
            messages_without_system.append(message)
            continue
        if system_blocks is None:
            system = body.get("system")
            if system is None or system == "":
                system_blocks = []
            elif isinstance(system, str):
                system_blocks = [{"type": "text", "text": system}]
            elif isinstance(system, list):
                system_blocks = list(system)
            else:
                raise InvalidInputError("Anthropic system must be a string or array")
        content = message.get("content")
        if isinstance(content, str):
            system_blocks.append({"type": "text", "text": content})
        elif isinstance(content, list):
            system_blocks.extend(content)
        else:
            raise InvalidInputError(
                "Anthropic message content must be a string or array"
            )

    if system_blocks is None:
        return body
    return {**body, "system": system_blocks, "messages": messages_without_system}


async def proxy_openai_chat(
    request: Request, gateway_key: GatewayApiKey = Depends(get_current_gateway_key)
) -> Response:
    """Proxy an authenticated OpenAI chat completion request."""
    return await _proxy_json_request(
        request,
        gateway_key,
        protocol=ProtocolKind.OPENAI_CHAT,
        body_name="Chat completion",
    )


async def proxy_openai_responses(
    request: Request, gateway_key: GatewayApiKey = Depends(get_current_gateway_key)
) -> Response:
    """Proxy an authenticated OpenAI Responses request."""
    return await _proxy_json_request(
        request,
        gateway_key,
        protocol=ProtocolKind.OPENAI_RESPONSES,
        body_name="Responses",
    )


async def proxy_anthropic_messages(
    request: Request, gateway_key: GatewayApiKey = Depends(get_current_gateway_key)
) -> Response:
    """Proxy an authenticated Anthropic Messages request."""
    body = _promote_anthropic_system_messages(
        await _read_json_object(request, "Anthropic messages")
    )
    return await proxy_protocol(
        ProtocolKind.ANTHROPIC,
        body,
        gateway_key,
        request.headers.get("user-agent"),
        request.headers,
    )


async def proxy_openai_embeddings(
    request: Request, gateway_key: GatewayApiKey = Depends(get_current_gateway_key)
) -> Response:
    """Proxy an authenticated OpenAI embeddings request without streaming."""
    return await _proxy_json_request(
        request,
        gateway_key,
        protocol=ProtocolKind.OPENAI_EMBEDDING,
        body_name="Embeddings",
        strip_stream=True,
    )


async def proxy_rerank(
    request: Request, gateway_key: GatewayApiKey = Depends(get_current_gateway_key)
) -> Response:
    """Proxy an authenticated rerank request without streaming."""
    return await _proxy_json_request(
        request,
        gateway_key,
        protocol=ProtocolKind.RERANK,
        body_name="Rerank",
        strip_stream=True,
    )


async def proxy_jev_systemone(
    request: Request, gateway_key: GatewayApiKey = Depends(get_current_gateway_key)
) -> Response:
    """Proxy an authenticated TypeSafe System One request."""
    content_type = (
        request.headers.get("content-type", "").partition(";")[0].strip().lower()
    )
    multipart_files: list[tuple[str, tuple[str, bytes, str]]] | None = None
    if content_type == "multipart/form-data":
        body, multipart_files = await _read_jev_multipart(request)
    else:
        body = _strip_jev_stream(await _read_json_object(request, "Jev"))
    return await proxy_protocol(
        ProtocolKind.JEV,
        body,
        gateway_key,
        request.headers.get("user-agent"),
        request.headers,
        multipart_files=multipart_files,
    )


async def proxy_openai_image_generations(
    request: Request, gateway_key: GatewayApiKey = Depends(get_current_gateway_key)
) -> Response:
    """Proxy an authenticated OpenAI image generation request."""
    return await _proxy_json_request(
        request,
        gateway_key,
        protocol=ProtocolKind.OPENAI_IMAGE,
        body_name="Image generations",
        path_suffix="images/generations",
    )


async def proxy_openai_image_edits(
    request: Request, gateway_key: GatewayApiKey = Depends(get_current_gateway_key)
) -> Response:
    """Forward an authenticated JSON or multipart image-edit request."""
    content_type = request.headers.get("content-type", "").partition(";")[0].strip()
    if content_type.lower() == "application/json":
        return await _proxy_json_request(
            request,
            gateway_key,
            protocol=ProtocolKind.OPENAI_IMAGE,
            body_name="Image edits",
            path_suffix="images/edits",
        )
    async with request.form() as form:
        fields: dict[str, object] = {}
        files: list[tuple[str, tuple[str, bytes, str]]] = []
        for field_name, value in form.multi_items():
            if isinstance(value, UploadFile):
                files.append(
                    (
                        field_name,
                        (
                            value.filename or field_name,
                            await value.read(),
                            value.content_type or "application/octet-stream",
                        ),
                    )
                )
            else:
                fields[field_name] = value
    if "stream" in fields:
        stream = fields["stream"].strip().lower()
        if stream not in {"true", "false"}:
            raise HTTPException(
                status_code=400, detail="Image edits stream must be true or false"
            )
        fields["stream"] = stream == "true"
    return await proxy_protocol(
        ProtocolKind.OPENAI_IMAGE,
        fields,
        gateway_key,
        request.headers.get("user-agent"),
        request.headers,
        path_suffix="images/edits",
        multipart_files=files,
    )


def build_openai_models_payload(
    groups: list[ModelGroupView],
    gateway_key: GatewayApiKey,
    protocols: frozenset[ProtocolKind] | set[ProtocolKind],
) -> dict[str, object]:
    names = _filtered_group_names(groups, gateway_key, protocols)
    return {
        "object": "list",
        "data": [
            {
                "id": name,
                "object": "model",
                "created": 0,
                "owned_by": "lens",
            }
            for name in names
        ],
    }


def build_gemini_models_payload(
    groups: list[ModelGroupView], gateway_key: GatewayApiKey
) -> dict[str, object]:
    names = _filtered_group_names(groups, gateway_key, {ProtocolKind.GEMINI})
    return {
        "models": [
            {
                "name": f"models/{name}",
                "baseModelId": name,
                "version": "001",
                "displayName": name,
                "supportedGenerationMethods": [
                    "generateContent",
                    "streamGenerateContent",
                ],
            }
            for name in names
        ]
    }


def _filtered_group_names(
    groups: list[ModelGroupView],
    gateway_key: GatewayApiKey,
    protocols: frozenset[ProtocolKind] | set[ProtocolKind],
) -> list[str]:
    group_by_id = {group.id: group for group in groups}
    requested_protocols = frozenset(protocols)

    def has_ready_item(group: ModelGroupView) -> bool:
        target = (
            group_by_id.get(group.route_group_id) if group.route_group_id else group
        )
        if not target:
            return False
        members = [*target.items, *target.route_models]
        for entry in target.route_entries or []:
            if entry.kind == "group" and entry.enabled:
                members.extend(group_by_id[entry.group_id].items)
        return any(
            item.state == ModelGroupItemState.READY
            and item.protocol is not None
            and any(
                can_reach_protocol(item.protocol, protocol)
                for protocol in requested_protocols
            )
            for item in members
        )

    return sorted(
        {
            group.name.strip()
            for group in groups
            if group.name.strip()
            and set(group.client_protocols) & requested_protocols
            and has_ready_item(group)
            and gateway_key_allows_model(gateway_key, group.name)
        }
    )


async def list_gateway_models(
    gateway_key: GatewayApiKey = Depends(get_current_gateway_key),
) -> dict[str, object]:
    """List model groups visible to the gateway key in the requested API format."""
    groups = await app_state.group_repo.list_groups()
    return build_openai_models_payload(groups, gateway_key, ALL_MODEL_LIST_PROTOCOLS)


async def list_gemini_models(
    gateway_key: GatewayApiKey = Depends(get_current_gateway_key),
) -> dict[str, object]:
    """List Gemini-compatible model groups visible to the gateway key."""
    groups = await app_state.group_repo.list_groups()
    return build_gemini_models_payload(groups, gateway_key)


async def proxy_gemini_generate_content(
    request: Request,
    model_name: str,
    gateway_key: GatewayApiKey = Depends(get_current_gateway_key),
) -> Response:
    body = await _read_json_object(request, "Gemini generateContent")
    body["model"] = model_name
    body["stream"] = request.url.path.endswith(":streamGenerateContent")
    return await proxy_protocol(
        ProtocolKind.GEMINI,
        body,
        gateway_key,
        request.headers.get("user-agent"),
        request.headers,
    )
