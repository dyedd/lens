"""Request log queries, writes, and statistics."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lens_backend.persistence.repositories.request_log.attribution import (
    RequestLogAttribution,
)
from lens_backend.persistence.repositories.request_log.overview import (
    RequestLogOverview,
)
from lens_backend.persistence.repositories.request_log.query import (
    RequestLogHydrator,
    RequestLogQueries,
)
from lens_backend.persistence.repositories.request_log.statistics import (
    RequestLogStatistics,
)
from lens_backend.persistence.repositories.request_log.types import (
    GatewayKeyPort,
    SettingsPort,
)
from lens_backend.persistence.repositories.request_log.write import (
    RequestLogCommands,
    RequestLogMaintenance,
)

__all__ = ["RequestLogRepository"]


class RequestLogRepository:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings_repo: SettingsPort,
        gateway_key_repo: GatewayKeyPort,
    ) -> None:
        hydrator = RequestLogHydrator(gateway_key_repo)
        statistics = RequestLogStatistics(session_factory, settings_repo)
        self.commands = RequestLogCommands(session_factory, gateway_key_repo)
        self.queries = RequestLogQueries(
            session_factory,
            settings_repo,
            gateway_key_repo,
            hydrator,
        )
        self.maintenance = RequestLogMaintenance(
            session_factory, settings_repo, statistics
        )
        self.overview = RequestLogOverview(session_factory, settings_repo, statistics)
        self.statistics = statistics
        self.attribution = RequestLogAttribution(self.overview)
