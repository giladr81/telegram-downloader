from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from telegram_downloader.database import DatabaseManager
from telegram_downloader.domain import ArchiveFilters, ChatType, RemoteChat, RemoteMedia, RemoteMessage
from telegram_downloader.repository import ArchiveRepository
from telegram_downloader.storage import ArchiveStorage
from telegram_downloader.sync_engine import SyncEngine


class FakeGateway:
    def __init__(
        self,
        *,
        messages_by_chat: dict[int, list[RemoteMessage]],
        file_bytes: dict[tuple[int, int, int], bytes],
        failures_before_success: dict[tuple[int, int, int], int] | None = None,
        deleted_message_ids: set[tuple[int, int]] | None = None,
    ) -> None:
        self.messages_by_chat = messages_by_chat
        self.file_bytes = file_bytes
        self.failures_before_success = failures_before_success or {}
        self.deleted_message_ids = deleted_message_ids or set()
        self.download_attempts: dict[tuple[int, int, int], int] = {}

    async def iter_media_messages(self, telegram_chat_id: int, *, min_message_id: int | None = None):
        messages = self.messages_by_chat.get(telegram_chat_id, [])
        for message in messages:
            if min_message_id is not None and message.message_id <= min_message_id:
                continue
            yield message

    async def probe_messages(self, telegram_chat_id: int, message_ids: list[int]) -> dict[int, RemoteMessage | None]:
        known = {message.message_id: message for message in self.messages_by_chat.get(telegram_chat_id, [])}
        result: dict[int, RemoteMessage | None] = {}
        for message_id in message_ids:
            if (telegram_chat_id, message_id) in self.deleted_message_ids:
                result[message_id] = None
            else:
                result[message_id] = known.get(message_id)
        return result

    async def download_media(self, remote_message: RemoteMessage, remote_media: RemoteMedia, destination: Path) -> Path:
        key = (remote_message.chat_id, remote_message.message_id, remote_media.ordinal)
        attempts = self.download_attempts.get(key, 0)
        self.download_attempts[key] = attempts + 1
        if attempts < self.failures_before_success.get(key, 0):
            raise RuntimeError("temporary download error")
        destination.write_bytes(self.file_bytes[key])
        return destination


@pytest.mark.asyncio
async def test_sync_engine_handles_backfill_incremental_and_duplicates(tmp_path) -> None:
    database = DatabaseManager(tmp_path / "archive")
    database.initialize()
    repository = ArchiveRepository(database)
    storage = ArchiveStorage(tmp_path / "archive")
    chat_one, chat_two = repository.upsert_tracked_chats(
        [
            RemoteChat(telegram_id=1001, title="DM Alice", chat_type=ChatType.DM),
            RemoteChat(telegram_id=2002, title="Group Beta", chat_type=ChatType.GROUP),
        ]
    )
    initial_messages = {
        1001: [
            RemoteMessage(
                chat_id=1001,
                message_id=1,
                sent_at=datetime(2024, 1, 1, 10, 0, tzinfo=UTC),
                edit_at=None,
                text="first",
                sender_id=1,
                sender_name="Alice",
                media=[RemoteMedia(ordinal=0, media_type="photo", original_filename="a.jpg", mime_type="image/jpeg")],
            ),
            RemoteMessage(
                chat_id=1001,
                message_id=2,
                sent_at=datetime(2024, 1, 2, 10, 0, tzinfo=UTC),
                edit_at=None,
                text="second",
                sender_id=1,
                sender_name="Alice",
                media=[RemoteMedia(ordinal=0, media_type="document", original_filename="b.txt", mime_type="text/plain")],
            ),
        ],
        2002: [
            RemoteMessage(
                chat_id=2002,
                message_id=5,
                sent_at=datetime(2024, 1, 3, 10, 0, tzinfo=UTC),
                edit_at=None,
                text="duplicate content",
                sender_id=2,
                sender_name="Bob",
                media=[RemoteMedia(ordinal=0, media_type="photo", original_filename="c.jpg", mime_type="image/jpeg")],
            )
        ],
    }
    file_bytes = {
        (1001, 1, 0): b"same-file",
        (1001, 2, 0): b"unique-file",
        (2002, 5, 0): b"same-file",
        (1001, 6, 0): b"new-file",
    }
    gateway = FakeGateway(messages_by_chat=initial_messages, file_bytes=file_bytes)
    engine = SyncEngine(repository=repository, storage=storage, gateway=gateway)

    first_summary = await engine.run([chat_one, chat_two])
    assert first_summary.status.value == "succeeded"
    assert first_summary.progress.downloaded_count == 2
    assert first_summary.progress.duplicate_count == 1

    entries = repository.list_archive_entries(ArchiveFilters())
    assert len(entries) == 3
    duplicate_entries = [entry for entry in entries if entry.is_duplicate]
    assert len(duplicate_entries) == 1
    assert duplicate_entries[0].local_path != next(entry.local_path for entry in entries if not entry.is_duplicate)

    gateway.messages_by_chat[1001].append(
        RemoteMessage(
            chat_id=1001,
            message_id=6,
            sent_at=datetime(2024, 1, 4, 10, 0, tzinfo=UTC),
            edit_at=None,
            text="new message",
            sender_id=1,
            sender_name="Alice",
            media=[RemoteMedia(ordinal=0, media_type="video", original_filename="new.mp4", mime_type="video/mp4")],
        )
    )
    second_summary = await engine.run(repository.list_tracked_chats())
    assert second_summary.progress.downloaded_count == 1
    assert second_summary.progress.discovered_count == 1
    assert len(repository.list_archive_entries(ArchiveFilters())) == 4


