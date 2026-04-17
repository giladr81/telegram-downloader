from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

from telegram_downloader.domain import LifecycleState, RemoteMedia, RemoteMessage, SyncProgress, SyncRunStatus, SyncSummary, TrackedChatSnapshot
from telegram_downloader.repository import ArchiveRepository
from telegram_downloader.storage import ArchiveStorage, compute_sha256
from telegram_downloader.telegram_client import TelegramGateway


ProgressCallback = Callable[[SyncProgress], Awaitable[None] | None]


class SyncEngine:
    def __init__(
        self,
        *,
        repository: ArchiveRepository,
        storage: ArchiveStorage,
        gateway: TelegramGateway,
        max_concurrency: int = 3,
        max_retries: int = 3,
    ) -> None:
        self.repository = repository
        self.storage = storage
        self.gateway = gateway
        self.max_concurrency = max_concurrency
        self.max_retries = max_retries
        self._progress_lock = asyncio.Lock()

    async def run(
        self,
        tracked_chats: Sequence[TrackedChatSnapshot],
        *,
        progress_callback: ProgressCallback | None = None,
    ) -> SyncSummary:
        sync_run_id = self.repository.create_sync_run([chat.id for chat in tracked_chats])
        progress = SyncProgress(sync_run_id=sync_run_id, status_message="Starting sync")
        await self._notify(progress, progress_callback)

        try:
            for tracked_chat in tracked_chats:
                progress.current_chat_title = tracked_chat.title
                progress.status_message = f"Scanning {tracked_chat.title}"
                progress.add_event(f"Scanning {tracked_chat.title}")
                await self._notify(progress, progress_callback)
                await self._sync_chat(tracked_chat, progress, progress_callback)
        except asyncio.CancelledError:
            progress.status_message = "Sync interrupted by user."
            progress.add_event(progress.status_message)
            self.repository.finish_sync_run(
                sync_run_id,
                progress,
                status=SyncRunStatus.FAILED,
                notes="Interrupted by user",
            )
            raise
        except Exception as exc:
            progress.status_message = f"Sync failed: {exc}"
            progress.add_event(progress.status_message)
            await self._notify(progress, progress_callback)
            summary = self.repository.finish_sync_run(
                sync_run_id,
                progress,
                status=SyncRunStatus.FAILED,
                notes=str(exc),
            )
            return SyncSummary(sync_run_id=summary.id, status=summary.status, progress=progress.clone())

        status = SyncRunStatus.PARTIAL if progress.failed_count else SyncRunStatus.SUCCEEDED
        summary = self.repository.finish_sync_run(sync_run_id, progress, status=status)
        progress.status_message = f"Sync completed with status: {status.value}"
        progress.add_event(progress.status_message)
        await self._notify(progress, progress_callback)
        return SyncSummary(sync_run_id=summary.id, status=summary.status, progress=progress.clone())

    async def _sync_chat(
        self,
        tracked_chat: TrackedChatSnapshot,
        progress: SyncProgress,
        progress_callback: ProgressCallback | None,
    ) -> None:
        queue: asyncio.Queue[tuple[RemoteMessage, RemoteMedia, int] | None] = asyncio.Queue()
        workers = [
            asyncio.create_task(self._download_worker(tracked_chat, queue, progress, progress_callback))
            for _ in range(self.max_concurrency)
        ]
        max_seen_message_id = tracked_chat.last_synced_message_id or 0
        min_message_id = tracked_chat.last_synced_message_id if tracked_chat.first_sync_completed else None

        try:
            async for remote_message in self.gateway.iter_media_messages(
                tracked_chat.telegram_chat_id,
                min_message_id=min_message_id,
            ):
                max_seen_message_id = max(max_seen_message_id, remote_message.message_id)
                message_record_id = self.repository.upsert_message(tracked_chat.id, remote_message)
                for remote_media in remote_message.media:
                    await self._increment(progress, "discovered_count", 1, progress_callback)
                    discovery = self.repository.record_media_discovery(
                        tracked_chat.id,
                        message_record_id,
                        remote_message,
                        remote_media,
                    )
                    if discovery.existing_final_state is not None:
                        async with self._progress_lock:
                            progress.skipped_count += 1
                            progress.add_event(
                                f"Skipped existing media {remote_message.message_id}:{remote_media.ordinal} in {tracked_chat.title}"
                            )
                        await self._notify(progress, progress_callback)
                        continue

                    self.repository.mark_media_state(discovery.media_record_id, LifecycleState.QUEUED)
                    await self._increment(progress, "queued_count", 1, progress_callback)
                    await queue.put((remote_message, remote_media, discovery.media_record_id))

            await queue.join()
            for _ in workers:
                await queue.put(None)
            await asyncio.gather(*workers)

            await self._refresh_remote_changes(tracked_chat)
            self.repository.update_tracked_chat_sync_state(
                tracked_chat.id,
                first_sync_completed=True,
                last_synced_message_id=max_seen_message_id or tracked_chat.last_synced_message_id,
            )
        finally:
            for worker in workers:
                if not worker.done():
                    worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

    async def _download_worker(
        self,
        tracked_chat: TrackedChatSnapshot,
        queue: asyncio.Queue[tuple[RemoteMessage, RemoteMedia, int] | None],
        progress: SyncProgress,
        progress_callback: ProgressCallback | None,
    ) -> None:
        while True:
            payload = await queue.get()
            if payload is None:
                queue.task_done()
                return
            remote_message, remote_media, media_record_id = payload
            try:
                await self._download_one(
                    tracked_chat,
                    remote_message,
                    remote_media,
                    media_record_id,
                    progress,
                    progress_callback,
                )
            finally:
                queue.task_done()

    async def _download_one(
        self,
        tracked_chat: TrackedChatSnapshot,
        remote_message: RemoteMessage,
        remote_media: RemoteMedia,
        media_record_id: int,
        progress: SyncProgress,
        progress_callback: ProgressCallback | None,
    ) -> None:
        self.repository.mark_media_state(media_record_id, LifecycleState.DOWNLOADING)
        await self._notify(progress, progress_callback)

        final_path = self.storage.build_media_path(
            chat_slug=tracked_chat.slug,
            sent_at=remote_message.sent_at,
            message_id=remote_message.message_id,
            ordinal=remote_media.ordinal,
            original_filename=remote_media.original_filename,
            mime_type=remote_media.mime_type,
            media_type=remote_media.media_type,
        )
        temp_path = self.storage.temporary_path(final_path)

        for attempt in range(1, self.max_retries + 1):
            try:
                if temp_path.exists():
                    temp_path.unlink()
                downloaded_path = await self.gateway.download_media(remote_message, remote_media, temp_path)
                content_hash = compute_sha256(downloaded_path)
                duplicate_of_media_id = self.repository.find_existing_media_by_hash(
                    content_hash,
                    exclude_media_id=media_record_id,
                )
                downloaded_path.replace(final_path)
                self.repository.mark_media_downloaded(
                    media_record_id,
                    local_path=str(final_path),
                    content_hash=content_hash,
                    file_size=final_path.stat().st_size,
                    is_duplicate=duplicate_of_media_id is not None,
                    duplicate_of_media_id=duplicate_of_media_id,
                )
                async with self._progress_lock:
                    if duplicate_of_media_id is not None:
                        progress.duplicate_count += 1
                        progress.add_event(
                            f"Downloaded duplicate media {remote_message.message_id}:{remote_media.ordinal} in {tracked_chat.title}"
                        )
                    else:
                        progress.downloaded_count += 1
                        progress.add_event(
                            f"Downloaded media {remote_message.message_id}:{remote_media.ordinal} in {tracked_chat.title}"
                        )
                await self._notify(progress, progress_callback)
                return
            except asyncio.CancelledError:
                if temp_path.exists():
                    temp_path.unlink()
                self.repository.mark_media_state(
                    media_record_id,
                    LifecycleState.FAILED,
                    failure_reason="Interrupted by user",
                )
                raise
            except Exception as exc:
                if temp_path.exists():
                    temp_path.unlink()
                if attempt >= self.max_retries:
                    self.repository.mark_media_state(
                        media_record_id,
                        LifecycleState.FAILED,
                        failure_reason=str(exc),
                    )
                    async with self._progress_lock:
                        progress.failed_count += 1
                        progress.add_event(
                            f"Failed media {remote_message.message_id}:{remote_media.ordinal} in {tracked_chat.title}: {exc}"
                        )
                    await self._notify(progress, progress_callback)
                    return
                await asyncio.sleep(0.25 * attempt)

    async def _refresh_remote_changes(self, tracked_chat: TrackedChatSnapshot) -> None:
        message_ids = self.repository.get_message_id_map(tracked_chat.id)
        for chunk in _chunked(message_ids, size=100):
            state_map = await self.gateway.probe_messages(tracked_chat.telegram_chat_id, list(chunk))
            for message_id, remote_message in state_map.items():
                if remote_message is None:
                    self.repository.mark_message_deleted(tracked_chat.id, message_id)
                    continue
                self.repository.upsert_message(tracked_chat.id, remote_message)

    async def _increment(
        self,
        progress: SyncProgress,
        field_name: str,
        amount: int,
        progress_callback: ProgressCallback | None,
    ) -> None:
        async with self._progress_lock:
            current_value = getattr(progress, field_name)
            setattr(progress, field_name, current_value + amount)
        await self._notify(progress, progress_callback)

    async def _notify(self, progress: SyncProgress, progress_callback: ProgressCallback | None) -> None:
        if progress.sync_run_id is not None:
            self.repository.update_sync_run_progress(progress.sync_run_id, progress)
        if progress_callback is None:
            return
        result = progress_callback(progress.clone())
        if asyncio.iscoroutine(result):
            await result


def _chunked(values: list[int], *, size: int) -> list[list[int]]:
    return [values[index : index + size] for index in range(0, len(values), size)]
