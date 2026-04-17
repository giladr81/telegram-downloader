from __future__ import annotations

from datetime import date

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, RichLog, Select, Static

from telegram_downloader.config import ConfigurationError
from telegram_downloader.controller import AppController
from telegram_downloader.domain import ArchiveEntry, ArchiveFilters, LifecycleState


class ManagedScreen(Screen[None]):
    @property
    def controller(self) -> AppController:
        return self.app.controller

    def report_error(
        self,
        error: Exception | str,
        *,
        title: str,
        status_widget_id: str | None = None,
    ) -> str:
        message = self.app.report_error(error, title=title)
        if status_widget_id is not None:
            try:
                self.query_one(status_widget_id, Static).update(message)
            except Exception:
                pass
        return message


class SetupScreen(ManagedScreen):
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with VerticalScroll(id="setup-screen"):
            yield Static("First-run setup", classes="screen-title")
            yield Static(
                "Choose where the local archive will live on disk, then connect your Telegram account.",
                classes="setup-intro",
            )
            with Vertical(classes="panel"):
                yield Static("Archive folder", classes="field-label")
                yield Static(
                    "Base folder where downloaded media and the local SQLite archive database will be stored.",
                    classes="field-help",
                )
                yield Input(
                    placeholder="Example: /Users/yourname/Telegram Archive",
                    id="archive-root",
                )
                yield Static("Telegram API ID", classes="field-label")
                yield Static(
                    "Numeric API ID from my.telegram.org/apps for your personal Telegram client app.",
                    classes="field-help",
                )
                yield Input(placeholder="Example: 12345678", id="api-id")
                yield Static("Telegram API hash", classes="field-label")
                yield Static(
                    "API hash paired with your API ID from my.telegram.org/apps.",
                    classes="field-help",
                )
                yield Input(
                    placeholder="Example: 0123456789abcdef0123456789abcdef",
                    id="api-hash",
                    password=True,
                )
                yield Static("Phone number", classes="field-label")
                yield Static(
                    "Your Telegram account phone number in international format, for example +15551234567.",
                    classes="field-help",
                )
                yield Input(placeholder="Example: +15551234567", id="phone-number")
                yield Static("Login code", classes="field-label")
                yield Static(
                    "The one-time code Telegram sends after you press Request code.",
                    classes="field-help",
                )
                yield Input(placeholder="Example: 12345", id="login-code")
                yield Static("2FA password", classes="field-label")
                yield Static(
                    "Only needed if your Telegram account has two-step verification enabled.",
                    classes="field-help",
                )
                yield Input(
                    placeholder="Leave blank unless Telegram asks for it",
                    id="login-password",
                    password=True,
                )
                with Horizontal(classes="button-row"):
                    yield Button("Save settings", id="save-settings", variant="primary")
                    yield Button("Request code", id="request-code")
                    yield Button("Complete login", id="complete-login")
                    yield Button("Continue", id="continue")
                yield Static("", id="setup-status", classes="status")
        yield Footer()

    def on_mount(self) -> None:
        controller = self.controller
        config = controller.config
        self.query_one("#archive-root", Input).value = config.archive_root or ""
        self.query_one("#api-id", Input).value = str(config.api_id or "")
        self.query_one("#api-hash", Input).value = config.api_hash or ""
        self.query_one("#phone-number", Input).value = config.phone_number or ""

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        try:
            if button_id == "save-settings":
                self._save_setup()
                self._set_status("Settings saved.")
            elif button_id == "request-code":
                self._save_setup()
                phone_number = self.query_one("#phone-number", Input).value.strip()
                self._set_status("Requesting login code from Telegram...")
                self.run_worker(
                    self._request_login_code(phone_number),
                    group="setup-auth",
                    exclusive=True,
                )
            elif button_id == "complete-login":
                code = self.query_one("#login-code", Input).value.strip()
                password = self.query_one("#login-password", Input).value.strip() or None
                self._set_status("Completing Telegram login...")
                self.run_worker(
                    self._complete_login(code=code, password=password),
                    group="setup-auth",
                    exclusive=True,
                )
            elif button_id == "continue":
                await self._continue_to_chats()
        except Exception as exc:
            self.report_error(exc, title="Setup error", status_widget_id="#setup-status")

    def _save_setup(self) -> None:
        archive_root = self.query_one("#archive-root", Input).value.strip()
        api_id_raw = self.query_one("#api-id", Input).value.strip()
        api_hash = self.query_one("#api-hash", Input).value.strip()
        phone_number = self.query_one("#phone-number", Input).value.strip() or None
        if not archive_root:
            raise ConfigurationError("Choose an archive folder before saving settings.")
        if not api_id_raw:
            raise ConfigurationError("API ID is required.")
        if not api_hash:
            raise ConfigurationError("API hash is required.")
        self.controller.save_setup(
            archive_root=archive_root,
            api_id=int(api_id_raw),
            api_hash=api_hash,
            phone_number=phone_number,
        )

    async def _continue_to_chats(self) -> None:
        if not self.controller.config.is_complete:
            raise ConfigurationError("Complete setup before opening chats.")
        if not await self.controller.is_authorized():
            raise ConfigurationError("Authenticate with Telegram before opening chats.")
        self.app.action_show_chats()

    async def _request_login_code(self, phone_number: str) -> None:
        try:
            await self.controller.request_login_code(phone_number)
            self._set_status("Login code requested. Enter the code and complete login.")
        except Exception as exc:
            self.report_error(exc, title="Setup error", status_widget_id="#setup-status")

    async def _complete_login(self, *, code: str, password: str | None) -> None:
        try:
            await self.controller.complete_login(code=code, password=password)
            self._set_status("Telegram session authenticated. You can continue to chat selection.")
        except Exception as exc:
            self.report_error(exc, title="Setup error", status_widget_id="#setup-status")

    def _set_status(self, message: str) -> None:
        self.query_one("#setup-status", Static).update(message)


