"""Unit and real BacktestEngine tests for StudioStrategyBase and both Binance strategies."""

from __future__ import annotations

import math
from decimal import Decimal

import pytest

from nt_studio.backtest.worker import (
    _create_reference_instruments,
    _generate_synthetic_market_data,
)
from nt_studio.compat.nautilus import (
    AccountType,
    BacktestEngine,
    BacktestEngineConfig,
    Bar,
    Currency,
    DefaultFillModel,
    FundingRateUpdate,
    LeveragedMarginModel,
    MakerTakerFeeModel,
    Money,
    OmsType,
    OrderSide,
    OrderType,
    PortfolioConfig,
    Price,
    Quantity,
    QuoteTick,
    StrategyId,
    TraderId,
    Venue,
)
from nt_studio.strategies import (
    STRATEGY_REGISTRY,
    TOPIC_RISK_HALT,
    TOPIC_STRATEGY_PAUSE,
    AdaptiveRegimeBreakoutConfig,
    AdaptiveRegimeBreakoutStrategy,
    FundingBasisCarryConfig,
    FundingBasisCarryStrategy,
    build_strategy_instance,
    get_strategy_spec,
    list_strategy_specs,
    resolve_bar_type,
    validate_strategy_params,
)

NANOS_PER_HOUR = 3600 * 1_000_000_000


def _make_engine(
    *,
    spot_inst: object | None,
    perp_inst: object,
    capital: str = "100000.00 USDT",
) -> BacktestEngine:
    usdt = Currency.from_str("USDT")
    venue = Venue("BINANCE")
    engine = BacktestEngine(
        config=BacktestEngineConfig(
            trader_id=TraderId("UNIT-TEST-001"),
            bypass_logging=True,
            run_analysis=True,
            portfolio=PortfolioConfig(bar_updates=True, equity_curve=True),
        )
    )
    leverages = {perp_inst.id: Decimal("3")}  # type: ignore[attr-defined]
    if spot_inst is not None:
        leverages[spot_inst.id] = Decimal("1")  # type: ignore[attr-defined]

    engine.add_venue(
        venue=venue,
        oms_type=OmsType.NETTING,
        account_type=AccountType.MARGIN,
        starting_balances=[Money.from_str(capital)],
        base_currency=usdt,
        default_leverage=Decimal("3"),
        leverages=leverages,
        fee_model=MakerTakerFeeModel(
            maker_rate=Decimal("0.0002"),
            taker_rate=Decimal("0.0005"),
        ),
        fill_model=DefaultFillModel(prob_fill_on_limit=1.0, prob_slippage=0.0, random_seed=42),
        margin_model=LeveragedMarginModel(),
        bar_execution=True,
        reject_stop_orders=False,
    )
    if spot_inst is not None:
        engine.add_instrument(spot_inst)
    engine.add_instrument(perp_inst)
    return engine


def test_registry_bilingual_schemas_and_validation() -> None:
    specs = list_strategy_specs()
    assert len(specs) == 2
    assert set(STRATEGY_REGISTRY) == {"funding_basis_carry", "adaptive_regime_breakout"}

    for spec in specs:
        assert spec.name_zh and spec.name_en
        assert spec.description_zh and spec.description_en
        assert spec.json_schema["type"] == "object"
        assert len(spec.params_schema) >= 10
        for field in spec.params_schema:
            assert field.label_zh and field.label_en
            assert field.description_zh and field.description_en
            assert field.name in spec.json_schema["properties"]

    # Default validation succeeds cleanly
    fbc_defaults = validate_strategy_params("funding_basis_carry", {})
    assert fbc_defaults["max_delta_drift_pct"] == 1.5
    arb_defaults = validate_strategy_params("adaptive_regime_breakout", {})
    assert arb_defaults["breakeven_r_mult"] == 1.5

    # Bounds and invariant checks reject bad parameters
    with pytest.raises(ValueError, match="below minimum"):
        validate_strategy_params("adaptive_regime_breakout", {"risk_per_trade_pct": 0.01})
    with pytest.raises(ValueError, match="strictly less"):
        validate_strategy_params(
            "adaptive_regime_breakout",
            {"fast_ema_period": 50, "slow_ema_period": 50},
        )
    with pytest.raises(ValueError, match="Unknown parameter"):
        validate_strategy_params("funding_basis_carry", {"nonexistent": 1})
    with pytest.raises(KeyError):
        get_strategy_spec("unknown_strategy")


