"""Async multi-channel AlertManager (Telegram, Feishu HMAC-SHA256, Generic/DingTalk Webhook).

Features per-rule cooldown deduplication so alert bursts never spam operators, while critical
escalations and explicit test alerts bypass suppression.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import logging
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote_plus

import httpx

from nt_studio.runtime.models import (
    AlertConfig,
    AlertDispatchResult,
    AlertMessage,
    ChannelDeliveryResult,
    RiskSeverity,
)
from nt_studio.runtime.telemetry import TelemetryBridge

logger = logging.getLogger(__name__)

_SEVERITY_RANK: dict[RiskSeverity, int] = {
    "INFO": 10,
    "WARNING": 20,
    "CRITICAL": 30,
}


def compute_feishu_signature(timestamp_secs: int, secret: str) -> str:
    """Compute official Feishu (Lark) custom bot webhook HMAC-SHA256 signature.

    Feishu specification:
      string_to_sign = f"{timestamp}\\n{secret}"
      hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
      sign = base64.b64encode(hmac_code).decode("utf-8")
    """
    string_to_sign = f"{timestamp_secs}\n{secret}"
    digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def compute_dingtalk_signature(timestamp_ms: int, secret: str) -> str:
    """Compute DingTalk custom bot webhook HMAC-SHA256 signature."""
    string_to_sign = f"{timestamp_ms}\n{secret}"
    digest = hmac.new(
        secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return quote_plus(base64.b64encode(digest).decode("utf-8"))


def _coerce_alert_config(config: AlertConfig | dict[str, Any] | Any | None) -> AlertConfig:
    if config is None:
        return AlertConfig(enabled=False)
    if isinstance(config, AlertConfig):
        return config
    if hasattr(config, "model_dump"):
        data = config.model_dump()
        return AlertConfig.model_validate(data)
    if isinstance(config, dict):
        return AlertConfig.model_validate(config)
    raise TypeError(f"Unsupported alert config type: {type(config)!r}")


class AlertManager:
    """Non-blocking async multi-channel alert dispatcher with per-rule cooldown deduplication."""

    def __init__(
        self,
        config: AlertConfig | dict[str, Any] | Any | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        timeout_secs: float = 10.0,
        monotonic_fn: Callable[[], float] = time.monotonic,
        time_fn: Callable[[], float] = time.time,
    ) -> None:
        self._config: AlertConfig = _coerce_alert_config(config)
        self._external_client: httpx.AsyncClient | None = http_client
        self._timeout_secs: float = timeout_secs
        self._monotonic = monotonic_fn
        self._time = time_fn

        # Tracks last dispatch monotonic timestamp and suppressed count per (rule, severity)
        self._last_sent: dict[tuple[str, str], float] = {}
        self._suppressed_counts: dict[tuple[str, str], int] = {}

    @property
    def config(self) -> AlertConfig:
        return self._config

    def update_config(self, config: AlertConfig | dict[str, Any] | Any) -> None:
        """Hot-update channel configuration (accepts runtime or vault AlertConfig / dict)."""
        self._config = _coerce_alert_config(config)

    def reset_cooldowns(self) -> None:
        """Clear all per-rule cooldown timers."""
        self._last_sent.clear()
        self._suppressed_counts.clear()

    def is_in_cooldown(self, rule: str, severity: RiskSeverity) -> bool:
        """Return True if sending (rule, severity) now would be deduplicated."""
        if self._config.cooldown_secs <= 0:
            return False
        key = (rule, severity)
        last = self._last_sent.get(key)
        if last is None:
            return False
        return (self._monotonic() - last) < self._config.cooldown_secs

    async def send(
        self,
        alert: AlertMessage,
        *,
        force: bool = False,
    ) -> AlertDispatchResult:
        """Deliver an alert across all enabled channels, respecting severity & cooldown rules."""
        if not force:
            if not self._config.enabled:
                return AlertDispatchResult(
                    rule=alert.rule,
                    severity=alert.severity,
                    suppressed=True,
                    suppression_reason="Alerting is disabled",
                )

            if _SEVERITY_RANK[alert.severity] < _SEVERITY_RANK[self._config.min_severity]:
                return AlertDispatchResult(
                    rule=alert.rule,
                    severity=alert.severity,
                    suppressed=True,
                    suppression_reason=(
                        f"Severity {alert.severity} below min_severity {self._config.min_severity}"
                    ),
                )

            key = (alert.rule, alert.severity)
            now = self._monotonic()
            last = self._last_sent.get(key)
            if (
                self._config.cooldown_secs > 0
                and last is not None
                and (now - last) < self._config.cooldown_secs
            ):
                self._suppressed_counts[key] = self._suppressed_counts.get(key, 0) + 1
                remaining = self._config.cooldown_secs - (now - last)
                return AlertDispatchResult(
                    rule=alert.rule,
                    severity=alert.severity,
                    suppressed=True,
                    suppression_reason=f"Cooldown active ({remaining:.1f}s remaining)",
                )

            suppressed_prior = self._suppressed_counts.pop(key, 0)
            self._last_sent[key] = now
            if suppressed_prior > 0:
                alert = alert.model_copy(
                    update={
                        "body": f"{alert.body}\n(Suppressed {suppressed_prior} duplicate alerts)"
                    }
                )

        tasks: list[tuple[str, Any]] = []
        if (
            self._config.telegram_enabled
            and self._config.telegram_bot_token
            and self._config.telegram_chat_id
        ):
            tasks.append(("telegram", self._send_telegram))
        if self._config.feishu_enabled and self._config.feishu_webhook_url:
            tasks.append(("feishu", self._send_feishu))
        if self._config.webhook_enabled and self._config.webhook_url:
            tasks.append((self._config.webhook_type, self._send_webhook))

        if not tasks:
            return AlertDispatchResult(
                rule=alert.rule,
                severity=alert.severity,
                suppressed=False,
                suppression_reason="No alert channels configured/enabled",
                deliveries=[],
            )

        if self._external_client is not None:
            deliveries = await self._dispatch_all(self._external_client, tasks, alert)
        else:
            async with httpx.AsyncClient(timeout=self._timeout_secs) as client:
                deliveries = await self._dispatch_all(client, tasks, alert)

        return AlertDispatchResult(
            rule=alert.rule,
            severity=alert.severity,
            suppressed=False,
            deliveries=deliveries,
        )

    async def send_alert(
        self,
        *,
        rule: str,
        severity: RiskSeverity,
        title: str,
        message: str,
        details: dict[str, Any] | None = None,
        force: bool = False,
    ) -> AlertDispatchResult:
        """Convenience wrapper constructing an AlertMessage and calling send()."""
        return await self.send(
            AlertMessage(
                rule=rule,
                severity=severity,
                title=title,
                body=message,
                details=dict(details or {}),
            ),
            force=force,
        )

    async def send_test_alert(self) -> AlertDispatchResult:
        """Send a test notification to all configured channels (bypassing cooldown)."""
        alert = AlertMessage(
            rule="TEST_ALERT",
            severity="INFO",
            title="Nautilus Quant Studio - Test Alert",
            body=(
                "Alert pipeline verification succeeded. "
                "Telegram / Feishu / Webhook notifications are operational."
            ),
            details={"test": True},
        )
        return await self.send(alert, force=True)

    def start_bridge_consumer(self, bridge: TelemetryBridge) -> asyncio.Task[None]:
        """Start a background asyncio task draining TelemetryBridge alerts into AlertManager."""

        async def _consume() -> None:
            sub_id, queue = bridge.subscribe_alerts()
            try:
                # Drain any alerts already queued before subscription attached
                for pending in bridge.drain_alerts():
                    await self._safe_send(pending)
                while True:
                    alert = await queue.get()
                    await self._safe_send(alert)
            except asyncio.CancelledError:
                raise
            finally:
                bridge.unsubscribe_alerts(sub_id)

        return asyncio.create_task(_consume(), name="nt-studio-alert-consumer")

    async def _safe_send(self, alert: AlertMessage) -> None:
        try:
            await self.send(alert)
        except Exception:
            logger.exception("Unhandled error while sending alert %s", alert.rule)

    async def _dispatch_all(
        self,
        client: httpx.AsyncClient,
        tasks: list[tuple[str, Any]],
        alert: AlertMessage,
    ) -> list[ChannelDeliveryResult]:
        coros = [fn(client, alert) for _, fn in tasks]
        results = await asyncio.gather(*coros, return_exceptions=True)
        deliveries: list[ChannelDeliveryResult] = []
        for (channel_name, _), outcome in zip(tasks, results, strict=True):
            if isinstance(outcome, ChannelDeliveryResult):
                deliveries.append(outcome)
            else:
                deliveries.append(
                    ChannelDeliveryResult(
                        channel=channel_name,
                        ok=False,
                        error=str(outcome),
                    )
                )
        return deliveries

    async def _send_telegram(
        self,
        client: httpx.AsyncClient,
        alert: AlertMessage,
    ) -> ChannelDeliveryResult:
        url = f"https://api.telegram.org/bot{self._config.telegram_bot_token}/sendMessage"
        badge = {"INFO": "INFO", "WARNING": "WARN", "CRITICAL": "CRITICAL"}[alert.severity]
        text = (
            f"<b>[{badge}] {html.escape(alert.title)}</b>\n"
            f"<code>Rule:</code> {html.escape(alert.rule)}\n"
            f"<code>Time:</code> {html.escape(alert.ts_iso)}\n\n"
            f"{html.escape(alert.body)}"
        )
        payload = {
            "chat_id": self._config.telegram_chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        try:
            resp = await client.post(url, json=payload)
            ok = 200 <= resp.status_code < 300
            return ChannelDeliveryResult(
                channel="telegram",
                ok=ok,
                status_code=resp.status_code,
                error=None if ok else resp.text[:300],
            )
        except Exception as exc:
            return ChannelDeliveryResult(channel="telegram", ok=False, error=str(exc))

    async def _send_feishu(
        self,
        client: httpx.AsyncClient,
        alert: AlertMessage,
    ) -> ChannelDeliveryResult:
        template_color = {
            "INFO": "blue",
            "WARNING": "orange",
            "CRITICAL": "red",
        }[alert.severity]

        payload: dict[str, Any] = {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "template": template_color,
                    "title": {
                        "tag": "plain_text",
                        "content": f"[{alert.severity}] {alert.title}",
                    },
                },
                "elements": [
                    {
                        "tag": "markdown",
                        "content": (
                            f"**Rule:** `{alert.rule}`\n"
                            f"**Time (UTC):** `{alert.ts_iso}`\n\n"
                            f"{alert.body}"
                        ),
                    }
                ],
            },
        }
        if self._config.feishu_secret:
            ts_secs = int(self._time())
            payload["timestamp"] = str(ts_secs)
            payload["sign"] = compute_feishu_signature(ts_secs, self._config.feishu_secret)

        try:
            resp = await client.post(self._config.feishu_webhook_url, json=payload)
            ok = 200 <= resp.status_code < 300
            error: str | None = None
            if ok:
                try:
                    body = resp.json()
                    if isinstance(body, dict) and body.get("code", 0) not in (0, None):
                        ok = False
                        error = str(body.get("msg") or body)[:300]
                except Exception:
                    pass
            else:
                error = resp.text[:300]
            return ChannelDeliveryResult(
                channel="feishu",
                ok=ok,
                status_code=resp.status_code,
                error=error,
            )
        except Exception as exc:
            return ChannelDeliveryResult(channel="feishu", ok=False, error=str(exc))

    async def _send_webhook(
        self,
        client: httpx.AsyncClient,
        alert: AlertMessage,
    ) -> ChannelDeliveryResult:
        channel_name = self._config.webhook_type
        url = self._config.webhook_url
        headers: dict[str, str] = {"Content-Type": "application/json"}

        if self._config.webhook_type == "dingtalk":
            if self._config.webhook_secret:
                ts_ms = int(self._time() * 1000)
                sign = compute_dingtalk_signature(ts_ms, self._config.webhook_secret)
                sep = "&" if "?" in url else "?"
                url = f"{url}{sep}timestamp={ts_ms}&sign={sign}"
            payload: dict[str, Any] = {
                "msgtype": "markdown",
                "markdown": {
                    "title": f"[{alert.severity}] {alert.title}",
                    "text": (
                        f"### [{alert.severity}] {alert.title}\n\n"
                        f"- **Rule**: `{alert.rule}`\n"
                        f"- **Time**: `{alert.ts_iso}`\n\n"
                        f"{alert.body}"
                    ),
                },
            }
        else:
            payload = {
                "event": "nt_studio.alert",
                "rule": alert.rule,
                "severity": alert.severity,
                "title": alert.title,
                "body": alert.body,
                "details": alert.details,
                "ts_ns": alert.ts_ns,
                "ts_iso": alert.ts_iso,
            }
            if self._config.webhook_secret:
                ts_secs = int(self._time())
                sig = hmac.new(
                    self._config.webhook_secret.encode("utf-8"),
                    f"{ts_secs}.{alert.rule}.{alert.ts_ns}".encode(),
                    digestmod=hashlib.sha256,
                ).hexdigest()
                headers["X-Studio-Timestamp"] = str(ts_secs)
                headers["X-Studio-Signature"] = sig

        try:
            resp = await client.post(url, json=payload, headers=headers)
            ok = 200 <= resp.status_code < 300
            return ChannelDeliveryResult(
                channel=channel_name,
                ok=ok,
                status_code=resp.status_code,
                error=None if ok else resp.text[:300],
            )
        except Exception as exc:
            return ChannelDeliveryResult(channel=channel_name, ok=False, error=str(exc))