class ChatPickerScreen(ManagedScreen):
    def __init__(self) -> None:
        super().__init__()
        self.available_chat_lookup: dict[int, str] = {}
        self.available_chat_cache = {}
        self.selected_available_chat_id: int | None = None
        self.selected_tracked_chat_id: int | None = None
        self.tracked_chat_active_state: dict[int, bool] = {}

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with VerticalScroll(id="chat-picker-screen"):
            yield Static("Chat picker", classes="screen-title")
            with Horizontal(classes="button-row"):
                yield Input(placeholder="Search chats", id="chat-search")
                yield Button("Refresh", id="refresh-available", variant="primary")
                yield Button("Track selected", id="track-selected")
                yield Button("Pause / resume", id="toggle-tracked")
                yield Button("Open sync", id="open-sync")
            yield Static("", id="chat-picker-status", classes="status")
            with Horizontal(classes="split-panels"):
                with Vertical(classes="panel"):
                    yield Static("Available chats")
                    yield DataTable(id="available-chats")
                with Vertical(classes="panel"):
                    yield Static("Tracked chats")
                    yield DataTable(id="tracked-chats")
        yield Footer()

    async def on_mount(self) -> None:
        available_table = self.query_one("#available-chats", DataTable)
        tracked_table = self.query_one("#tracked-chats", DataTable)
        available_table.cursor_type = "row"
        tracked_table.cursor_type = "row"
        available_table.add_columns("Title", "Type", "Username")
        tracked_table.add_columns("Title", "Type", "Active", "Last Sync")
        self._set_status("Loading chats...")
        self.run_worker(self._load_initial_state(), group="chat-picker", exclusive=True)

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        try:
            if button_id == "refresh-available":
                await self._refresh_available()
            elif button_id == "track-selected":
                if self.selected_available_chat_id is None:
                    raise RuntimeError("Choose an available chat first.")
                self.controller.track_cached_chats([self.selected_available_chat_id])
                await self._refresh_all(status="Tracked selected chat.")
            elif button_id == "toggle-tracked":
                if self.selected_tracked_chat_id is None:
                    raise RuntimeError("Choose a tracked chat first.")
                current_state = self.tracked_chat_active_state[self.selected_tracked_chat_id]
                snapshot = self.controller.set_tracked_chat_active(
                    self.selected_tracked_chat_id,
                    not current_state,
                )
                await self._refresh_all(
                    status=f"{snapshot.title} is now {'active' if snapshot.is_active else 'paused'}."
                )
            elif button_id == "open-sync":
                self.app.action_show_sync()
        except Exception as exc:
            self.report_error(exc, title="Chat picker error", status_widget_id="#chat-picker-status")

    async def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "chat-search":
            return
        try:
            await self._refresh_available()
        except Exception as exc:
            self.report_error(exc, title="Chat picker error", status_widget_id="#chat-picker-status")

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id == "available-chats" and event.row_key is not None:
            self.selected_available_chat_id = int(str(event.row_key.value))
        if event.data_table.id == "tracked-chats" and event.row_key is not None:
            self.selected_tracked_chat_id = int(str(event.row_key.value))

    async def _refresh_all(self, *, status: str | None = None) -> None:
        await self._refresh_available()
        self._refresh_tracked()
        if status:
            self._set_status(status)

    async def _load_initial_state(self) -> None:
        try:
            await self._refresh_all()
            if not self.available_chat_cache:
                self._set_status("No chats loaded yet.")
        except Exception as exc:
            self.report_error(exc, title="Chat picker error", status_widget_id="#chat-picker-status")

    async def _refresh_available(self) -> None:
        search_value = self.query_one("#chat-search", Input).value.strip()
        chats = await self.controller.list_available_chats(search=search_value)
        table = self.query_one("#available-chats", DataTable)
        table.clear(columns=False)
        self.available_chat_cache = {chat.telegram_id: chat for chat in chats}
        self.selected_available_chat_id = None
        for chat in chats:
            table.add_row(chat.title, chat.chat_type.value, chat.username or "", key=str(chat.telegram_id))

    def _refresh_tracked(self) -> None:
        table = self.query_one("#tracked-chats", DataTable)
        table.clear(columns=False)
        self.selected_tracked_chat_id = None
        self.tracked_chat_active_state.clear()
        for chat in self.controller.list_tracked_chats():
            self.tracked_chat_active_state[chat.id] = chat.is_active
            last_sync = chat.last_synced_at.isoformat(timespec="seconds") if chat.last_synced_at else "Never"
            table.add_row(chat.title, chat.chat_type.value, "yes" if chat.is_active else "no", last_sync, key=str(chat.id))

    def _set_status(self, message: str) -> None:
        self.query_one("#chat-picker-status", Static).update(message)


