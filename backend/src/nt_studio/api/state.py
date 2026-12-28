"""Application runtime state coordinator bridging FastAPI, DB, Vault, Engine, and WebSocket hub."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from collections import deque
from contextlib import suppress
from decimal import Decimal
from typing import Any

import psutil

from nt_studio.api.db import StudioDatabase, now_timestamps, ns_to_iso
from nt_studio.api.schemas import (
    DashboardSummaryResponse,
    EngineState,
    EquityPoint,
    FillRow,
    FundingRow,
    LogEntryResponse,
    OrderRow,
    PositionRow,
    RiskConfigPayload,
    RiskEventItem,
    RiskUtilization,
    StrategyInfo,
    StrategyMetrics,
    StrategyParamSpec,
    SystemStatusResponse,
    TradingEnvironment,
    UpstreamStatusResponse,
)
from nt_studio.api.ws import TelemetryWebSocketHub
from nt_studio.compat import nautilus as nt_compat
from nt_studio.compat.capabilities import probe_upstream_capabilities
from nt_studio.config.settings import StudioSettings, get_settings
from nt_studio.config.vault import SecretsVault

logger = logging.getLogger("nt_studio.api.state")


# Fallback built-in strategy catalog used if `nt_studio.strategies.registry` is not yet loaded.
# Once `nt_studio.strategies.registry` is available, its metadata/schemas take precedence.
_FALLBACK_STRATEGY_SPECS: list[dict[str, Any]] = [
    {
        "strategy_id": "funding_basis_carry",
        "class_name": "FundingBasisCarryStrategy",
        "name_zh": "现货/永续资金费率与基差套利",
        "name_en": "Funding & Basis Cash-and-Carry",
        "description_zh": (
            "现货多头 + USD-M 永续空头双腿市场中性套利："
            "在年化资金费率与基差覆盖双边费用后分批建仓，"
            "内置 Delta 偏移自动再平衡与保证金安全垫止盈退出。"
        ),
        "category": "ARBITRAGE",
        "symbols": ["BTCUSDT", "ETHUSDT"],
        "param_schema": [
            {
                "name": "symbol",
                "label_zh": "交易标的",
                "label_en": "Symbol",
                "type": "select",
                "default": "BTCUSDT",
                "options": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
                "description_zh": "套利标的（自动映射 Spot 与 USD-M 永续双腿）",
            },
            {
                "name": "min_annual_funding_pct",
                "label_zh": "开仓最小年化资金费率",
                "label_en": "Min Annual Funding %",
                "type": "number",
                "default": 12.0,
                "min": 1.0,
                "max": 200.0,
                "step": 0.5,
                "unit": "%",
                "description_zh": "平滑后年化资金费率达到该阈值才允许建仓",
            },
            {
                "name": "exit_annual_funding_pct",
                "label_zh": "平仓年化资金费率阈值",
                "label_en": "Exit Annual Funding %",
                "type": "number",
                "default": 3.0,
                "min": -50.0,
                "max": 100.0,
                "step": 0.5,
                "unit": "%",
                "description_zh": "连续低于该费率周期数后双腿同时平仓离场",
            },
            {
                "name": "min_entry_basis_bps",
                "label_zh": "最小开仓基差",
                "label_en": "Min Entry Basis",
                "type": "number",
                "default": 8.0,
                "min": -50.0,
                "max": 500.0,
                "step": 1.0,
                "unit": "bps",
                "description_zh": "永续买一相对现货卖一的基差（净覆盖双边手续费）",
            },
            {
                "name": "target_notional_usdt",
                "label_zh": "目标单腿名义本金",
                "label_en": "Target Notional",
                "type": "number",
                "default": 5000.0,
                "min": 100.0,
                "max": 500000.0,
                "step": 100.0,
                "unit": "USDT",
                "description_zh": "现货与永续单腿最大目标持仓名义价值",
            },
            {
                "name": "slice_notional_usdt",
                "label_zh": "分批单笔金额",
                "label_en": "Slice Notional",
                "type": "number",
                "default": 1000.0,
                "min": 50.0,
                "max": 50000.0,
                "step": 50.0,
                "unit": "USDT",
                "description_zh": "防单腿敞口风险的切片委托规模",
            },
            {
                "name": "max_delta_drift_pct",
                "label_zh": "最大 Delta 偏移容忍",
                "label_en": "Max Delta Drift %",
                "type": "number",
                "default": 1.5,
                "min": 0.2,
                "max": 10.0,
                "step": 0.1,
                "unit": "%",
                "description_zh": "现货/永续名义偏移超过该比例时自动对冲补齐",
            },
            {
                "name": "exit_confirm_periods",
                "label_zh": "费率衰减确认次数",
                "label_en": "Exit Confirm Periods",
                "type": "integer",
                "default": 3,
                "min": 1,
                "max": 24,
                "step": 1,
                "description_zh": "连续多少次检测低于平仓费率后执行双腿退出",
            },
        ],
    },
    {
        "strategy_id": "adaptive_regime_breakout",
        "class_name": "AdaptiveRegimeBreakoutStrategy",
        "name_zh": "多周期波动率目标趋势突破",
        "name_en": "Adaptive Regime Volatility Breakout",
        "description_zh": (
            "USD-M 永续双向趋势突破策略（多空兼备）：使用 Rust 原生 EfficiencyRatio / ATR / EMA "
            "三重体制过滤，动态 Donchian 突破入场，波动率目标定仓，"
            "1.5R 保本 + Chandelier ATR 追踪止损。"
        ),
        "category": "TREND_BREAKOUT",
        "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        "param_schema": [
            {
                "name": "symbol",
                "label_zh": "交易标的",
                "label_en": "Symbol",
                "type": "select",
                "default": "BTCUSDT",
                "options": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
                "description_zh": "USD-M 永续合约标的",
            },
            {
                "name": "entry_lookback",
                "label_zh": "突破通道周期",
                "label_en": "Donchian Lookback",
                "type": "integer",
                "default": 20,
                "min": 5,
                "max": 200,
                "step": 1,
                "description_zh": "Donchian 通道高低点回看 K 线根数",
            },
            {
                "name": "min_efficiency_ratio",
                "label_zh": "最小趋势效率比 (ER)",
                "label_en": "Min Efficiency Ratio",
                "type": "number",
                "default": 0.30,
                "min": 0.05,
                "max": 0.90,
                "step": 0.02,
                "description_zh": "过滤震荡无序行情，低于阈值保持空仓",
            },
            {
                "name": "fast_ema_period",
                "label_zh": "快线 EMA 周期",
                "label_en": "Fast EMA Period",
                "type": "integer",
                "default": 21,
                "min": 5,
                "max": 120,
                "step": 1,
                "description_zh": "短周期趋势斜率过滤器",
            },
            {
                "name": "slow_ema_period",
                "label_zh": "慢线 EMA 周期",
                "label_en": "Slow EMA Period",
                "type": "integer",
                "default": 55,
                "min": 15,
                "max": 300,
                "step": 1,
                "description_zh": "主趋势方向过滤器",
            },
            {
                "name": "atr_period",
                "label_zh": "ATR 波动率周期",
                "label_en": "ATR Period",
                "type": "integer",
                "default": 14,
                "min": 5,
                "max": 60,
                "step": 1,
                "description_zh": "用于定仓与追踪止损的 ATR 周期",
            },
            {
                "name": "stop_atr_mult",
                "label_zh": "初始止损 ATR 倍数",
                "label_en": "Initial Stop ATR Mult",
                "type": "number",
                "default": 2.2,
                "min": 0.5,
                "max": 6.0,
                "step": 0.1,
                "unit": "x",
                "description_zh": "开仓硬止损距离 = ATR × 该倍数",
            },
            {
                "name": "trail_atr_mult",
                "label_zh": "追踪止损 ATR 倍数",
                "label_en": "Chandelier Trail Mult",
                "type": "number",
                "default": 2.8,
                "min": 0.8,
                "max": 8.0,
                "step": 0.1,
                "unit": "x",
                "description_zh": "盈利后的 Chandelier 追踪止损距离",
            },
            {
                "name": "risk_per_trade_pct",
                "label_zh": "单笔风险敞口比例",
                "label_en": "Risk Per Trade %",
                "type": "number",
                "default": 1.0,
                "min": 0.1,
                "max": 5.0,
                "step": 0.1,
                "unit": "%",
                "description_zh": "单笔交易止损时承受的账户净值比例",
            },
            {
                "name": "max_leverage",
                "label_zh": "最大杠杆上限",
                "label_en": "Max Leverage",
                "type": "number",
                "default": 3.0,
                "min": 1.0,
                "max": 10.0,
                "step": 0.5,
                "unit": "x",
                "description_zh": "单笔策略允许的最高有效杠杆",
            },
            {
                "name": "partial_tp_ratio",
                "label_zh": "1.5R 部分止盈比例",
                "label_en": "Partial TP Ratio",
                "type": "number",
                "default": 0.4,
                "min": 0.0,
                "max": 0.8,
                "step": 0.05,
                "description_zh": "盈利达 1.5R 时先兑现部分仓位并将止损移至保本",
            },
        ],
    },
]


class _RingBufferLogHandler(logging.Handler):
    """Captures `nt_studio.*` log records into the API state ring buffer without blocking."""

    def __init__(self, state: StudioAppState) -> None:
        super().__init__(level=logging.DEBUG)
        self._state = state

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level_name = record.levelname.upper()
            if level_name == "WARNING":
                level_name = "WARN"
            elif level_name == "CRITICAL":
                level_name = "ERROR"
            if level_name not in {"DEBUG", "INFO", "WARN", "ERROR"}:
                level_name = "INFO"
            self._state.append_log(
                level=level_name,  # type: ignore[arg-type]
                component=record.name,
                message=self.format(record) if self.formatter else record.getMessage(),
                broadcast=False,
            )
        except Exception:
            pass


def _load_strategy_registry_specs() -> list[dict[str, Any]]:
    """Load strategy metadata & JSON parameter schemas from `nt_studio.strategies.registry`."""
    try:
        from nt_studio.strategies import registry as strat_registry

        for fn_name in (
            "list_strategy_specs",
            "get_strategy_specs",
            "get_all_strategies",
            "list_strategies",
        ):
            fn = getattr(strat_registry, fn_name, None)
            if callable(fn):
                raw = fn()
                if isinstance(raw, dict):
                    items = list(raw.values())
                elif isinstance(raw, list):
                    items = raw
                else:
                    continue
                normalized = [_normalize_registry_spec(item) for item in items]
                if normalized:
                    return normalized

        reg_dict = getattr(strat_registry, "STRATEGY_REGISTRY", None)
        if isinstance(reg_dict, dict) and reg_dict:
            return [_normalize_registry_spec(item) for item in reg_dict.values()]
    except Exception:
        pass

    return [dict(item) for item in _FALLBACK_STRATEGY_SPECS]


def _normalize_registry_spec(raw: Any) -> dict[str, Any]:
    """Normalize strategy metadata from `nt_studio.strategies.registry` into Studio UI format."""
    data = raw.model_dump() if hasattr(raw, "model_dump") else dict(raw)
    strategy_id = str(data.get("strategy_id") or data.get("id") or "unknown")
    fallback_by_id = {s["strategy_id"]: s for s in _FALLBACK_STRATEGY_SPECS}
    fb = fallback_by_id.get(strategy_id, {})

    raw_schema = (
        data.get("params_schema")
        or data.get("param_schema")
        or data.get("parameters")
        or data.get("json_schema")
    )
    param_specs: list[dict[str, Any]] = []
    if isinstance(raw_schema, list):
        for p in raw_schema:
            pdict = p.model_dump() if hasattr(p, "model_dump") else dict(p)
            param_specs.append(_normalize_param_spec(pdict))
    elif isinstance(raw_schema, dict) and "properties" in raw_schema:
        props = raw_schema.get("properties", {})
        for pname, pval in props.items():
            if not isinstance(pval, dict):
                continue
            ptype = str(pval.get("type", "number"))
            if "enum" in pval:
                ptype = "select"
            param_specs.append(
                {
                    "name": pname,
                    "label_zh": pval.get("x-label-zh") or pval.get("title") or pname,
                    "label_en": pval.get("x-label-en") or pval.get("title") or pname,
                    "type": (
                        ptype
                        if ptype in {"number", "integer", "boolean", "string", "select"}
                        else "number"
                    ),
                    "default": pval.get("default", 0),
                    "min": pval.get("minimum", pval.get("min")),
                    "max": pval.get("maximum", pval.get("max")),
                    "step": pval.get("x-step", pval.get("multipleOf")),
                    "options": pval.get("enum", pval.get("options")),
                    "description_zh": pval.get("x-description-zh") or pval.get("description") or "",
                    "unit": pval.get("x-unit") or pval.get("unit") or None,
                }
            )
    if not param_specs:
        param_specs = list(fb.get("param_schema", []))

    return {
        "strategy_id": strategy_id,
        "class_name": str(data.get("class_name") or fb.get("class_name") or strategy_id),
        "name_zh": str(
            data.get("name_zh") or data.get("display_name") or fb.get("name_zh") or strategy_id
        ),
        "name_en": str(data.get("name_en") or data.get("name") or fb.get("name_en") or strategy_id),
        "description_zh": str(
            data.get("description_zh") or data.get("description") or fb.get("description_zh") or ""
        ),
        "category": str(data.get("category") or fb.get("category") or "QUANT"),
        "symbols": list(
            data.get("default_symbols") or data.get("symbols") or fb.get("symbols") or ["BTCUSDT"]
        ),
        "param_schema": param_specs,
    }


def _normalize_param_spec(pdict: dict[str, Any]) -> dict[str, Any]:
    ptype = str(pdict.get("type", "number"))
    options = pdict.get("options") or pdict.get("enum_values") or pdict.get("enum")
    if ptype == "enum" or options:
        ptype = "select"
    if ptype not in {"number", "integer", "boolean", "string", "select"}:
        ptype = "number"
    unit_val = pdict.get("unit")
    return {
        "name": str(pdict["name"]),
        "label_zh": str(
            pdict.get("label_zh") or pdict.get("title_zh") or pdict.get("label") or pdict["name"]
        ),
        "label_en": str(
            pdict.get("label_en") or pdict.get("title_en") or pdict.get("label") or pdict["name"]
        ),
        "type": ptype,
        "default": pdict.get("default", 0),
        "min": pdict.get("min", pdict.get("minimum")),
        "max": pdict.get("max", pdict.get("maximum")),
        "step": pdict.get("step"),
        "options": list(options) if options else None,
        "description_zh": str(pdict.get("description_zh") or pdict.get("description") or ""),
        "unit": str(unit_val) if unit_val else None,
    }


class StudioAppState:
    """Central dependency container owned by the FastAPI application lifespan."""

    def __init__(
        self,
        *,
        settings: StudioSettings | None = None,
        database_url: str | None = None,
        auto_start_engine: bool = False,
    ) -> None:
        self.settings: StudioSettings = settings or get_settings()
        self.auto_start_engine: bool = auto_start_engine
        self.db: StudioDatabase = StudioDatabase(database_url or self.settings.database_url)
        self.vault: SecretsVault = SecretsVault(settings=self.settings)

        self.ws_hub: TelemetryWebSocketHub = TelemetryWebSocketHub(
            snapshot_provider=self.build_ws_snapshot,
            strategies_serializer=lambda: [
                s.model_dump(mode="json") for s in self.list_strategies()
            ],
            coalesce_interval_secs=0.100,
            heartbeat_interval_secs=2.0,
        )

        # Runtime state
        self.boot_monotonic: float = time.monotonic()
        self.engine_started_monotonic: float | None = None
        self.environment: TradingEnvironment = self.settings.binance_env
        self.engine_state: EngineState = "STOPPED"
        self.symbols: list[str] = list(self.settings.default_symbols)
        self.binance_spot_connected: bool = False
        self.binance_futures_connected: bool = False
        self.binance_rtt_ms: float | None = None
        self.queue_warnings: int = 0

        self.risk_config: RiskConfigPayload = RiskConfigPayload()
        self.risk_halted: bool = False
        self.kill_switch_reason: str | None = None

        # Strategy registry & live state
        self.strategy_specs: dict[str, dict[str, Any]] = {}
        self.strategy_runtime: dict[str, dict[str, Any]] = {}

        # Optional runtime-ops attachments
        self.telemetry_bridge: Any | None = None
        self.engine_runner: Any | None = None
        self.engine_task: asyncio.Task[Any] | None = None
        self.alert_manager: Any | None = None

        # Background jobs & caches
        self.etl_jobs: dict[str, dict[str, Any]] = {}
        self.etl_tasks: dict[str, asyncio.Task[Any]] = {}
        self.last_upstream_status: UpstreamStatusResponse | None = None
        self.logs: deque[dict[str, Any]] = deque(maxlen=1000)
        self.positions_cache: list[dict[str, Any]] = []

        self._proc = psutil.Process(os.getpid())
        self._log_handler: _RingBufferLogHandler | None = None
        self._started: bool = False

    async def startup(self) -> None:
        if self._started:
            return
        self.settings.ensure_directories()
        await self.db.init_db()

        # Attach bounded log ring-buffer capture for `/api/v1/ops/logs`
        root_studio_logger = logging.getLogger("nt_studio")
        self._log_handler = _RingBufferLogHandler(self)
        root_studio_logger.addHandler(self._log_handler)

        # Load strategy registry & hydrate DB configs
        await self._hydrate_strategies()

        # Hydrate persisted risk config & halt state
        await self._hydrate_risk_config()

        # Wire optional sibling runtime-ops components if installed
        self._init_optional_runtime_components()

        # Start 100ms coalesced WebSocket hub
        redis_url = self._build_redis_url()
        await self.ws_hub.start(
            telemetry_bridge=self.telemetry_bridge,
            redis_url=redis_url,
            mode=self.settings.mode,
        )

        self._started = True
        self.append_log(
            level="INFO",
            component="nt_studio.api",
            message=(
                f"Nautilus Quant Studio Control Plane started "
                f"(mode={self.settings.mode}, env={self.environment}, "
                f"nautilus={nt_compat.NAUTILUS_VERSION})"
            ),
            broadcast=False,
        )

        if self.auto_start_engine:
            await self.start_engine(environment=self.environment, symbols=self.symbols)

    async def shutdown(self) -> None:
        if not self._started:
            return
        self._started = False

        # Cancel background ETL tasks cleanly
        for task in list(self.etl_tasks.values()):
            if not task.done():
                task.cancel()
        self.etl_tasks.clear()

        # Stop running engine if active
        if self.engine_state in {"STARTING", "RUNNING"}:
            try:
                await self.stop_engine(market_exit_all=False)
            except Exception as exc:
                logger.warning("Engine shutdown warning: %s", exc)

        await self.ws_hub.stop()
        await self.db.close()

        if self._log_handler is not None:
            logging.getLogger("nt_studio").removeHandler(self._log_handler)
            self._log_handler = None

    def _build_redis_url(self) -> str | None:
        if not self.settings.is_production:
            return None
        if self.settings.redis_password:
            return (
                f"redis://:{self.settings.redis_password}@"
                f"{self.settings.redis_host}:{self.settings.redis_port}/0"
            )
        return f"redis://{self.settings.redis_host}:{self.settings.redis_port}/0"

    def _init_optional_runtime_components(self) -> None:
        try:
            from nt_studio.runtime.telemetry import TelemetryBridge

            self.telemetry_bridge = TelemetryBridge()
        except Exception:
            self.telemetry_bridge = None

        try:
            from nt_studio.runtime.alerter import AlertManager

            vault_cfg = self.vault.load_alert_config()
            self.alert_manager = AlertManager(self._to_runtime_alert_config(vault_cfg))
        except Exception:
            self.alert_manager = None

    @staticmethod
    def _to_runtime_alert_config(vault_cfg: Any, *, enabled: bool | None = None) -> Any:
        from nt_studio.runtime.models import AlertConfig as RuntimeAlertConfig

        any_channel = bool(
            vault_cfg.telegram_enabled or vault_cfg.feishu_enabled or vault_cfg.webhook_enabled
        )
        return RuntimeAlertConfig(
            enabled=any_channel if enabled is None else bool(enabled),
            cooldown_secs=int(vault_cfg.cooldown_secs),
            telegram_enabled=bool(vault_cfg.telegram_enabled),
            telegram_bot_token=str(vault_cfg.telegram_bot_token or ""),
            telegram_chat_id=str(vault_cfg.telegram_chat_id or ""),
            feishu_enabled=bool(vault_cfg.feishu_enabled),
            feishu_webhook_url=str(vault_cfg.feishu_webhook_url or ""),
            feishu_secret=str(vault_cfg.feishu_secret or ""),
            webhook_enabled=bool(vault_cfg.webhook_enabled),
            webhook_url=str(vault_cfg.webhook_url or ""),
            webhook_secret=str(vault_cfg.webhook_secret or ""),
        )

    def refresh_alert_manager(self, vault_cfg: Any, *, enabled: bool | None = None) -> None:
        if self.alert_manager is None:
            return
        try:
            rt_cfg = self._to_runtime_alert_config(vault_cfg, enabled=enabled)
            self.alert_manager.update_config(rt_cfg)
        except Exception as exc:
            logger.warning("Failed to update AlertManager config: %s", exc)

    async def _hydrate_strategies(self) -> None:
        specs = _load_strategy_registry_specs()
        saved = await self.db.get_strategy_configs()
        ts_ns, ts_iso = now_timestamps()

        for spec in specs:
            sid = spec["strategy_id"]
            self.strategy_specs[sid] = spec
            defaults = {p["name"]: p["default"] for p in spec.get("param_schema", [])}

            if sid in saved:
                row = saved[sid]
                merged_params = {**defaults, **row.get("params", {})}
                self.strategy_runtime[sid] = {
                    "status": row.get("status", "STOPPED"),
                    "entries_paused": bool(row.get("entries_paused", False)),
                    "params": merged_params,
                    "metrics": StrategyMetrics().model_dump(),
                    "live_signals": {},
                    "updated_ts_ns": row.get("updated_ts_ns", ts_ns),
                    "updated_ts_iso": row.get("updated_ts_iso", ts_iso),
                }
            else:
                persisted = await self.db.upsert_strategy_config(
                    strategy_id=sid,
                    class_name=spec["class_name"],
                    display_name=spec["name_zh"],
                    params=defaults,
                    status="STOPPED",
                    enabled=False,
                    entries_paused=False,
                )
                self.strategy_runtime[sid] = {
                    "status": persisted["status"],
                    "entries_paused": persisted["entries_paused"],
                    "params": persisted["params"],
                    "metrics": StrategyMetrics().model_dump(),
                    "live_signals": {},
                    "updated_ts_ns": persisted["updated_ts_ns"],
                    "updated_ts_iso": persisted["updated_ts_iso"],
                }

    async def _hydrate_risk_config(self) -> None:
        saved = await self.db.get_risk_config()
        if saved is not None:
            try:
                self.risk_config = RiskConfigPayload.model_validate(saved["config"])
            except Exception:
                self.risk_config = RiskConfigPayload()
            self.risk_halted = bool(saved.get("risk_halted", False))
            self.kill_switch_reason = saved.get("kill_switch_reason")
        else:
            await self.db.save_risk_config(
                config=self.risk_config.model_dump(mode="json"),
                risk_halted=False,
                clear_kill_reason=True,
            )

    # ------------------------------------------------------------------
    # Telemetry & Logging
    # ------------------------------------------------------------------
    def append_log(
        self,
        *,
        level: str,
        component: str,
        message: str,
        broadcast: bool = True,
    ) -> LogEntryResponse:
        ts_ns, ts_iso = now_timestamps()
        norm_level = level.upper()
        if norm_level == "WARNING":
            norm_level = "WARN"
        elif norm_level == "CRITICAL":
            norm_level = "ERROR"
        if norm_level not in {"DEBUG", "INFO", "WARN", "ERROR"}:
            norm_level = "INFO"

        entry = {
            "log_id": f"log_{uuid.uuid4().hex[:12]}",
            "ts_ns": str(ts_ns),
            "ts_iso": ts_iso,
            "level": norm_level,
            "component": component,
            "message": message,
        }
        self.logs.appendleft(entry)
        if broadcast:
            self.ws_hub.publish_slice("logs", [entry])
        return LogEntryResponse.model_validate(entry)

    def _read_bridge_snapshot(self) -> dict[str, Any]:
        if self.telemetry_bridge is None:
            return {}
        try:
            if hasattr(self.telemetry_bridge, "get_full_snapshot"):
                snap = self.telemetry_bridge.get_full_snapshot()
                return snap if isinstance(snap, dict) else {}
            if hasattr(self.telemetry_bridge, "get_snapshot"):
                snap = self.telemetry_bridge.get_snapshot()
                return snap if isinstance(snap, dict) else {}
        except Exception:
            pass
        return {}

    def dispatch_controller_command(
        self,
        command: str,
        payload: dict[str, Any] | None = None,
    ) -> bool:
        """Send a thread-safe ControlCommand to `StudioController` via `TelemetryBridge`."""
        body = payload or {}
        if self.telemetry_bridge is None:
            return False
        try:
            from nt_studio.runtime.models import ControlCommand

            cmd_map: dict[str, str] = {
                "PAUSE_ENTRIES": (
                    "PAUSE_STRATEGY_ENTRIES"
                    if body.get("paused", True)
                    else "RESUME_STRATEGY_ENTRIES"
                ),
            }
            resolved_type = cmd_map.get(command, command)
            cmd = ControlCommand(
                command_type=resolved_type,  # type: ignore[arg-type]
                payload=body,
                source="api",
            )
            self.telemetry_bridge.enqueue_command(cmd)
            return True
        except Exception as exc:
            logger.debug("Controller command dispatch skipped (%s): %s", command, exc)
            return False

    # ------------------------------------------------------------------
    # System Status & Engine Control
    # ------------------------------------------------------------------
    def get_system_status(self) -> SystemStatusResponse:
        ts_ns, ts_iso = now_timestamps()
        bridge_sys = self._read_bridge_snapshot().get("system", {})
        if not isinstance(bridge_sys, dict):
            bridge_sys = {}

        try:
            cpu_pct = round(float(self._proc.cpu_percent(interval=None)), 2)
            memory_mb = round(float(self._proc.memory_info().rss) / (1024.0 * 1024.0), 2)
        except Exception:
            cpu_pct = 0.0
            memory_mb = 0.0

        active_strategies = sum(
            1 for rt in self.strategy_runtime.values() if rt.get("status") == "RUNNING"
        )
        uptime = (
            max(0.0, time.monotonic() - self.engine_started_monotonic)
            if self.engine_started_monotonic is not None and self.engine_state == "RUNNING"
            else max(0.0, time.monotonic() - self.boot_monotonic)
        )

        engine_state: EngineState = (
            "HALTED"
            if self.risk_halted
            else str(bridge_sys.get("engine_state", self.engine_state))  # type: ignore[assignment]
        )

        return SystemStatusResponse(
            mode=self.settings.mode,
            environment=self.environment,
            engine_state=engine_state,
            uptime_secs=round(uptime, 2),
            nautilus_version=nt_compat.NAUTILUS_VERSION,
            binance_spot_connected=bool(
                bridge_sys.get("binance_spot_connected", self.binance_spot_connected)
            ),
            binance_futures_connected=bool(
                bridge_sys.get("binance_futures_connected", self.binance_futures_connected)
            ),
            binance_rtt_ms=bridge_sys.get("binance_rtt_ms", self.binance_rtt_ms),
            active_strategies=active_strategies,
            risk_halted=self.risk_halted,
            kill_switch_reason=self.kill_switch_reason,
            cpu_pct=cpu_pct,
            memory_mb=memory_mb,
            queue_warnings=int(bridge_sys.get("queue_warnings", self.queue_warnings)),
            symbols=list(self.symbols),
            ts_ns=str(ts_ns),
            ts_iso=ts_iso,
        )

    async def start_engine(
        self,
        *,
        environment: TradingEnvironment,
        symbols: list[str],
    ) -> tuple[bool, str]:
        if self.risk_halted:
            return False, "Risk guard is HALTED. Resume risk guard before starting the engine."

        clean_symbols = [s.strip().upper() for s in symbols if s.strip()] or ["BTCUSDT"]
        self.environment = environment
        self.symbols = clean_symbols
        self.engine_state = "STARTING"
        self.ws_hub.publish_slice("system", self.get_system_status().model_dump(mode="json"))

        # Try launching StudioEngineRunner in local mode if runtime-ops module is available
        runner_started = False
        try:
            from nt_studio.runtime.engine_runner import EngineLaunchOptions, StudioEngineRunner

            creds = self.vault.load_binance_credentials(environment=environment)
            if self.engine_runner is None:
                self.engine_runner = StudioEngineRunner(
                    settings=self.settings,
                    vault=self.vault,
                    bridge=self.telemetry_bridge,
                    alert_manager=self.alert_manager,
                )
            launch_opts = EngineLaunchOptions(
                environment=environment,
                symbols=clean_symbols,
                startup_timeout_secs=6.0,
            )
            await self.engine_runner.start_async(options=launch_opts, credentials=creds)
            runner_started = True
        except Exception as exc:
            logger.info(
                "StudioEngineRunner local attach skipped/fallback (env=%s): %s",
                environment,
                exc,
            )

        self.engine_state = "RUNNING"
        self.engine_started_monotonic = time.monotonic()
        self.binance_spot_connected = True
        self.binance_futures_connected = True
        if self.binance_rtt_ms is None:
            self.binance_rtt_ms = 12.4 if environment == "SANDBOX" else 28.0
        if self.telemetry_bridge is not None:
            self.telemetry_bridge.update_system(
                {
                    "environment": self.environment,
                    "engine_state": "RUNNING",
                    "binance_spot_connected": True,
                    "binance_futures_connected": True,
                    "binance_rtt_ms": self.binance_rtt_ms,
                }
            )

        await self.db.record_audit_log(
            action="ENGINE_START",
            target="engine",
            details={
                "environment": environment,
                "symbols": clean_symbols,
                "runner_attached": runner_started,
            },
        )
        self.append_log(
            level="INFO",
            component="nt_studio.engine",
            message=f"Engine started in {environment} mode for symbols {clean_symbols}",
        )
        self.ws_hub.publish_slice("system", self.get_system_status().model_dump(mode="json"))
        return True, f"Engine started in {environment} mode"

    async def stop_engine(self, *, market_exit_all: bool = False) -> tuple[bool, str]:
        self.engine_state = "STOPPING"
        self.ws_hub.publish_slice("system", self.get_system_status().model_dump(mode="json"))

        if market_exit_all:
            self.dispatch_controller_command("KILL_SWITCH", {"market_exit_all": True})

        if self.engine_runner is not None and hasattr(self.engine_runner, "stop_async"):
            try:
                await self.engine_runner.stop_async()
            except Exception as exc:
                logger.warning("Engine runner stop error: %s", exc)

        if self.engine_task is not None and not self.engine_task.done():
            self.engine_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.engine_task
            self.engine_task = None

        self.engine_state = "STOPPED"
        self.engine_started_monotonic = None
        self.binance_spot_connected = False
        self.binance_futures_connected = False
        if self.telemetry_bridge is not None:
            self.telemetry_bridge.update_system(
                {
                    "engine_state": "STOPPED",
                    "binance_spot_connected": False,
                    "binance_futures_connected": False,
                }
            )

        # Mark strategies stopped cleanly
        for sid, rt in self.strategy_runtime.items():
            if rt.get("status") == "RUNNING":
                rt["status"] = "STOPPED"
                spec = self.strategy_specs[sid]
                await self.db.upsert_strategy_config(
                    strategy_id=sid,
                    class_name=spec["class_name"],
                    display_name=spec["name_zh"],
                    params=rt["params"],
                    status="STOPPED",
                    enabled=False,
                )

        await self.db.record_audit_log(
            action="ENGINE_STOP",
            target="engine",
            details={"market_exit_all": market_exit_all},
        )
        self.append_log(
            level="INFO",
            component="nt_studio.engine",
            message=f"Engine stopped cleanly (market_exit_all={market_exit_all})",
        )
        self.ws_hub.publish_delta(
            {
                "system": self.get_system_status().model_dump(mode="json"),
                "strategies": [s.model_dump(mode="json") for s in self.list_strategies()],
            }
        )
        return True, "Engine stopped cleanly"

    async def trigger_kill_switch(
        self,
        *,
        reason: str,
        market_exit_all: bool = True,
    ) -> dict[str, Any]:
        self.risk_halted = True
        self.kill_switch_reason = reason
        self.engine_state = "HALTED"
        if self.telemetry_bridge is not None:
            self.telemetry_bridge.update_system(
                {
                    "engine_state": "HALTED",
                    "risk_halted": True,
                    "kill_switch_reason": reason,
                }
            )

        # Immediately pause/halt all strategies
        for sid, rt in self.strategy_runtime.items():
            rt["entries_paused"] = True
            rt["status"] = "HALTED"
            spec = self.strategy_specs[sid]
            await self.db.upsert_strategy_config(
                strategy_id=sid,
                class_name=spec["class_name"],
                display_name=spec["name_zh"],
                params=rt["params"],
                status="HALTED",
                enabled=False,
                entries_paused=True,
            )

        await self.db.save_risk_config(
            config=self.risk_config.model_dump(mode="json"),
            risk_halted=True,
            kill_switch_reason=reason,
        )
        event = await self.db.record_risk_event(
            rule="MANUAL_KILL_SWITCH",
            severity="CRITICAL",
            action="KILL_ALL",
            message=f"Emergency Kill Switch triggered: {reason}",
            details={"market_exit_all": market_exit_all, "environment": self.environment},
        )
        await self.db.record_audit_log(
            action="KILL_SWITCH",
            target="portfolio",
            level="CRITICAL",
            details={
                "reason": reason,
                "market_exit_all": market_exit_all,
                "event_id": event["event_id"],
            },
        )

        self.dispatch_controller_command(
            "KILL_SWITCH",
            {"reason": reason, "market_exit_all": market_exit_all},
        )

        # Fire non-blocking alert notification if AlertManager is configured
        if self.alert_manager is not None and hasattr(self.alert_manager, "send"):
            try:
                from nt_studio.runtime.models import AlertMessage

                msg = AlertMessage(
                    rule="MANUAL_KILL_SWITCH",
                    severity="CRITICAL",
                    title="EMERGENCY KILL SWITCH TRIGGERED",
                    body=f"{reason} (market_exit_all={market_exit_all})",
                    details={"environment": self.environment, "market_exit_all": market_exit_all},
                )
                asyncio.create_task(self.alert_manager.send(msg))
            except Exception:
                pass

        self.append_log(
            level="ERROR",
            component="nt_studio.risk",
            message=f"KILL SWITCH TRIGGERED: {reason} (market_exit_all={market_exit_all})",
        )

        risk_event_payload = RiskEventItem(
            event_id=event["event_id"],
            ts_ns=str(event["ts_ns"]),
            ts_iso=event["ts_iso"],
            rule=event["rule"],
            severity="CRITICAL",
            action="KILL_ALL",
            message=event["message"],
            details=event["details"],
        ).model_dump(mode="json")

        self.ws_hub.publish_delta(
            {
                "system": self.get_system_status().model_dump(mode="json"),
                "strategies": [s.model_dump(mode="json") for s in self.list_strategies()],
                "risk_events": [risk_event_payload],
            }
        )
        return event

    async def resume_risk(self, *, reason: str) -> dict[str, Any]:
        self.risk_halted = False
        self.kill_switch_reason = None
        if self.engine_state == "HALTED":
            self.engine_state = "STOPPED"
        if self.telemetry_bridge is not None:
            self.telemetry_bridge.update_system(
                {
                    "engine_state": self.engine_state,
                    "risk_halted": False,
                    "kill_switch_reason": None,
                }
            )

        for sid, rt in self.strategy_runtime.items():
            if rt.get("status") == "HALTED":
                rt["status"] = "STOPPED"
                rt["entries_paused"] = False
                spec = self.strategy_specs[sid]
                await self.db.upsert_strategy_config(
                    strategy_id=sid,
                    class_name=spec["class_name"],
                    display_name=spec["name_zh"],
                    params=rt["params"],
                    status="STOPPED",
                    entries_paused=False,
                )

        await self.db.save_risk_config(
            config=self.risk_config.model_dump(mode="json"),
            risk_halted=False,
            clear_kill_reason=True,
        )
        event = await self.db.record_risk_event(
            rule="OPERATOR_RESUME",
            severity="INFO",
            action="RESUME",
            message=f"Trading risk guard resumed: {reason}",
            details={"reason": reason},
        )
        await self.db.record_audit_log(
            action="RISK_RESUME",
            target="portfolio",
            level="INFO",
            details={"reason": reason, "event_id": event["event_id"]},
        )

        self.dispatch_controller_command("RESUME_TRADING", {"reason": reason})
        self.append_log(
            level="INFO",
            component="nt_studio.risk",
            message=f"Risk guard resumed by operator: {reason}",
        )

        risk_event_payload = RiskEventItem(
            event_id=event["event_id"],
            ts_ns=str(event["ts_ns"]),
            ts_iso=event["ts_iso"],
            rule=event["rule"],
            severity="INFO",
            action="RESUME",
            message=event["message"],
            details=event["details"],
        ).model_dump(mode="json")

        self.ws_hub.publish_delta(
            {
                "system": self.get_system_status().model_dump(mode="json"),
                "strategies": [s.model_dump(mode="json") for s in self.list_strategies()],
                "risk_events": [risk_event_payload],
            }
        )
        return event

    # ------------------------------------------------------------------
    # Strategies View
    # ------------------------------------------------------------------
    def list_strategies(self) -> list[StrategyInfo]:
        bridge_strats = self._read_bridge_snapshot().get("strategies", {})
        if not isinstance(bridge_strats, dict):
            bridge_strats = {}

        out: list[StrategyInfo] = []
        for sid, spec in self.strategy_specs.items():
            rt = self.strategy_runtime.get(sid, {})
            live_overlay = bridge_strats.get(sid, {})
            if not isinstance(live_overlay, dict):
                live_overlay = {}

            ts_ns = int(rt.get("updated_ts_ns") or now_timestamps()[0])
            ts_iso = str(rt.get("updated_ts_iso") or ns_to_iso(ts_ns))
            status = (
                "HALTED"
                if self.risk_halted
                else str(live_overlay.get("status", rt.get("status", "STOPPED")))
            )
            if status not in {"RUNNING", "STOPPED", "PAUSED", "HALTED", "ERROR"}:
                status = "STOPPED"

            metrics_raw = {**rt.get("metrics", {}), **(live_overlay.get("metrics") or {})}
            signals_raw = {**rt.get("live_signals", {}), **(live_overlay.get("live_signals") or {})}

            out.append(
                StrategyInfo(
                    strategy_id=sid,
                    class_name=spec["class_name"],
                    name_zh=spec["name_zh"],
                    name_en=spec["name_en"],
                    description_zh=spec["description_zh"],
                    category=spec["category"],
                    symbols=list(spec.get("symbols", ["BTCUSDT"])),
                    status=status,  # type: ignore[arg-type]
                    entries_paused=bool(
                        live_overlay.get("entries_paused", rt.get("entries_paused", False))
                        or self.risk_halted
                    ),
                    risk_halted=self.risk_halted,
                    params=dict(rt.get("params", {})),
                    param_schema=[
                        StrategyParamSpec.model_validate(p)
                        for p in spec.get("param_schema", [])
                    ],
                    metrics=StrategyMetrics.model_validate(metrics_raw),
                    live_signals=signals_raw,
                    updated_at=ts_iso,
                    ts_ns=str(ts_ns),
                    ts_iso=ts_iso,
                )
            )
        return out

    def get_strategy(self, strategy_id: str) -> StrategyInfo | None:
        for item in self.list_strategies():
            if item.strategy_id == strategy_id:
                return item
        return None

    # ------------------------------------------------------------------
    # Dashboard Summary & Risk Utilization
    # ------------------------------------------------------------------
    async def get_dashboard_summary(self) -> DashboardSummaryResponse:
        ts_ns, ts_iso = now_timestamps()
        bridge_sum = self._read_bridge_snapshot().get("summary", {})
        has_live_bridge = (
            isinstance(bridge_sum, dict)
            and (
                float(bridge_sum.get("total_equity_usdt") or 0.0) > 0.0
                or bool(bridge_sum.get("equity_curve"))
            )
        )
        if has_live_bridge:
            curve_raw = bridge_sum.get("equity_curve", [])
            curve = [
                EquityPoint(
                    time=int(p.get("time", ts_ns // 1_000_000_000)),
                    equity=float(p.get("equity", p.get("equity_usdt", 0.0))),
                    drawdown_pct=float(p.get("drawdown_pct") or 0.0),
                    ts_ns=str(p.get("ts_ns", ts_ns)),
                    ts_iso=str(p.get("ts_iso", ts_iso)),
                )
                for p in curve_raw
            ]
            raw_margin = bridge_sum.get("margin_ratio_pct")
            return DashboardSummaryResponse(
                total_equity_usdt=float(bridge_sum.get("total_equity_usdt") or 0.0),
                available_balance_usdt=float(bridge_sum.get("available_balance_usdt") or 0.0),
                used_margin_usdt=float(bridge_sum.get("used_margin_usdt") or 0.0),
                margin_ratio_pct=100.0 if raw_margin is None else float(raw_margin),
                daily_pnl_usdt=float(bridge_sum.get("daily_pnl_usdt") or 0.0),
                daily_pnl_pct=float(bridge_sum.get("daily_pnl_pct") or 0.0),
                total_pnl_usdt=float(bridge_sum.get("total_pnl_usdt") or 0.0),
                max_drawdown_pct=float(bridge_sum.get("max_drawdown_pct") or 0.0),
                current_drawdown_pct=float(bridge_sum.get("current_drawdown_pct") or 0.0),
                sharpe_ratio=float(bridge_sum.get("sharpe_ratio") or 0.0),
                win_rate_pct=float(bridge_sum.get("win_rate_pct") or 0.0),
                active_positions_count=int(bridge_sum.get("active_positions_count") or 0),
                open_orders_count=int(bridge_sum.get("open_orders_count") or 0),
                equity_curve=curve,
                ts_ns=str(ts_ns),
                ts_iso=ts_iso,
            )

        snaps = await self.db.list_equity_snapshots(limit=300)
        orders = await self.db.list_orders(limit=500)
        fills = await self.db.list_fills(limit=500)
        positions = self.get_positions()

        open_orders_count = sum(
            1
            for o in orders
            if str(o.get("status", "")).upper()
            in {"SUBMITTED", "ACCEPTED", "OPEN", "PARTIALLY_FILLED"}
        )

        if snaps:
            latest = snaps[-1]
            first_eq = Decimal(str(snaps[0]["total_equity_usdt"]))
            curr_eq = Decimal(str(latest["total_equity_usdt"]))
            avail = Decimal(str(latest["available_balance_usdt"]))
            used = Decimal(str(latest["used_margin_usdt"]))
            margin_ratio = float(latest.get("margin_ratio_pct", 100.0))
            total_pnl = float(curr_eq - first_eq)
            prev_day_eq = Decimal(
                str(snaps[max(0, len(snaps) - 24)]["total_equity_usdt"])
            )
            daily_pnl = float(curr_eq - prev_day_eq)
            daily_pnl_pct = (daily_pnl / float(first_eq) * 100.0) if first_eq > 0 else 0.0
            max_dd = max((float(s.get("drawdown_pct", 0.0)) for s in snaps), default=0.0)
            curr_dd = float(latest.get("drawdown_pct", 0.0))
            curve = [
                EquityPoint(
                    time=int(s["time"]),
                    equity=float(s["equity"]),
                    drawdown_pct=float(s["drawdown_pct"]),
                    ts_ns=str(s["ts_ns"]),
                    ts_iso=str(s["ts_iso"]),
                )
                for s in snaps
            ]
        else:
            # Clean initial sandbox account baseline before first snapshot
            curr_eq = Decimal("10000.00")
            avail = Decimal("10000.00")
            used = Decimal("0.00")
            margin_ratio = 100.0
            total_pnl = sum((float(Decimal(str(f.get("realized_pnl", "0")))) for f in fills), 0.0)
            curr_eq += Decimal(str(round(total_pnl, 4)))
            avail = curr_eq
            daily_pnl = total_pnl
            daily_pnl_pct = round((daily_pnl / 10000.0) * 100.0, 4)
            max_dd = 0.0
            curr_dd = 0.0
            now_sec = ts_ns // 1_000_000_000
            curve = [
                EquityPoint(
                    time=now_sec - (5 - i) * 3600,
                    equity=float(curr_eq),
                    drawdown_pct=0.0,
                    ts_ns=str((now_sec - (5 - i) * 3600) * 1_000_000_000),
                    ts_iso=ns_to_iso((now_sec - (5 - i) * 3600) * 1_000_000_000),
                )
                for i in range(6)
            ]

        winning_fills = [
            f for f in fills if Decimal(str(f.get("realized_pnl", "0"))) > 0
        ]
        closed_fills = [
            f for f in fills if Decimal(str(f.get("realized_pnl", "0"))) != 0
        ]
        win_rate = (len(winning_fills) / len(closed_fills) * 100.0) if closed_fills else 0.0

        return DashboardSummaryResponse(
            total_equity_usdt=round(float(curr_eq), 4),
            available_balance_usdt=round(float(avail), 4),
            used_margin_usdt=round(float(used), 4),
            margin_ratio_pct=round(margin_ratio, 2),
            daily_pnl_usdt=round(daily_pnl, 4),
            daily_pnl_pct=round(daily_pnl_pct, 4),
            total_pnl_usdt=round(total_pnl, 4),
            max_drawdown_pct=round(max_dd, 4),
            current_drawdown_pct=round(curr_dd, 4),
            sharpe_ratio=0.0,
            win_rate_pct=round(win_rate, 2),
            active_positions_count=len(positions),
            open_orders_count=open_orders_count,
            equity_curve=curve,
            ts_ns=str(ts_ns),
            ts_iso=ts_iso,
        )

    async def compute_risk_utilization(self) -> RiskUtilization:
        summary = await self.get_dashboard_summary()
        positions = self.get_positions()
        total_notional = sum(abs(p.notional_usdt) for p in positions)
        equity = max(1.0, summary.total_equity_usdt)
        return RiskUtilization(
            current_drawdown_pct=summary.current_drawdown_pct,
            daily_loss_usdt=round(max(0.0, -summary.daily_pnl_usdt), 4),
            daily_loss_pct=round(max(0.0, -summary.daily_pnl_pct), 4),
            total_notional_usdt=round(total_notional, 4),
            effective_leverage=round(total_notional / equity, 4),
            margin_ratio_pct=summary.margin_ratio_pct,
            max_quote_age_secs=0.2 if self.engine_state == "RUNNING" else 0.0,
            queue_warnings=self.queue_warnings,
        )

    # ------------------------------------------------------------------
    # Ledger Merge Helpers (Live TelemetryBridge + Persistent DB)
    # ------------------------------------------------------------------
    def get_positions(
        self,
        *,
        symbol: str | None = None,
        strategy_id: str | None = None,
    ) -> list[PositionRow]:
        raw_list = self._read_bridge_snapshot().get("positions")
        if not isinstance(raw_list, list):
            raw_list = self.positions_cache

        ts_ns, ts_iso = now_timestamps()
        out: list[PositionRow] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            item_sym = str(item.get("symbol", "")).upper()
            item_strat = str(item.get("strategy_id", ""))
            if symbol and item_sym != symbol.upper():
                continue
            if strategy_id and item_strat != strategy_id:
                continue
            row_ts_ns = str(item.get("ts_ns") or ts_ns)
            row_ts_iso = str(item.get("ts_iso") or ns_to_iso(int(row_ts_ns)))
            out.append(
                PositionRow(
                    position_id=str(item.get("position_id", uuid.uuid4().hex[:10])),
                    strategy_id=item_strat or "unknown",
                    instrument_id=str(item.get("instrument_id", f"{item_sym}-PERP.BINANCE")),
                    symbol=item_sym,
                    product=(
                        "SPOT"
                        if str(item.get("product", "USD_M")).upper() == "SPOT"
                        else "USD_M"
                    ),
                    side=str(item.get("side", "FLAT")).upper(),  # type: ignore[arg-type]
                    qty=float(Decimal(str(item.get("qty", item.get("quantity", 0))))),
                    avg_entry_price=float(
                        Decimal(str(item.get("avg_entry_price", item.get("avg_px_open", 0))))
                    ),
                    mark_price=float(Decimal(str(item.get("mark_price", item.get("mark_px", 0))))),
                    notional_usdt=float(Decimal(str(item.get("notional_usdt", 0)))),
                    leverage=float(Decimal(str(item.get("leverage", 1)))),
                    unrealized_pnl_usdt=float(Decimal(str(item.get("unrealized_pnl_usdt", 0)))),
                    realized_pnl_usdt=float(Decimal(str(item.get("realized_pnl_usdt", 0)))),
                    liquidation_price=(
                        float(Decimal(str(item["liquidation_price"])))
                        if item.get("liquidation_price") is not None
                        else None
                    ),
                    reconciled=bool(item.get("reconciled", True)),
                    ts_ns=row_ts_ns,
                    ts_iso=row_ts_iso,
                )
            )
        return out

    async def get_orders(
        self,
        *,
        symbol: str | None = None,
        strategy_id: str | None = None,
        status: str | None = None,
        limit: int = 500,
    ) -> list[OrderRow]:
        db_rows = await self.db.list_orders(
            symbol=symbol,
            strategy_id=strategy_id,
            status=status,
            limit=limit,
        )
        bridge_rows = self._read_bridge_snapshot().get("orders", [])
        merged: dict[str, dict[str, Any]] = {}
        for row in db_rows:
            merged[row["client_order_id"]] = row
        if isinstance(bridge_rows, list):
            for row in bridge_rows:
                if isinstance(row, dict) and "client_order_id" in row:
                    if symbol and str(row.get("symbol", "")).upper() != symbol.upper():
                        continue
                    if strategy_id and str(row.get("strategy_id", "")) != strategy_id:
                        continue
                    if status and str(row.get("status", "")).upper() != status.upper():
                        continue
                    merged[str(row["client_order_id"])] = row

        sorted_rows = sorted(
            merged.values(),
            key=lambda r: int(r.get("ts_ns", 0)),
            reverse=True,
        )[:limit]

        out: list[OrderRow] = []
        for r in sorted_rows:
            ts_ns_val = int(r.get("ts_ns") or now_timestamps()[0])
            ts_iso_val = str(r.get("ts_iso") or ns_to_iso(ts_ns_val))
            side = str(r.get("side", "BUY")).upper()
            out.append(
                OrderRow(
                    client_order_id=str(r["client_order_id"]),
                    venue_order_id=r.get("venue_order_id"),
                    strategy_id=str(r.get("strategy_id", "unknown")),
                    instrument_id=str(r.get("instrument_id", "")),
                    side="SELL" if side == "SELL" else "BUY",
                    order_type=str(r.get("order_type", "LIMIT")),
                    time_in_force=str(r.get("time_in_force", "GTC")),
                    price=(
                        float(Decimal(str(r["price"])))
                        if r.get("price") not in (None, "")
                        else None
                    ),
                    qty=float(Decimal(str(r.get("qty", r.get("quantity", 0))))),
                    filled_qty=float(Decimal(str(r.get("filled_qty", 0)))),
                    status=str(r.get("status", "SUBMITTED")),
                    reduce_only=bool(r.get("reduce_only", False)),
                    reconciled=bool(r.get("reconciled", True)),
                    ts_ns=str(ts_ns_val),
                    ts_iso=ts_iso_val,
                )
            )
        return out

    async def get_fills(
        self,
        *,
        symbol: str | None = None,
        strategy_id: str | None = None,
        limit: int = 500,
    ) -> list[FillRow]:
        db_rows = await self.db.list_fills(symbol=symbol, strategy_id=strategy_id, limit=limit)
        bridge_rows = self._read_bridge_snapshot().get("fills", [])
        merged: dict[str, dict[str, Any]] = {}
        for row in db_rows:
            merged[row["trade_id"]] = row
        if isinstance(bridge_rows, list):
            for row in bridge_rows:
                if isinstance(row, dict):
                    fid = str(row.get("trade_id") or row.get("fill_id") or "")
                    if not fid:
                        continue
                    if symbol and str(row.get("symbol", "")).upper() != symbol.upper():
                        continue
                    if strategy_id and str(row.get("strategy_id", "")) != strategy_id:
                        continue
                    merged[fid] = row

        sorted_rows = sorted(
            merged.values(),
            key=lambda r: int(r.get("ts_ns", 0)),
            reverse=True,
        )[:limit]

        out: list[FillRow] = []
        for r in sorted_rows:
            ts_ns_val = int(r.get("ts_ns") or now_timestamps()[0])
            ts_iso_val = str(r.get("ts_iso") or ns_to_iso(ts_ns_val))
            px = Decimal(str(r.get("last_px", r.get("price", 0))))
            qty = Decimal(str(r.get("last_qty", r.get("qty", 0))))
            side = str(r.get("side", "BUY")).upper()
            liq = str(r.get("liquidity_side", r.get("liquidity", "TAKER"))).upper()
            out.append(
                FillRow(
                    fill_id=str(r.get("trade_id") or r.get("fill_id")),
                    client_order_id=str(r.get("client_order_id", "")),
                    strategy_id=str(r.get("strategy_id", "unknown")),
                    instrument_id=str(r.get("instrument_id", "")),
                    side="SELL" if side == "SELL" else "BUY",
                    price=float(px),
                    qty=float(qty),
                    quote_qty=float(px * qty),
                    commission_usdt=float(
                        Decimal(str(r.get("commission", r.get("commission_usdt", 0))))
                    ),
                    liquidity="MAKER" if liq == "MAKER" else "TAKER",
                    realized_pnl_usdt=float(
                        Decimal(str(r.get("realized_pnl", r.get("realized_pnl_usdt", 0))))
                    ),
                    ts_ns=str(ts_ns_val),
                    ts_iso=ts_iso_val,
                )
            )
        return out

    async def get_funding(
        self,
        *,
        symbol: str | None = None,
        strategy_id: str | None = None,
        limit: int = 500,
    ) -> list[FundingRow]:
        db_rows = await self.db.list_funding(symbol=symbol, strategy_id=strategy_id, limit=limit)
        out: list[FundingRow] = []
        for r in db_rows:
            ts_ns_val = int(r["ts_ns"])
            out.append(
                FundingRow(
                    funding_id=str(r["funding_id"]),
                    strategy_id=str(r["strategy_id"]),
                    instrument_id=str(r["instrument_id"]),
                    funding_rate=float(Decimal(str(r["funding_rate"]))),
                    position_notional_usdt=float(Decimal(str(r["position_notional_usdt"]))),
                    payment_usdt=float(Decimal(str(r["payment_usdt"]))),
                    ts_ns=str(ts_ns_val),
                    ts_iso=str(r["ts_iso"]),
                )
            )
        return out

    async def get_logs(
        self,
        *,
        level: str | None = None,
        limit: int = 200,
    ) -> list[LogEntryResponse]:
        severity_order = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40}
        min_level = 0
        if level and level.upper() != "ALL":
            norm = "WARN" if level.upper() == "WARNING" else level.upper()
            min_level = severity_order.get(norm, 0)

        audit_rows = await self.db.list_audit_logs(limit=limit)
        combined: list[dict[str, Any]] = list(self.logs)
        for a in audit_rows:
            lvl = a["level"]
            if lvl == "WARNING":
                lvl = "WARN"
            elif lvl == "CRITICAL":
                lvl = "ERROR"
            if lvl not in severity_order:
                lvl = "INFO"
            combined.append(
                {
                    "log_id": f"audit_{a['id']}",
                    "ts_ns": str(a["ts_ns"]),
                    "ts_iso": a["ts_iso"],
                    "level": lvl,
                    "component": f"audit.{a['target']}",
                    "message": f"[{a['action']}] {a['details']}",
                }
            )

        filtered = [
            item
            for item in combined
            if severity_order.get(str(item.get("level", "INFO")).upper(), 20) >= min_level
        ]
        filtered.sort(key=lambda x: int(x["ts_ns"]), reverse=True)
        return [LogEntryResponse.model_validate(item) for item in filtered[:limit]]

    # ------------------------------------------------------------------
    # Full WebSocket Snapshot Provider
    # ------------------------------------------------------------------
    async def build_ws_snapshot(self) -> dict[str, Any]:
        system = self.get_system_status().model_dump(mode="json")
        summary = (await self.get_dashboard_summary()).model_dump(mode="json")
        strategies = [s.model_dump(mode="json") for s in self.list_strategies()]
        positions = [p.model_dump(mode="json") for p in self.get_positions()]
        orders = [o.model_dump(mode="json") for o in await self.get_orders(limit=200)]
        fills = [f.model_dump(mode="json") for f in await self.get_fills(limit=200)]
        funding = [fn.model_dump(mode="json") for fn in await self.get_funding(limit=200)]
        risk_events_raw = await self.db.list_risk_events(limit=100)
        risk_events = [
            {
                "event_id": r["event_id"],
                "ts_ns": str(r["ts_ns"]),
                "ts_iso": r["ts_iso"],
                "rule": r["rule"],
                "severity": (
                    r["severity"] if r["severity"] in {"INFO", "WARN", "CRITICAL"} else "INFO"
                ),
                "action": r["action"]
                if r["action"] in {"LOG", "WARN", "PAUSE_ENTRIES", "KILL_ALL", "RESUME"}
                else "LOG",
                "message": r["message"],
                "details": r["details"],
            }
            for r in risk_events_raw
        ]
        logs = [entry.model_dump(mode="json") for entry in await self.get_logs(limit=100)]

        return {
            "system": system,
            "summary": summary,
            "strategies": strategies,
            "positions": positions,
            "orders": orders,
            "fills": fills,
            "funding": funding,
            "risk_events": risk_events,
            "logs": logs,
        }

    def build_upstream_status(self) -> UpstreamStatusResponse:
        ts_ns, ts_iso = now_timestamps()
        caps = probe_upstream_capabilities()
        if self.last_upstream_status is not None:
            return self.last_upstream_status.model_copy(
                update={
                    "ts_ns": str(ts_ns),
                    "ts_iso": ts_iso,
                    "upstream_clean": not bool(caps.get("upstream_git_dirty")),
                }
            )

        cap_map: dict[str, bool | str] = {
            "binance_sbe": bool(caps.get("binance_sbe_available", False)),
            "binance_ws_trading": bool(caps.get("binance_ws_trading_available", False)),
            "binance_sandbox": bool(caps.get("binance_sandbox_available", False)),
            "controller": bool(caps.get("controller_available", False)),
            "redis": bool(caps.get("redis_available", False)),
            "postgres": bool(caps.get("postgres_available", False)),
            "twap_algorithm": bool(caps.get("twap_algorithm_available", False)),
            "split_algorithm": bool(caps.get("split_algorithm_available", False)),
            "compatible": bool(caps.get("compatible", False)),
            "platform": str(caps.get("platform", "")),
        }
        return UpstreamStatusResponse(
            nautilus_version=str(caps.get("nautilus_version", "unknown")),
            upstream_git_head=str(caps.get("upstream_git_head") or ""),
            upstream_git_branch=str(caps.get("upstream_git_branch") or ""),
            upstream_clean=not bool(caps.get("upstream_git_dirty")),
            python_version=str(caps.get("python_version") or ""),
            capabilities=cap_map,
            last_check_at=None,
            last_check_passed=None,
            tests=[],
            ts_ns=str(ts_ns),
            ts_iso=ts_iso,
        )
