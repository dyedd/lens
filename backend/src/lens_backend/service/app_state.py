from __future__ import annotations

import asyncio
import json
import logging
from collections import OrderedDict, deque
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from functools import partial
from threading import Lock
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI
from lens_gateway.core.errors import ModelDiscoveryError
from lens_gateway.models.protocols import ChannelModelSyncStatus
from lens_gateway.router import GatewayRouter
from lens_gateway.router.cooldown import CooldownPolicy

from lens_backend.core.auth import validate_auth_secret_key
from lens_backend.core.config import settings
from lens_backend.core.db import create_engine, create_session_factory
from lens_backend.core.time_zone import load_time_zone
from lens_backend.cronjob_runner import CronjobRunner
from lens_backend.models.settings import RuntimeSettings
from lens_backend.persistence.backup_store import BackupStore
from lens_backend.persistence.channel_store import ChannelStore
from lens_backend.persistence.cronjob_store import CronjobSpec, CronjobStore
from lens_backend.persistence.repositories import (
    AdminRepository,
    GatewayApiKeyRepository,
    ModelGroupRepository,
    ModelPriceRepository,
    ModelSyncRunRepository,
    RequestLogRepository,
    SettingsRepository,
    SiteCredentialRateRepository,
)
from lens_backend.service.app_context import app_state as app_state
from lens_backend.service.app_context import bind_app_state as bind_app_state
from lens_backend.service.app_context import (
    get_current_app_state as get_current_app_state,
)
from lens_backend.service.app_context import reset_app_state as reset_app_state
from lens_backend.service.request_support import RequestCancellation
from lens_backend.service.tasks.credential_rate_tasks import (
    sync_all_site_credential_rates,
)
from lens_backend.service.tasks.litellm_sync_tasks import sync_litellm_metadata
from lens_backend.service.tasks.model_sync import (
    run_model_group_reconcile,
    sync_channel_models,
)
from lens_backend.service.tasks.version_check import sync_version

TASK_REQUEST_LOG_PRUNE = "request_log_prune"
TASK_MODEL_PRICE_SYNC = "model_price_sync"
TASK_REQUEST_LOG_STATS_PERSIST = "request_log_stats_persist"
TASK_VERSION_CHECK = "version_check"
TASK_CHANNEL_MODEL_SYNC = "channel_model_sync"
TASK_CREDENTIAL_RATE_SYNC = "credential_rate_sync"

CRONJOB_SPECS = (
    CronjobSpec(
        id=TASK_REQUEST_LOG_PRUNE,
        name="请求日志清理",
        description="按日志保留天数清理过期请求日志",
        default_interval_hours=1,
    ),
    CronjobSpec(
        id=TASK_MODEL_PRICE_SYNC,
        name="模型价格同步",
        description="从 LiteLLM 同步模型价格",
        default_interval_hours=24,
    ),
    CronjobSpec(
        id=TASK_REQUEST_LOG_STATS_PERSIST,
        name="请求日志统计落库",
        description="归档请求日志统计数据",
        default_interval_hours=1,
    ),
    CronjobSpec(
        id=TASK_VERSION_CHECK,
        name="版本检测",
        description="从文档站检测已发布的新版本",
        default_interval_hours=24,
    ),
    CronjobSpec(
        id=TASK_CHANNEL_MODEL_SYNC,
        name="渠道模型同步",
        description="核对启用渠道的已保存模型，移除上游已下线项并更新模型组",
        default_interval_hours=24,
    ),
    CronjobSpec(
        id=TASK_CREDENTIAL_RATE_SYNC,
        name="凭据倍率同步",
        description="同步 Sub2API 有效倍率与 NewAPI 分组参考倍率",
        default_interval_hours=24,
    ),
)

logger = logging.getLogger(__name__)