def test_base_decimal_make_safe_qty_and_price() -> None:
    spot_inst, perp_inst, _ = _create_reference_instruments("BTCUSDT")
    strategy, _ = build_strategy_instance("adaptive_regime_breakout", symbol="BTCUSDT")

    # Quantizes down cleanly to perp size_increment (0.001)
    qty = strategy.make_safe_qty(perp_inst, Decimal("0.1234567"), price=Decimal("65000"))
    assert qty is not None
    assert str(qty) == "0.123"

    # Below min_quantity -> returns None
    too_small = strategy.make_safe_qty(perp_inst, Decimal("0.0004"), price=Decimal("65000"))
    assert too_small is None

    # Below min_notional ($5.00) -> returns None
    below_notional = strategy.make_safe_qty(spot_inst, Decimal("0.00002"), price=Decimal("65000"))
    assert below_notional is None

    # Price snapping respects instrument precision
    px = strategy.make_safe_price(perp_inst, Decimal("65123.47"), round_down=True)
    assert Decimal(str(px)) <= Decimal("65123.47")


def test_risk_halt_and_pause_topics_and_persistence() -> None:
    _, perp_inst, _ = _create_reference_instruments("BTCUSDT")
    bar_type = resolve_bar_type(perp_inst.id, "1h")
    cfg = AdaptiveRegimeBreakoutConfig(
        strategy_id=StrategyId("ARB-TOPIC-001"),
        instrument_id=perp_inst.id,
        bar_type=bar_type,
    )

    observed_during_run: dict[str, object] = {}

    class _TopicProbeStrategy(AdaptiveRegimeBreakoutStrategy):
        def on_bar(self, bar: Bar) -> None:
            super().on_bar(bar)
            # Simulate StudioController publishing risk-halt & pause while strategy is RUNNING
            self.publish_message(
                TOPIC_RISK_HALT, {"paused": True, "reason": "max_drawdown_breach"}
            )
            observed_during_run["halted"] = self.risk_halted
            observed_during_run["reason"] = self.halt_reason
            observed_during_run["can_enter_after_halt"] = self.can_open_new_entries()

            # Pause targeting a DIFFERENT strategy must not affect this strategy
            self.publish_message(
                TOPIC_STRATEGY_PAUSE, {"strategy_id": "OTHER-001", "paused": True}
            )
            observed_during_run["paused_other"] = self.entries_paused

            # Pause targeting THIS strategy must pause entries
            self.publish_message(
                TOPIC_STRATEGY_PAUSE, {"strategy_id": "ARB-TOPIC-001", "paused": True}
            )
            observed_during_run["paused_self"] = self.entries_paused

    strat = _TopicProbeStrategy(cfg)
    engine = _make_engine(spot_inst=None, perp_inst=perp_inst)
    engine.add_strategy(strat)

    t0 = 1_700_000_000_000_000_000
    engine.add_data(
        [
            Bar(
                bar_type=bar_type,
                open=Price.from_str("65000.0"),
                high=Price.from_str("65100.0"),
                low=Price.from_str("64900.0"),
                close=Price.from_str("65050.0"),
                volume=Quantity.from_str("100.000"),
                ts_event=t0,
                ts_init=t0,
            )
        ]
    )
    engine.run()

    assert observed_during_run == {
        "halted": True,
        "reason": "max_drawdown_breach",
        "can_enter_after_halt": False,
        "paused_other": False,
        "paused_self": True,
    }

    # Save & restore persistence roundtrip (dict[str, bytes])
    saved = strat.save()
    assert isinstance(saved, dict)
    assert isinstance(saved["studio_state"], bytes)

    restored = AdaptiveRegimeBreakoutStrategy(cfg)
    restored.on_load(saved)
    assert restored.risk_halted is True
    assert restored.entries_paused is True
    assert restored.halt_reason == "max_drawdown_breach"
    engine.dispose()


