"""Restore authorized placeholders without buffering complete responses."""

import codecs
import json
import re
from collections.abc import AsyncIterator

from lens_gateway.core.privacy_context import PrivacyContext
from lens_gateway.core.privacy_rules import MAX_PRIVACY_TEXT_LENGTH, PrivacyError
from lens_gateway.core.privacy_stream import (
    PrivacyStreamRestorer,
)
from lens_gateway.models.protocols import ProtocolKind

from lens_backend.service.streaming.capture import StreamCapture


async def restore_privacy_stream(
    stream: AsyncIterator[bytes],
    context: PrivacyContext,
    protocol: ProtocolKind,
    capture: StreamCapture,
    *,
    ndjson: bool,
) -> AsyncIterator[bytes]:
    restorer = PrivacyStreamRestorer(context, protocol)
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    buffer = ""

    def encode(payload: dict[str, object], prefix: list[str]) -> bytes:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        return (
            (text + "\n") if ndjson else "\n".join([*prefix, "data: " + text]) + "\n\n"
        ).encode()

    def drain() -> bytes:
        frames = b"".join(
            encode(payload, ["event: " + payload["type"]] if "type" in payload else [])
            for payload in restorer.flushed
        )
        restorer.flushed.clear()
        return frames

    async def frame(raw: str) -> bytes:
        if len(raw) > MAX_PRIVACY_TEXT_LENGTH:
            raise PrivacyError("Privacy stream event limit exceeded")
        if ndjson:
            data = raw.strip()
            prefix: list[str] = []
        else:
            lines = raw.splitlines()
            data = "\n".join(
                line[5:].lstrip(" ") for line in lines if line.startswith("data:")
            )
            prefix = [line for line in lines if not line.startswith("data:")]
        ending = "\n" if ndjson else "\n\n"
        if not data:
            return (raw + ending).encode()
        if data == "[DONE]":
            restorer.complete()
            return drain() + (raw + ending).encode()
        try:
            payload = json.loads(data)
        except ValueError as exc:
            raise PrivacyError("Invalid JSON in privacy response stream") from exc
        if not isinstance(payload, dict):
            raise PrivacyError("Invalid privacy response stream event")
        try:
            restored = restorer.payload(payload, copy_payload=False)
        except Exception as exc:
            raise PrivacyError("Privacy response event could not be restored") from exc
        return drain() + encode(restored, prefix)

    try:
        async for chunk in stream:
            buffer += decoder.decode(chunk)
            while True:
                delimiter = re.search(r"\r?\n" if ndjson else r"\r?\n\r?\n", buffer)
                if delimiter is None:
                    break
                raw, buffer = buffer[: delimiter.start()], buffer[delimiter.end() :]
                yield await frame(raw)
            if len(buffer) > MAX_PRIVACY_TEXT_LENGTH:
                raise PrivacyError("Privacy stream event limit exceeded")
        buffer += decoder.decode(b"", final=True)
        if buffer.strip():
            yield await frame(buffer)
        restorer.complete()
        if restorer.flushed:
            yield drain()
    except (PrivacyError, UnicodeError) as exc:
        capture.skip_route_failure = True
        context.status = "restoration_error"
        raise PrivacyError("Privacy response stream could not be restored") from exc
    finally:
        restorer.pending.clear()
        restorer.blocks.clear()
        restorer.response_templates.clear()