@pytest.mark.asyncio
async def test_sync_engine_retries_and_marks_remote_deletions(tmp_path) -> None:
    database = DatabaseManager(tmp_path / "archive")
    database.initialize()
    repository = ArchiveRepository(database)
    storage = ArchiveStorage(tmp_path / "archive")
    tracked_chat = repository.upsert_tracked_chats(
        [RemoteChat(telegram_id=1001, title="DM Alice", chat_type=ChatType.DM)]
    )[0]
    message = RemoteMessage(
        chat_id=1001,
        message_id=10,
        sent_at=datetime(2024, 2, 1, 10, 0, tzinfo=UTC),
        edit_at=None,
        text="retry me",
        sender_id=1,
        sender_name="Alice",
        media=[RemoteMedia(ordinal=0, media_type="document", original_filename="retry.bin", mime_type="application/octet-stream")],
    )
    gateway = FakeGateway(
        messages_by_chat={1001: [message]},
        file_bytes={(1001, 10, 0): b"payload"},
        failures_before_success={(1001, 10, 0): 1},
    )
    engine = SyncEngine(repository=repository, storage=storage, gateway=gateway)

    summary = await engine.run([tracked_chat])
    assert summary.progress.downloaded_count == 1
    assert gateway.download_attempts[(1001, 10, 0)] == 2

    gateway.messages_by_chat = {1001: []}
    gateway.deleted_message_ids.add((1001, 10))
    await engine.run(repository.list_tracked_chats())
    entry = repository.list_archive_entries(ArchiveFilters())[0]
    assert entry.remote_deleted is True


@pytest.mark.asyncio
async def test_sync_engine_marks_run_failed_and_cleans_temp_file_on_interrupt(tmp_path) -> None:
    database = DatabaseManager(tmp_path / "archive")
    database.initialize()
    repository = ArchiveRepository(database)
    storage = ArchiveStorage(tmp_path / "archive")
    tracked_chat = repository.upsert_tracked_chats(
        [RemoteChat(telegram_id=1001, title="DM Alice", chat_type=ChatType.DM)]
    )[0]
    message = RemoteMessage(
        chat_id=1001,
        message_id=11,
        sent_at=datetime(2024, 2, 2, 10, 0, tzinfo=UTC),
        edit_at=None,
        text="interrupt me",
        sender_id=1,
        sender_name="Alice",
        media=[RemoteMedia(ordinal=0, media_type="document", original_filename="interrupt.bin", mime_type="application/octet-stream")],
    )

    class InterruptingGateway(FakeGateway):
        async def download_media(self, remote_message: RemoteMessage, remote_media: RemoteMedia, destination: Path) -> Path:
            destination.write_bytes(b"partial")
            raise asyncio.CancelledError

    gateway = InterruptingGateway(
        messages_by_chat={1001: [message]},
        file_bytes={(1001, 11, 0): b"unused"},
    )
    engine = SyncEngine(repository=repository, storage=storage, gateway=gateway)

    final_path = storage.build_media_path(
        chat_slug=tracked_chat.slug,
        sent_at=message.sent_at,
        message_id=message.message_id,
        ordinal=0,
        original_filename="interrupt.bin",
        mime_type="application/octet-stream",
        media_type="document",
    )
    temp_path = storage.temporary_path(final_path)

    with pytest.raises(asyncio.CancelledError):
        await engine.run([tracked_chat])

    assert not temp_path.exists()
    sync_run = repository.list_recent_sync_runs(limit=1)[0]
    assert sync_run.status.value == "failed"
    assert sync_run.notes == "Interrupted by user"
    entry = repository.list_archive_entries(ArchiveFilters())[0]
    assert entry.lifecycle_state.value == "failed"
