# telegram-downloader

`telegram-downloader` is a Python CLI archive tool for a single Telegram account. It helps list DMs, groups, and bots, track selected chats, backfill media history, run manual incremental syncs, and inspect a local archive with duplicate tracking.

## Planned stack

- Python 3.12
- `uv` + `pyproject.toml`
- `Telethon` for Telegram access
- SQLite for archive metadata

## Running

```bash
uv run telegram-downloader
```

The CLI stores local app state under `~/Library/Application Support/telegram-downloader/`.

## Telegram Requirements

This app logs into a regular Telegram user account. It does not use a bot token.

Before you start, you need:

- a Telegram account
- a Telegram `api_id`
- a Telegram `api_hash`
- your phone number
- the login code Telegram sends to that account
- your Telegram 2FA password, if enabled

To get `api_id` and `api_hash`, create a Telegram API application for your account and use those values with the `setup` command.

## First-Time Setup

```bash
uv run telegram-downloader setup \
  --archive-root "/path/to/archive" \
  --api-id 12345678 \
  --api-hash 0123456789abcdef0123456789abcdef \
  --phone-number +15551234567
```

Then authenticate:

```bash
uv run telegram-downloader request-code
uv run telegram-downloader complete-login --code 12345
```

If your Telegram account has two-step verification enabled:

```bash
uv run telegram-downloader complete-login --code 12345 --password "your-2fa-password"
```

Telegram may deliver the login code inside the Telegram app rather than by SMS.

## Common Commands

List available chats:

```bash
uv run telegram-downloader list-chats
```

Track a chat by Telegram chat ID:

```bash
uv run telegram-downloader track --chat-id 123456789
```

List tracked chats:

```bash
uv run telegram-downloader tracked-chats
```

Run a manual sync:

```bash
uv run telegram-downloader sync
```

Show recent archive entries:

```bash
uv run telegram-downloader archive
```

The app stores its local config and Telethon session under `~/Library/Application Support/telegram-downloader/`.
