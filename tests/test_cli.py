from __future__ import annotations

from dataclasses import dataclass, field

from telegram_downloader import cli
from telegram_downloader.config import AppConfig
from telegram_downloader.domain import ChatType, RemoteChat, SyncProgress, SyncRunStatus, SyncSummary, TrackedChatSnapshot


@dataclass
class FakeController:
    config: AppConfig = field(
        default_factory=lambda: AppConfig(
            archive_root="/tmp/archive",
            api_id=123,
            api_hash="hash",
            phone_number="+15551234567",
        )
    )

    def __post_init__(self) -> None:
        self.saved_setup: dict | None = None
        self.requested_phone_number: str | None = None
        self.completed_login: tuple[str, str | None] | None = None
        self.authorized = False

    def save_setup(self, **kwargs):
        self.saved_setup = kwargs
        self.config = AppConfig(**kwargs)
        return self.config

    async def is_authorized(self) -> bool:
        return self.authorized

    async def request_login_code(self, phone_number: str) -> None:
        self.requested_phone_number = phone_number
        self.config.phone_code_hash = "phone-code-hash"

    async def complete_login(self, code: str, password: str | None = None) -> None:
        self.completed_login = (code, password)
        self.authorized = True
        self.config.phone_code_hash = None

    async def list_available_chats(self, search: str = ""):
        chats = [
            RemoteChat(telegram_id=1, title="Alice", chat_type=ChatType.DM, username="alice"),
            RemoteChat(telegram_id=2, title="Group Beta", chat_type=ChatType.GROUP, username=None),
        ]
        if not search:
            return chats
        return [chat for chat in chats if search.casefold() in chat.title.casefold()]

    async def track_chats(self, telegram_chat_ids):
        return [
            TrackedChatSnapshot(
                id=10,
                telegram_chat_id=telegram_chat_ids[0],
                title="Alice",
                slug="alice-1",
                chat_type=ChatType.DM,
                username="alice",
                is_active=True,
                first_sync_completed=False,
                last_synced_message_id=None,
                last_synced_at=None,
            )
        ]

    def list_tracked_chats(self):
        return []

    def set_tracked_chat_active(self, tracked_chat_id: int, is_active: bool):
        return TrackedChatSnapshot(
            id=tracked_chat_id,
            telegram_chat_id=1,
            title="Alice",
            slug="alice-1",
            chat_type=ChatType.DM,
            username="alice",
            is_active=is_active,
            first_sync_completed=False,
            last_synced_message_id=None,
            last_synced_at=None,
        )

    async def run_manual_sync(self, *, tracked_chat_ids=None, progress_callback=None):
        progress = SyncProgress(sync_run_id=1, downloaded_count=1, duplicate_count=0, failed_count=0)
        progress.add_event("Downloaded media 22:0 in Alice")
        if progress_callback is not None:
            await progress_callback(progress)
        return SyncSummary(sync_run_id=1, status=SyncRunStatus.SUCCEEDED, progress=progress)

    def list_archive_entries(self, filters):
        return []

    def list_recent_sync_runs(self):
        return []


def test_setup_command_saves_configuration(monkeypatch, capsys) -> None:
    controller = FakeController()
    monkeypatch.setattr(cli, "AppController", lambda: controller)
    monkeypatch.setattr("builtins.input", lambda _prompt: "12345")

    exit_code = cli.main(
        [
            "setup",
            "--archive-root",
            "/tmp/archive",
            "--api-id",
            "123",
            "--api-hash",
            "hash",
            "--phone-number",
            "+15551234567",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert controller.saved_setup is not None
    assert "Saved configuration." in captured.out
    assert "Telegram session authenticated." in captured.out
    assert controller.completed_login == ("12345", None)


def test_setup_command_can_skip_login(monkeypatch, capsys) -> None:
    controller = FakeController()
    monkeypatch.setattr(cli, "AppController", lambda: controller)

    exit_code = cli.main(
        [
            "setup",
            "--archive-root",
            "/tmp/archive",
            "--api-id",
            "123",
            "--api-hash",
            "hash",
            "--phone-number",
            "+15551234567",
            "--skip-login",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "Skipped Telegram login." in captured.out
    assert controller.completed_login is None


def test_list_chats_prints_results(monkeypatch, capsys) -> None:
    controller = FakeController()
    monkeypatch.setattr(cli, "AppController", lambda: controller)

    exit_code = cli.main(["list-chats", "--search", "Alice"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "Alice" in captured.out
    assert "Group Beta" not in captured.out


def test_sync_command_prints_progress_and_summary(monkeypatch, capsys) -> None:
    controller = FakeController()
    monkeypatch.setattr(cli, "AppController", lambda: controller)

    exit_code = cli.main(["sync"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "[sync] Downloaded media 22:0 in Alice" not in captured.out
    assert "[sync] status=succeeded downloaded=1 duplicates=0 failed=0" in captured.out


def test_sync_command_verbose_prints_events(monkeypatch, capsys) -> None:
    controller = FakeController()
    monkeypatch.setattr(cli, "AppController", lambda: controller)

    exit_code = cli.main(["sync", "--verbose"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "[sync] Downloaded media 22:0 in Alice" in captured.out
    assert "[sync] status=succeeded downloaded=1 duplicates=0 failed=0" in captured.out
