from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from datetime import datetime
from itertools import islice
from tempfile import SpooledTemporaryFile
from typing import BinaryIO

from fastapi import Depends, File, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from lens_backend import __version__
from lens_backend.core.time_zone import load_time_zone
from lens_backend.models.backups import (
    ConfigBackupDump,
    ConfigBackupRequestLog,
    ConfigImportResult,
)
from lens_backend.models.settings import SettingItem
from lens_backend.persistence.backup_store.export_import import (
    iter_backup_logs,
    parse_backup_header,
)
from lens_backend.persistence.editable_settings import canonicalize_editable_settings
from lens_backend.persistence.entities import AdminUserEntity
from lens_backend.service.app_state import app_state
from lens_backend.service.auth import get_current_admin
from lens_backend.service.payload_serialization import json_body_bytes
from lens_backend.service.tasks.model_sync import run_model_group_reconcile

BACKUP_SPOOL_MEMORY_LIMIT_BYTES = 1_048_576
BACKUP_STREAM_CHUNK_BYTES = 65_536
BACKUP_LOG_BATCH_SIZE = 16


class _BackupStreamingResponse(StreamingResponse):
    def __init__(self, backup_file: BinaryIO, headers: dict[str, str]) -> None:
        self.backup_file: BinaryIO = backup_file
        super().__init__(
            _read_backup_file(backup_file),
            media_type="application/json",
            headers=headers,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.backup_file.close()


async def export_settings_bundle(
    include_logs: bool = False,
    include_gateway_api_keys: bool = False,
    _: AdminUserEntity = Depends(get_current_admin),
) -> Response:
    """Export the selected configuration as a downloadable backup."""
    await app_state.request_log_store.statistics.persist_request_log_stats(force=True)
    runtime = await app_state.settings_repo.get_runtime_settings()
    timestamp = datetime.now(load_time_zone(str(runtime["time_zone"]))).strftime(
        "%Y%m%d%H%M%S"
    )
    headers = {
        "content-disposition": f'attachment; filename="lens-backup-{timestamp}.json"',
    }
    async with app_state.backup_store.export_dump(
        lens_version=__version__,
        include_request_logs=include_logs,
        include_gateway_api_keys=include_gateway_api_keys,
    ) as (dump, request_logs):
        exclude = {
            "sites": {
                "__all__": {
                    "credentials": {
                        "__all__": {
                            "rate_multiplier",
                            "rate_observed_at",
                            "rate_last_synced_at",
                            "rate_last_error",
                        }
                    }
                }
            }
        }
        if not include_logs:
            return JSONResponse(
                content=dump.model_dump(mode="json", exclude=exclude),
                headers=headers,
            )

        backup_file = SpooledTemporaryFile(
            max_size=BACKUP_SPOOL_MEMORY_LIMIT_BYTES, mode="w+b"
        )
        try:
            await run_in_threadpool(_write_backup_header, backup_file, dump, exclude)
            first_batch = True
            async for batch in request_logs:
                await run_in_threadpool(
                    _write_backup_log_batch,
                    backup_file,
                    batch,
                    first_batch,
                )
                first_batch = False
            backup_file.write(b"]}")
            headers["content-length"] = str(backup_file.tell())
            backup_file.seek(0)
        except BaseException:
            backup_file.close()
            raise
    return _BackupStreamingResponse(backup_file, headers)


async def import_settings_bundle(
    file: UploadFile = File(...), _: AdminUserEntity = Depends(get_current_admin)
) -> ConfigImportResult:
    """Import configuration from an uploaded backup."""
    try:
        dump = await run_in_threadpool(parse_backup_header, file.file)
        privacy_settings = canonicalize_editable_settings(
            item for item in dump.settings if item.key == "privacy_config"
        )
        if not privacy_settings:
            current = (await app_state.settings_repo.get_runtime_settings())[
                "privacy_config"
            ]
            dump.settings.append(
                SettingItem(key="privacy_config", value=current.model_dump_json())
            )

        async def request_logs() -> AsyncIterator[ConfigBackupRequestLog]:
            logs = iter_backup_logs(file.file)
            while batch := await run_in_threadpool(_read_backup_log_batch, logs):
                for log in batch:
                    yield log

        result = await app_state.backup_store.import_dump(dump, request_logs())
    finally:
        await file.close()

    app_state.settings_repo.invalidate_settings_cache()
    app_state.apply_router_settings(
        await app_state.settings_repo.get_runtime_settings()
    )
    await run_model_group_reconcile(app_state)
    return result


def _write_backup_header(
    backup_file: BinaryIO,
    dump: ConfigBackupDump,
    exclude: dict[str, object],
) -> None:
    content = dump.model_dump(mode="json", exclude={**exclude, "request_logs": True})
    backup_file.write(json_body_bytes(content)[:-1])
    backup_file.write(b',"request_logs":[')


def _write_backup_log_batch(
    backup_file: BinaryIO,
    logs: list[ConfigBackupRequestLog],
    first_log: bool,
) -> None:
    for log in logs:
        if not first_log:
            backup_file.write(b",")
        backup_file.write(json_body_bytes(log.model_dump(mode="json")))
        first_log = False


def _read_backup_file(backup_file: BinaryIO) -> Iterator[bytes]:
    while chunk := backup_file.read(BACKUP_STREAM_CHUNK_BYTES):
        yield chunk


def _read_backup_log_batch(
    logs: Iterator[ConfigBackupRequestLog],
) -> list[ConfigBackupRequestLog]:
    return list(islice(logs, BACKUP_LOG_BATCH_SIZE))
