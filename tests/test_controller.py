from __future__ import annotations

from pathlib import Path

import pytest

from telegram_downloader.config import AppPaths, ConfigManager
from telegram_downloader.controller import AppController


class FakeGateway:
    def __init__(self) -> None:
        self.requested_phone_number: str | None = None
        self.completed_with: tuple[str, str | None, str | None, str | None] | None = None

    async def request_login_code(self, phone_number: str) -> str:
        self.requested_phone_number = phone_number
        return "phone-code-hash"

    async def complete_login(
        self,
        code: str,
        password: str | None = None,
        phone_number: str | None = None,
        phone_code_hash: str | None = None,
    ) -> None:
        self.completed_with = (code, password, phone_number, phone_code_hash)


@pytest.mark.asyncio
async def test_controller_persists_phone_code_hash_between_auth_steps(tmp_path: Path) -> None:
    paths = AppPaths(
        support_dir=tmp_path / "support",
        config_path=tmp_path / "support" / "config.json",
        session_path=tmp_path / "support" / "telegram.session",
    )
    controller = AppController(config_manager=ConfigManager(paths))
    controller.save_setup(
        archive_root=str(tmp_path / "archive"),
        api_id=123,
        api_hash="hash",
        phone_number="+15551234567",
    )

    gateway = FakeGateway()

    async def fake_get_gateway():
        return gateway

    controller._get_gateway = fake_get_gateway  # type: ignore[method-assign]

    await controller.request_login_code("+15551234567")

    assert controller.config.phone_code_hash == "phone-code-hash"
    reloaded = controller.config_manager.load()
    assert reloaded.phone_code_hash == "phone-code-hash"

    await controller.complete_login("12345")

    assert gateway.completed_with == ("12345", None, "+15551234567", "phone-code-hash")
    assert controller.config.phone_code_hash is None
    reloaded = controller.config_manager.load()
    assert reloaded.phone_code_hash is None
