"""StudioEngineRunner: NautilusTrader v2 LiveNode lifecycle orchestrator (Local & Production).

Strict compliance with `docs/concepts/live.md#hosted-event-loops`:
- Single LiveNode per process; captures `cache`, `portfolio`, and `handle = node.handle()` BEFORE
  starting `run_async()` or `run()`.
- Guarantees `node.dispose()`, reference release, and `gc.collect()` before any restart.
- Local Mode (`run_async`): supports Binance `SANDBOX` (real Binance live market data +
  `SandboxExecutionClient` local paper matching), `TESTNET`, `DEMO`, and `LIVE` with ZERO
  cache database backing (required for hosted event loops).
- Production Mode (`LiveNode.run()`, CLI `python -m nt_studio.runtime.engine_runner`): attaches
  `RedisCacheConfig` / `PostgresCacheConfig` + `RedisMessageBusConfig` (MsgPack, `types_filter`,
  `autotrim_mins=30`) + battle-tested `LiveExecutionEngineConfig` (`reconciliation=True`,
  `open_check_interval_secs=10`, `position_check_interval_secs=30`,
  `SubmissionRecoveryPolicy.RETAIN_UNRESOLVED`, 15-min purge intervals) + `QueueMonitorConfig` +
  `shutdown_on_error=True`.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import gc
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from nt_studio.compat.nautilus import (
    BINANCE_VENUE,
    AccountId,
    AccountType,
    BinanceDataClientConfig,
    BinanceDataClientFactory,
    BinanceEnvironment,
    BinanceExecutionClientConfig,
    BinanceExecutionClientFactory,
    BinanceInstrumentProviderConfig,
    BinanceMarginType,
    BinanceProductType,
    BinanceSpotMarketDataMode,
    BookType,
    CacheConfig,
    Currency,
    DefaultFillModel,
    Environment,
    ImportableControllerConfig,
    ImportableStrategyConfig,
    LeveragedMarginModel,
    LiveDataEngineConfig,
    LiveExecutionEngineConfig,
    LiveNode,
    LiveNodeBuilder,
    LiveNodeConfig,
    LiveNodeHandle,
    LiveRiskEngineConfig,
    LoggerConfig,
    LogLevel,
    MakerTakerFeeModel,
    MessageBusConfig,
    Money,
    OmsType,
    PortfolioConfig,
    PostgresCacheConfig,
    QueueMonitorConfig,
    RedisCacheConfig,
    RedisMessageBusConfig,
    RoutingConfig,
    SandboxExecutionClientConfig,
    SandboxExecutionClientFactory,
    SerializationEncoding,
    StaticLatencyModel,
    SubmissionRecoveryPolicy,
    TraderId,
)
from nt_studio.config.settings import BinanceEnvName, StudioSettings, get_settings
from nt_studio.config.vault import BinanceCredentials, SecretsVault
from nt_studio.runtime.alerter import AlertManager
from nt_studio.runtime.controller import (
    ControllerRuntimeContext,
    make_external_stream_processor,
    register_runtime_context,
    unregister_runtime_context,
)
from nt_studio.runtime.models import (
    CommandResult,
    ControlCommand,
    EngineState,
    RiskGuardConfig,
)
from nt_studio.runtime.risk_guard import PortfolioRiskGuard
from nt_studio.runtime.telemetry import TelemetryBridge

logger = logging.getLogger(__name__)

_BINANCE_ENV_MAP: dict[str, BinanceEnvironment] = {
    "LIVE": BinanceEnvironment.LIVE,
    "TESTNET": BinanceEnvironment.TESTNET,
    "DEMO": BinanceEnvironment.DEMO,
}


@dataclass(slots=True)
class EngineLaunchOptions:
    """Launch parameters for building a LiveNode."""

    environment: BinanceEnvName = "SANDBOX"
    symbols: list[str] = field(default_factory=lambda: ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
    trader_id: str = "STUDIO-001"
    node_name: str = "NT-STUDIO"
    enable_spot: bool = True
    enable_futures: bool = True
    starting_balance_usdt: Decimal = Decimal("10000")
    default_leverage: int = 3
    use_sbe: bool = False
    control_stream: str = "studio-control-commands"
    strategies: list[ImportableStrategyConfig | Any] = field(default_factory=list)
    heartbeat_path: Path | None = None
    startup_timeout_secs: float = 45.0


def _parse_postgres_dsn(dsn: str) -> PostgresCacheConfig:
    """Convert a SQLAlchemy or libpq Postgres DSN into Nautilus PostgresCacheConfig."""
    normalized = dsn.replace("postgresql+asyncpg://", "postgresql://").replace(
        "postgresql+psycopg://", "postgresql://"
    )
    parsed = urlparse(normalized)
    return PostgresCacheConfig(
        host=parsed.hostname or "127.0.0.1",
        port=parsed.port or 5432,
        username=parsed.username,
        password=parsed.password,
        database=(parsed.path.lstrip("/") if parsed.path else None) or "nautilus",
    )


def _build_redis_url(settings: StudioSettings) -> str:
    if settings.redis_password:
        return f"redis://:{settings.redis_password}@{settings.redis_host}:{settings.redis_port}/0"
    return f"redis://{settings.redis_host}:{settings.redis_port}/0"


def _normalize_symbols(symbols: list[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in symbols:
        sym = raw.strip().upper().replace("/", "").replace("-PERP", "")
        if sym and sym not in seen:
            seen.add(sym)
            cleaned.append(sym)
    return cleaned or ["BTCUSDT"]


def build_queue_monitor_config() -> QueueMonitorConfig:
    """Standard runner queue pressure thresholds (clear strictly < trigger)."""
    return QueueMonitorConfig(
        queue_depth_trigger=1_000,
        queue_depth_clear=500,
        mean_dispatch_ns_trigger=250_000,
        mean_dispatch_ns_clear=150_000,
    )


def build_production_exec_engine_config(
    *,
    reconciliation: bool = True,
) -> LiveExecutionEngineConfig:
    """Battle-tested 24/7 LiveExecutionEngineConfig for production operation."""
    return LiveExecutionEngineConfig(
        load_cache=True,
        reconciliation=reconciliation,
        reconciliation_startup_delay_secs=10.0,
        reconciliation_lookback_mins=60,
        open_check_interval_secs=10.0 if reconciliation else None,
        open_check_open_only=True,
        open_check_lookback_mins=60,
        position_check_interval_secs=30.0 if reconciliation else None,
        position_check_lookback_mins=60,
        submission_recovery_policy=SubmissionRecoveryPolicy.RETAIN_UNRESOLVED,
        snapshot_orders=True,
        snapshot_positions=True,
        snapshot_positions_interval_secs=30.0,
        purge_closed_orders_interval_mins=15,
        purge_closed_orders_buffer_mins=60,
        purge_closed_positions_interval_mins=15,
        purge_closed_positions_buffer_mins=60,
        purge_account_events_interval_mins=15,
        purge_account_events_lookback_mins=60,
        purge_from_database=False,
    )


def build_local_exec_engine_config(*, is_sandbox: bool) -> LiveExecutionEngineConfig:
    """Local hosted-loop execution engine configuration."""
    return LiveExecutionEngineConfig(
        load_cache=False,
        reconciliation=not is_sandbox,
        reconciliation_startup_delay_secs=10.0,
        open_check_interval_secs=None if is_sandbox else 10.0,
        position_check_interval_secs=None if is_sandbox else 30.0,
        submission_recovery_policy=SubmissionRecoveryPolicy.RETAIN_UNRESOLVED,
        purge_closed_orders_interval_mins=15,
        purge_closed_orders_buffer_mins=60,
        purge_closed_positions_interval_mins=15,
        purge_closed_positions_buffer_mins=60,
        purge_account_events_interval_mins=15,
        purge_account_events_lookback_mins=60,
    )


def build_production_msgbus_config(control_stream: str) -> MessageBusConfig:
    """Production Redis MessageBusConfig with MsgPack, tick filter, and 30m autotrim."""
    return MessageBusConfig(
        encoding=SerializationEncoding.MSG_PACK,
        timestamps_as_iso8601=True,
        use_instance_id=False,
        types_filter=["QuoteTick", "TradeTick"],
        stream_per_topic=False,
        autotrim_mins=30,
        external_streams=[control_stream],
        heartbeat_interval_secs=1,
    )


class StudioEngineRunner:
    """Manages a single NautilusTrader v2 LiveNode in Local (hosted) or Production mode."""

    def __init__(
        self,
        *,
        settings: StudioSettings | None = None,
        vault: SecretsVault | None = None,
        bridge: TelemetryBridge | None = None,
        telemetry_bridge: TelemetryBridge | None = None,
        risk_guard: PortfolioRiskGuard | None = None,
        alert_manager: AlertManager | None = None,
    ) -> None:
        self.settings: StudioSettings = settings or get_settings()
        self.vault: SecretsVault = vault or SecretsVault(settings=self.settings)
        self.bridge: TelemetryBridge = telemetry_bridge or bridge or TelemetryBridge()
        self.risk_guard: PortfolioRiskGuard = risk_guard or PortfolioRiskGuard()
        self.alert_manager: AlertManager = alert_manager or AlertManager(
            self.vault.load_alert_config()
        )

        self._state: EngineState = "STOPPED"
        self._environment: BinanceEnvName = self.settings.binance_env
        self._symbols: list[str] = list(self.settings.default_symbols)
        self._started_monotonic: float | None = None

        # Active hosted-run ownership (always cleared + gc.collect() before restart)
        self._node: LiveNode | None = None
        self._handle: LiveNodeHandle | None = None
        self._cache: Any | None = None
        self._portfolio: Any | None = None
        self._run_task: asyncio.Task[None] | None = None
        self._alert_task: asyncio.Task[None] | None = None
        self._ctx: ControllerRuntimeContext | None = None
        self._lifecycle_lock: asyncio.Lock = asyncio.Lock()

        self.bridge.update_system(
            {
                "mode": self.settings.mode,
                "environment": self._environment,
                "engine_state": self._state,
                "risk_halted": (
                    self.risk_guard.entries_paused or self.risk_guard.kill_switch_triggered
                ),
                "kill_switch_reason": self.risk_guard.halt_reason,
            }
        )

    @property
    def state(self) -> EngineState:
        if self._handle is not None:
            try:
                if self._handle.is_running:
                    return "RUNNING"
                if self._handle.is_stopping:
                    return "STOPPING"
            except Exception:
                pass
        return self._state

    @property
    def is_running(self) -> bool:
        if self._handle is not None:
            try:
                return bool(self._handle.is_running)
            except Exception:
                pass
        return self._state == "RUNNING"

    @property
    def environment(self) -> BinanceEnvName:
        return self._environment

    @property
    def symbols(self) -> list[str]:
        return list(self._symbols)

    @property
    def uptime_secs(self) -> float:
        if self._started_monotonic is None or not self.is_running:
            return 0.0
        return round(max(0.0, time.monotonic() - self._started_monotonic), 2)

    # ------------------------------------------------------------------
    # Node Construction (Local & Production)
    # ------------------------------------------------------------------

    def build_node(
        self,
        options: EngineLaunchOptions,
        *,
        production: bool = False,
        credentials: BinanceCredentials | None = None,
    ) -> tuple[LiveNode, ControllerRuntimeContext]:
        """Construct a configured LiveNode + StudioController runtime context."""
        symbols = _normalize_symbols(options.symbols)
        is_sandbox = options.environment == "SANDBOX"
        nautilus_env = Environment.SANDBOX if is_sandbox else Environment.LIVE
        trader_id = TraderId(options.trader_id)
        context_id = f"ctx-{uuid.uuid4().hex[:12]}"

        heartbeat_path = options.heartbeat_path
        if heartbeat_path is None:
            env_hb = os.environ.get("STUDIO_HEARTBEAT_FILE")
            heartbeat_path = (
                Path(env_hb) if env_hb else (self.settings.data_dir / "engine.heartbeat")
            )

        redis_url = _build_redis_url(self.settings) if production else None

        ctx = ControllerRuntimeContext(
            context_id=context_id,
            bridge=self.bridge,
            risk_guard=self.risk_guard,
            mode="production" if production else "local",
            environment=options.environment,
            trader_id=options.trader_id,
            monitored_venues=["BINANCE"],
            heartbeat_path=heartbeat_path,
            redis_url=redis_url,
        )
        register_runtime_context(ctx)

        controller_cfg = ImportableControllerConfig(
            controller_path="nt_studio.runtime.controller:StudioController",
            config_path="nt_studio.runtime.controller:StudioControllerConfig",
            config={
                "actor_id": "STUDIO-CTRL-001",
                "context_id": context_id,
                "mode": "production" if production else "local",
                "heartbeat_path": str(heartbeat_path),
                "redis_url": redis_url,
                "monitored_venues": ["BINANCE"],
            },
        )

        cache_cfg = (
            CacheConfig(
                encoding=SerializationEncoding.MSG_PACK,
                timestamps_as_iso8601=True,
                buffer_interval_ms=100,
                flush_on_start=False,
            )
            if production
            else CacheConfig()
        )
        msgbus_cfg = (
            build_production_msgbus_config(options.control_stream)
            if production
            else MessageBusConfig()
        )
        exec_cfg = (
            build_production_exec_engine_config(reconciliation=not is_sandbox)
            if production
            else build_local_exec_engine_config(is_sandbox=is_sandbox)
        )

        node_config = LiveNodeConfig(
            environment=nautilus_env,
            trader_id=trader_id,
            load_state=production,
            save_state=production,
            shutdown_on_error=production,
            logging=LoggerConfig(stdout_level=LogLevel.INFO),
            timeout_connection_secs=60.0,
            timeout_reconciliation_secs=30.0,
            timeout_portfolio_secs=10.0,
            timeout_disconnection_secs=10.0,
            delay_post_stop_secs=10.0,
            cache=cache_cfg,
            msgbus=msgbus_cfg,
            portfolio=PortfolioConfig(use_mark_prices=True, equity_curve=True),
            queue_monitor=build_queue_monitor_config(),
            data_engine=LiveDataEngineConfig(),
            risk_engine=LiveRiskEngineConfig(
                max_order_submit_rate="100/00:00:01",
                max_order_modify_rate="100/00:00:01",
            ),
            exec_engine=exec_cfg,
            controller=controller_cfg,
        )

        try:
            builder = LiveNodeBuilder.from_config(options.node_name, node_config)

            if production:
                # Production cache backing (Postgres preferred if DSN set, else Redis)
                if self.settings.postgres_dsn:
                    builder = builder.with_cache_database_factory(
                        _parse_postgres_dsn(self.settings.postgres_dsn)
                    )
                else:
                    builder = builder.with_cache_database_factory(
                        RedisCacheConfig(
                            host=self.settings.redis_host,
                            port=self.settings.redis_port,
                            password=self.settings.redis_password,
                            connection_timeout=2,
                            response_timeout=2,
                        )
                    )

                # Production external Redis MessageBus egress + ingress
                builder = builder.with_external_msgbus_factory(
                    RedisMessageBusConfig(
                        host=self.settings.redis_host,
                        port=self.settings.redis_port,
                        password=self.settings.redis_password,
                        connection_timeout=2,
                        response_timeout=2,
                    )
                )

            creds = credentials or self.vault.load_binance_credentials(
                environment=None if is_sandbox else options.environment
            )
            builder = self._attach_clients(builder, options, symbols, creds)
            node = builder.build()

            # Register configured strategies before starting the node
            for strategy in options.strategies:
                if isinstance(strategy, ImportableStrategyConfig):
                    node.add_strategy_from_config(strategy)
                    sid = strategy.config.get("strategy_id")
                    if sid:
                        ctx.strategy_ids.add(str(sid))
                else:
                    node.add_strategy(strategy)
                    sid = getattr(strategy, "strategy_id", None)
                    if sid is not None:
                        ctx.strategy_ids.add(str(sid))
                        ctx.strategy_refs[str(sid)] = strategy

            # Production external command stream processor ingress
            if production:
                node.add_stream_processor(make_external_stream_processor(ctx))

            return node, ctx
        except Exception:
            unregister_runtime_context(context_id)
            raise

    def _attach_clients(
        self,
        builder: LiveNodeBuilder,
        options: EngineLaunchOptions,
        symbols: list[str],
        creds: BinanceCredentials | None,
    ) -> LiveNodeBuilder:
        cred_proxy = creds.proxy_url if creds and creds.proxy_url else None
        proxy_url = cred_proxy or self.settings.proxy_url
        api_key = creds.api_key if creds and creds.api_key else None
        api_secret = creds.api_secret if creds and creds.api_secret else None

        spot_ids = [f"{sym}.BINANCE" for sym in symbols]
        perp_ids = [f"{sym}-PERP.BINANCE" for sym in symbols]
        is_sandbox = options.environment == "SANDBOX"

        data_env = (
            BinanceEnvironment.LIVE
            if is_sandbox
            else _BINANCE_ENV_MAP.get(options.environment, BinanceEnvironment.TESTNET)
        )
        spot_md_mode = (
            BinanceSpotMarketDataMode.Sbe
            if (not is_sandbox and options.environment == "LIVE" and options.use_sbe and api_key)
            else BinanceSpotMarketDataMode.Json
        )

        # Data clients (Spot + USD-M Futures)
        if options.enable_spot:
            spot_data_cfg = BinanceDataClientConfig(
                product_type=BinanceProductType.SPOT,
                environment=data_env,
                api_key=api_key if not is_sandbox else None,
                api_secret=api_secret if not is_sandbox else None,
                spot_market_data_mode=spot_md_mode,
                instrument_provider=BinanceInstrumentProviderConfig(
                    load_all=False,
                    load_ids=spot_ids,
                ),
                proxy_url=proxy_url,
            )
            builder = builder.add_data_client(
                "BINANCE_SPOT",
                BinanceDataClientFactory(),
                spot_data_cfg,
                RoutingConfig(default=not options.enable_futures),
            )

        if options.enable_futures:
            futures_data_cfg = BinanceDataClientConfig(
                product_type=BinanceProductType.USD_M,
                environment=data_env,
                api_key=api_key if not is_sandbox else None,
                api_secret=api_secret if not is_sandbox else None,
                instrument_provider=BinanceInstrumentProviderConfig(
                    load_all=False,
                    load_ids=perp_ids,
                ),
                proxy_url=proxy_url,
            )
            builder = builder.add_data_client(
                "BINANCE_FUTURES",
                BinanceDataClientFactory(),
                futures_data_cfg,
                RoutingConfig(default=True, venues=["BINANCE"]),
            )

        # Execution clients
        if is_sandbox:
            # Local paper matching against live Binance market data via SandboxExecutionClient
            usdt = Currency.from_str("USDT")
            sandbox_cfg = SandboxExecutionClientConfig(
                venue=BINANCE_VENUE,
                starting_balances=[Money(options.starting_balance_usdt, usdt)],
                account_id=AccountId("BINANCE-SANDBOX-001"),
                base_currency=usdt,
                oms_type=OmsType.NETTING,
                account_type=AccountType.MARGIN,
                default_leverage=Decimal(str(options.default_leverage)),
                book_type=BookType.L1_MBP,
                fill_model=DefaultFillModel(),
                fee_model=MakerTakerFeeModel(),
                margin_model=LeveragedMarginModel(),
                latency_model=StaticLatencyModel(0),
                bar_execution=True,
                trade_execution=True,
            )
            builder = builder.add_simulated_exec_client(
                "BINANCE",
                SandboxExecutionClientFactory(),
                sandbox_cfg,
            )
            return builder

        exec_env = _BINANCE_ENV_MAP.get(options.environment, BinanceEnvironment.TESTNET)

        if options.enable_spot:
            spot_exec_cfg = BinanceExecutionClientConfig(
                account_id=AccountId("BINANCE-SPOT-001"),
                product_type=BinanceProductType.SPOT,
                environment=exec_env,
                use_ws_trading=True,
                instrument_provider=BinanceInstrumentProviderConfig(
                    load_all=False,
                    load_ids=spot_ids,
                ),
                api_key=api_key,
                api_secret=api_secret,
                proxy_url=proxy_url,
            )
            builder = builder.add_exec_client(
                "BINANCE_SPOT",
                BinanceExecutionClientFactory(),
                spot_exec_cfg,
                RoutingConfig(default=not options.enable_futures),
            )

        if options.enable_futures:
            leverages = {sym: int(options.default_leverage) for sym in symbols}
            margin_types = {sym: BinanceMarginType.CROSS for sym in symbols}
            futures_exec_cfg = BinanceExecutionClientConfig(
                account_id=AccountId("BINANCE-FUTURES-001"),
                product_type=BinanceProductType.USD_M,
                environment=exec_env,
                use_ws_trading=True,
                use_trade_lite=True,
                instrument_provider=BinanceInstrumentProviderConfig(
                    load_all=False,
                    load_ids=perp_ids,
                ),
                api_key=api_key,
                api_secret=api_secret,
                futures_leverages=leverages,
                futures_margin_types=margin_types,
                proxy_url=proxy_url,
            )
            builder = builder.add_exec_client(
                "BINANCE_FUTURES",
                BinanceExecutionClientFactory(),
                futures_exec_cfg,
                RoutingConfig(default=True, venues=["BINANCE"]),
            )

        return builder

    # ------------------------------------------------------------------
    # Local Mode: Hosted Asyncio Event Loop (`run_async`)
    # ------------------------------------------------------------------

    async def start_async(
        self,
        options: EngineLaunchOptions | None = None,
        *,
        environment: BinanceEnvName | None = None,
        symbols: list[str] | None = None,
        strategies: list[ImportableStrategyConfig | Any] | None = None,
        credentials: BinanceCredentials | None = None,
    ) -> None:
        """Start LiveNode on the host asyncio event loop (strictly follows live.md)."""
        async with self._lifecycle_lock:
            if self._run_task is not None and not self._run_task.done():
                raise RuntimeError("LiveNode is already running; call stop_async() first")

            # Guarantee clean process-singleton release before constructing a new LiveNode
            await self._cleanup_node_references()

            resolved_symbols = (
                list(symbols) if symbols is not None else list(self.settings.default_symbols)
            )
            launch = options or EngineLaunchOptions(
                environment=environment or self.settings.binance_env,
                symbols=resolved_symbols,
                strategies=list(strategies) if strategies is not None else [],
            )
            if options is not None:
                if environment is not None:
                    launch.environment = environment
                if symbols is not None:
                    launch.symbols = list(symbols)
                if strategies is not None:
                    launch.strategies = list(strategies)
            self._environment = launch.environment
            self._symbols = _normalize_symbols(launch.symbols)
            self._state = "STARTING"
            self.bridge.update_system(
                {
                    "mode": "local",
                    "environment": self._environment,
                    "engine_state": "STARTING",
                }
            )

            try:
                node, ctx = self.build_node(launch, production=False, credentials=credentials)

                # CRITICAL (docs/concepts/live.md#hosted-event-loops):
                # Capture cache, portfolio, and handle BEFORE starting run_async()
                cache = node.cache
                portfolio = node.portfolio
                handle = node.handle()

                ctx.cache = cache
                ctx.portfolio = portfolio
                ctx.node_handle = handle

                self._node = node
                self._cache = cache
                self._portfolio = portfolio
                self._handle = handle
                self._ctx = ctx

                # Start async alert consumer task
                if self._alert_task is None or self._alert_task.done():
                    self._alert_task = self.alert_manager.start_bridge_consumer(self.bridge)

                run_task = asyncio.create_task(
                    self._drive_hosted_node(node),
                    name=f"nautilus-live-node-{launch.trader_id}",
                )
                self._run_task = run_task

                # Wait until LiveNodeHandle reports Running or startup fails
                await self._wait_until_running(
                    handle,
                    run_task,
                    timeout_secs=launch.startup_timeout_secs,
                )
                self._state = "RUNNING"
                self._started_monotonic = time.monotonic()
                self.bridge.update_system(
                    {
                        "mode": "local",
                        "environment": self._environment,
                        "engine_state": "RUNNING",
                    }
                )
            except Exception as exc:
                self._state = "ERROR"
                self.bridge.update_system({"engine_state": "ERROR"})
                self.bridge.append_log("ERROR", "EngineRunner", f"Engine startup failed: {exc}")
                await self._teardown_hosted_run()
                raise

    async def stop_async(self, *, market_exit_all: bool = False) -> None:
        """Gracefully stop hosted LiveNode, dispose it, release refs, and run gc.collect()."""
        async with self._lifecycle_lock:
            if market_exit_all and self.is_running:
                await self.send_command(
                    ControlCommand(
                        command_type="MARKET_EXIT",
                        payload={"strategy_id": "*", "reason": "Engine shutdown market exit"},
                    ),
                    timeout_secs=5.0,
                )
            await self._teardown_hosted_run()

    async def restart_async(
        self,
        options: EngineLaunchOptions | None = None,
        *,
        market_exit_all: bool = False,
        credentials: BinanceCredentials | None = None,
    ) -> None:
        """Stop, dispose + gc.collect(), and launch a fresh LiveNode."""
        await self.stop_async(market_exit_all=market_exit_all)
        await self.start_async(options=options, credentials=credentials)

    async def _drive_hosted_node(self, node: LiveNode) -> None:
        try:
            await node.run_async()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Hosted LiveNode exited with error: %s", exc)
            self._state = "ERROR"
            self.bridge.update_system({"engine_state": "ERROR"})
            self.bridge.append_log("ERROR", "EngineRunner", f"LiveNode error: {exc}")
            raise
        finally:
            if self._state != "ERROR":
                self._state = "STOPPED"
                self.bridge.update_system({"engine_state": "STOPPED"})

    @staticmethod
    async def _wait_until_running(
        handle: LiveNodeHandle,
        run_task: asyncio.Task[None],
        *,
        timeout_secs: float,
    ) -> None:
        deadline = time.monotonic() + timeout_secs
        while not handle.is_running:
            if run_task.done():
                await run_task
                raise RuntimeError("LiveNode stopped during startup")
            if time.monotonic() >= deadline:
                handle.stop()
                raise TimeoutError(
                    f"LiveNode did not reach RUNNING state within {timeout_secs:.1f}s"
                )
            await asyncio.sleep(0.02)

    async def _teardown_hosted_run(self) -> None:
        self._state = "STOPPING"
        self.bridge.update_system({"engine_state": "STOPPING"})

        run_task = self._run_task
        handle = self._handle
        node = self._node

        try:
            if run_task is not None:
                if handle is not None:
                    with contextlib.suppress(Exception):
                        handle.stop()
                if not run_task.done():
                    try:
                        await run_task
                    except asyncio.CancelledError:
                        pass
                    except Exception as exc:
                        logger.warning("LiveNode run_async raised during shutdown: %s", exc)
        finally:
            if node is not None:
                try:
                    node.dispose()
                except Exception as exc:
                    logger.warning("LiveNode.dispose() raised: %s", exc)
            await self._cleanup_node_references()
            self._state = "STOPPED"
            self._started_monotonic = None
            self.bridge.update_system({"engine_state": "STOPPED"})

    async def _cleanup_node_references(self) -> None:
        """Drop every reference to LiveNode/cache/portfolio and run gc.collect()."""
        if self._alert_task is not None and not self._alert_task.done():
            self._alert_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._alert_task
        self._alert_task = None

        if self._ctx is not None:
            unregister_runtime_context(self._ctx.context_id)
            self._ctx = None

        self._run_task = None
        self._handle = None
        self._cache = None
        self._portfolio = None
        self._node = None
        # Essential per docs/concepts/live.md ("One LiveNode per process"):
        # release any reference cycles holding the Rust process guard before rebuild.
        gc.collect()

    # ------------------------------------------------------------------
    # Production Mode: Dedicated Thread / Process (`LiveNode.run()`)
    # ------------------------------------------------------------------

    def run_production_blocking(
        self,
        options: EngineLaunchOptions | None = None,
        *,
        credentials: BinanceCredentials | None = None,
    ) -> None:
        """Build and run a database-backed production LiveNode via blocking LiveNode.run()."""
        launch = options or EngineLaunchOptions(
            environment=self.settings.binance_env,
            symbols=list(self.settings.default_symbols),
        )
        self._environment = launch.environment
        self._symbols = _normalize_symbols(launch.symbols)
        self._state = "STARTING"

        node: LiveNode | None = None
        ctx: ControllerRuntimeContext | None = None
        try:
            node, ctx = self.build_node(launch, production=True, credentials=credentials)
            ctx.cache = node.cache
            ctx.portfolio = node.portfolio
            ctx.node_handle = node.handle()
            self._ctx = ctx
            self._started_monotonic = time.monotonic()
            self._state = "RUNNING"

            logger.info(
                "Starting production LiveNode (trader_id=%s, env=%s, symbols=%s)",
                launch.trader_id,
                launch.environment,
                self._symbols,
            )
            node.run()
        finally:
            if node is not None:
                try:
                    node.dispose()
                except Exception as exc:
                    logger.error("Production LiveNode.dispose() failed: %s", exc)
            if ctx is not None:
                unregister_runtime_context(ctx.context_id)
            self._ctx = None
            node = None
            ctx = None
            self._state = "STOPPED"
            self._started_monotonic = None
            gc.collect()

    # ------------------------------------------------------------------
    # Unified Control Plane Helpers (works both when Running & Stopped)
    # ------------------------------------------------------------------

    async def send_command(
        self,
        command: ControlCommand,
        *,
        timeout_secs: float = 5.0,
    ) -> CommandResult:
        """Dispatch a command to StudioController when running, or handle offline safely."""
        if self.is_running:
            result = await self.bridge.send_command(command, timeout_secs=timeout_secs)
            if result is not None:
                return result
            return CommandResult(
                command_id=command.command_id,
                command_type=command.command_type,
                success=False,
                message=f"Timed out waiting for StudioController ({timeout_secs:.1f}s)",
            )

        # Offline handling for risk config / kill switch / resume so API stays consistent
        if command.command_type == "UPDATE_RISK_CONFIG":
            cfg = RiskGuardConfig.model_validate(command.payload)
            self.risk_guard.update_config(cfg)
            self.bridge.update_risk(self.risk_guard.snapshot().model_dump(mode="json"))
            return CommandResult(
                command_id=command.command_id,
                command_type=command.command_type,
                success=True,
                message="Risk guard configuration updated (engine stopped)",
                data={"config": cfg.model_dump(mode="json")},
            )

        if command.command_type == "KILL_SWITCH":
            reason = str(command.payload.get("reason", "Operator emergency kill switch"))
            breach = self.risk_guard.trigger_kill_switch(reason)
            event_rec = breach.to_event_record()
            self.bridge.append_risk_event(event_rec)
            self.bridge.update_risk(self.risk_guard.snapshot().model_dump(mode="json"))
            self.bridge.update_system({"risk_halted": True, "kill_switch_reason": reason})
            return CommandResult(
                command_id=command.command_id,
                command_type=command.command_type,
                success=True,
                message="Kill switch armed (engine stopped)",
                data={"event_id": event_rec.event_id, "exited_strategies": []},
            )

        if command.command_type == "RESUME_TRADING":
            reason = str(command.payload.get("reason", "Operator resumed trading"))
            self.risk_guard.resume_trading(reason)
            self.bridge.update_risk(self.risk_guard.snapshot().model_dump(mode="json"))
            self.bridge.update_system({"risk_halted": False, "kill_switch_reason": None})
            return CommandResult(
                command_id=command.command_id,
                command_type=command.command_type,
                success=True,
                message=f"Trading resumed (engine stopped): {reason}",
                data={"risk_halted": False},
            )

        return CommandResult(
            command_id=command.command_id,
            command_type=command.command_type,
            success=False,
            message=(
                f"Engine is not running (state={self.state}); "
                f"cannot execute {command.command_type}"
            ),
        )

    async def kill_switch(
        self,
        reason: str,
        *,
        market_exit_all: bool = True,
    ) -> CommandResult:
        """Activate global kill switch and optionally market-exit all strategies."""
        return await self.send_command(
            ControlCommand(
                command_type="KILL_SWITCH",
                payload={"reason": reason, "market_exit_all": market_exit_all},
            )
        )

    async def resume_trading(self, reason: str = "Operator resumed trading") -> CommandResult:
        """Clear halt/kill-switch state and allow strategies to resume entries."""
        return await self.send_command(
            ControlCommand(
                command_type="RESUME_TRADING",
                payload={"reason": reason},
            )
        )

    async def update_risk_config(self, config: RiskGuardConfig) -> CommandResult:
        """Hot-update PortfolioRiskGuard configuration."""
        return await self.send_command(
            ControlCommand(
                command_type="UPDATE_RISK_CONFIG",
                payload=config.model_dump(mode="json"),
            )
        )


def _parse_cli_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="nt-engine",
        description="Nautilus Quant Studio 24/7 Production Trading Engine",
    )
    parser.add_argument(
        "--env",
        dest="environment",
        choices=("SANDBOX", "TESTNET", "DEMO", "LIVE"),
        default=None,
        help="Target Binance trading environment (defaults to STUDIO_BINANCE_ENV)",
    )
    parser.add_argument(
        "--symbols",
        default=None,
        help="Comma-separated Binance symbols (e.g. BTCUSDT,ETHUSDT,SOLUSDT)",
    )
    parser.add_argument(
        "--trader-id",
        default=os.environ.get("STUDIO_TRADER_ID", "STUDIO-001"),
        help="Unique Nautilus TraderId (name-tag format)",
    )
    parser.add_argument(
        "--heartbeat-file",
        default=os.environ.get("STUDIO_HEARTBEAT_FILE"),
        help="Path to JSON heartbeat file monitored by nt-watchdog",
    )
    parser.add_argument(
        "--no-spot",
        action="store_true",
        help="Disable Binance Spot client",
    )
    parser.add_argument(
        "--no-futures",
        action="store_true",
        help="Disable Binance USD-M Futures client",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _parse_cli_args(argv)
    settings = get_settings()
    settings.ensure_directories()

    symbols = (
        [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
        if args.symbols
        else list(settings.default_symbols)
    )
    options = EngineLaunchOptions(
        environment=args.environment or settings.binance_env,
        symbols=symbols,
        trader_id=args.trader_id,
        enable_spot=not args.no_spot,
        enable_futures=not args.no_futures,
        heartbeat_path=Path(args.heartbeat_file) if args.heartbeat_file else None,
    )
    runner = StudioEngineRunner(settings=settings)
    runner.run_production_blocking(options=options)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
