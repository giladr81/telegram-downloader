from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from telegram_downloader.domain import ChatType, RemoteChat, RemoteMedia, RemoteMessage


class AuthorizationRequiredError(RuntimeError):
    """Raised when an authenticated Telegram session is required."""


class PasswordRequiredError(RuntimeError):
    """Raised when Telegram requests a 2FA password."""


class TelegramGateway(Protocol):
    async def connect(self) -> None: ...

    async def close(self) -> None: ...

    async def is_authorized(self) -> bool: ...

    async def request_login_code(self, phone_number: str) -> str: ...

    async def complete_login(
        self,
        code: str,
        password: str | None = None,
        phone_number: str | None = None,
        phone_code_hash: str | None = None,
    ) -> None: ...

    async def list_dialogs(self) -> list[RemoteChat]: ...

    async def iter_media_messages(
        self,
        telegram_chat_id: int,
        *,
        min_message_id: int | None = None,
    ): ...

    async def probe_messages(
        self,
        telegram_chat_id: int,
        message_ids: list[int],
    ) -> dict[int, RemoteMessage | None]: ...

    async def download_media(
        self,
        remote_message: RemoteMessage,
        remote_media: RemoteMedia,
        destination: Path,
    ) -> Path: ...


@dataclass(slots=True)
class TelethonGateway:
    api_id: int
    api_hash: str
    session_path: Path
    _client: object | None = field(init=False, default=None, repr=False)
    _pending_phone_number: str | None = field(init=False, default=None, repr=False)
    _connect_timeout_seconds: float = field(init=False, default=20.0, repr=False)
    _request_timeout_seconds: float = field(init=False, default=30.0, repr=False)

    def __post_init__(self) -> None:
        self.session_path = self.session_path.expanduser()

    async def connect(self) -> None:
        if self._client is not None:
            return
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        from telethon import TelegramClient

        self._client = TelegramClient(str(self.session_path), self.api_id, self.api_hash)
        try:
            async with asyncio.timeout(self._connect_timeout_seconds):
                await self._client.connect()
        except TimeoutError as exc:
            self._client = None
            raise RuntimeError("Timed out while connecting to Telegram. Check your network and try again.") from exc

    async def close(self) -> None:
        if self._client is None:
            return
        await self._client.disconnect()
        self._client = None

    async def is_authorized(self) -> bool:
        await self.connect()
        return bool(await self._client.is_user_authorized())

    async def request_login_code(self, phone_number: str) -> str:
        await self.connect()
        try:
            async with asyncio.timeout(self._request_timeout_seconds):
                sent_code = await self._client.send_code_request(phone_number)
        except TimeoutError as exc:
            raise RuntimeError("Timed out while requesting the Telegram login code. Try again.") from exc
        except Exception as exc:
            raise self._map_telegram_error(exc) from exc
        self._pending_phone_number = phone_number
        phone_code_hash = getattr(sent_code, "phone_code_hash", None)
        if not phone_code_hash:
            raise RuntimeError("Telegram did not return a phone_code_hash for this login attempt.")
        return str(phone_code_hash)

    async def complete_login(
        self,
        code: str,
        password: str | None = None,
        phone_number: str | None = None,
        phone_code_hash: str | None = None,
    ) -> None:
        await self.connect()
        login_phone_number = phone_number or self._pending_phone_number
        if not login_phone_number and not await self._client.is_user_authorized():
            raise AuthorizationRequiredError("Request a login code before trying to sign in.")
        if not phone_code_hash and not await self._client.is_user_authorized():
            raise AuthorizationRequiredError("Request a login code before trying to sign in.")
        from telethon.errors import SessionPasswordNeededError

        try:
            if not await self._client.is_user_authorized():
                await self._client.sign_in(
                    phone=login_phone_number,
                    code=code,
                    phone_code_hash=phone_code_hash,
                )
        except SessionPasswordNeededError as exc:
            if not password:
                raise PasswordRequiredError("Telegram requested a 2FA password.") from exc
            await self._client.sign_in(password=password)
        except Exception as exc:
            raise self._map_telegram_error(exc) from exc
        self._pending_phone_number = None

    async def list_dialogs(self) -> list[RemoteChat]:
        await self._ensure_authorized()
        dialogs = await self._client.get_dialogs(ignore_migrated=True)
        chats: list[RemoteChat] = []
        for dialog in dialogs:
            entity = dialog.entity
            chat_type = self._classify_dialog(dialog)
            if chat_type is None:
                continue
            title = getattr(dialog, "name", None) or getattr(entity, "title", None) or "Untitled"
            chats.append(
                RemoteChat(
                    telegram_id=dialog.id,
                    title=title,
                    chat_type=chat_type,
                    username=getattr(entity, "username", None),
                )
            )
        return sorted(chats, key=lambda item: item.title.casefold())

    async def iter_media_messages(
        self,
        telegram_chat_id: int,
        *,
        min_message_id: int | None = None,
    ):
        await self._ensure_authorized()
        async for message in self._client.iter_messages(
            telegram_chat_id,
            min_id=min_message_id or 0,
            reverse=True,
        ):
            media_items = self._extract_media(message)
            if not media_items:
                continue
            yield self._to_remote_message(telegram_chat_id, message, media_items=media_items)

    async def probe_messages(
        self,
        telegram_chat_id: int,
        message_ids: list[int],
    ) -> dict[int, RemoteMessage | None]:
        await self._ensure_authorized()
        if not message_ids:
            return {}
        messages = await self._client.get_messages(telegram_chat_id, ids=message_ids)
        if not isinstance(messages, list):
            messages = [messages]
        result: dict[int, RemoteMessage | None] = {}
        for requested_id, message in zip(message_ids, messages, strict=False):
            if message is None:
                result[requested_id] = None
                continue
            media_items = self._extract_media(message)
            result[requested_id] = self._to_remote_message(
                telegram_chat_id,
                message,
                media_items=media_items,
            )
        return result

    async def download_media(
        self,
        remote_message: RemoteMessage,
        remote_media: RemoteMedia,
        destination: Path,
    ) -> Path:
        await self._ensure_authorized()
        destination.parent.mkdir(parents=True, exist_ok=True)
        result = await self._client.download_media(remote_message.raw, file=str(destination))
        if result is None:
            raise RuntimeError(
                f"Telethon did not return a path when downloading message {remote_message.message_id}."
            )
        return Path(result)

    async def _ensure_authorized(self) -> None:
        if not await self.is_authorized():
            raise AuthorizationRequiredError("Telegram session is not authorized.")

    def _classify_dialog(self, dialog) -> ChatType | None:
        entity = dialog.entity
        if getattr(dialog, "is_user", False):
            return ChatType.BOT if getattr(entity, "bot", False) else ChatType.DM
        if getattr(dialog, "is_group", False):
            return ChatType.GROUP
        if getattr(dialog, "is_channel", False) and getattr(entity, "megagroup", False):
            return ChatType.GROUP
        return None

    def _extract_media(self, message) -> list[RemoteMedia]:
        if not getattr(message, "media", None):
            return []
        file_info = getattr(message, "file", None)
        media_type = self._classify_media_type(message)
        if media_type == "gif":
            return []
        return [
            RemoteMedia(
                ordinal=0,
                media_type=media_type,
                original_filename=getattr(file_info, "name", None),
                mime_type=getattr(file_info, "mime_type", None),
                file_size=getattr(file_info, "size", None),
            )
        ]

    def _classify_media_type(self, message) -> str:
        if getattr(message, "photo", None):
            return "photo"
        if getattr(message, "video", None):
            return "video"
        if getattr(message, "video_note", None):
            return "video_note"
        if getattr(message, "voice", None):
            return "voice"
        if getattr(message, "audio", None):
            return "audio"
        if getattr(message, "sticker", None):
            return "sticker"
        if getattr(message, "gif", None):
            return "gif"
        if getattr(message, "document", None):
            return "document"
        return "document"

    def _to_remote_message(self, telegram_chat_id: int, message, *, media_items: list[RemoteMedia]) -> RemoteMessage:
        sender_name = self._resolve_sender_name(getattr(message, "sender", None))
        return RemoteMessage(
            chat_id=telegram_chat_id,
            message_id=message.id,
            sent_at=self._normalize_datetime(message.date),
            edit_at=self._normalize_datetime(message.edit_date),
            text=getattr(message, "message", None),
            sender_id=getattr(message, "sender_id", None),
            sender_name=sender_name,
            media=media_items,
            raw=message,
        )

    def _resolve_sender_name(self, sender) -> str | None:
        if sender is None:
            return None
        first_name = getattr(sender, "first_name", None)
        last_name = getattr(sender, "last_name", None)
        title = getattr(sender, "title", None)
        username = getattr(sender, "username", None)
        joined = " ".join(part for part in [first_name, last_name] if part)
        return joined or title or username

    def _normalize_datetime(self, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def _map_telegram_error(self, error: Exception) -> RuntimeError:
        name = error.__class__.__name__
        if name == "ApiIdInvalidError":
            return RuntimeError("Telegram rejected the API ID or API hash. Verify both values from my.telegram.org.")
        if name == "PhoneNumberInvalidError":
            return RuntimeError("Telegram rejected the phone number. Use international format, for example +15551234567.")
        if name == "PhoneNumberBannedError":
            return RuntimeError("Telegram reports that this phone number is banned.")
        if name == "PhoneNumberFloodError":
            return RuntimeError("Telegram rate-limited code requests for this phone number. Wait and try again later.")
        if name == "PhoneCodeInvalidError":
            return RuntimeError("Telegram rejected the login code. Request a new code and try again.")
        if name == "PhoneCodeExpiredError":
            return RuntimeError("The Telegram login code expired. Request a new code and try again.")
        return RuntimeError(str(error).strip() or name)
