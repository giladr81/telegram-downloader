from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone
from typing import Sequence

from sqlalchemy import and_, select

from telegram_downloader.database import (
    DatabaseManager,
    MediaRecordModel,
    MessageRecordModel,
    SyncRunModel,
    TrackedChatModel,
    utcnow,
)
from telegram_downloader.domain import (
    ArchiveEntry,
    ArchiveFilters,
    ChatType,
    LifecycleState,
    RemoteChat,
    RemoteMedia,
    RemoteMessage,
    SyncProgress,
    SyncRunSnapshot,
    SyncRunStatus,
    TrackedChatSnapshot,
)
from telegram_downloader.storage import slugify_chat


FINAL_MEDIA_STATES = {LifecycleState.DOWNLOADED, LifecycleState.DUPLICATE}


@dataclass(slots=True)
class MediaDiscoveryResult:
    media_record_id: int
    existing_final_state: LifecycleState | None = None


class ArchiveRepository:
    def __init__(self, database: DatabaseManager) -> None:
        self.database = database

    def list_tracked_chats(self) -> list[TrackedChatSnapshot]:
        with self.database.session_scope() as session:
            rows = session.scalars(select(TrackedChatModel).order_by(TrackedChatModel.title.asc())).all()
            return [self._to_tracked_chat_snapshot(row) for row in rows]

    def get_tracked_chats_by_ids(self, tracked_chat_ids: Sequence[int]) -> list[TrackedChatSnapshot]:
        if not tracked_chat_ids:
            return []
        with self.database.session_scope() as session:
            rows = session.scalars(
                select(TrackedChatModel)
                .where(TrackedChatModel.id.in_(tracked_chat_ids))
                .order_by(TrackedChatModel.title.asc())
            ).all()
            return [self._to_tracked_chat_snapshot(row) for row in rows]

    def upsert_tracked_chats(self, chats: Sequence[RemoteChat]) -> list[TrackedChatSnapshot]:
        if not chats:
            return []
        with self.database.session_scope() as session:
            snapshots: list[TrackedChatSnapshot] = []
            for chat in chats:
                row = session.scalar(
                    select(TrackedChatModel).where(TrackedChatModel.telegram_chat_id == chat.telegram_id)
                )
                if row is None:
                    row = TrackedChatModel(
                        telegram_chat_id=chat.telegram_id,
                        title=chat.title,
                        slug=slugify_chat(chat.title, chat.telegram_id),
                        chat_type=chat.chat_type.value,
                        username=chat.username,
                        is_active=True,
                    )
                    session.add(row)
                    session.flush()
                else:
                    row.title = chat.title
                    row.slug = slugify_chat(chat.title, chat.telegram_id)
                    row.chat_type = chat.chat_type.value
                    row.username = chat.username
                    row.updated_at = utcnow()
                    session.flush()
                snapshots.append(self._to_tracked_chat_snapshot(row))
            return snapshots

    def set_tracked_chat_active(self, tracked_chat_id: int, is_active: bool) -> TrackedChatSnapshot:
        with self.database.session_scope() as session:
            row = session.get(TrackedChatModel, tracked_chat_id)
            if row is None:
                raise KeyError(f"Tracked chat {tracked_chat_id} was not found.")
            row.is_active = is_active
            row.updated_at = utcnow()
            session.flush()
            return self._to_tracked_chat_snapshot(row)

    def create_sync_run(self, tracked_chat_ids: Sequence[int]) -> int:
        with self.database.session_scope() as session:
            row = SyncRunModel(
                status=SyncRunStatus.RUNNING.value,
                target_chat_ids=",".join(str(value) for value in tracked_chat_ids),
            )
            session.add(row)
            session.flush()
            return row.id

    def update_sync_run_progress(self, sync_run_id: int, progress: SyncProgress) -> None:
        with self.database.session_scope() as session:
            row = session.get(SyncRunModel, sync_run_id)
            if row is None:
                raise KeyError(f"Sync run {sync_run_id} was not found.")
            row.discovered_count = progress.discovered_count
            row.queued_count = progress.queued_count
            row.downloaded_count = progress.downloaded_count
            row.duplicate_count = progress.duplicate_count
            row.skipped_count = progress.skipped_count
            row.failed_count = progress.failed_count

    def finish_sync_run(
        self,
        sync_run_id: int,
        progress: SyncProgress,
        *,
        status: SyncRunStatus,
        notes: str | None = None,
    ) -> SyncRunSnapshot:
        with self.database.session_scope() as session:
            row = session.get(SyncRunModel, sync_run_id)
            if row is None:
                raise KeyError(f"Sync run {sync_run_id} was not found.")
            row.finished_at = utcnow()
            row.status = status.value
            row.discovered_count = progress.discovered_count
            row.queued_count = progress.queued_count
            row.downloaded_count = progress.downloaded_count
            row.duplicate_count = progress.duplicate_count
            row.skipped_count = progress.skipped_count
            row.failed_count = progress.failed_count
            row.notes = notes
            session.flush()
            return self._to_sync_run_snapshot(row)

    def list_recent_sync_runs(self, limit: int = 20) -> list[SyncRunSnapshot]:
        with self.database.session_scope() as session:
            rows = session.scalars(
                select(SyncRunModel).order_by(SyncRunModel.started_at.desc()).limit(limit)
            ).all()
            return [self._to_sync_run_snapshot(row) for row in rows]

    def upsert_message(self, tracked_chat_id: int, remote_message: RemoteMessage) -> int:
        with self.database.session_scope() as session:
            row = session.scalar(
                select(MessageRecordModel).where(
                    and_(
                        MessageRecordModel.tracked_chat_id == tracked_chat_id,
                        MessageRecordModel.telegram_message_id == remote_message.message_id,
                    )
                )
            )
            message_was_edited = False
            if row is None:
                row = MessageRecordModel(
                    tracked_chat_id=tracked_chat_id,
                    telegram_message_id=remote_message.message_id,
                    sender_id=remote_message.sender_id,
                    sender_name=remote_message.sender_name,
                    sent_at=remote_message.sent_at,
                    edit_at=remote_message.edit_at,
                    message_text=remote_message.text,
                    remote_deleted=False,
                    remote_edited=bool(remote_message.edit_at),
                    last_seen_remote_at=utcnow(),
                )
                session.add(row)
                session.flush()
                return row.id

            if remote_message.edit_at and row.edit_at != remote_message.edit_at:
                message_was_edited = True
            row.sender_id = remote_message.sender_id
            row.sender_name = remote_message.sender_name
            row.sent_at = remote_message.sent_at
            row.edit_at = remote_message.edit_at
            row.message_text = remote_message.text
            row.remote_deleted = False
            row.remote_edited = row.remote_edited or message_was_edited
            row.last_seen_remote_at = utcnow()
            row.updated_at = utcnow()
            session.flush()
            return row.id

    def get_message_id_map(self, tracked_chat_id: int) -> list[int]:
        with self.database.session_scope() as session:
            rows = session.scalars(
                select(MessageRecordModel.telegram_message_id)
                .where(MessageRecordModel.tracked_chat_id == tracked_chat_id)
                .order_by(MessageRecordModel.telegram_message_id.asc())
            ).all()
            return list(rows)

    def record_media_discovery(
        self,
        tracked_chat_id: int,
        message_record_id: int,
        remote_message: RemoteMessage,
        remote_media: RemoteMedia,
    ) -> MediaDiscoveryResult:
        with self.database.session_scope() as session:
            row = session.scalar(
                select(MediaRecordModel).where(
                    and_(
                        MediaRecordModel.tracked_chat_id == tracked_chat_id,
                        MediaRecordModel.telegram_message_id == remote_message.message_id,
                        MediaRecordModel.media_ordinal == remote_media.ordinal,
                    )
                )
            )
            if row is None:
                row = MediaRecordModel(
                    message_record_id=message_record_id,
                    tracked_chat_id=tracked_chat_id,
                    telegram_message_id=remote_message.message_id,
                    media_ordinal=remote_media.ordinal,
                    media_type=remote_media.media_type,
                    lifecycle_state=LifecycleState.DISCOVERED.value,
                    original_filename=remote_media.original_filename,
                    mime_type=remote_media.mime_type,
                    file_size=remote_media.file_size,
                )
                session.add(row)
                session.flush()
                return MediaDiscoveryResult(media_record_id=row.id)

            current_state = LifecycleState(row.lifecycle_state)
            if current_state in FINAL_MEDIA_STATES:
                return MediaDiscoveryResult(media_record_id=row.id, existing_final_state=current_state)

            row.message_record_id = message_record_id
            row.media_type = remote_media.media_type
            row.original_filename = remote_media.original_filename
            row.mime_type = remote_media.mime_type
            row.file_size = remote_media.file_size
            row.lifecycle_state = LifecycleState.DISCOVERED.value
            row.failure_reason = None
            row.updated_at = utcnow()
            session.flush()
            return MediaDiscoveryResult(media_record_id=row.id)

    def mark_media_state(
        self,
        media_record_id: int,
        state: LifecycleState,
        *,
        failure_reason: str | None = None,
    ) -> None:
        with self.database.session_scope() as session:
            row = session.get(MediaRecordModel, media_record_id)
            if row is None:
                raise KeyError(f"Media record {media_record_id} was not found.")
            row.lifecycle_state = state.value
            row.failure_reason = failure_reason
            row.updated_at = utcnow()

    def mark_media_downloaded(
        self,
        media_record_id: int,
        *,
        local_path: str,
        content_hash: str,
        file_size: int,
        is_duplicate: bool,
        duplicate_of_media_id: int | None,
    ) -> None:
        with self.database.session_scope() as session:
            row = session.get(MediaRecordModel, media_record_id)
            if row is None:
                raise KeyError(f"Media record {media_record_id} was not found.")
            row.lifecycle_state = (
                LifecycleState.DUPLICATE.value if is_duplicate else LifecycleState.DOWNLOADED.value
            )
            row.local_path = local_path
            row.content_hash = content_hash
            row.file_size = file_size
            row.is_duplicate = is_duplicate
            row.duplicate_of_media_id = duplicate_of_media_id
            row.downloaded_at = utcnow()
            row.failure_reason = None
            row.updated_at = utcnow()

    def find_existing_media_by_hash(self, content_hash: str, *, exclude_media_id: int | None = None) -> int | None:
        with self.database.session_scope() as session:
            query = select(MediaRecordModel).where(
                and_(
                    MediaRecordModel.content_hash == content_hash,
                    MediaRecordModel.lifecycle_state.in_(
                        [LifecycleState.DOWNLOADED.value, LifecycleState.DUPLICATE.value]
                    ),
                )
            )
            if exclude_media_id is not None:
                query = query.where(MediaRecordModel.id != exclude_media_id)
            existing = session.scalar(query.order_by(MediaRecordModel.id.asc()))
            return existing.id if existing else None

    def update_tracked_chat_sync_state(
        self,
        tracked_chat_id: int,
        *,
        first_sync_completed: bool,
        last_synced_message_id: int | None,
    ) -> None:
        with self.database.session_scope() as session:
            row = session.get(TrackedChatModel, tracked_chat_id)
            if row is None:
                raise KeyError(f"Tracked chat {tracked_chat_id} was not found.")
            row.first_sync_completed = first_sync_completed
            row.last_synced_message_id = last_synced_message_id
            row.last_synced_at = utcnow()
            row.updated_at = utcnow()

    def mark_message_deleted(self, tracked_chat_id: int, telegram_message_id: int) -> None:
        with self.database.session_scope() as session:
            row = session.scalar(
                select(MessageRecordModel).where(
                    and_(
                        MessageRecordModel.tracked_chat_id == tracked_chat_id,
                        MessageRecordModel.telegram_message_id == telegram_message_id,
                    )
                )
            )
            if row is None:
                return
            row.remote_deleted = True
            row.updated_at = utcnow()

    def list_archive_entries(self, filters: ArchiveFilters) -> list[ArchiveEntry]:
        with self.database.session_scope() as session:
            query = (
                select(MediaRecordModel, MessageRecordModel, TrackedChatModel)
                .join(MessageRecordModel, MediaRecordModel.message_record_id == MessageRecordModel.id)
                .join(TrackedChatModel, MediaRecordModel.tracked_chat_id == TrackedChatModel.id)
                .order_by(MessageRecordModel.sent_at.desc(), MediaRecordModel.id.desc())
            )
            if filters.tracked_chat_id is not None:
                query = query.where(MediaRecordModel.tracked_chat_id == filters.tracked_chat_id)
            if filters.media_type is not None:
                query = query.where(MediaRecordModel.media_type == filters.media_type)
            if filters.lifecycle_state is not None:
                query = query.where(MediaRecordModel.lifecycle_state == filters.lifecycle_state.value)
            if filters.duplicate_only is True:
                query = query.where(MediaRecordModel.is_duplicate.is_(True))
            if filters.duplicate_only is False:
                query = query.where(MediaRecordModel.is_duplicate.is_(False))
            if filters.sent_after is not None:
                query = query.where(
                    MessageRecordModel.sent_at >= datetime.combine(filters.sent_after, time.min, timezone.utc)
                )
            if filters.sent_before is not None:
                query = query.where(
                    MessageRecordModel.sent_at <= datetime.combine(filters.sent_before, time.max, timezone.utc)
                )

            rows = session.execute(query.limit(500)).all()
            return [
                ArchiveEntry(
                    media_record_id=media.id,
                    tracked_chat_id=chat.id,
                    chat_title=chat.title,
                    chat_slug=chat.slug,
                    telegram_message_id=message.telegram_message_id,
                    sent_at=message.sent_at,
                    message_text=message.message_text,
                    sender_name=message.sender_name,
                    media_type=media.media_type,
                    lifecycle_state=LifecycleState(media.lifecycle_state),
                    local_path=media.local_path,
                    original_filename=media.original_filename,
                    content_hash=media.content_hash,
                    is_duplicate=media.is_duplicate,
                    remote_deleted=message.remote_deleted,
                    remote_edited=message.remote_edited,
                    file_size=media.file_size,
                )
                for media, message, chat in rows
            ]

    def _to_tracked_chat_snapshot(self, row: TrackedChatModel) -> TrackedChatSnapshot:
        return TrackedChatSnapshot(
            id=row.id,
            telegram_chat_id=row.telegram_chat_id,
            title=row.title,
            slug=row.slug,
            chat_type=ChatType(row.chat_type),
            username=row.username,
            is_active=row.is_active,
            first_sync_completed=row.first_sync_completed,
            last_synced_message_id=row.last_synced_message_id,
            last_synced_at=row.last_synced_at,
        )

    def _to_sync_run_snapshot(self, row: SyncRunModel) -> SyncRunSnapshot:
        return SyncRunSnapshot(
            id=row.id,
            started_at=row.started_at,
            finished_at=row.finished_at,
            status=SyncRunStatus(row.status),
            target_chat_ids=row.target_chat_ids,
            discovered_count=row.discovered_count,
            queued_count=row.queued_count,
            downloaded_count=row.downloaded_count,
            duplicate_count=row.duplicate_count,
            skipped_count=row.skipped_count,
            failed_count=row.failed_count,
            notes=row.notes,
        )
