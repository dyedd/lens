"""Encrypted session and reference records used by rule privacy."""

from datetime import datetime

from sqlalchemy import Index, Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from ..core.db import Base


class PrivacyHistorySessionEntity(Base):
    __tablename__ = "privacy_history_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mapping_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    last_accessed: Mapped[datetime] = mapped_column(nullable=False, index=True)


class PrivacyHistoryMappingEntity(Base):
    __tablename__ = "privacy_history_mappings"

    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    placeholder_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    encrypted_value: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)


class PrivacyHistoryReferenceEntity(Base):
    __tablename__ = "privacy_history_references"
    __table_args__ = (Index("ix_privacy_history_references_session", "session_id"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    encrypted_node: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
