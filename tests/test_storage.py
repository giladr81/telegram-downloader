from __future__ import annotations

from datetime import UTC, datetime

from telegram_downloader.storage import build_generated_filename, build_relative_media_path, compute_sha256, slugify_chat


def test_slugify_chat_uses_title_and_chat_id() -> None:
    assert slugify_chat("My Group Chat", 42) == "my-group-chat-42"


def test_generated_filename_is_stable() -> None:
    sent_at = datetime(2024, 5, 1, 14, 30, 45, tzinfo=UTC)
    filename = build_generated_filename(
        sent_at=sent_at,
        message_id=99,
        ordinal=0,
        original_filename="holiday.mov",
        mime_type="video/quicktime",
        media_type="video",
    )
    assert filename == "20240501T143045_msg99_0.mov"


def test_relative_media_path_groups_by_chat_and_month() -> None:
    sent_at = datetime(2024, 5, 1, 14, 30, 45, tzinfo=UTC)
    path = build_relative_media_path(
        chat_slug="my-group-chat-42",
        sent_at=sent_at,
        message_id=99,
        ordinal=0,
        original_filename="holiday.mov",
        mime_type="video/quicktime",
        media_type="video",
    )
    assert path.as_posix() == "my-group-chat-42/2024/05/20240501T143045_msg99_0.mov"


def test_compute_sha256(tmp_path) -> None:
    path = tmp_path / "sample.bin"
    path.write_bytes(b"hello telegram")
    assert compute_sha256(path) == "838799ba93fe1539c53ae1c8de1375808f5f3db74f099f93357e643edafbdc46"
