from __future__ import annotations

from datetime import UTC, datetime

from telegram_downloader.database import DatabaseManager
from telegram_downloader.domain import ArchiveFilters, ChatType, LifecycleState, RemoteChat, RemoteMedia, RemoteMessage
from telegram_downloader.repository import ArchiveRepository


def test_database_initialization_is_idempotent(tmp_path) -> None:
    archive_root = tmp_path / "archive"
    database = DatabaseManager(archive_root)
    database.initialize()
    database.initialize()
    assert database.database_path.exists()


def test_repository_records_and_filters_archive_entries(tmp_path) -> None:
    database = DatabaseManager(tmp_path / "archive")
    database.initialize()
    repository = ArchiveRepository(database)
    tracked_chat = repository.upsert_tracked_chats(
        [RemoteChat(telegram_id=1001, title="Inbox", chat_type=ChatType.DM)]
    )[0]
    message = RemoteMessage(
        chat_id=1001,
        message_id=7,
        sent_at=datetime(2024, 1, 1, 12, 0, tzinfo=UTC),
        edit_at=None,
        text="caption",
        sender_id=501,
        sender_name="Alice",
        media=[RemoteMedia(ordinal=0, media_type="photo", original_filename="a.jpg", mime_type="image/jpeg")],
    )
    message_record_id = repository.upsert_message(tracked_chat.id, message)
    discovery = repository.record_media_discovery(
        tracked_chat.id,
        message_record_id,
        message,
        message.media[0],
    )
    repository.mark_media_downloaded(
        discovery.media_record_id,
        local_path="/tmp/archive/a.jpg",
        content_hash="abc123",
        file_size=123,
        is_duplicate=False,
        duplicate_of_media_id=None,
    )
    entries = repository.list_archive_entries(ArchiveFilters(media_type="photo"))
    assert len(entries) == 1
    assert entries[0].chat_title == "Inbox"
    assert entries[0].lifecycle_state is LifecycleState.DOWNLOADED

