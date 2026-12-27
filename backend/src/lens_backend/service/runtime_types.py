from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter
from typing import TYPE_CHECKING, Literal

from fastapi import HTTPException, Response
from lens_gateway.core.model_name_parser import ParsedModelName
from lens_gateway.models.protocols import RoutingStrategy
from lens_gateway.router import RouteTarget
from lens_gateway.router.cooldown import CooldownScope, ErrorCategory
from lens_gateway.router.targets import RetryAction

from lens_backend.models.model_groups import ModelGroup
from lens_backend.persistence.repositories.model_price_repository import BillingSource

if TYPE_CHECKING:
    from lens_backend.service.streaming.capture import StreamCapture

_TimeoutKind = Literal["first_token", "stream_idle"]


@dataclass(slots=True)
class RoutingPlan:
    requested_group_name: str | None
    resolved_group_name: str | None
    requested_group: ModelGroup | None
    resolved_group: ModelGroup | None
    strategy: RoutingStrategy
    route_targets: list[RouteTarget] | None
    use_model_matching: bool
    billing: BillingSource | None = None
    composite: bool = False
    cursor_key: str | None = None
    parsed_model: ParsedModelName | None = None


@dataclass(slots=True)
class UpstreamResult:
    response: Response
    status_code: int
    is_stream: bool = False
    first_token_latency_ms: int = 0
    upstream_model_name: str | None = None
    upstream_gateway: str | None = None
    upstream_provider: str | None = None
    upstream_engine: str | None = None
    input_tokens: int = 0
    image_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    input_cost_usd: float = 0.0
    output_cost_usd: float = 0.0
    total_cost_usd: float = 0.0
    billing_mode: str = "tokens"
    billing_units: int = 0
    request_content: str | None = None
    response_content: str | None = None
    stream_capture: StreamCapture | None = None


@dataclass(slots=True)
class AttemptLog:
    channel_id: str
    channel_name: str
    credential_id: str | None
    credential_name: str
    model_name: str | None
    status_code: int | None
    success: bool
    duration_ms: int
    upstream_gateway: str | None = None
    upstream_provider: str | None = None
    upstream_engine: str | None = None
    upstream_started: bool = False
    error_message: str | None = None
    reasoning_effort: str | None = None


@dataclass(frozen=True, slots=True)
class RequestDeadline:
    started_at: float
    first_token_timeout_seconds: float
    stream_idle_timeout_seconds: float

    def first_token_remaining_seconds(self) -> float | None:
        """Remaining first-token budget from started_at; None means unlimited."""
        if self.first_token_timeout_seconds <= 0:
            return None
        return max(
            self.first_token_timeout_seconds - (perf_counter() - self.started_at),
            0.0,
        )

    def is_first_token_expired(self) -> bool:
        remaining = self.first_token_remaining_seconds()
        return remaining is not None and remaining <= 0

    def stream_chunk_wait_seconds(self, *, has_seen_first_chunk: bool) -> float | None:
        if not has_seen_first_chunk:
            return self.first_token_remaining_seconds()
        return (
            self.stream_idle_timeout_seconds
            if self.stream_idle_timeout_seconds > 0
            else None
        )

    def timeout_message(self, *, kind: _TimeoutKind) -> str:
        if kind == "first_token":
            timeout_seconds = self.first_token_timeout_seconds
            label = self._format_timeout_label(timeout_seconds)
            return f"Gateway first-token timed out after {label}s"
        timeout_seconds = self.stream_idle_timeout_seconds
        label = self._format_timeout_label(timeout_seconds)
        return f"Gateway stream idle timed out after {label}s"

    @staticmethod
    def _format_timeout_label(timeout_seconds: float) -> str:
        if timeout_seconds.is_integer():
            return str(int(timeout_seconds))
        return f"{timeout_seconds:.3f}".rstrip("0").rstrip(".")


class GatewayTimeoutError(TimeoutError):
    """Raised only when a Lens-managed gateway timeout expires."""


class UpstreamRequestError(HTTPException):
    def __init__(
        self,
        status_code: int,
        detail: object,
        *,
        router_status_code: int | None,
        router_error_category: ErrorCategory | None = None,
        router_error_scope: CooldownScope = "model",
        router_retry_action: RetryAction | None = None,
        router_cooldown_seconds: float | None = None,
        error_type: str = "upstream_error",
        skip_route_failure: bool = False,
        stop_fallback: bool = False,
        request_content: str | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.router_status_code = router_status_code
        self.router_error_category = router_error_category
        self.router_error_scope = router_error_scope
        self.router_retry_action = router_retry_action
        self.router_cooldown_seconds = router_cooldown_seconds
        self.error_type = error_type
        self.skip_route_failure = skip_route_failure
        self.stop_fallback = stop_fallback
        self.request_content = request_content


def attempt_logs_to_dicts(attempts: list[AttemptLog]) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for attempt in attempts:
        item = {
            "channel_id": attempt.channel_id,
            "channel_name": attempt.channel_name,
            "credential_id": attempt.credential_id,
            "credential_name": attempt.credential_name,
            "model_name": attempt.model_name,
            "upstream_gateway": attempt.upstream_gateway,
            "upstream_provider": attempt.upstream_provider,
            "upstream_engine": attempt.upstream_engine,
            "status_code": attempt.status_code,
            "success": attempt.success,
            "duration_ms": attempt.duration_ms,
            "upstream_started": attempt.upstream_started,
            "error_message": attempt.error_message,
        }
        if attempt.reasoning_effort is not None:
            item["reasoning_effort"] = attempt.reasoning_effort
        items.append(item)
    return items
