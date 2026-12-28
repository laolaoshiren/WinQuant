"""Upstream NautilusTrader v2 compatibility & foundation contract tests.

This suite serves as the automated upgrade gate for ``scripts/sync_upstream.*``:
whenever upstream ``nautilus_trader`` is upgraded, running this contract test
pinpoints any renamed, removed, or signature-changed upstream API so it can be
adapted cleanly inside ``nt_studio.compat.nautilus``.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet

from nt_studio.compat import (
    NAUTILUS_VERSION,
    probe_upstream_capabilities,
)
from nt_studio.compat import nautilus as nt
from nt_studio.config import (
    AlertConfig,
    SecretsVault,
    StudioSettings,
    mask_secret,
)


def test_required_compat_exports_all_present_and_non_none() -> None:
    """Every required symbol in the anti-corruption façade must resolve cleanly."""
    assert isinstance(NAUTILUS_VERSION, str)
    assert NAUTILUS_VERSION.startswith("2.")

    for symbol_name in nt.REQUIRED_EXPORTS:
        assert symbol_name in nt.__all__, f"{symbol_name} missing from nt.__all__"
        obj = getattr(nt, symbol_name, None)
        assert obj is not None, f"Required compat symbol {symbol_name} resolved to None"

    for optional_name in nt.OPTIONAL_EXPORTS:
        assert optional_name in nt.__all__, f"{optional_name} missing from nt.__all__"
        assert hasattr(nt, optional_name), f"Optional compat symbol {optional_name} missing attr"


def test_probe_upstream_capabilities() -> None:
    """Capability probe reports structured v2 features and version differences."""
    caps = probe_upstream_capabilities()
    assert caps["compatible"] is True
    assert caps["nautilus_version"] == NAUTILUS_VERSION
    assert caps["missing_required_exports"] == []
    assert caps["binance_sbe_available"] is True
    assert caps["binance_ws_trading_available"] is True
    assert caps["binance_sandbox_available"] is True
    assert caps["controller_available"] is True
    assert caps["redis_available"] is True
    assert caps["postgres_available"] is True
    assert caps["required_exports_count"] == len(nt.REQUIRED_EXPORTS)

    if nt.TwapAlgorithm is None:
        assert caps["twap_algorithm_available"] is False
        assert "TwapAlgorithm" in caps["missing_optional_exports"]
    else:
        assert caps["twap_algorithm_available"] is True

    if nt.SplitAlgorithm is None:
        assert caps["split_algorithm_available"] is False
        assert "SplitAlgorithm" in caps["missing_optional_exports"]
    else:
        assert caps["split_algorithm_available"] is True


def test_binance_v2_configs_and_factories() -> None:
    """Instantiate Binance Spot & USD-M Futures v2 configs and factories."""
    spot_provider = nt.BinanceInstrumentProviderConfig(
        load_all=False,
        load_ids=["BTCUSDT.BINANCE"],
    )
    assert spot_provider.load_all is False
    assert spot_provider.load_ids == ["BTCUSDT.BINANCE"]

    spot_data_cfg = nt.BinanceDataClientConfig(
        product_type=nt.BinanceProductType.SPOT,
        environment=nt.BinanceEnvironment.TESTNET,
        spot_market_data_mode=nt.BinanceSpotMarketDataMode.Json,
        instrument_provider=spot_provider,
    )
    assert spot_data_cfg.product_type == nt.BinanceProductType.SPOT
    assert spot_data_cfg.spot_market_data_mode == nt.BinanceSpotMarketDataMode.Json

    spot_sbe_cfg = nt.BinanceDataClientConfig(
        product_type=nt.BinanceProductType.SPOT,
        environment=nt.BinanceEnvironment.LIVE,
        spot_market_data_mode=nt.BinanceSpotMarketDataMode.Sbe,
        instrument_provider=spot_provider,
    )
    assert spot_sbe_cfg.spot_market_data_mode == nt.BinanceSpotMarketDataMode.Sbe

    perp_provider = nt.BinanceInstrumentProviderConfig(
        load_all=False,
        load_ids=["BTCUSDT-PERP.BINANCE"],
    )
    perp_exec_cfg = nt.BinanceExecutionClientConfig(
        account_id=nt.AccountId("BINANCE_FUTURES-001"),
        product_type=nt.BinanceProductType.USD_M,
        environment=nt.BinanceEnvironment.DEMO,
        use_ws_trading=True,
        use_trade_lite=True,
        futures_leverages={"BTCUSDT": 3},
        futures_margin_types={"BTCUSDT": nt.BinanceMarginType.CROSS},
        instrument_provider=perp_provider,
    )
    assert perp_exec_cfg.product_type == nt.BinanceProductType.USD_M
    assert perp_exec_cfg.use_ws_trading is True
    assert perp_exec_cfg.use_trade_lite is True
    assert perp_exec_cfg.futures_leverages == {"BTCUSDT": 3}

    data_factory = nt.BinanceDataClientFactory()
    exec_factory = nt.BinanceExecutionClientFactory()
    assert data_factory.name()
    assert exec_factory.name()


def test_live_and_infra_configs_instantiation() -> None:
    """Instantiate LiveNode/Engine/Queue/Routing/Sandbox/Redis/Postgres configs."""
    queue_cfg = nt.QueueMonitorConfig(
        queue_depth_trigger=1000,
        queue_depth_clear=200,
        mean_dispatch_ns_trigger=5_000_000,
        mean_dispatch_ns_clear=1_000_000,
    )
    assert queue_cfg.queue_depth_trigger == 1000

    routing_cfg = nt.RoutingConfig(default=False, venues=["BINANCE"])
    assert routing_cfg.venues == ["BINANCE"]

    data_engine_cfg = nt.LiveDataEngineConfig(debug=False)
    exec_engine_cfg = nt.LiveExecutionEngineConfig(
        reconciliation=True,
        open_check_interval_secs=10.0,
        position_check_interval_secs=30.0,
        submission_recovery_policy=nt.SubmissionRecoveryPolicy.RETAIN_UNRESOLVED,
    )
    risk_engine_cfg = nt.LiveRiskEngineConfig(bypass=False)
    logger_cfg = nt.LoggerConfig(stdout_level=nt.LogLevel.INFO, bypass_logging=True)
    cache_cfg = nt.CacheConfig(timestamps_as_iso8601=True)
    msgbus_cfg = nt.MessageBusConfig(
        encoding=nt.SerializationEncoding.MSG_PACK,
        autotrim_mins=30,
        types_filter=["QuoteTick", "TradeTick"],
    )
    portfolio_cfg = nt.PortfolioConfig()

    live_cfg = nt.LiveNodeConfig(
        trader_id=nt.TraderId("STUDIO-001"),
        environment=nt.Environment.SANDBOX,
        logging=logger_cfg,
        cache=cache_cfg,
        msgbus=msgbus_cfg,
        data_engine=data_engine_cfg,
        exec_engine=exec_engine_cfg,
        risk_engine=risk_engine_cfg,
        portfolio=portfolio_cfg,
        queue_monitor=queue_cfg,
        shutdown_on_error=True,
    )
    assert live_cfg.trader_id == nt.TraderId("STUDIO-001")
    assert live_cfg.shutdown_on_error is True

    sandbox_cfg = nt.SandboxExecutionClientConfig(
        account_id=nt.AccountId("BINANCE-SANDBOX-001"),
        venue=nt.BINANCE_VENUE,
        starting_balances=[nt.Money(10_000.0, nt.Currency.from_str("USDT"))],
        oms_type=nt.OmsType.NETTING,
        account_type=nt.AccountType.MARGIN,
    )
    assert sandbox_cfg.venue == nt.BINANCE_VENUE
    assert nt.SandboxExecutionClientFactory() is not None

    redis_cache = nt.RedisCacheConfig(host="127.0.0.1", port=6379)
    redis_bus = nt.RedisMessageBusConfig(host="127.0.0.1", port=6379)
    pg_cache = nt.PostgresCacheConfig(host="127.0.0.1", port=5432, database="nautilus")
    assert redis_cache.port == 6379
    assert redis_bus.port == 6379
    assert pg_cache.database == "nautilus"


def test_backtest_models_indicators_and_catalog(tmp_path: Path) -> None:
    """Instantiate BacktestEngine, instruments, bars, funding, indicators, and catalog."""
    usdt = nt.Currency.from_str("USDT")
    btc = nt.Currency("BTC", 8, 0, "BTC", nt.CurrencyType.CRYPTO)
    assert usdt.code == "USDT"
    assert btc.code == "BTC"

    spot_id = nt.InstrumentId.from_str("BTCUSDT.BINANCE")
    perp_id = nt.InstrumentId.from_str("BTCUSDT-PERP.BINANCE")

    spot_inst = nt.CurrencyPair(
        instrument_id=spot_id,
        raw_symbol=nt.Symbol("BTCUSDT"),
        base_currency=btc,
        quote_currency=usdt,
        price_precision=2,
        size_precision=5,
        price_increment=nt.Price.from_str("0.01"),
        size_increment=nt.Quantity.from_str("0.00001"),
        ts_event=0,
        ts_init=0,
    )
    perp_inst = nt.CryptoPerpetual(
        instrument_id=perp_id,
        raw_symbol=nt.Symbol("BTCUSDT"),
        base_currency=btc,
        quote_currency=usdt,
        settlement_currency=usdt,
        is_inverse=False,
        price_precision=2,
        size_precision=3,
        price_increment=nt.Price.from_str("0.01"),
        size_increment=nt.Quantity.from_str("0.001"),
        ts_event=0,
        ts_init=0,
    )
    assert spot_inst.id == spot_id
    assert perp_inst.id == perp_id

    bar_spec = nt.BarSpecification(15, nt.BarAggregation.MINUTE, nt.PriceType.LAST)
    bar_type = nt.BarType(perp_id, bar_spec, nt.AggregationSource.EXTERNAL)
    bar = nt.Bar(
        bar_type=bar_type,
        open=nt.Price.from_str("65000.00"),
        high=nt.Price.from_str("65500.00"),
        low=nt.Price.from_str("64800.00"),
        close=nt.Price.from_str("65200.00"),
        volume=nt.Quantity.from_str("12.500"),
        ts_event=1_700_000_000_000_000_000,
        ts_init=1_700_000_000_000_000_000,
    )
    assert bar.close == nt.Price.from_str("65200.00")

    funding = nt.FundingRateUpdate(
        instrument_id=perp_id,
        rate=Decimal("0.0001"),
        ts_event=1_700_000_000_000_000_000,
        ts_init=1_700_000_000_000_000_000,
    )
    assert funding.rate == Decimal("0.0001")

    fee_model = nt.MakerTakerFeeModel(
        maker_rate=Decimal("0.0002"),
        taker_rate=Decimal("0.0005"),
    )
    fill_model = nt.DefaultFillModel(prob_fill_on_limit=1.0, prob_slippage=0.0, random_seed=42)
    latency_model = nt.StaticLatencyModel(base_latency_nanos=5_000_000)
    margin_model = nt.LeveragedMarginModel()

    venue_cfg = nt.BacktestVenueConfig(
        name="BINANCE",
        oms_type=nt.OmsType.NETTING,
        account_type=nt.AccountType.MARGIN,
        starting_balances=["100000 USDT"],
        book_type=nt.BookType.L1_MBP,
        fee_model=fee_model,
        fill_model=fill_model,
        latency_model=latency_model,
        margin_model=margin_model,
    )
    assert venue_cfg.name == "BINANCE"

    engine = nt.BacktestEngine(
        nt.BacktestEngineConfig(
            trader_id=nt.TraderId("BACKTEST-001"),
            bypass_logging=True,
        ),
    )
    try:
        engine.add_venue(
            venue=nt.BINANCE_VENUE,
            oms_type=nt.OmsType.NETTING,
            account_type=nt.AccountType.MARGIN,
            starting_balances=[nt.Money(100_000.0, usdt)],
            fee_model=fee_model,
            fill_model=fill_model,
            latency_model=latency_model,
            margin_model=margin_model,
        )
        engine.add_instrument(perp_inst)
        engine.add_data([bar])
        assert nt.BINANCE_VENUE in engine.list_venues()
    finally:
        engine.dispose()

    ema = nt.ExponentialMovingAverage(20)
    atr = nt.AverageTrueRange(14)
    er = nt.EfficiencyRatio(10)
    ema.handle_bar(bar)
    atr.handle_bar(bar)
    er.handle_bar(bar)
    assert ema.count == 1
    assert atr.count == 1
    assert er.has_inputs is True

    catalog_dir = tmp_path / "catalog"
    catalog_dir.mkdir(parents=True, exist_ok=True)
    catalog = nt.ParquetDataCatalog(str(catalog_dir))
    catalog.write_bars([bar])
    intervals = catalog.get_intervals(nt.NautilusDataType.Bar, str(bar_type))
    assert len(intervals) == 1
    loaded_bars = catalog.query_bars(identifiers=[str(bar_type)])
    assert len(loaded_bars) == 1
    assert loaded_bars[0].close == bar.close


def test_strategy_and_controller_config_subclassing() -> None:
    """Verify v2 PyO3 StrategyConfig and DataActorConfig subclassing with **_kwargs."""

    class DemoStrategyConfig(nt.StrategyConfig):
        def __init__(
            self,
            instrument_id: str,
            fast_period: int = 10,
            **_kwargs: Any,
        ) -> None:
            super().__init__()
            self.instrument_id = instrument_id
            self.fast_period = fast_period

    cfg = DemoStrategyConfig(
        instrument_id="BTCUSDT-PERP.BINANCE",
        fast_period=12,
        strategy_id=nt.StrategyId("DEMO-001"),
    )
    assert cfg.instrument_id == "BTCUSDT-PERP.BINANCE"
    assert cfg.fast_period == 12
    assert cfg.strategy_id == nt.StrategyId("DEMO-001")

    class DemoControllerConfig(nt.DataActorConfig):
        def __init__(self, poll_ms: int = 50, **_kwargs: Any) -> None:
            super().__init__()
            self.poll_ms = poll_ms

    ctrl_cfg = DemoControllerConfig(poll_ms=100, actor_id=nt.ActorId("STUDIO-CTRL"))
    assert ctrl_cfg.poll_ms == 100
    assert ctrl_cfg.actor_id == nt.ActorId("STUDIO-CTRL")

    imp_strat = nt.ImportableStrategyConfig(
        strategy_path="nt_studio.strategies.adaptive_regime_breakout:AdaptiveRegimeBreakoutStrategy",
        config_path="nt_studio.strategies.adaptive_regime_breakout:AdaptiveRegimeBreakoutConfig",
        config={"instrument_id": "BTCUSDT-PERP.BINANCE"},
    )
    imp_ctrl = nt.ImportableControllerConfig(
        controller_path="nt_studio.runtime.controller:StudioController",
        config_path="nt_studio.runtime.controller:StudioControllerConfig",
        config={"poll_ms": 50},
    )
    assert imp_strat.strategy_path.endswith("AdaptiveRegimeBreakoutStrategy")
    assert imp_ctrl.controller_path.endswith("StudioController")


def test_studio_settings_and_secrets_vault(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify StudioSettings defaults/env parsing and SecretsVault Fernet roundtrip."""
    data_dir = tmp_path / "data"
    settings = StudioSettings(
        mode="local",
        binance_env="testnet",  # type: ignore[arg-type]
        data_dir=data_dir,
        default_symbols="btcusdt, ethusdt",  # type: ignore[arg-type]
    )
    settings.ensure_directories()
    assert settings.binance_env == "TESTNET"
    assert settings.default_symbols == ["BTCUSDT", "ETHUSDT"]
    assert settings.catalog_dir == data_dir.resolve() / "catalog"
    assert settings.sqlite_path == data_dir.resolve() / "studio.db"
    assert settings.database_url.startswith("sqlite+aiosqlite:///")

    vault = SecretsVault(settings=settings)
    assert vault.load_binance_credentials() is None
    assert vault.get_masked_credentials()["configured"] is False
    assert vault.load_alert_config().telegram_enabled is False

    masked = vault.save_binance_credentials(
        api_key="my_super_secret_binance_api_key_1234",
        api_secret="my_super_secret_binance_api_secret_9876",
        environment="TESTNET",
        use_sbe=False,
        proxy_url="http://127.0.0.1:7890",
    )
    assert masked["configured"] is True
    assert masked["api_key_masked"] == "my_s****1234"
    assert masked["api_secret_masked"] == "********"
    assert "super_secret" not in masked["api_key_masked"]
    assert "super_secret" not in masked["api_secret_masked"]

    # Ciphertext on disk must never contain plaintext secrets
    raw_bytes = settings.vault_path.read_bytes()
    assert b"my_super_secret_binance_api_key_1234" not in raw_bytes
    assert b"my_super_secret_binance_api_secret_9876" not in raw_bytes
    assert settings.vault_key_path.exists()

    loaded = vault.load_binance_credentials()
    assert loaded is not None
    assert loaded.api_key == "my_super_secret_binance_api_key_1234"
    assert loaded.api_secret == "my_super_secret_binance_api_secret_9876"
    assert loaded.environment == "TESTNET"
    assert loaded.proxy_url == "http://127.0.0.1:7890"

    alert_saved = vault.save_alert_config(
        AlertConfig(
            telegram_enabled=True,
            telegram_bot_token="123456:ABCDEF_TOKEN_XYZ",
            telegram_chat_id="-1001234567890",
            feishu_enabled=True,
            feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test",
            feishu_secret="feishu_hmac_secret_key",
            cooldown_secs=90,
        ),
    )
    assert alert_saved.updated_at is not None
    alert_loaded = vault.load_alert_config()
    assert alert_loaded.telegram_bot_token == "123456:ABCDEF_TOKEN_XYZ"
    assert alert_loaded.feishu_secret == "feishu_hmac_secret_key"
    assert alert_loaded.cooldown_secs == 90

    # Verify STUDIO_VAULT_KEY env override works independently without key file
    env_key = Fernet.generate_key().decode("utf-8")
    monkeypatch.setenv("STUDIO_VAULT_KEY", env_key)
    env_vault = SecretsVault(
        vault_path=tmp_path / "env_vault" / "secrets.enc",
        key_path=tmp_path / "env_vault" / ".vault.key",
    )
    env_vault.save_binance_credentials("env_key_1234567890", "env_secret_1234567890", "DEMO")
    assert not (tmp_path / "env_vault" / ".vault.key").exists()
    env_loaded = env_vault.load_binance_credentials("DEMO")
    assert env_loaded is not None
    assert env_loaded.api_key == "env_key_1234567890"

    assert mask_secret("short") == "*****"
    assert mask_secret("") == ""