def test_funding_basis_carry_end_to_end_bar_backtest() -> None:
    spot_inst, perp_inst, ref_px = _create_reference_instruments("BTCUSDT")
    spot_bt = resolve_bar_type(spot_inst.id, "1h")
    perp_bt = resolve_bar_type(perp_inst.id, "1h")

    spot_bars, perp_bars, funding_rates = _generate_synthetic_market_data(
        strategy_id="funding_basis_carry",
        spot_instrument=spot_inst,
        perp_instrument=perp_inst,
        spot_bar_type=spot_bt,
        perp_bar_type=perp_bt,
        ref_price=ref_px,
        interval="1h",
        num_bars=360,
        seed=42,
    )

    cfg = FundingBasisCarryConfig(
        strategy_id=StrategyId("FBC-BT-001"),
        spot_instrument_id=spot_inst.id,
        perp_instrument_id=perp_inst.id,
        spot_bar_type=spot_bt,
        perp_bar_type=perp_bt,
        subscribe_quotes=False,
        target_notional_usdt=Decimal("20000"),
        slice_notional_usdt=Decimal("5000"),
        min_annual_funding_pct=Decimal("10.0"),
        exit_annual_funding_pct=Decimal("3.0"),
        exit_confirm_periods=2,
        min_entry_basis_bps=Decimal("6.0"),
        take_profit_basis_bps=Decimal("-4.0"),
        max_delta_drift_pct=Decimal("1.5"),
    )
    strat = FundingBasisCarryStrategy(cfg)
    engine = _make_engine(spot_inst=spot_inst, perp_inst=perp_inst, capital="100000.00 USDT")
    engine.add_strategy(strat)
    engine.add_data(spot_bars, sort=False)
    engine.add_data(perp_bars, sort=False)
    engine.add_data(funding_rates, sort=False)
    engine.sort_data()

    engine.run()

    orders = engine.cache.orders()
    spot_fills = [o for o in orders if o.instrument_id == spot_inst.id and o.filled_qty > 0]
    perp_fills = [o for o in orders if o.instrument_id == perp_inst.id and o.filled_qty > 0]
    assert len(spot_fills) >= 2, "Expected Spot entry and unwind fills"
    assert len(perp_fills) >= 2, "Expected Perp hedge and unwind fills"

    signals = strat.get_telemetry_snapshot()
    assert signals["cumulative_funding_usdt"] > 0.0
    assert signals["delta_drift_pct"] <= 1.5
    assert signals["last_exit_reason"] in ("funding_decay", "basis_take_profit")

    # Verify save/load persistence roundtrip on FundingBasisCarryStrategy
    saved = strat.save()
    restored = FundingBasisCarryStrategy(cfg)
    restored.on_load(saved)
    assert restored._cumulative_funding_usdt == strat._cumulative_funding_usdt
    assert restored._last_exit_reason == strat._last_exit_reason

    engine.dispose()


