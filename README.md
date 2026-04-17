# telegram-downloader

`telegram-downloader` is a Python TUI archive for a single Telegram account. It helps select DMs, groups, and bots, backfill media history, run manual incremental syncs, and browse a local archive with duplicate tracking.

## Planned stack

- Python 3.12
- `uv` + `pyproject.toml`
- `Textual` for the TUI
- `Telethon` for Telegram access
- SQLite for archive metadata

## Running

```bash
uv run telegram-downloader
```

The first launch guides setup in the TUI and stores local app state under `~/Library/Application Support/telegram-downloader/`.

## Telegram Requirements

This app logs into a regular Telegram user account. It does not use a bot token.

Before you start, you need:

- a Telegram account
- a Telegram `api_id`
- a Telegram `api_hash`
- your phone number
- the login code Telegram sends to that account
- your Telegram 2FA password, if enabled

To get `api_id` and `api_hash`, create a Telegram API application for your account and copy those values into the setup screen.

## First-Time Setup

On first launch, enter:

- an archive folder on your machine
- your Telegram `api_id`
- your Telegram `api_hash`
- your phone number

Then:

1. Save settings.
2. Request a login code.
3. Enter the code Telegram sends you.
4. Enter your 2FA password if Telegram asks for it.
5. Continue to chat selection after the session is authenticated.

The app stores its local config and Telethon session under `~/Library/Application Support/telegram-downloader/`.
