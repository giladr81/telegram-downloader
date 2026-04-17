from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from datetime import date
from typing import Sequence

from telegram_downloader.config import ConfigurationError
from telegram_downloader.controller import AppController
from telegram_downloader.domain import ArchiveFilters, LifecycleState, SyncProgress, SyncSummary
from telegram_downloader.telegram_client import AuthorizationRequiredError, PasswordRequiredError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="telegram-downloader",
        description="Archive Telegram media from selected chats using a command-line interface.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    setup_parser = subparsers.add_parser("setup", help="Interactively configure and authenticate Telegram access.")
    setup_parser.add_argument("--archive-root", help="Base folder for archive data.")
    setup_parser.add_argument("--api-id", type=int, help="Telegram API ID from my.telegram.org.")
    setup_parser.add_argument("--api-hash", help="Telegram API hash from my.telegram.org.")
    setup_parser.add_argument("--phone-number", help="Telegram phone number in international format.")
    setup_parser.add_argument(
        "--skip-login",
        action="store_true",
        help="Save configuration only and skip the interactive Telegram login step.",
    )

    list_chats_parser = subparsers.add_parser("list-chats", help="List available Telegram chats.")
    list_chats_parser.add_argument("--search", default="", help="Filter chats by title or username.")

    subparsers.add_parser("tracked-chats", help="List tracked chats in the local archive.")

    track_parser = subparsers.add_parser("track", help="Track one or more Telegram chats by Telegram chat ID.")
    track_parser.add_argument(
        "--chat-id",
        dest="chat_ids",
        type=int,
        action="append",
        required=True,
        help="Telegram chat ID to track. Repeat for multiple chats.",
    )

    pause_parser = subparsers.add_parser("pause", help="Pause syncing for a tracked chat by tracked chat ID.")
    pause_parser.add_argument("--tracked-chat-id", type=int, required=True)

    resume_parser = subparsers.add_parser("resume", help="Resume syncing for a tracked chat by tracked chat ID.")
    resume_parser.add_argument("--tracked-chat-id", type=int, required=True)

    sync_parser = subparsers.add_parser("sync", help="Run a manual sync.")
    sync_parser.add_argument(
        "--tracked-chat-id",
        dest="tracked_chat_ids",
        type=int,
        action="append",
        help="Limit sync to specific tracked chat IDs. Repeat for multiple chats.",
    )
    sync_parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print per-event sync output in addition to the live status line.",
    )

    archive_parser = subparsers.add_parser("archive", help="List archive entries from the local database.")
    archive_parser.add_argument("--tracked-chat-id", type=int)
    archive_parser.add_argument("--media-type")
    archive_parser.add_argument(
        "--state",
        choices=[state.value for state in LifecycleState],
        help="Filter by lifecycle state.",
    )
    archive_parser.add_argument(
        "--duplicates",
        choices=["all", "only", "exclude"],
        default="all",
        help="Filter duplicate records.",
    )
    archive_parser.add_argument("--sent-after", type=_parse_date, help="Only include media on or after YYYY-MM-DD.")
    archive_parser.add_argument("--sent-before", type=_parse_date, help="Only include media on or before YYYY-MM-DD.")

    subparsers.add_parser("sync-runs", help="List recent sync runs.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    controller = AppController()

    try:
        return asyncio.run(_run_command(args, controller))
    except KeyboardInterrupt:
        print("Interrupted.")
        return 130
    except (AuthorizationRequiredError, PasswordRequiredError, ConfigurationError, RuntimeError) as exc:
        print(f"Error: {exc}")
        return 1


async def _run_command(args: argparse.Namespace, controller: AppController) -> int:
    command = args.command
    if command == "setup":
        await _run_interactive_setup(args, controller)
        return 0

    if command == "list-chats":
        chats = await controller.list_available_chats(search=args.search)
        if not chats:
            print("No chats found.")
            return 0
        for chat in chats:
            username = f" @{chat.username}" if chat.username else ""
            print(f"{chat.telegram_id}\t{chat.chat_type.value}\t{chat.title}{username}")
        return 0

    if command == "tracked-chats":
        tracked_chats = controller.list_tracked_chats()
        if not tracked_chats:
            print("No tracked chats.")
            return 0
        for chat in tracked_chats:
            last_sync = chat.last_synced_at.isoformat(timespec="seconds") if chat.last_synced_at else "-"
            print(
                f"{chat.id}\t{'active' if chat.is_active else 'paused'}\t"
                f"{chat.telegram_chat_id}\t{chat.chat_type.value}\t{chat.title}\t{last_sync}"
            )
        return 0

    if command == "track":
        snapshots = await controller.track_chats(args.chat_ids)
        if not snapshots:
            raise RuntimeError("No matching Telegram chats were found for the requested --chat-id values.")
        for chat in snapshots:
            print(f"Tracked {chat.title} ({chat.telegram_chat_id}) as tracked chat {chat.id}.")
        return 0

    if command == "pause":
        snapshot = controller.set_tracked_chat_active(args.tracked_chat_id, False)
        print(f"Paused tracked chat {snapshot.id}: {snapshot.title}")
        return 0

    if command == "resume":
        snapshot = controller.set_tracked_chat_active(args.tracked_chat_id, True)
        print(f"Resumed tracked chat {snapshot.id}: {snapshot.title}")
        return 0

    if command == "sync":
        renderer = SyncRenderer(verbose=args.verbose)

        async def progress_update(progress: SyncProgress) -> None:
            renderer.render(progress)

        try:
            summary = await controller.run_manual_sync(
                tracked_chat_ids=args.tracked_chat_ids,
                progress_callback=progress_update,
            )
        except asyncio.CancelledError:
            renderer.interrupt()
            raise
        renderer.finish(summary)
        return 0

    if command == "archive":
        filters = ArchiveFilters(
            tracked_chat_id=args.tracked_chat_id,
            media_type=args.media_type,
            lifecycle_state=LifecycleState(args.state) if args.state else None,
            duplicate_only=_duplicate_filter_value(args.duplicates),
            sent_after=args.sent_after,
            sent_before=args.sent_before,
        )
        entries = controller.list_archive_entries(filters)
        if not entries:
            print("No archive entries found.")
            return 0
        for entry in entries:
            path = entry.local_path or "-"
            print(
                f"{entry.media_record_id}\t{entry.chat_title}\t{entry.sent_at.isoformat(timespec='seconds')}\t"
                f"{entry.media_type}\t{entry.lifecycle_state.value}\t{'dup' if entry.is_duplicate else 'unique'}\t{path}"
            )
        return 0

    if command == "sync-runs":
        sync_runs = controller.list_recent_sync_runs()
        if not sync_runs:
            print("No sync runs found.")
            return 0
        for sync_run in sync_runs:
            finished_at = sync_run.finished_at.isoformat(timespec="seconds") if sync_run.finished_at else "-"
            print(
                f"{sync_run.id}\t{sync_run.status.value}\t"
                f"{sync_run.started_at.isoformat(timespec='seconds')}\t{finished_at}\t"
                f"{sync_run.downloaded_count}\t{sync_run.duplicate_count}\t{sync_run.failed_count}"
            )
        return 0

    raise RuntimeError(f"Unknown command: {command}")


async def _run_interactive_setup(args: argparse.Namespace, controller: AppController) -> None:
    current_config = controller.config
    archive_root = args.archive_root or _prompt("Archive root", current_config.archive_root)
    api_id = args.api_id or _prompt_int("API ID", current_config.api_id)
    api_hash = args.api_hash or _prompt("API hash", current_config.api_hash, secret=True)
    phone_number = args.phone_number or _prompt("Phone number", current_config.phone_number)

    controller.save_setup(
        archive_root=archive_root,
        api_id=api_id,
        api_hash=api_hash,
        phone_number=phone_number,
    )
    print("Saved configuration.")
    print(f"Archive root: {controller.config.archive_root}")
    print(f"Phone number: {controller.config.phone_number}")

    if args.skip_login:
        print("Skipped Telegram login.")
        return

    if await controller.is_authorized():
        print("Telegram session is already authenticated.")
        return

    print("Requesting Telegram login code...")
    await controller.request_login_code(phone_number)
    print("Requested Telegram login code.")
    print("Telegram may deliver the code inside the Telegram app rather than by SMS.")

    code = _prompt("Login code")
    try:
        await controller.complete_login(code=code)
    except PasswordRequiredError:
        password = _prompt("2FA password", secret=True)
        await controller.complete_login(code=code, password=password)
    print("Telegram session authenticated.")


def _parse_date(raw: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid date: {raw}. Use YYYY-MM-DD.") from exc


def _duplicate_filter_value(raw: str) -> bool | None:
    if raw == "only":
        return True
    if raw == "exclude":
        return False
    return None


def _prompt(label: str, current_value: str | None = None, *, secret: bool = False) -> str:
    prompt_label = f"{label}"
    if current_value:
        prompt_label += f" [{current_value}]"
    prompt_label += ": "

    while True:
        value = getpass.getpass(prompt_label) if secret else input(prompt_label)
        value = value.strip()
        if value:
            return value
        if current_value:
            return current_value
        print(f"{label} is required.")


def _prompt_int(label: str, current_value: int | None = None) -> int:
    while True:
        raw = _prompt(label, str(current_value) if current_value is not None else None)
        try:
            return int(raw)
        except ValueError:
            print(f"{label} must be a number.")


class SyncRenderer:
    def __init__(self, *, verbose: bool = False) -> None:
        self._stream = sys.stdout
        self._interactive = self._stream.isatty()
        self._verbose = verbose
        self._last_event_count = 0
        self._last_status_line = ""
        self._live_line_visible = False

    def render(self, progress: SyncProgress) -> None:
        new_events = progress.recent_events[self._last_event_count :]
        self._last_event_count = len(progress.recent_events)

        if self._verbose:
            for event in new_events:
                self._print_event(event)

        if self._interactive:
            self._render_live_status(progress)

    def finish(self, summary: SyncSummary) -> None:
        if self._live_line_visible:
            self._clear_live_line()
            self._stream.write("\n")
            self._stream.flush()
            self._live_line_visible = False
        print(
            f"[sync] status={summary.status.value} "
            f"downloaded={summary.progress.downloaded_count} "
            f"duplicates={summary.progress.duplicate_count} "
            f"failed={summary.progress.failed_count}"
        )

    def interrupt(self) -> None:
        if self._live_line_visible:
            self._clear_live_line()
            self._stream.write("\n")
            self._stream.flush()
            self._live_line_visible = False

    def _print_event(self, event: str) -> None:
        if self._live_line_visible:
            self._clear_live_line()
            self._stream.write("\n")
            self._stream.flush()
            self._live_line_visible = False
        print(f"[sync] {event}")

    def _render_live_status(self, progress: SyncProgress) -> None:
        chat = progress.current_chat_title or "-"
        status_line = (
            f"[sync] chat={chat} "
            f"discovered={progress.discovered_count} "
            f"queued={progress.queued_count} "
            f"downloaded={progress.downloaded_count} "
            f"duplicates={progress.duplicate_count} "
            f"failed={progress.failed_count}"
        )
        if status_line == self._last_status_line:
            return
        self._clear_live_line()
        self._stream.write(f"\r{status_line}")
        self._stream.flush()
        self._last_status_line = status_line
        self._live_line_visible = True

    def _clear_live_line(self) -> None:
        if not self._live_line_visible and not self._last_status_line:
            return
        self._stream.write("\r" + (" " * len(self._last_status_line)) + "\r")