class AppState:
    def __init__(self) -> None:
        self.http = self._create_http_client()
        self._proxy_http_clients: dict[str, httpx.AsyncClient] = {}
        self.login_attempts_by_client: OrderedDict[str, deque[float]] = OrderedDict()
        self.login_attempts_lock = Lock()
        self.active_requests: dict[int, RequestCancellation] = {}
        self.engine = create_engine(settings.database_url)
        self.session_factory = create_session_factory(self.engine)
        self.admin_repo = AdminRepository(self.session_factory)
        self.settings_repo = SettingsRepository(self.session_factory)
        self.gateway_api_key_repo = GatewayApiKeyRepository(self.session_factory)
        self.channel_store = ChannelStore(self.session_factory)
        self.group_repo = ModelGroupRepository(self.session_factory, self.channel_store)
        self.model_price_repo = ModelPriceRepository(self.session_factory)
        self.model_sync_run_repo = ModelSyncRunRepository(self.session_factory)
        self.site_credential_rate_repo = SiteCredentialRateRepository(
            self.session_factory
        )
        self.request_log_store = RequestLogRepository(
            self.session_factory,
            settings_repo=self.settings_repo,
            gateway_key_repo=self.gateway_api_key_repo,
        )

        self.cronjob_store = CronjobStore(self.session_factory)
        self.backup_store = BackupStore(self.session_factory)
        self.router = GatewayRouter()
        self.cronjob_runner = CronjobRunner(
            store=self.cronjob_store,
            specs=CRONJOB_SPECS,
            handlers={
                TASK_REQUEST_LOG_PRUNE: self.request_log_store.maintenance.prune_request_logs,
                TASK_MODEL_PRICE_SYNC: partial(sync_litellm_metadata, self),
                TASK_REQUEST_LOG_STATS_PERSIST: self.request_log_store.statistics.persist_request_log_stats,
                TASK_VERSION_CHECK: partial(sync_version, self),
                TASK_CHANNEL_MODEL_SYNC: self._sync_channel_models,
                TASK_CREDENTIAL_RATE_SYNC: partial(
                    sync_all_site_credential_rates, self
                ),
            },
            time_zone_provider=self._runtime_time_zone,
            logger=logger,
        )

    def apply_router_settings(self, runtime: RuntimeSettings) -> None:
        self.router.configure(
            health_scoring_enabled=runtime["health_scoring_enabled"],
            health_window_seconds=runtime["health_window_seconds"],
            health_penalty_weight=runtime["health_penalty_weight"],
            health_min_samples=runtime["health_min_samples"],
            routing_environment_signature=(
                runtime["proxy_url"],
                json.dumps(
                    runtime["upstream_headers_config"].model_dump(mode="json"),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            ),
            cooldown_policy=CooldownPolicy(
                failure_threshold=runtime["circuit_breaker_threshold"],
                failure_window_seconds=runtime[
                    "circuit_breaker_failure_window_seconds"
                ],
                timeout_threshold=runtime["circuit_breaker_timeout_threshold"],
                network_threshold=runtime["circuit_breaker_network_threshold"],
                server_cooldown_seconds=runtime["circuit_breaker_cooldown"],
                auth_cooldown_seconds=runtime["circuit_breaker_auth_cooldown"],
                not_found_cooldown_seconds=runtime[
                    "circuit_breaker_not_found_cooldown"
                ],
                rate_limit_cooldown_seconds=runtime[
                    "circuit_breaker_rate_limit_cooldown"
                ],
                timeout_cooldown_seconds=runtime["circuit_breaker_timeout_cooldown"],
                network_cooldown_seconds=runtime["circuit_breaker_network_cooldown"],
                backoff_multiplier=runtime["circuit_breaker_backoff_multiplier"],
                max_cooldown_seconds=runtime["circuit_breaker_max_cooldown"],
                escalate_threshold=runtime["circuit_breaker_escalate_threshold"],
                escalate_window_seconds=runtime[
                    "circuit_breaker_escalate_window_seconds"
                ],
                detection_rules=runtime["cooldown_detection_rules"],
            ),
            affinity_seconds=runtime["failover_affinity_seconds"],
        )

    @staticmethod
    def _create_http_client(proxy_url: str | None = None) -> httpx.AsyncClient:
        limits = httpx.Limits(
            max_connections=settings.max_connections,
            max_keepalive_connections=settings.max_keepalive_connections,
        )
        if proxy_url:
            return httpx.AsyncClient(
                proxy=proxy_url,
                timeout=None,
                limits=limits,
                trust_env=False,
            )
        return httpx.AsyncClient(timeout=None, limits=limits, trust_env=False)

    def get_http_client(self, proxy_url: str | None) -> httpx.AsyncClient:
        proxy_cache_key = (proxy_url or "").strip()
        if not proxy_cache_key:
            return self.http

        client = self._proxy_http_clients.get(proxy_cache_key)
        if client is None or client.is_closed:
            client = self._create_http_client(proxy_cache_key)
            self._proxy_http_clients[proxy_cache_key] = client
        return client

    async def close_http_clients(self) -> None:
        clients = (self.http, *self._proxy_http_clients.values())
        self._proxy_http_clients.clear()
        for client in clients:
            if not client.is_closed:
                await client.aclose()

    async def _runtime_time_zone(self) -> ZoneInfo:
        runtime = await self.settings_repo.get_runtime_settings()
        return load_time_zone(str(runtime["time_zone"]))

    async def _sync_channel_models(self) -> None:
        run = await sync_channel_models(self)
        failed_items = [
            item for item in run.items if item.status == ChannelModelSyncStatus.FAILED
        ]
        if failed_items:
            targets = list(
                dict.fromkeys(
                    f"{item.site_name}/{item.credential_name or item.credential_id}"
                    for item in failed_items
                )
            )
            preview = ", ".join(targets[:5])
            if len(targets) > 5:
                preview = f"{preview} (+{len(targets) - 5} more)"
            first_error = next((item.error for item in failed_items if item.error), "")
            message = f"Channel model sync failed for {preview}"
            if first_error:
                message = f"{message}: {first_error}"
            raise ModelDiscoveryError(message)


async def _startup_app_state(state: AppState) -> None:
    validate_auth_secret_key(settings.auth_secret_key)
    load_time_zone(None)
    if state.http.is_closed:
        state.http = state._create_http_client()
    state.apply_router_settings(await state.settings_repo.get_runtime_settings())
    await state.request_log_store.maintenance.fail_running_request_logs()
    await run_model_group_reconcile(state, should_raise=True)


@asynccontextmanager
async def _managed_lifespan(state: AppState) -> AsyncIterator[None]:
    async with AsyncExitStack() as cleanup:
        cleanup.push_async_callback(state.engine.dispose)
        cleanup.push_async_callback(state.close_http_clients)
        await _startup_app_state(state)
        cleanup.push_async_callback(state.cronjob_runner.stop)
        await state.cronjob_runner.start()
        # On Windows, Uvicorn handles Ctrl+C with a cancelled lifespan receive loop.
        with suppress(asyncio.CancelledError):
            yield


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    state = getattr(app.state, "app_state", None)
    if state is None:
        state = AppState()
        app.state.app_state = state
    token = bind_app_state(state)
    try:
        async with _managed_lifespan(state):
            yield
    finally:
        reset_app_state(token)
