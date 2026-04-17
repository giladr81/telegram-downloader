from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile


APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "telegram-downloader"


class ConfigurationError(RuntimeError):
    """Raised when configuration is missing or invalid."""


@dataclass(slots=True)
class AppConfig:
    archive_root: str | None = None
    api_id: int | None = None
    api_hash: str | None = None
    phone_number: str | None = None
    phone_code_hash: str | None = None

    @property
    def is_complete(self) -> bool:
        return bool(self.archive_root and self.api_id and self.api_hash)

    @property
    def archive_root_path(self) -> Path | None:
        if not self.archive_root:
            return None
        return Path(self.archive_root).expanduser()


@dataclass(slots=True)
class AppPaths:
    support_dir: Path
    config_path: Path
    session_path: Path

    @classmethod
    def default(cls) -> "AppPaths":
        support_dir = APP_SUPPORT_DIR
        return cls(
            support_dir=support_dir,
            config_path=support_dir / "config.json",
            session_path=support_dir / "telegram.session",
        )


class ConfigManager:
    def __init__(self, paths: AppPaths | None = None) -> None:
        self.paths = paths or AppPaths.default()

    def ensure_support_dir(self) -> None:
        self.paths.support_dir.mkdir(parents=True, exist_ok=True)

    def load(self) -> AppConfig:
        if not self.paths.config_path.exists():
            return AppConfig()
        data = json.loads(self.paths.config_path.read_text(encoding="utf-8"))
        return AppConfig(
            archive_root=data.get("archive_root"),
            api_id=data.get("api_id"),
            api_hash=data.get("api_hash"),
            phone_number=data.get("phone_number"),
            phone_code_hash=data.get("phone_code_hash"),
        )

    def save(self, config: AppConfig) -> AppConfig:
        self.ensure_support_dir()
        payload = json.dumps(asdict(config), indent=2, sort_keys=True)
        with NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=self.paths.support_dir,
            prefix="config-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(payload)
            temp_path = Path(handle.name)
        temp_path.replace(self.paths.config_path)
        return config