def test_funding_basis_carry_quote_mode_post_only_and_hedge() -> None:
    spot_inst, perp_inst, _ = _create_reference_instruments("BTCUSDT")
    cfg = FundingBasisCarryConfig(
        strategy_id=StrategyId("FBC-QUOTE-001"),
        spot_instrument_id=spot_inst.id,
        perp_instrument_id=perp_inst.id,
        subscribe_quotes=True,
        target_notional_usdt=Decimal("10000"),
        slice_notional_usdt=Decimal("5000"),
        min_annual_funding_pct=Decimal("12.0"),
        min_entry_basis_bps=Decimal("10.0"),
        estimated_roundtrip_cost_bps=Decimal("12.0"),
        use_post_only_primary=True,
    )
    strat = FundingBasisCarryStrategy(cfg)
    engine = _make_engine(spot_inst=spot_inst, perp_inst=perp_inst)
    engine.add_strategy(strat)

    t0 = 1_700_000_000_000_000_000
    data: list[object] = [
        FundingRateUpdate(
            instrument_id=perp_inst.id,
            rate=Decimal("0.0003"),  # 32.85% annualized
            ts_event=t0,
            ts_init=t0,
            interval=480,
            next_funding_ns=t0 + 8 * NANOS_PER_HOUR,
        ),
        QuoteTick(
            instrument_id=spot_inst.id,
            bid_price=Price.from_str("65000.00"),
            ask_price=Price.from_str("65005.00"),
            bid_size=Quantity.from_str("10.00000"),
            ask_size=Quantity.from_str("10.00000"),
            ts_event=t0 + 1_000_000_000,
            ts_init=t0 + 1_000_000_000,
        ),
        QuoteTick(
            instrument_id=perp_inst.id,
            bid_price=Price.from_str("65130.0"),  # ~19.2 bps positive basis
            ask_price=Price.from_str("65135.0"),
            bid_size=Quantity.from_str("10.000"),
            ask_size=Quantity.from_str("10.000"),
            ts_event=t0 + 2_000_000_000,
            ts_init=t0 + 2_000_000_000,
        ),
        # Dip spot ask below resting post-only bid 65000.00 so maker limit fills
        QuoteTick(
            instrument_id=spot_inst.id,
            bid_price=Price.from_str("64990.00"),
            ask_price=Price.from_str("64995.00"),
            bid_size=Quantity.from_str("10.00000"),
            ask_size=Quantity.from_str("10.00000"),
            ts_event=t0 + 3_000_000_000,
            ts_init=t0 + 3_000_000_000,
        ),
        QuoteTick(
            instrument_id=perp_inst.id,
            bid_price=Price.from_str("65120.0"),
            ask_price=Price.from_str("65125.0"),
            bid_size=Quantity.from_str("10.000"),
            ask_size=Quantity.from_str("10.000"),
            ts_event=t0 + 4_000_000_000,
            ts_init=t0 + 4_000_000_000,
        ),
    ]
    engine.add_data(data)
    engine.run()

    spot_pos = engine.portfolio.net_position(spot_inst.id)
    perp_pos = engine.portfolio.net_position(perp_inst.id)
    assert spot_pos > Decimal("0"), "Post-Only Spot primary leg should fill"
    assert perp_pos < Decimal("0"), "Opposite Perp leg should hedge immediately"
    assert abs(spot_pos + perp_pos) <= Decimal("0.001"), "Legs must be delta-hedged"
    engine.dispose()


def test_adaptive_regime_breakout_stays_flat_in_choppy_market() -> None:
    _, perp_inst, _ = _create_reference_instruments("BTCUSDT")
    perp_bt = resolve_bar_type(perp_inst.id, "1h")

    t0 = 1_700_000_000_000_000_000
    bars: list[Bar] = []
    # High-frequency alternating chop -> very low Kaufman EfficiencyRatio
    for i in range(180):
        ts = t0 + i * NANOS_PER_HOUR
        mid = 65000.0 + (220.0 if i % 2 == 0 else -220.0)
        bars.append(
            Bar(
                bar_type=perp_bt,
                open=Price.from_str(f"{mid - 30.0:.1f}"),
                high=Price.from_str(f"{mid + 80.0:.1f}"),
                low=Price.from_str(f"{mid - 80.0:.1f}"),
                close=Price.from_str(f"{mid:.1f}"),
                volume=Quantity.from_str("100.000"),
                ts_event=ts,
                ts_init=ts,
            )
        )

    cfg = AdaptiveRegimeBreakoutConfig(
        strategy_id=StrategyId("ARB-CHOP-001"),
        instrument_id=perp_inst.id,
        bar_type=perp_bt,
        min_efficiency_ratio=Decimal("0.30"),
    )
    strat = AdaptiveRegimeBreakoutStrategy(cfg)
    engine = _make_engine(spot_inst=None, perp_inst=perp_inst)
    engine.add_strategy(strat)
    engine.add_data(bars)
    engine.run()

    assert len(engine.cache.orders()) == 0, "Strategy must remain flat in choppy sideways regime"
    assert strat.get_telemetry_snapshot().get("regime") == "CHOPPY"
    engine.dispose()


