from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytest.importorskip("textual")

from telegram_downloader.app import TelegramDownloaderApp
from telegram_downloader.config import AppConfig
from telegram_downloader.domain import ArchiveEntry, ArchiveFilters, ChatType, LifecycleState, RemoteChat, SyncProgress, SyncRunSnapshot, SyncRunStatus, SyncSummary, TrackedChatSnapshot
from textual.widgets import Static


class FakeController:
    def __init__(self, *, configured: bool) -> None:
        self.config = AppConfig(
            archive_root="/tmp/archive" if configured else None,
            api_id=123 if configured else None,
            api_hash="hash" if configured else None,
            phone_number="+15551234567",
        )
        self.available = [
            RemoteChat(telegram_id=1, title="Alice", chat_type=ChatType.DM, username="alice"),
            RemoteChat(telegram_id=2, title="Bot Echo", chat_type=ChatType.BOT, username="echo_bot"),
        ]
        self.tracked = [
            TrackedChatSnapshot(
                id=10,
                telegram_chat_id=1,
                title="Alice",
                slug="alice-1",
                chat_type=ChatType.DM,
                username="alice",
                is_active=True,
                first_sync_completed=True,
                last_synced_message_id=22,
                last_synced_at=datetime(2024, 3, 1, 12, 0, tzinfo=UTC),
            )
        ]
        self.sync_runs = [
            SyncRunSnapshot(
                id=1,
                started_at=datetime(2024, 3, 1, 12, 0, tzinfo=UTC),
                finished_at=datetime(2024, 3, 1, 12, 5, tzinfo=UTC),
                status=SyncRunStatus.SUCCEEDED,
                target_chat_ids="10",
                discovered_count=3,
                queued_count=3,
                downloaded_count=2,
                duplicate_count=1,
                skipped_count=0,
                failed_count=0,
                notes=None,
            )
        ]

    def save_setup(self, **_kwargs):
        self.config.archive_root = "/tmp/archive"
        self.config.api_id = 123
        self.config.api_hash = "hash"
        return self.config

    async def request_login_code(self, _phone_number: str) -> None:
        return None

    async def complete_login(self, code: str, password: str | None = None) -> None:
        return None

    async def list_available_chats(self, search: str = ""):
        if not search:
            return self.available
        needle = search.casefold()
        return [chat for chat in self.available if needle in chat.title.casefold()]

    def track_cached_chats(self, _telegram_chat_ids):
        return self.tracked

    def list_tracked_chats(self):
        return self.tracked

    def set_tracked_chat_active(self, tracked_chat_id: int, is_active: bool):
        chat = self.tracked[0]
        self.tracked[0] = TrackedChatSnapshot(
            id=chat.id,
            telegram_chat_id=chat.telegram_chat_id,
            title=chat.title,
            slug=chat.slug,
            chat_type=chat.chat_type,
            username=chat.username,
            is_active=is_active,
            first_sync_completed=chat.first_sync_completed,
            last_synced_message_id=chat.last_synced_message_id,
            last_synced_at=chat.last_synced_at,
        )
        return self.tracked[0]

    def list_archive_entries(self, _filters: ArchiveFilters):
        return [
            ArchiveEntry(
                media_record_id=1,
                tracked_chat_id=10,
                chat_title="Alice",
                chat_slug="alice-1",
                telegram_message_id=22,
                sent_at=datetime(2024, 3, 1, 12, 0, tzinfo=UTC),
                message_text="hello",
                sender_name="Alice",
                media_type="photo",
                lifecycle_state=LifecycleState.DOWNLOADED,
                local_path="/tmp/archive/alice-1/2024/03/file.jpg",
                original_filename="file.jpg",
                content_hash="hash",
                is_duplicate=False,
                remote_deleted=False,
                remote_edited=False,
                file_size=10,
            )
        ]

    def list_recent_sync_runs(self):
        return self.sync_runs

    async def run_manual_sync(self, *, tracked_chat_ids=None, progress_callback=None):
        progress = SyncProgress(
            sync_run_id=1,
            current_chat_title="Alice",
            discovered_count=1,
            queued_count=1,
            downloaded_count=1,
            duplicate_count=0,
            skipped_count=0,
            failed_count=0,
            status_message="done",
        )
        progress.add_event("Downloaded media 22:0 in Alice")
        if progress_callback is not None:
            await progress_callback(progress)
        return SyncSummary(sync_run_id=1, status=SyncRunStatus.SUCCEEDED, progress=progress)


@pytest.mark.asyncio
async def test_app_shows_setup_screen_for_incomplete_config() -> None:
    app = TelegramDownloaderApp(controller=FakeController(configured=False))
    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.screen.query_one("#archive-root")


@pytest.mark.asyncio
async def test_app_can_navigate_and_render_main_screens() -> None:
    app = TelegramDownloaderApp(controller=FakeController(configured=True))
    async with app.run_test() as pilot:
        await pilot.pause()
        app.action_show_chats()
        await pilot.pause()
        assert app.screen.query_one("#available-chats")

        app.action_show_sync()
        await pilot.pause()
        assert app.screen.query_one("#sync-history")

        app.action_show_archive()
        await pilot.pause()
        assert app.screen.query_one("#archive-table")


class FailingChatController(FakeController):
    async def list_available_chats(self, search: str = ""):
        raise RuntimeError("Chat load failed")


@pytest.mark.asyncio
async def test_chat_screen_reports_mount_errors_without_crashing() -> None:
    app = TelegramDownloaderApp(controller=FailingChatController(configured=True))
    async with app.run_test() as pilot:
        await pilot.pause()
        status = app.screen.query_one("#chat-picker-status", Static)
        assert "Chat load failed" in str(status.content)
