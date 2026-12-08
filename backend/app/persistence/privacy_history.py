"""Encrypted shared storage for rule privacy sessions and references."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
from collections.abc import AsyncIterator, Sequence
from collections.abc import Set as AbstractSet
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import delete, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.privacy_rules import MAX_PRIVACY_MATCHES, REQUEST_MAPPING_MAX_BYTES

from .entities import SettingEntity
from .privacy_history_entities import (
    PrivacyHistoryMappingEntity,
    PrivacyHistoryReferenceEntity,
    PrivacyHistorySessionEntity,
)

PrivacyHistoryKind = Literal["response", "signature"]
HISTORY_LOCK_KEY = "privacy_history_capacity_lock"
HISTORY_MAX_SESSIONS = 256
HISTORY_MAX_REFERENCES_PER_SESSION = MAX_PRIVACY_MATCHES
HISTORY_MAX_BYTES = 16_000_000
HISTORY_TTL = timedelta(days=7)
HISTORY_TOUCH_INTERVAL = timedelta(hours=1)
HISTORY_STALE_PRUNE_INTERVAL = timedelta(minutes=1)
HISTORY_ROW_BYTES = 256


class PrivacyHistoryUnavailableError(Exception):
    """Raised when persisted privacy history cannot be authenticated."""


class PrivacyHistoryLimitError(Exception):
    """Raised when one privacy history update exceeds its storage limits."""


@dataclass(slots=True, kw_only=True)
class PrivacyHistorySnapshot:
    mapping: dict[str, str] | None
    references: dict[tuple[PrivacyHistoryKind, str], str | None]
    reference_scopes: dict[tuple[PrivacyHistoryKind, str], str]


class PrivacyHistory:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        secret_key: str,
    ) -> None:
        derived_keys = HKDF(
            algorithm=SHA256(),
            length=64,
            salt=b"lens/privacy-history/v1",
            info=b"session and reference storage",
        ).derive(secret_key.encode())
        self.session_factory = session_factory
        self.encryption_key = derived_keys[:32]
        self.index_key = derived_keys[32:]
        self._aesgcm = AESGCM(self.encryption_key)
        self.capacity_lock = asyncio.Lock()
        self._last_stale_prune: datetime | None = None

    def mapping_key(self, session_id: str, placeholder: str) -> str:
        message = f"mapping\0{session_id}\0{placeholder}".encode()
        return hmac.new(self.index_key, message, hashlib.sha256).hexdigest()

    def reference_key(
        self, gateway_key_id: str, kind: PrivacyHistoryKind, reference: str
    ) -> str:
        message = f"reference\0{gateway_key_id}\0{kind}\0{reference}".encode()
        return hmac.new(self.index_key, message, hashlib.sha256).hexdigest()

    def _encrypt(self, row_id: str, kind: str, scope: str, value: bytes) -> bytes:
        nonce = secrets.token_bytes(12)
        associated_data = f"lens/privacy-history/v1\0{row_id}\0{kind}\0{scope}".encode()
        return nonce + self._aesgcm.encrypt(nonce, value, associated_data)

    def _decrypt(self, row_id: str, kind: str, scope: str, value: bytes) -> bytes:
        associated_data = f"lens/privacy-history/v1\0{row_id}\0{kind}\0{scope}".encode()
        try:
            return self._aesgcm.decrypt(value[:12], value[12:], associated_data)
        except (InvalidTag, ValueError) as exc:
            raise PrivacyHistoryUnavailableError from exc

    def _decode_mapping_fields(
        self, session_id: str, placeholder_id: str, encrypted_value: bytes
    ) -> tuple[str, str]:
        plaintext = self._decrypt(
            placeholder_id,
            "mapping",
            session_id,
            encrypted_value,
        )
        try:
            value = json.loads(plaintext)
        except (UnicodeDecodeError, ValueError) as exc:
            raise PrivacyHistoryUnavailableError from exc
        if (
            not isinstance(value, list)
            or len(value) != 2
            or not isinstance(value[0], str)
            or not isinstance(value[1], str)
            or self.mapping_key(session_id, value[0]) != placeholder_id
        ):
            raise PrivacyHistoryUnavailableError
        return value[0], value[1]

    async def load(
        self,
        gateway_key_id: str,
        scope: str | None,
        references: Sequence[tuple[PrivacyHistoryKind, str]],
    ) -> PrivacyHistorySnapshot:
        if scope is None and not references:
            return PrivacyHistorySnapshot(
                mapping=None, references={}, reference_scopes={}
            )
        reference_keys = {
            self.reference_key(gateway_key_id, kind, reference): (kind, reference)
            for kind, reference in references
        }
        now = datetime.now(UTC).replace(tzinfo=None)
        needs_expiry_delete = False
        needs_touch = False
        async with self.session_factory() as session:
            reference_rows = (
                (
                    await session.execute(
                        select(
                            PrivacyHistoryReferenceEntity.id,
                            PrivacyHistoryReferenceEntity.kind,
                            PrivacyHistoryReferenceEntity.session_id,
                            PrivacyHistoryReferenceEntity.encrypted_node,
                        ).where(PrivacyHistoryReferenceEntity.id.in_(reference_keys))
                    )
                ).all()
                if reference_keys
                else []
            )
            reference_scopes = {
                reference_keys[row.id]: row.session_id for row in reference_rows
            }
            effective_scopes = set(reference_scopes.values())
            if scope is not None:
                session_id = scope
            elif len(effective_scopes) == 1:
                session_id = next(iter(effective_scopes))
            else:
                session_id = None

            mapping: dict[str, str] | None = None
            if session_id is not None:
                session_mapping_rows = (
                    await session.execute(
                        select(
                            PrivacyHistorySessionEntity.last_accessed,
                            PrivacyHistoryMappingEntity.placeholder_id,
                            PrivacyHistoryMappingEntity.encrypted_value,
                        )
                        .outerjoin(
                            PrivacyHistoryMappingEntity,
                            PrivacyHistoryMappingEntity.session_id
                            == PrivacyHistorySessionEntity.id,
                        )
                        .where(PrivacyHistorySessionEntity.id == session_id)
                    )
                ).all()
                if session_mapping_rows:
                    last_accessed = session_mapping_rows[0].last_accessed
                    if last_accessed < now - HISTORY_TTL:
                        needs_expiry_delete = True
                    else:
                        if last_accessed < now - HISTORY_TOUCH_INTERVAL:
                            needs_touch = True
                        mapping = {}
                        for row in session_mapping_rows:
                            if row.placeholder_id is None:
                                continue
                            assert row.encrypted_value is not None
                            placeholder, original = self._decode_mapping_fields(
                                session_id,
                                row.placeholder_id,
                                row.encrypted_value,
                            )
                            mapping[placeholder] = original

        if session_id is not None and (needs_expiry_delete or needs_touch):
            async with self._transaction() as write_session:
                write_session_row = await write_session.get(
                    PrivacyHistorySessionEntity, session_id, with_for_update=True
                )
                if write_session_row is None:
                    mapping = None
                    reference_rows = [
                        row for row in reference_rows if row.session_id != session_id
                    ]
                    reference_scopes = {
                        reference: reference_scope
                        for reference, reference_scope in reference_scopes.items()
                        if reference_scope != session_id
                    }
                elif write_session_row.last_accessed < now - HISTORY_TTL:
                    await self._delete_sessions(write_session, [session_id])
                    mapping = None
                    reference_rows = [
                        row for row in reference_rows if row.session_id != session_id
                    ]
                    reference_scopes = {
                        reference: reference_scope
                        for reference, reference_scope in reference_scopes.items()
                        if reference_scope != session_id
                    }
                elif write_session_row.last_accessed < now - HISTORY_TOUCH_INTERVAL:
                    write_session_row.last_accessed = now

        loaded_references: dict[tuple[PrivacyHistoryKind, str], str | None] = {}
        for row in reference_rows:
            reference_identity = reference_keys[row.id]
            plaintext = self._decrypt(
                row.id, row.kind, row.session_id, row.encrypted_node
            )
            try:
                loaded_references[reference_identity] = (
                    plaintext.decode() if row.kind == "signature" else None
                )
            except UnicodeDecodeError as exc:
                raise PrivacyHistoryUnavailableError from exc
        return PrivacyHistorySnapshot(
            mapping=mapping,
            references=loaded_references,
            reference_scopes=reference_scopes,
        )

    async def save(
        self,
        gateway_key_id: str,
        scope: str,
        mapping: dict[str, str],
        references: dict[tuple[PrivacyHistoryKind, str], str | None],
        *,
        known_placeholders: AbstractSet[str] = frozenset(),
    ) -> None:
        session_id = scope
        mapping_entries = [
            (self.mapping_key(session_id, placeholder), placeholder, original)
            for placeholder, original in mapping.items()
        ]
        check_known_fast_path = (
            bool(mapping_entries)
            and len(mapping_entries) <= 500
            and all(
                placeholder in known_placeholders
                for _, placeholder, _ in mapping_entries
            )
        )
        known_placeholder_ids = (
            [placeholder_id for placeholder_id, _, _ in mapping_entries]
            if check_known_fast_path
            else []
        )
        pending_references: dict[str, tuple[PrivacyHistoryKind, bytes]] = {}
        for (kind, reference), node in references.items():
            reference_id = self.reference_key(gateway_key_id, kind, reference)
            pending_references[reference_id] = (
                kind,
                self._encrypt(
                    reference_id,
                    kind,
                    session_id,
                    node.encode() if node is not None else b"",
                ),
            )

        async with self._transaction() as session:
            now = datetime.now(UTC).replace(tzinfo=None)
            ran_stale_prune = (
                self._last_stale_prune is None
                or abs(now - self._last_stale_prune) >= HISTORY_STALE_PRUNE_INTERVAL
            )
            if ran_stale_prune:
                await self._prune_stale_sessions(session, now)

            anchor = select(literal(1).label("one")).subquery()
            matched_known_column = (
                select(func.count())
                .select_from(PrivacyHistoryMappingEntity)
                .where(
                    PrivacyHistoryMappingEntity.session_id == session_id,
                    PrivacyHistoryMappingEntity.placeholder_id.in_(
                        known_placeholder_ids
                    ),
                )
                .scalar_subquery()
                if check_known_fast_path
                else literal(0)
            )
            existing_ref_count_column = (
                select(func.count())
                .select_from(PrivacyHistoryReferenceEntity)
                .where(PrivacyHistoryReferenceEntity.session_id == session_id)
                .scalar_subquery()
                if pending_references
                else literal(0)
            )
            (
                previous_mapping_bytes,
                previous_session_size_bytes,
                previous_last_accessed,
                total_session_count,
                total_stored_bytes,
                existing_reference_count,
                matched_known_mapping_count,
            ) = (
                await session.execute(
                    select(
                        PrivacyHistorySessionEntity.mapping_bytes,
                        PrivacyHistorySessionEntity.size_bytes,
                        PrivacyHistorySessionEntity.last_accessed,
                        select(func.count())
                        .select_from(PrivacyHistorySessionEntity)
                        .scalar_subquery(),
                        select(
                            func.coalesce(
                                func.sum(PrivacyHistorySessionEntity.size_bytes), 0
                            )
                        ).scalar_subquery(),
                        existing_ref_count_column,
                        matched_known_column,
                    )
                    .select_from(anchor)
                    .outerjoin(
                        PrivacyHistorySessionEntity,
                        PrivacyHistorySessionEntity.id == session_id,
                    )
                )
            ).one()

            is_new_session = previous_last_accessed is None
            previous_size_bytes = (
                0 if is_new_session else int(previous_session_size_bytes or 0)
            )
            total_session_count = int(total_session_count or 0)
            total_stored_bytes = int(total_stored_bytes or 0)
            existing_reference_count = (
                0 if is_new_session else int(existing_reference_count or 0)
            )
            matched_known_mapping_count = (
                0 if is_new_session else int(matched_known_mapping_count or 0)
            )
            if (
                not is_new_session
                and previous_last_accessed is not None
                and previous_last_accessed < now - HISTORY_TTL
            ):
                await self._delete_sessions(session, [session_id])
                total_session_count -= 1
                total_stored_bytes -= previous_size_bytes
                is_new_session = True
                previous_size_bytes = 0
                previous_mapping_bytes = 0
                existing_reference_count = 0
                matched_known_mapping_count = 0

            mapping_value_bytes = (
                0 if is_new_session else int(previous_mapping_bytes or 0)
            )
            current_size_bytes = (
                HISTORY_ROW_BYTES if is_new_session else previous_size_bytes
            )

            all_known_present = (
                not is_new_session
                and check_known_fast_path
                and matched_known_mapping_count == len(mapping_entries)
            )
            if not all_known_present and mapping_entries:
                existing_placeholder_ids = (
                    set(
                        (
                            await session.scalars(
                                select(
                                    PrivacyHistoryMappingEntity.placeholder_id
                                ).where(
                                    PrivacyHistoryMappingEntity.session_id == session_id
                                )
                            )
                        ).all()
                    )
                    if not is_new_session
                    else set()
                )
                mapping_count = len(existing_placeholder_ids)
                unverified_mappings: dict[str, tuple[str, str]] = {}
                for placeholder_id, placeholder, original in mapping_entries:
                    if placeholder_id in existing_placeholder_ids:
                        if placeholder not in known_placeholders:
                            unverified_mappings[placeholder_id] = (
                                placeholder,
                                original,
                            )
                        continue
                    encrypted_value = self._encrypt(
                        placeholder_id,
                        "mapping",
                        session_id,
                        json.dumps([placeholder, original], ensure_ascii=True).encode(),
                    )
                    row_size = len(encrypted_value) + HISTORY_ROW_BYTES
                    session.add(
                        PrivacyHistoryMappingEntity(
                            session_id=session_id,
                            placeholder_id=placeholder_id,
                            encrypted_value=encrypted_value,
                            size_bytes=row_size,
                        )
                    )
                    mapping_count += 1
                    mapping_value_bytes += len(original.encode())
                    current_size_bytes += row_size

                if unverified_mappings:
                    unverified_rows = (
                        await session.scalars(
                            select(PrivacyHistoryMappingEntity).where(
                                PrivacyHistoryMappingEntity.session_id == session_id,
                                PrivacyHistoryMappingEntity.placeholder_id.in_(
                                    unverified_mappings
                                ),
                            )
                        )
                    ).all()
                    for mapping_row in unverified_rows:
                        if (
                            self._decode_mapping_fields(
                                mapping_row.session_id,
                                mapping_row.placeholder_id,
                                mapping_row.encrypted_value,
                            )
                            != unverified_mappings[mapping_row.placeholder_id]
                        ):
                            raise PrivacyHistoryUnavailableError

                if (
                    mapping_count > MAX_PRIVACY_MATCHES
                    or mapping_value_bytes > REQUEST_MAPPING_MAX_BYTES
                ):
                    raise PrivacyHistoryLimitError

            reference_rows = (
                {
                    row.id: row
                    for row in await session.scalars(
                        select(PrivacyHistoryReferenceEntity).where(
                            PrivacyHistoryReferenceEntity.id.in_(pending_references)
                        )
                    )
                }
                if pending_references
                else {}
            )
            for reference_id, (kind, encrypted_node) in pending_references.items():
                reference_row = reference_rows.get(reference_id)
                row_size = len(encrypted_node) + HISTORY_ROW_BYTES
                if reference_row is None:
                    session.add(
                        PrivacyHistoryReferenceEntity(
                            id=reference_id,
                            session_id=session_id,
                            kind=kind,
                            encrypted_node=encrypted_node,
                            size_bytes=row_size,
                        )
                    )
                    existing_reference_count += 1
                    current_size_bytes += row_size
                else:
                    if (
                        reference_row.session_id != session_id
                        or reference_row.kind != kind
                    ):
                        raise PrivacyHistoryUnavailableError
                    self._decrypt(
                        reference_row.id,
                        reference_row.kind,
                        reference_row.session_id,
                        reference_row.encrypted_node,
                    )
                    reference_row.encrypted_node = encrypted_node
                    current_size_bytes += row_size - reference_row.size_bytes
                    reference_row.size_bytes = row_size
            if existing_reference_count > HISTORY_MAX_REFERENCES_PER_SESSION:
                raise PrivacyHistoryLimitError

            if is_new_session:
                session.add(
                    PrivacyHistorySessionEntity(
                        id=session_id,
                        mapping_bytes=mapping_value_bytes,
                        size_bytes=current_size_bytes,
                        last_accessed=now,
                    )
                )
                total_session_count += 1
                total_stored_bytes += current_size_bytes
            else:
                await session.execute(
                    update(PrivacyHistorySessionEntity)
                    .where(PrivacyHistorySessionEntity.id == session_id)
                    .values(
                        mapping_bytes=mapping_value_bytes,
                        size_bytes=current_size_bytes,
                        last_accessed=now,
                    )
                )
                total_stored_bytes += current_size_bytes - previous_size_bytes

            if (is_new_session or current_size_bytes > previous_size_bytes) and (
                total_session_count > HISTORY_MAX_SESSIONS
                or total_stored_bytes > HISTORY_MAX_BYTES
            ):
                await session.flush()
                if not ran_stale_prune:
                    await self._prune_stale_sessions(session, now)
                    ran_stale_prune = True
                session_count, stored_bytes = (
                    await session.execute(
                        select(
                            func.count(),
                            func.coalesce(
                                func.sum(PrivacyHistorySessionEntity.size_bytes), 0
                            ),
                        )
                    )
                ).one()
                if (
                    session_count > HISTORY_MAX_SESSIONS
                    or stored_bytes > HISTORY_MAX_BYTES
                ):
                    oldest_sessions = (
                        await session.execute(
                            select(
                                PrivacyHistorySessionEntity.id,
                                PrivacyHistorySessionEntity.size_bytes,
                            )
                            .where(PrivacyHistorySessionEntity.id != session_id)
                            .order_by(
                                PrivacyHistorySessionEntity.last_accessed,
                                PrivacyHistorySessionEntity.id,
                            )
                        )
                    ).all()
                    evicted_session_ids = []
                    for oldest_session_id, oldest_size_bytes in oldest_sessions:
                        evicted_session_ids.append(oldest_session_id)
                        session_count -= 1
                        stored_bytes -= oldest_size_bytes
                        if (
                            session_count <= HISTORY_MAX_SESSIONS
                            and stored_bytes <= HISTORY_MAX_BYTES
                        ):
                            break
                    else:
                        raise PrivacyHistoryLimitError
                    await self._delete_sessions(session, evicted_session_ids)
            if ran_stale_prune:
                self._last_stale_prune = now

    async def clear(self) -> None:
        async with self._transaction() as session:
            await session.execute(delete(PrivacyHistoryReferenceEntity))
            await session.execute(delete(PrivacyHistoryMappingEntity))
            await session.execute(delete(PrivacyHistorySessionEntity))
            self._last_stale_prune = None

    async def _prune_stale_sessions(self, session: AsyncSession, now: datetime) -> None:
        stale_session_ids = list(
            (
                await session.scalars(
                    select(PrivacyHistorySessionEntity.id).where(
                        PrivacyHistorySessionEntity.last_accessed < now - HISTORY_TTL
                    )
                )
            ).all()
        )
        if stale_session_ids:
            await self._delete_sessions(session, stale_session_ids)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[AsyncSession]:
        async with self.capacity_lock, self.session_factory.begin() as session:
            await self._lock_capacity(session)
            yield session

    async def _delete_sessions(
        self, session: AsyncSession, session_ids: Sequence[str]
    ) -> None:
        await session.execute(
            delete(PrivacyHistoryReferenceEntity).where(
                PrivacyHistoryReferenceEntity.session_id.in_(session_ids)
            )
        )
        await session.execute(
            delete(PrivacyHistoryMappingEntity).where(
                PrivacyHistoryMappingEntity.session_id.in_(session_ids)
            )
        )
        await session.execute(
            delete(PrivacyHistorySessionEntity).where(
                PrivacyHistorySessionEntity.id.in_(session_ids)
            )
        )

    async def _lock_capacity(self, session: AsyncSession) -> None:
        dialect = session.get_bind().dialect.name
        if dialect == "sqlite":
            insert = sqlite_insert
        elif dialect == "postgresql":
            insert = postgresql_insert
        else:
            raise RuntimeError(f"Unsupported privacy history database: {dialect}")
        await session.execute(
            insert(SettingEntity)
            .values(key=HISTORY_LOCK_KEY, value="0")
            .on_conflict_do_update(
                index_elements=[SettingEntity.key],
                set_={"value": SettingEntity.value},
            )
        )