def test_adaptive_regime_breakout_bidirectional_long_and_short_with_stops() -> None:
    spot_inst, perp_inst, ref_px = _create_reference_instruments("BTCUSDT")
    spot_bt = resolve_bar_type(spot_inst.id, "1h")
    perp_bt = resolve_bar_type(perp_inst.id, "1h")

    _, perp_bars, funding_rates = _generate_synthetic_market_data(
        strategy_id="adaptive_regime_breakout",
        spot_instrument=spot_inst,
        perp_instrument=perp_inst,
        spot_bar_type=spot_bt,
        perp_bar_type=perp_bt,
        ref_price=ref_px,
        interval="1h",
        num_bars=720,
        seed=42,
    )

    cfg = AdaptiveRegimeBreakoutConfig(
        strategy_id=StrategyId("ARB-MULTI-001"),
        instrument_id=perp_inst.id,
        bar_type=perp_bt,
        min_efficiency_ratio=Decimal("0.25"),
        risk_per_trade_pct=Decimal("1.0"),
        stop_atr_mult=Decimal("2.2"),
        breakeven_r_mult=Decimal("1.5"),
        partial_tp_ratio=Decimal("0.40"),
        trail_atr_mult=Decimal("2.8"),
        allow_short=True,
    )
    strat = AdaptiveRegimeBreakoutStrategy(cfg)
    engine = _make_engine(spot_inst=None, perp_inst=perp_inst, capital="100000.00 USDT")
    engine.add_strategy(strat)
    engine.add_data(perp_bars, sort=False)
    engine.add_data(funding_rates, sort=False)
    engine.sort_data()
    engine.run()

    orders = engine.cache.orders()
    positions = [*engine.cache.position_snapshots(), *engine.cache.positions()]
    assert len(positions) >= 2, "Expected both bull Long and bear Short positions across regimes"

    entry_sides = {p.entry for p in positions}
    assert OrderSide.BUY in entry_sides, "Expected bullish Long breakout position"
    assert OrderSide.SELL in entry_sides, "Expected bearish Short crisis-alpha breakout position"

    stop_orders = [o for o in orders if o.order_type == OrderType.STOP_MARKET]
    assert len(stop_orders) >= 2, "Expected protective STOP_MARKET reduce_only orders"
    assert all(o.is_reduce_only for o in stop_orders)

    # Confirm partial TP orders fired on sustained trend legs
    partial_tp_orders = [
        o for o in orders if o.tags and any("ARB_PARTIAL_TP" in str(t) for t in o.tags)
    ]
    assert len(partial_tp_orders) >= 1, "Expected 1.5R partial take-profit execution"

    res = engine.get_result()
    assert res.total_orders > 0
    assert math.isfinite(float(strat.get_telemetry_snapshot().get("atr") or 0.0))
    engine.dispose()


def test_funding_basis_carry_delta_drift_auto_rebalance() -> None:
    spot_inst, perp_inst, _ = _create_reference_instruments("BTCUSDT")
    spot_bt = resolve_bar_type(spot_inst.id, "1h")
    perp_bt = resolve_bar_type(perp_inst.id, "1h")

    class _DriftTriggerFBC(FundingBasisCarryStrategy):
        def __init__(self, config: FundingBasisCarryConfig) -> None:
            super().__init__(config)
            self._injected_drift = False

        def on_bar(self, bar: Bar) -> None:
            # Inject an unhedged spot buy on bar 1 to simulate legging/partial-fill drift
            if not self._injected_drift and bar.bar_type == self.config.spot_bar_type:
                self._injected_drift = True
                inst = self.cache.instrument(self.config.spot_instrument_id)
                order = self.order_factory.market(
                    self.config.spot_instrument_id,
                    OrderSide.BUY,
                    inst.make_qty(0.100),
                )
                self.submit_order(order)
                return
            super().on_bar(bar)

    cfg = FundingBasisCarryConfig(
        strategy_id=StrategyId("FBC-DRIFT-001"),
        spot_instrument_id=spot_inst.id,
        perp_instrument_id=perp_inst.id,
        spot_bar_type=spot_bt,
        perp_bar_type=perp_bt,
        subscribe_quotes=False,
        max_delta_drift_pct=Decimal("1.5"),
    )
    strat = _DriftTriggerFBC(cfg)
    engine = _make_engine(spot_inst=spot_inst, perp_inst=perp_inst)
    engine.add_strategy(strat)

    t0 = 1_700_000_000_000_000_000
    bars = []
    for i in range(4):
        ts = t0 + i * NANOS_PER_HOUR
        bars.append(
            Bar(
                spot_bt,
                Price.from_str("65000.00"),
                Price.from_str("65050.00"),
                Price.from_str("64950.00"),
                Price.from_str("65000.00"),
                Quantity.from_str("10.00000"),
                ts,
                ts,
            )
        )
        bars.append(
            Bar(
                perp_bt,
                Price.from_str("65010.0"),
                Price.from_str("65060.0"),
                Price.from_str("64960.0"),
                Price.from_str("65010.0"),
                Quantity.from_str("10.000"),
                ts,
                ts,
            )
        )
    engine.add_data(bars)
    engine.run()

    signals = strat.get_telemetry_snapshot()
    assert signals["rebalance_count"] >= 1, "Expected automatic delta-drift rebalance"
    assert signals["delta_drift_pct"] <= 1.5
    assert engine.portfolio.net_position(spot_inst.id) == Decimal("0.1")
    assert engine.portfolio.net_position(perp_inst.id) == Decimal("-0.1")
    engine.dispose()


