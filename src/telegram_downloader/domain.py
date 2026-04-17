from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum


class ChatType(str, Enum):
    DM = "dm"
    GROUP = "group"
    BOT = "bot"


class LifecycleState(str, Enum):
    DISCOVERED = "discovered"
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    DOWNLOADED = "downloaded"
    DUPLICATE = "duplicate"
    SKIPPED = "skipped"
    FAILED = "failed"


class SyncRunStatus(str, Enum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


@dataclass(slots=True)
class RemoteChat:
    telegram_id: int
    title: str
    chat_type: ChatType
    username: str | None = None


@dataclass(slots=True)
class RemoteMedia:
    ordinal: int
    media_type: str
    original_filename: str | None = None
    mime_type: str | None = None
    file_size: int | None = None


@dataclass(slots=True)
class RemoteMessage:
    chat_id: int
    message_id: int
    sent_at: datetime
    edit_at: datetime | None
    text: str | None
    sender_id: int | None
    sender_name: str | None
    media: list[RemoteMedia]
    raw: object | None = None


@dataclass(slots=True)
class TrackedChatSnapshot:
    id: int
    telegram_chat_id: int
    title: str
    slug: str
    chat_type: ChatType
    username: str | None
    is_active: bool
    first_sync_completed: bool
    last_synced_message_id: int | None
    last_synced_at: datetime | None


@dataclass(slots=True)
class ArchiveFilters:
    tracked_chat_id: int | None = None
    media_type: str | None = None
    lifecycle_state: LifecycleState | None = None
    duplicate_only: bool | None = None
    sent_after: date | None = None
    sent_before: date | None = None


@dataclass(slots=True)
class ArchiveEntry:
    media_record_id: int
    tracked_chat_id: int
    chat_title: str
    chat_slug: str
    telegram_message_id: int
    sent_at: datetime
    message_text: str | None
    sender_name: str | None
    media_type: str
    lifecycle_state: LifecycleState
    local_path: str | None
    original_filename: str | None
    content_hash: str | None
    is_duplicate: bool
    remote_deleted: bool
    remote_edited: bool
    file_size: int | None


@dataclass(slots=True)
class SyncRunSnapshot:
    id: int
    started_at: datetime
    finished_at: datetime | None
    status: SyncRunStatus
    target_chat_ids: str
    discovered_count: int
    queued_count: int
    downloaded_count: int
    duplicate_count: int
    skipped_count: int
    failed_count: int
    notes: str | None


@dataclass(slots=True)
class SyncProgress:
    sync_run_id: int | None = None
    current_chat_title: str | None = None
    discovered_count: int = 0
    queued_count: int = 0
    downloaded_count: int = 0
    duplicate_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    status_message: str = ""
    recent_events: list[str] = field(default_factory=list)

    def clone(self) -> "SyncProgress":
        return SyncProgress(
            sync_run_id=self.sync_run_id,
            current_chat_title=self.current_chat_title,
            discovered_count=self.discovered_count,
            queued_count=self.queued_count,
            downloaded_count=self.downloaded_count,
            duplicate_count=self.duplicate_count,
            skipped_count=self.skipped_count,
            failed_count=self.failed_count,
            status_message=self.status_message,
            recent_events=list(self.recent_events),
        )

    def add_event(self, event: str, *, keep: int = 50) -> None:
        self.recent_events.append(event)
        if len(self.recent_events) > keep:
            del self.recent_events[:-keep]


@dataclass(slots=True)
class SyncSummary:
    sync_run_id: int
    status: SyncRunStatus
    progress: SyncProgress

