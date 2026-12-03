from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from datetime import datetime
from itertools import islice
from tempfile import SpooledTemporaryFile
from typing import Any, BinaryIO

from fastapi import Depends, File, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from app import __version__
from app.core.config import settings
from app.models.privacy import PrivacyConfig
from app.models.settings import SettingItem
from app.persistence.editable_settings import canonicalize_editable_settings

from ....core.time_zone import load_time_zone
from ....models.backups import (
    ConfigBackupDump,
    ConfigBackupRequestLog,
    ConfigImportResult,
)
from ....persistence.backup_store.export_import import (
    iter_backup_logs,
    parse_backup_header,
)
from ..app_state import app_state
from ..auth import get_current_admin
from ..privacy_context import PrivacyContext
from ..streaming.privacy_content import clean_privacy_stream_log
from ..tasks.model_group_reconcile import run_model_group_reconcile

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
    _: Any = Depends(get_current_admin),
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
                    runtime["privacy_config"],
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
    file: UploadFile = File(...), _: Any = Depends(get_current_admin)
) -> ConfigImportResult:
    """Import configuration from an uploaded backup."""
    try:
        dump, protocols = await run_in_threadpool(parse_backup_header, file.file)
        privacy_settings = canonicalize_editable_settings(
            item for item in dump.settings if item.key == "privacy_config"
        )
        current = (await app_state.settings_repo.get_runtime_settings())[
            "privacy_config"
        ]
        imported = next(
            (
                PrivacyConfig.model_validate_json(item.value)
                for item in privacy_settings
                if item.key == "privacy_config"
            ),
            None,
        )
        if imported is None:
            imported = current
            dump.settings.append(
                SettingItem(key="privacy_config", value=imported.model_dump_json())
            )

        async def request_logs() -> AsyncIterator[ConfigBackupRequestLog]:
            logs = iter_backup_logs(file.file, protocols)
            while batch := await run_in_threadpool(
                _read_clean_backup_log_batch, logs, current, imported
            ):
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
    exclude: dict[str, Any],
) -> None:
    content = dump.model_dump(mode="json", exclude={**exclude, "request_logs": True})
    backup_file.write(JSONResponse(content=content).body[:-1])
    backup_file.write(b',"request_logs":[')


def _write_backup_log_batch(
    backup_file: BinaryIO,
    logs: list[ConfigBackupRequestLog],
    privacy_config: PrivacyConfig,
    first_log: bool,
) -> None:
    for log in logs:
        _clean_backup_log(log, privacy_config)
        if not first_log:
            backup_file.write(b",")
        backup_file.write(JSONResponse(content=log.model_dump(mode="json")).body)
        first_log = False


def _read_backup_file(backup_file: BinaryIO) -> Iterator[bytes]:
    while chunk := backup_file.read(BACKUP_STREAM_CHUNK_BYTES):
        yield chunk


def _read_clean_backup_log_batch(
    logs: Iterator[ConfigBackupRequestLog],
    current: PrivacyConfig,
    imported: PrivacyConfig,
) -> list[ConfigBackupRequestLog]:
    batch = list(islice(logs, BACKUP_LOG_BATCH_SIZE))
    for log in batch:
        _clean_backup_log(log, current)
        _clean_backup_log(log, imported)
    return batch


def _clean_backup_log(log: ConfigBackupRequestLog, config: PrivacyConfig) -> None:
    if config.enabled:
        context = PrivacyContext(
            config.model_copy(update={"action": "mask"}), settings.auth_secret_key
        )
        for text in (
            log.request_content,
            log.response_content,
            log.error_message,
            *(attempt.error_message for attempt in log.attempts),
        ):
            if context.clean_log(text, collect_values=True) == (
                "[privacy content unavailable]"
            ):
                log.request_content = log.response_content = log.error_message = (
                    "[privacy content unavailable]"
                )
                for attempt in log.attempts:
                    attempt.error_message = "[privacy content unavailable]"
                break
        log.request_content = context.clean_log(log.request_content)
        if log.is_stream and log.response_content:
            log.response_content = (
                clean_privacy_stream_log(log.response_content, log.protocol, context)
                if log.success
                else "[privacy incomplete stream content omitted]"
            )
        else:
            log.response_content = context.clean_log(log.response_content)
        log.error_message = context.clean_log(log.error_message)
        for attempt in log.attempts:
            attempt.error_message = context.clean_log(attempt.error_message)
