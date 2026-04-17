from __future__ import annotations

from textual.app import App

from telegram_downloader.config import ConfigurationError
from telegram_downloader.controller import AppController
from telegram_downloader.telegram_client import AuthorizationRequiredError, PasswordRequiredError
from telegram_downloader.screens import ArchiveBrowserScreen, ChatPickerScreen, SetupScreen, SyncDashboardScreen


class TelegramDownloaderApp(App[None]):
    CSS_PATH = "styles.tcss"
    TITLE = "telegram-downloader"
    BINDINGS = [
        ("f1", "show_setup", "Setup"),
        ("f2", "show_chats", "Chats"),
        ("f3", "show_sync", "Sync"),
        ("f4", "show_archive", "Archive"),
        ("q", "quit", "Quit"),
    ]

    def __init__(self, controller: AppController | None = None) -> None:
        super().__init__()
        self.controller = controller or AppController()

    async def on_mount(self) -> None:
        try:
            self.install_screen(SetupScreen(), name="setup")
            self.install_screen(ChatPickerScreen(), name="chats")
            self.install_screen(SyncDashboardScreen(), name="sync")
            self.install_screen(ArchiveBrowserScreen(), name="archive")
            self.push_screen("setup" if not self.controller.config.is_complete else "chats")
        except Exception as exc:
            self.report_error(exc, title="Startup error")
            raise

    def report_error(self, error: Exception | str, *, title: str = "Error") -> str:
        message = self._message_for_error(error)
        self.notify(message, title=title, severity="error", timeout=8)
        return message

    def action_show_setup(self) -> None:
        self._switch_screen("setup", title="Navigation error")

    def action_show_chats(self) -> None:
        self._switch_screen("chats", title="Navigation error")

    def action_show_sync(self) -> None:
        self._switch_screen("sync", title="Navigation error")

    def action_show_archive(self) -> None:
        self._switch_screen("archive", title="Navigation error")

    def _switch_screen(self, screen_name: str, *, title: str) -> None:
        try:
            self.switch_screen(screen_name)
        except Exception as exc:
            self.report_error(exc, title=title)

    def _message_for_error(self, error: Exception | str) -> str:
        if isinstance(error, str):
            return error
        if isinstance(error, AuthorizationRequiredError):
            return "Complete Telegram login in Setup before opening this part of the app."
        if isinstance(error, PasswordRequiredError):
            return "Telegram requires your 2FA password. Enter it in Setup and try again."
        if isinstance(error, ConfigurationError):
            return str(error)
        message = str(error).strip()
        return message or error.__class__.__name__