class SyncDashboardScreen(ManagedScreen):
    def __init__(self) -> None:
        super().__init__()
        self._log_length = 0

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with VerticalScroll(id="sync-dashboard-screen"):
            yield Static("Sync dashboard", classes="screen-title")
            with Horizontal(classes="button-row"):
                yield Button("Refresh", id="refresh-sync", variant="primary")
                yield Button("Start manual sync", id="start-sync")
                yield Button("Open archive", id="open-archive")
            yield Static("", id="sync-stats", classes="status")
            with Horizontal(classes="split-panels"):
                with Vertical(classes="panel"):
                    yield Static("Tracked chats")
                    yield DataTable(id="sync-tracked-chats")
                with Vertical(classes="panel"):
                    yield Static("Recent sync runs")
                    yield DataTable(id="sync-history")
            with Vertical(classes="panel"):
                yield Static("Sync log")
                yield RichLog(id="sync-log", wrap=True, highlight=True, auto_scroll=True)
        yield Footer()

    def on_mount(self) -> None:
        tracked_table = self.query_one("#sync-tracked-chats", DataTable)
        history_table = self.query_one("#sync-history", DataTable)
        tracked_table.add_columns("Title", "Active", "First Sync", "Last Sync")
        history_table.add_columns("Run ID", "Status", "Started", "Finished", "Downloaded", "Duplicates", "Failed")
        try:
            self._refresh_tables()
        except Exception as exc:
            self.report_error(exc, title="Sync dashboard error", status_widget_id="#sync-stats")

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        try:
            if button_id == "refresh-sync":
                self._refresh_tables()
            elif button_id == "start-sync":
                await self._start_sync()
            elif button_id == "open-archive":
                self.app.action_show_archive()
        except Exception as exc:
            self.report_error(exc, title="Sync dashboard error", status_widget_id="#sync-stats")

    async def _start_sync(self) -> None:
        log = self.query_one("#sync-log", RichLog)
        self._log_length = 0
        log.clear()

        async def update(progress) -> None:
            self._render_progress(progress)

        summary = await self.controller.run_manual_sync(progress_callback=update)
        self._render_progress(summary.progress)
        self._set_stats(f"Manual sync finished with status: {summary.status.value}")
        self._refresh_tables()

    def _render_progress(self, progress) -> None:
        stats = (
            f"Chat: {progress.current_chat_title or '-'} | "
            f"discovered={progress.discovered_count} queued={progress.queued_count} "
            f"downloaded={progress.downloaded_count} duplicates={progress.duplicate_count} "
            f"skipped={progress.skipped_count} failed={progress.failed_count}"
        )
        self._set_stats(stats)
        if len(progress.recent_events) <= self._log_length:
            return
        log = self.query_one("#sync-log", RichLog)
        for entry in progress.recent_events[self._log_length :]:
            log.write(entry)
        self._log_length = len(progress.recent_events)

    def _refresh_tables(self) -> None:
        tracked_table = self.query_one("#sync-tracked-chats", DataTable)
        history_table = self.query_one("#sync-history", DataTable)
        tracked_table.clear(columns=False)
        history_table.clear(columns=False)
        for chat in self.controller.list_tracked_chats():
            tracked_table.add_row(
                chat.title,
                "yes" if chat.is_active else "no",
                "yes" if chat.first_sync_completed else "no",
                chat.last_synced_at.isoformat(timespec="seconds") if chat.last_synced_at else "Never",
            )
        for sync_run in self.controller.list_recent_sync_runs():
            history_table.add_row(
                str(sync_run.id),
                sync_run.status.value,
                sync_run.started_at.isoformat(timespec="seconds"),
                sync_run.finished_at.isoformat(timespec="seconds") if sync_run.finished_at else "-",
                str(sync_run.downloaded_count),
                str(sync_run.duplicate_count),
                str(sync_run.failed_count),
            )

    def _set_stats(self, message: str) -> None:
        self.query_one("#sync-stats", Static).update(message)


