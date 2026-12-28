"""Pydantic Settings for Nautilus Quant Studio."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

StudioMode = Literal["local", "production"]
BinanceEnvName = Literal["TESTNET", "DEMO", "LIVE", "SANDBOX"]


def _resolve_default_studio_dir() -> Path:
    """Resolve the WinQuant project root portably across Windows, macOS, and Linux."""
    # File path: <project_root>/backend/src/nt_studio/config/settings.py
    resolved = Path(__file__).resolve()
    for parent in resolved.parents:
        if (parent / "backend").is_dir() and (
            (parent / "frontend").is_dir() or (parent / "scripts").is_dir()
        ):
            return parent
    return Path.cwd()


def _default_data_dir() -> Path:
    return _resolve_default_studio_dir() / "data"


class StudioSettings(BaseSettings):
    """Runtime settings loaded from environment variables (``STUDIO_*``) or ``.env``."""

    model_config = SettingsConfigDict(
        env_prefix="STUDIO_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    mode: StudioMode = "local"
    binance_env: BinanceEnvName = "SANDBOX"

    data_dir: Path = Field(default_factory=_default_data_dir)
    catalog_dir: Path | None = None
    sqlite_path: Path | None = None

    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_password: str | None = None

    postgres_dsn: str | None = None

    api_host: str = "127.0.0.1"
    api_port: int = 28471
    api_token: str | None = None

    proxy_url: str | None = None
    default_symbols: list[str] = Field(
        default_factory=lambda: ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
    )

    @field_validator("binance_env", mode="before")
    @classmethod
    def _normalize_binance_env(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("mode", mode="before")
    @classmethod
    def _normalize_mode(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("redis_password", "postgres_dsn", "api_token", "proxy_url", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("default_symbols", mode="before")
    @classmethod
    def _parse_default_symbols(cls, value: Any) -> list[str]:
        if value is None:
            return ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
            if raw.startswith("["):
                parsed = json.loads(raw)
                return [str(item).strip().upper() for item in parsed if str(item).strip()]
            return [part.strip().upper() for part in raw.split(",") if part.strip()]
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip().upper() for item in value if str(item).strip()]
        raise TypeError(f"Invalid default_symbols value: {value!r}")

    @model_validator(mode="after")
    def _derive_default_paths(self) -> StudioSettings:
        self.data_dir = Path(self.data_dir).expanduser().resolve()
        if self.catalog_dir is None:
            self.catalog_dir = self.data_dir / "catalog"
        else:
            self.catalog_dir = Path(self.catalog_dir).expanduser().resolve()
        if self.sqlite_path is None:
            self.sqlite_path = self.data_dir / "studio.db"
        else:
            self.sqlite_path = Path(self.sqlite_path).expanduser().resolve()
        return self

    @property
    def is_production(self) -> bool:
        return self.mode == "production"

    @property
    def vault_path(self) -> Path:
        return self.data_dir / "secrets.enc"

    @property
    def vault_key_path(self) -> Path:
        return self.data_dir / ".vault.key"

    @property
    def database_url(self) -> str:
        """Async SQLAlchemy URL (Postgres in production when configured, else local SQLite)."""
        if self.is_production and self.postgres_dsn:
            return self.postgres_dsn
        assert self.sqlite_path is not None
        return f"sqlite+aiosqlite:///{self.sqlite_path.as_posix()}"

    def ensure_directories(self) -> None:
        """Ensure runtime storage directories exist."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        assert self.catalog_dir is not None
        self.catalog_dir.mkdir(parents=True, exist_ok=True)
        assert self.sqlite_path is not None
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> StudioSettings:
    """Return cached singleton ``StudioSettings`` instance."""
    return StudioSettings()


def reset_settings_cache() -> None:
    """Clear the cached ``StudioSettings`` singleton (primarily for tests)."""
    get_settings.cache_clear()
