"""Measure request timing, enforce gateway limits, and track request cancellation."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from time import perf_counter

import anyio
from lens_gateway.core.errors import RequestCancelledError

from lens_backend.service.runtime_types import GatewayTimeoutError


@dataclass(slots=True)
class RequestCancellation:
    is_cancelled: bool = False
    _scope: anyio.CancelScope | None = None

    def cancel(self) -> None:
        self.is_cancelled = True
        if self._scope is not None:
            self._scope.cancel()

    @contextmanager
    def watch(self) -> Iterator[None]:
        if self.is_cancelled:
            raise RequestCancelledError()
        with anyio.CancelScope() as scope:
            self._scope = scope
            try:
                yield
            finally:
                self._scope = None
        if self.is_cancelled:
            raise RequestCancelledError()


def elapsed_ms(started_at: float) -> int:
    return max(int((perf_counter() - started_at) * 1000), 0)


@asynccontextmanager
async def gateway_timeout_scope(
    wait: float | None, *, timeout_message: str
) -> AsyncIterator[None]:
    """Bound a critical section without rewriting unrelated TimeoutError values."""
    if wait is None:
        yield
        return
    if wait <= 0:
        raise GatewayTimeoutError(timeout_message)
    timeout_scope = asyncio.timeout(wait)
    try:
        async with timeout_scope:
            yield
    except TimeoutError as exc:
        if not timeout_scope.expired():
            raise
        raise GatewayTimeoutError(timeout_message) from exc


def request_body_too_large_message(size: int, limit: int) -> str | None:
    bounded_limit = max(int(limit), 0)
    if bounded_limit <= 0 or size <= bounded_limit:
        return None
    return (
        f"Request body is {size} bytes, exceeds Lens limit "
        f"{bounded_limit} bytes. Split the context or increase "
        "the maximum request body size in Settings."
    )
