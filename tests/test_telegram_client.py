from pathlib import Path

from telegram_downloader.telegram_client import TelethonGateway


def test_telethon_gateway_initializes_internal_state() -> None:
    gateway = TelethonGateway(
        api_id=123,
        api_hash="hash",
        session_path=Path("~/telegram.session"),
    )

    assert gateway.session_path == Path.home() / "telegram.session"
    assert gateway._client is None
    assert gateway._pending_phone_number is None


def test_telethon_gateway_maps_common_telegram_errors() -> None:
    gateway = TelethonGateway(
        api_id=123,
        api_hash="hash",
        session_path=Path("~/telegram.session"),
    )

    invalid_phone_error = type("PhoneNumberInvalidError", (Exception,), {})()
    mapped = gateway._map_telegram_error(invalid_phone_error)

    assert str(mapped) == "Telegram rejected the phone number. Use international format, for example +15551234567."
