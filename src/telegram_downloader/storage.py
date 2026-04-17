from __future__ import annotations

import hashlib
import mimetypes
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_NON_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_DEFAULT_EXTENSIONS = {
    "audio": ".mp3",
    "document": ".bin",
    "gif": ".gif",
    "photo": ".jpg",
    "sticker": ".webp",
    "video": ".mp4",
    "video_note": ".mp4",
    "voice": ".ogg",
}


def slugify_chat(title: str, telegram_chat_id: int) -> str:
    base = _NON_ALNUM_RE.sub("-", title.strip().lower()).strip("-")
    base = base or "chat"
    return f"{base}-{abs(telegram_chat_id)}"


def sanitize_filename(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = _NON_FILENAME_RE.sub("_", value.strip())
    cleaned = cleaned.strip("._")
    return cleaned or None


def choose_extension(
    *,
    original_filename: str | None,
    mime_type: str | None,
    media_type: str,
) -> str:
    if original_filename:
        suffix = Path(original_filename).suffix
        if suffix:
            return suffix.lower()
    if mime_type:
        guessed = mimetypes.guess_extension(mime_type, strict=False)
        if guessed:
            return guessed
    return _DEFAULT_EXTENSIONS.get(media_type, ".bin")


def build_generated_filename(
    *,
    sent_at: datetime,
    message_id: int,
    ordinal: int,
    original_filename: str | None,
    mime_type: str | None,
    media_type: str,
) -> str:
    extension = choose_extension(
        original_filename=original_filename,
        mime_type=mime_type,
        media_type=media_type,
    )
    timestamp = sent_at.strftime("%Y%m%dT%H%M%S")
    return f"{timestamp}_msg{message_id}_{ordinal}{extension}"


def build_relative_media_path(
    *,
    chat_slug: str,
    sent_at: datetime,
    message_id: int,
    ordinal: int,
    original_filename: str | None,
    mime_type: str | None,
    media_type: str,
) -> Path:
    filename = build_generated_filename(
        sent_at=sent_at,
        message_id=message_id,
        ordinal=ordinal,
        original_filename=original_filename,
        mime_type=mime_type,
        media_type=media_type,
    )
    return Path(chat_slug) / sent_at.strftime("%Y") / sent_at.strftime("%m") / filename


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(slots=True)
class ArchiveStorage:
    root: Path

    def __post_init__(self) -> None:
        self.root = self.root.expanduser()

    @property
    def metadata_dir(self) -> Path:
        return self.root / ".telegram-downloader"

    @property
    def database_path(self) -> Path:
        return self.metadata_dir / "state.db"

    def ensure_directories(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.metadata_dir.mkdir(parents=True, exist_ok=True)

    def build_media_path(
        self,
        *,
        chat_slug: str,
        sent_at: datetime,
        message_id: int,
        ordinal: int,
        original_filename: str | None,
        mime_type: str | None,
        media_type: str,
    ) -> Path:
        relative_path = build_relative_media_path(
            chat_slug=chat_slug,
            sent_at=sent_at,
            message_id=message_id,
            ordinal=ordinal,
            original_filename=original_filename,
            mime_type=mime_type,
            media_type=media_type,
        )
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def temporary_path(self, final_path: Path) -> Path:
        temp_path = final_path.with_suffix(f"{final_path.suffix}.part")
        temp_path.parent.mkdir(parents=True, exist_ok=True)
        return temp_path