class ArchiveBrowserScreen(ManagedScreen):
    def __init__(self) -> None:
        super().__init__()
        self.selected_entry: ArchiveEntry | None = None
        self.entry_lookup: dict[int, ArchiveEntry] = {}

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with VerticalScroll(id="archive-browser-screen"):
            yield Static("Archive browser", classes="screen-title")
            with Horizontal(classes="button-row"):
                yield Select([("All chats", "all")], value="all", id="filter-chat")
                yield Select(
                    [("All media", "all")] + [(value.title(), value) for value in self._media_type_values()],
                    value="all",
                    id="filter-media-type",
                )
                yield Select(
                    [("All states", "all")] + [(value.value.title(), value.value) for value in LifecycleState],
                    value="all",
                    id="filter-state",
                )
                yield Select(
                    [("All duplicates", "all"), ("Only duplicates", "true"), ("Only uniques", "false")],
                    value="all",
                    id="filter-duplicate",
                )
            with Horizontal(classes="button-row"):
                yield Input(placeholder="Sent after (YYYY-MM-DD)", id="filter-sent-after")
                yield Input(placeholder="Sent before (YYYY-MM-DD)", id="filter-sent-before")
                yield Button("Refresh", id="refresh-archive", variant="primary")
            yield Static("", id="archive-status", classes="status")
            with Horizontal(classes="split-panels"):
                with Vertical(classes="panel"):
                    yield DataTable(id="archive-table")
                with Vertical(classes="panel"):
                    yield Static("Entry detail")
                    yield Static("", id="archive-detail", classes="detail")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#archive-table", DataTable)
        table.cursor_type = "row"
        table.add_columns("Chat", "Sent At", "Media", "State", "Duplicate", "Path")
        try:
            self._refresh_chat_filter()
            self._refresh_entries()
        except Exception as exc:
            self.report_error(exc, title="Archive browser error", status_widget_id="#archive-status")

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        try:
            if event.button.id == "refresh-archive":
                self._refresh_chat_filter()
                self._refresh_entries()
        except Exception as exc:
            self.report_error(exc, title="Archive browser error", status_widget_id="#archive-status")

    def on_select_changed(self, _event: Select.Changed) -> None:
        self._refresh_entries()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id in {"filter-sent-after", "filter-sent-before"}:
            self._refresh_entries()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id != "archive-table" or event.row_key is None:
            return
        media_record_id = int(str(event.row_key.value))
        self.selected_entry = self.entry_lookup.get(media_record_id)
        self._refresh_detail()

    def _refresh_chat_filter(self) -> None:
        options = [("All chats", "all")]
        for chat in self.controller.list_tracked_chats():
            options.append((chat.title, str(chat.id)))
        chat_filter = self.query_one("#filter-chat", Select)
        chat_filter.set_options(options)

    def _refresh_entries(self) -> None:
        try:
            filters = self._build_filters()
            entries = self.controller.list_archive_entries(filters)
        except Exception as exc:
            self._set_status(str(exc))
            return

        table = self.query_one("#archive-table", DataTable)
        table.clear(columns=False)
        self.entry_lookup = {}
        for entry in entries:
            self.entry_lookup[entry.media_record_id] = entry
            table.add_row(
                entry.chat_title,
                entry.sent_at.isoformat(timespec="seconds"),
                entry.media_type,
                entry.lifecycle_state.value,
                "yes" if entry.is_duplicate else "no",
                entry.local_path or "",
                key=str(entry.media_record_id),
            )
        self._set_status(f"Loaded {len(entries)} archive entries.")
        self.selected_entry = entries[0] if entries else None
        self._refresh_detail()

    def _refresh_detail(self) -> None:
        detail = self.query_one("#archive-detail", Static)
        if self.selected_entry is None:
            detail.update("No archive entry selected.")
            return
        entry = self.selected_entry
        detail.update(
            "\n".join(
                [
                    f"Chat: {entry.chat_title}",
                    f"Sent: {entry.sent_at.isoformat(timespec='seconds')}",
                    f"Sender: {entry.sender_name or '-'}",
                    f"Media: {entry.media_type}",
                    f"State: {entry.lifecycle_state.value}",
                    f"Duplicate: {'yes' if entry.is_duplicate else 'no'}",
                    f"Remote deleted: {'yes' if entry.remote_deleted else 'no'}",
                    f"Remote edited: {'yes' if entry.remote_edited else 'no'}",
                    f"Original filename: {entry.original_filename or '-'}",
                    f"Stored path: {entry.local_path or '-'}",
                    "",
                    entry.message_text or "",
                ]
            )
        )

    def _build_filters(self) -> ArchiveFilters:
        tracked_chat_value = self.query_one("#filter-chat", Select).value
        media_type_value = self.query_one("#filter-media-type", Select).value
        state_value = self.query_one("#filter-state", Select).value
        duplicate_value = self.query_one("#filter-duplicate", Select).value
        sent_after_raw = self.query_one("#filter-sent-after", Input).value.strip()
        sent_before_raw = self.query_one("#filter-sent-before", Input).value.strip()
        return ArchiveFilters(
            tracked_chat_id=None if tracked_chat_value in {None, "all"} else int(str(tracked_chat_value)),
            media_type=None if media_type_value in {None, "all"} else str(media_type_value),
            lifecycle_state=None if state_value in {None, "all"} else LifecycleState(str(state_value)),
            duplicate_only=None
            if duplicate_value in {None, "all"}
            else str(duplicate_value) == "true",
            sent_after=date.fromisoformat(sent_after_raw) if sent_after_raw else None,
            sent_before=date.fromisoformat(sent_before_raw) if sent_before_raw else None,
        )

    def _media_type_values(self) -> list[str]:
        return ["audio", "document", "gif", "photo", "sticker", "video", "video_note", "voice"]

    def _set_status(self, message: str) -> None:
        self.query_one("#archive-status", Static).update(message)
