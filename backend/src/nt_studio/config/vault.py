"""Encrypted local secrets vault for API credentials and alert webhooks."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field

from nt_studio.config.settings import BinanceEnvName, StudioSettings, get_settings

VAULT_KEY_ENV_VAR = "STUDIO_VAULT_KEY"


def mask_secret(value: str, visible_prefix: int = 4, visible_suffix: int = 4) -> str:
    """Return a masked representation of a secret string without leaking sensitive material."""
    if not value:
        return ""
    if len(value) <= visible_prefix + visible_suffix:
        return "*" * max(4, len(value))
    return f"{value[:visible_prefix]}****{value[-visible_suffix:]}"


class BinanceCredentials(BaseModel):
    """Decrypted Binance API credentials stored in ``SecretsVault``."""

    api_key: str = ""
    api_secret: str = ""
    environment: BinanceEnvName = "SANDBOX"
    use_sbe: bool = False
    proxy_url: str | None = None
    updated_at: str | None = None

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_secret)


class AlertConfig(BaseModel):
    """Multi-channel notification configuration stored in ``SecretsVault``."""

    telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    feishu_enabled: bool = False
    feishu_webhook_url: str = ""
    feishu_secret: str = ""
    webhook_enabled: bool = False
    webhook_url: str = ""
    webhook_secret: str = ""
    cooldown_secs: int = Field(default=60, ge=0, le=86400)
    updated_at: str | None = None


class SecretsVault:
    """Fernet-encrypted JSON vault persisted to ``studio/data/secrets.enc``.

    Key resolution order:
    1. Explicit ``vault_key`` constructor argument
    2. ``STUDIO_VAULT_KEY`` environment variable
    3. ``key_path`` file (defaults to ``studio/data/.vault.key``), auto-generated if missing.
    """

    def __init__(
        self,
        vault_path: Path | None = None,
        key_path: Path | None = None,
        *,
        vault_key: str | bytes | None = None,
        settings: StudioSettings | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self.vault_path = Path(vault_path) if vault_path is not None else cfg.vault_path
        self.key_path = Path(key_path) if key_path is not None else cfg.vault_key_path
        self._explicit_key = vault_key

    def _resolve_key(self, *, create_if_missing: bool) -> bytes | None:
        if self._explicit_key is not None:
            raw = self._explicit_key
            return raw.encode("utf-8") if isinstance(raw, str) else raw

        env_key = os.environ.get(VAULT_KEY_ENV_VAR, "").strip()
        if env_key:
            return env_key.encode("utf-8")

        if self.key_path.exists():
            return self.key_path.read_bytes().strip()

        if not create_if_missing:
            return None

        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        generated = Fernet.generate_key()
        self._atomic_write_bytes(self.key_path, generated + b"\n", restrict_permissions=True)
        return generated

    def _get_fernet(self, *, create_if_missing: bool) -> Fernet | None:
        key = self._resolve_key(create_if_missing=create_if_missing)
        if key is None:
            return None
        return Fernet(key)

    @staticmethod
    def _atomic_write_bytes(
        target: Path,
        data: bytes,
        *,
        restrict_permissions: bool = True,
    ) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            if restrict_permissions and os.name != "nt":
                os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, target)
            if restrict_permissions and os.name != "nt":
                os.chmod(target, 0o600)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    def _read_store(self) -> dict[str, Any]:
        if not self.vault_path.exists():
            return {}
        fernet = self._get_fernet(create_if_missing=False)
        if fernet is None:
            raise ValueError(
                f"Encrypted vault exists at {self.vault_path}, but neither "
                f"{VAULT_KEY_ENV_VAR} nor key file {self.key_path} is available."
            )
        ciphertext = self.vault_path.read_bytes()
        if not ciphertext.strip():
            return {}
        try:
            plaintext = fernet.decrypt(ciphertext)
        except InvalidToken as exc:
            raise ValueError(
                f"Failed to decrypt vault {self.vault_path}: invalid vault key or corrupted file."
            ) from exc
        data = json.loads(plaintext.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Vault payload must be a JSON object.")
        return data

    def _write_store(self, payload: dict[str, Any]) -> None:
        fernet = self._get_fernet(create_if_missing=True)
        assert fernet is not None
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        token = fernet.encrypt(serialized)
        self._atomic_write_bytes(self.vault_path, token, restrict_permissions=True)

    @staticmethod
    def _utc_now_iso() -> str:
        return datetime.now(UTC).isoformat()

    def save_binance_credentials(
        self,
        api_key: str,
        api_secret: str,
        environment: BinanceEnvName = "SANDBOX",
        *,
        use_sbe: bool = False,
        proxy_url: str | None = None,
    ) -> dict[str, Any]:
        """Encrypt and persist Binance API credentials, returning masked metadata."""
        env_norm: BinanceEnvName = environment.strip().upper()  # type: ignore[assignment]
        clean_proxy = (
            proxy_url.strip() if isinstance(proxy_url, str) and proxy_url.strip() else None
        )
        creds = BinanceCredentials(
            api_key=api_key.strip(),
            api_secret=api_secret.strip(),
            environment=env_norm,
            use_sbe=use_sbe,
            proxy_url=clean_proxy,
            updated_at=self._utc_now_iso(),
        )
        store = self._read_store()
        dumped = creds.model_dump()
        store["binance"] = dumped
        by_env = store.setdefault("binance_by_env", {})
        if isinstance(by_env, dict):
            by_env[env_norm] = dumped
        self._write_store(store)
        return self._mask_binance_credentials(creds)

    def load_binance_credentials(
        self,
        environment: str | None = None,
    ) -> BinanceCredentials | None:
        """Load decrypted Binance credentials (active or scoped to ``environment``)."""
        store = self._read_store()
        if environment is not None:
            env_norm = environment.strip().upper()
            by_env = store.get("binance_by_env")
            if isinstance(by_env, dict) and env_norm in by_env:
                return BinanceCredentials.model_validate(by_env[env_norm])
            active = store.get("binance")
            if isinstance(active, dict) and str(active.get("environment", "")).upper() == env_norm:
                return BinanceCredentials.model_validate(active)
            return None

        raw = store.get("binance")
        if not isinstance(raw, dict):
            return None
        return BinanceCredentials.model_validate(raw)

    def get_masked_credentials(self, environment: str | None = None) -> dict[str, Any]:
        """Return safe masked Binance credential status suitable for REST responses."""
        creds = self.load_binance_credentials(environment=environment)
        if creds is None:
            env_val = environment.strip().upper() if environment else "SANDBOX"
            return {
                "configured": False,
                "has_api_key": False,
                "has_api_secret": False,
                "api_key_masked": "",
                "api_secret_masked": "",
                "environment": env_val,
                "use_sbe": False,
                "proxy_url": None,
                "updated_at": None,
            }
        return self._mask_binance_credentials(creds)

    @staticmethod
    def _mask_binance_credentials(creds: BinanceCredentials) -> dict[str, Any]:
        return {
            "configured": creds.is_configured,
            "has_api_key": bool(creds.api_key),
            "has_api_secret": bool(creds.api_secret),
            "api_key_masked": mask_secret(creds.api_key),
            "api_secret_masked": "********" if creds.api_secret else "",
            "environment": creds.environment,
            "use_sbe": creds.use_sbe,
            "proxy_url": creds.proxy_url,
            "updated_at": creds.updated_at,
        }

    def delete_binance_credentials(self, environment: str | None = None) -> None:
        """Remove stored Binance credentials for a given environment or all environments."""
        if not self.vault_path.exists():
            return
        store = self._read_store()
        if environment is None:
            store.pop("binance", None)
            store.pop("binance_by_env", None)
        else:
            env_norm = environment.strip().upper()
            by_env = store.get("binance_by_env")
            if isinstance(by_env, dict):
                by_env.pop(env_norm, None)
            active = store.get("binance")
            if isinstance(active, dict) and str(active.get("environment", "")).upper() == env_norm:
                store.pop("binance", None)
        self._write_store(store)

    def save_alert_config(self, config: AlertConfig | dict[str, Any]) -> AlertConfig:
        """Encrypt and persist multi-channel alert configuration."""
        parsed = (
            config
            if isinstance(config, AlertConfig)
            else AlertConfig.model_validate(config)
        )
        updated = parsed.model_copy(update={"updated_at": self._utc_now_iso()})
        store = self._read_store()
        store["alerts"] = updated.model_dump()
        self._write_store(store)
        return updated

    def load_alert_config(self) -> AlertConfig:
        """Load alert configuration, returning safe disabled defaults if unset."""
        store = self._read_store()
        raw = store.get("alerts")
        if not isinstance(raw, dict):
            return AlertConfig()
        return AlertConfig.model_validate(raw)

    def get_masked_alert_config(self) -> dict[str, Any]:
        """Return alert config with sensitive tokens/secrets masked for UI display."""
        cfg = self.load_alert_config()
        return {
            "telegram_enabled": cfg.telegram_enabled,
            "telegram_bot_token_masked": mask_secret(cfg.telegram_bot_token),
            "has_telegram_bot_token": bool(cfg.telegram_bot_token),
            "telegram_chat_id": cfg.telegram_chat_id,
            "feishu_enabled": cfg.feishu_enabled,
            "feishu_webhook_url": cfg.feishu_webhook_url,
            "feishu_secret_masked": mask_secret(cfg.feishu_secret),
            "has_feishu_secret": bool(cfg.feishu_secret),
            "webhook_enabled": cfg.webhook_enabled,
            "webhook_url": cfg.webhook_url,
            "webhook_secret_masked": mask_secret(cfg.webhook_secret),
            "has_webhook_secret": bool(cfg.webhook_secret),
            "cooldown_secs": cfg.cooldown_secs,
            "updated_at": cfg.updated_at,
        }