def test_adaptive_regime_breakout_crowding_filter_and_halt_preserves_stops() -> None:
    spot_inst, perp_inst, ref_px = _create_reference_instruments("BTCUSDT")
    spot_bt = resolve_bar_type(spot_inst.id, "1h")
    perp_bt = resolve_bar_type(perp_inst.id, "1h")

    _, perp_bars, _ = _generate_synthetic_market_data(
        strategy_id="adaptive_regime_breakout",
        spot_instrument=spot_inst,
        perp_instrument=perp_inst,
        spot_bar_type=spot_bt,
        perp_bar_type=perp_bt,
        ref_price=ref_px,
        interval="1h",
        num_bars=320,
        seed=42,
    )
    # 1. Inject extreme overheated positive funding (109.5% annualized > 60% cap) -> blocks longs!
    extreme_funding = [
        FundingRateUpdate(
            instrument_id=perp_inst.id,
            rate=Decimal("0.0010"),  # 109.5% annualized
            ts_event=perp_bars[0].ts_event,
            ts_init=perp_bars[0].ts_event,
            interval=480,
            next_funding_ns=perp_bars[0].ts_event + 8 * NANOS_PER_HOUR,
        )
    ]
    cfg_crowded = AdaptiveRegimeBreakoutConfig(
        strategy_id=StrategyId("ARB-CROWD-001"),
        instrument_id=perp_inst.id,
        bar_type=perp_bt,
        max_long_funding_annual_pct=Decimal("60.0"),
        allow_short=False,
    )
    strat_crowded = AdaptiveRegimeBreakoutStrategy(cfg_crowded)
    eng1 = _make_engine(spot_inst=None, perp_inst=perp_inst)
    eng1.add_strategy(strat_crowded)
    eng1.add_data(perp_bars, sort=False)
    eng1.add_data(extreme_funding, sort=False)
    eng1.sort_data()
    eng1.run()
    assert len(eng1.cache.orders()) == 0, "Overheated funding must block crowded long breakouts"
    eng1.dispose()

    # 2. Verify studio.risk.halt halts new entries WITHOUT stripping protective STOP_MARKET orders
    stop_survived_halt = {"checked": False, "stop_open": False}

    class _HaltWhileOpenARB(AdaptiveRegimeBreakoutStrategy):
        def on_bar(self, bar: Bar) -> None:
            super().on_bar(bar)
            if (
                not stop_survived_halt["checked"]
                and self.get_net_position_decimal(self.config.instrument_id) != Decimal("0")
                and self._active_stop_order_id is not None
            ):
                self.publish_message(TOPIC_RISK_HALT, {"paused": True, "reason": "test_halt"})
                stop_order = self.cache.order(self._active_stop_order_id)
                stop_survived_halt["checked"] = True
                stop_survived_halt["stop_open"] = bool(
                    stop_order is not None and not getattr(stop_order, "is_closed", True)
                )

    cfg_halt = AdaptiveRegimeBreakoutConfig(
        strategy_id=StrategyId("ARB-HALT-001"),
        instrument_id=perp_inst.id,
        bar_type=perp_bt,
        min_efficiency_ratio=Decimal("0.25"),
    )
    strat_halt = _HaltWhileOpenARB(cfg_halt)
    eng2 = _make_engine(spot_inst=None, perp_inst=perp_inst)
    eng2.add_strategy(strat_halt)
    eng2.add_data(perp_bars)
    eng2.run()

    assert stop_survived_halt["checked"] is True
    assert stop_survived_halt["stop_open"] is True, (
        "Risk halt must preserve existing protective stop"
    )
    eng2.dispose()
