from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path

from telegram_downloader.config import AppConfig, ConfigManager, ConfigurationError
from telegram_downloader.database import DatabaseManager
from telegram_downloader.domain import ArchiveEntry, ArchiveFilters, RemoteChat, SyncSummary, TrackedChatSnapshot
from telegram_downloader.repository import ArchiveRepository
from telegram_downloader.storage import ArchiveStorage
from telegram_downloader.sync_engine import ProgressCallback, SyncEngine
from telegram_downloader.telegram_client import TelethonGateway


class AppController:
    def __init__(self, config_manager: ConfigManager | None = None) -> None:
        self.config_manager = config_manager or ConfigManager()
        self.config = self.config_manager.load()
        self._database: DatabaseManager | None = None
        self._repository: ArchiveRepository | None = None
        self._storage: ArchiveStorage | None = None
        self._gateway: TelethonGateway | None = None
        self._available_chat_cache: dict[int, RemoteChat] = {}
        self._sync_lock = asyncio.Lock()
        if self.config.is_complete:
            self._initialize_archive()

    @property
    def repository(self) -> ArchiveRepository:
        if self._repository is None:
            raise ConfigurationError("Archive storage is not configured yet.")
        return self._repository

    @property
    def storage(self) -> ArchiveStorage:
        if self._storage is None:
            raise ConfigurationError("Archive storage is not configured yet.")
        return self._storage

    def save_setup(
        self,
        *,
        archive_root: str,
        api_id: int,
        api_hash: str,
        phone_number: str | None = None,
    ) -> AppConfig:
        config = AppConfig(
            archive_root=archive_root,
            api_id=api_id,
            api_hash=api_hash,
            phone_number=phone_number or None,
            phone_code_hash=None,
        )
        self.config = self.config_manager.save(config)
        self._initialize_archive()
        self._gateway = None
        return self.config

    async def is_authorized(self) -> bool:
        gateway = await self._get_gateway()
        return await gateway.is_authorized()

    async def request_login_code(self, phone_number: str) -> None:
        if not phone_number:
            raise ConfigurationError("A phone number is required to request a Telegram login code.")
        self._update_phone_number(phone_number)
        gateway = await self._get_gateway()
        phone_code_hash = await gateway.request_login_code(phone_number)
        self.config.phone_code_hash = phone_code_hash
        self.config_manager.save(self.config)

    async def complete_login(self, code: str, password: str | None = None) -> None:
        gateway = await self._get_gateway()
        await gateway.complete_login(
            code=code,
            password=password,
            phone_number=self.config.phone_number,
            phone_code_hash=self.config.phone_code_hash,
        )
        self.config.phone_code_hash = None
        self.config_manager.save(self.config)

    async def list_available_chats(self, search: str = "") -> list[RemoteChat]:
        gateway = await self._get_gateway()
        chats = await gateway.list_dialogs()
        self._available_chat_cache = {chat.telegram_id: chat for chat in chats}
        if not search:
            return chats
        needle = search.casefold()
        return [
            chat
            for chat in chats
            if needle in chat.title.casefold() or needle in (chat.username or "").casefold()
        ]

    async def track_chats(self, telegram_chat_ids: Sequence[int]) -> list[TrackedChatSnapshot]:
        if not telegram_chat_ids:
            return []
        missing_chat_ids = [chat_id for chat_id in telegram_chat_ids if chat_id not in self._available_chat_cache]
        if missing_chat_ids:
            await self.list_available_chats()
        chats = [self._available_chat_cache[chat_id] for chat_id in telegram_chat_ids if chat_id in self._available_chat_cache]
        return self.repository.upsert_tracked_chats(chats)

    def track_cached_chats(self, telegram_chat_ids: Sequence[int]) -> list[TrackedChatSnapshot]:
        chats = [self._available_chat_cache[chat_id] for chat_id in telegram_chat_ids if chat_id in self._available_chat_cache]
        return self.repository.upsert_tracked_chats(chats)

    def list_tracked_chats(self) -> list[TrackedChatSnapshot]:
        return self.repository.list_tracked_chats()

    def set_tracked_chat_active(self, tracked_chat_id: int, is_active: bool) -> TrackedChatSnapshot:
        return self.repository.set_tracked_chat_active(tracked_chat_id, is_active)

    def list_archive_entries(self, filters: ArchiveFilters) -> list[ArchiveEntry]:
        return self.repository.list_archive_entries(filters)

    def list_recent_sync_runs(self):
        return self.repository.list_recent_sync_runs()

    async def run_manual_sync(
        self,
        *,
        tracked_chat_ids: Sequence[int] | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> SyncSummary:
        if self._sync_lock.locked():
            raise RuntimeError("A sync is already running.")
        gateway = await self._get_gateway()
        tracked_chats = self._resolve_sync_chats(tracked_chat_ids)
        if not tracked_chats:
            raise RuntimeError("No active tracked chats are available for syncing.")

        engine = SyncEngine(
            repository=self.repository,
            storage=self.storage,
            gateway=gateway,
        )
        async with self._sync_lock:
            return await engine.run(tracked_chats, progress_callback=progress_callback)

    def _resolve_sync_chats(self, tracked_chat_ids: Sequence[int] | None) -> list[TrackedChatSnapshot]:
        if tracked_chat_ids:
            chats = self.repository.get_tracked_chats_by_ids(tracked_chat_ids)
            return [chat for chat in chats if chat.is_active]
        return [chat for chat in self.repository.list_tracked_chats() if chat.is_active]

    def _initialize_archive(self) -> None:
        archive_root = self.config.archive_root_path
        if archive_root is None:
            raise ConfigurationError("Archive root is required before initializing storage.")
        self._database = DatabaseManager(archive_root)
        self._database.initialize()
        self._repository = ArchiveRepository(self._database)
        self._storage = ArchiveStorage(archive_root)
        self._storage.ensure_directories()

    async def _get_gateway(self) -> TelethonGateway:
        if not self.config.is_complete or self.config.api_id is None or self.config.api_hash is None:
            raise ConfigurationError("Complete setup before using Telegram features.")
        if self._gateway is None:
            self._gateway = TelethonGateway(
                api_id=self.config.api_id,
                api_hash=self.config.api_hash,
                session_path=self.config_manager.paths.session_path,
            )
            await self._gateway.connect()
        return self._gateway

    def _update_phone_number(self, phone_number: str) -> None:
        if self.config.phone_number == phone_number:
            return
        self.config.phone_number = phone_number
        self.config_manager.save(self.config)
