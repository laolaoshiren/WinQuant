"""Shared pytest fixtures for Nautilus Quant Studio backend tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from nt_studio.config import SecretsVault, StudioSettings, reset_settings_cache


@pytest.fixture()
def tmp_data_dir(tmp_path: Path) -> Path:
    """Isolated temporary data directory for settings, SQLite, catalog, and vault."""
    data_dir = tmp_path / "studio_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


@pytest.fixture()
def studio_settings(tmp_data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> StudioSettings:
    """Isolated ``StudioSettings`` pointed at a temporary directory."""
    monkeypatch.setenv("STUDIO_DATA_DIR", str(tmp_data_dir))
    monkeypatch.delenv("STUDIO_CATALOG_DIR", raising=False)
    monkeypatch.delenv("STUDIO_SQLITE_PATH", raising=False)
    monkeypatch.delenv("STUDIO_VAULT_KEY", raising=False)
    reset_settings_cache()
    settings = StudioSettings(data_dir=tmp_data_dir)
    settings.ensure_directories()
    yield settings
    reset_settings_cache()


@pytest.fixture()
def secrets_vault(studio_settings: StudioSettings) -> SecretsVault:
    """Isolated ``SecretsVault`` backed by a temporary directory."""
    return SecretsVault(settings=studio_settings)
