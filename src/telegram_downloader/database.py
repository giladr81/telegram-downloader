from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from telegram_downloader.storage import ArchiveStorage


CURRENT_SCHEMA_VERSION = 1


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class SchemaVersionModel(Base):
    __tablename__ = "schema_version"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class TrackedChatModel(Base):
    __tablename__ = "tracked_chats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False, unique=True, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    chat_type: Mapped[str] = mapped_column(String(16), nullable=False)
    username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    first_sync_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_synced_message_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )

    messages: Mapped[list["MessageRecordModel"]] = relationship(back_populates="tracked_chat")
    media_records: Mapped[list["MediaRecordModel"]] = relationship(back_populates="tracked_chat")


class MessageRecordModel(Base):
    __tablename__ = "message_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tracked_chat_id: Mapped[int] = mapped_column(ForeignKey("tracked_chats.id"), nullable=False, index=True)
    telegram_message_id: Mapped[int] = mapped_column(Integer, nullable=False)
    sender_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sender_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    edit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    message_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    remote_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    remote_edited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_seen_remote_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )

    tracked_chat: Mapped[TrackedChatModel] = relationship(back_populates="messages")
    media_records: Mapped[list["MediaRecordModel"]] = relationship(back_populates="message_record")


class MediaRecordModel(Base):
    __tablename__ = "media_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_record_id: Mapped[int] = mapped_column(ForeignKey("message_records.id"), nullable=False, index=True)
    tracked_chat_id: Mapped[int] = mapped_column(ForeignKey("tracked_chats.id"), nullable=False, index=True)
    telegram_message_id: Mapped[int] = mapped_column(Integer, nullable=False)
    media_ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    media_type: Mapped[str] = mapped_column(String(32), nullable=False)
    lifecycle_state: Mapped[str] = mapped_column(String(32), nullable=False)
    local_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_filename: Mapped[str | None] = mapped_column(Text, nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duplicate_of_media_id: Mapped[int | None] = mapped_column(ForeignKey("media_records.id"), nullable=True)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    downloaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )

    message_record: Mapped[MessageRecordModel] = relationship(back_populates="media_records")
    tracked_chat: Mapped[TrackedChatModel] = relationship(back_populates="media_records")
    duplicate_of: Mapped["MediaRecordModel | None"] = relationship(remote_side=[id])


class SyncRunModel(Base):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    target_chat_ids: Mapped[str] = mapped_column(Text, nullable=False)
    discovered_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    queued_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    downloaded_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class DatabaseManager:
    def __init__(self, archive_root: Path | str) -> None:
        self.storage = ArchiveStorage(Path(archive_root))
        self._engine = None
        self._session_factory = None

    @property
    def database_path(self) -> Path:
        return self.storage.database_path

    @property
    def engine(self):
        if self._engine is None:
            self.storage.ensure_directories()
            self._engine = create_engine(
                f"sqlite:///{self.database_path}",
                future=True,
            )
            event.listen(self._engine, "connect", _enable_sqlite_pragmas)
        return self._engine

    @property
    def session_factory(self):
        if self._session_factory is None:
            self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        return self._session_factory

    def initialize(self) -> None:
        self.storage.ensure_directories()
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS schema_version (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        version INTEGER NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
            )
            version = connection.execute(
                text("SELECT version FROM schema_version WHERE id = 1")
            ).scalar_one_or_none()
            if version is None:
                Base.metadata.create_all(connection)
                connection.execute(
                    text(
                        """
                        INSERT INTO schema_version (id, version, updated_at)
                        VALUES (1, :version, :updated_at)
                        """
                    ),
                    {"version": CURRENT_SCHEMA_VERSION, "updated_at": utcnow().isoformat()},
                )
                return
            if version > CURRENT_SCHEMA_VERSION:
                raise RuntimeError(
                    f"Database schema version {version} is newer than supported version "
                    f"{CURRENT_SCHEMA_VERSION}."
                )
            Base.metadata.create_all(connection)
            if version < CURRENT_SCHEMA_VERSION:
                connection.execute(
                    text(
                        """
                        UPDATE schema_version
                        SET version = :version, updated_at = :updated_at
                        WHERE id = 1
                        """
                    ),
                    {"version": CURRENT_SCHEMA_VERSION, "updated_at": utcnow().isoformat()},
                )

    @contextmanager
    def session_scope(self) -> Iterator:
        session = self.session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


def _enable_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.close()

