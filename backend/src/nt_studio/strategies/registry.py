"""Strategy metadata registry, bilingual JSON-Schema definitions, and factory helpers."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from nt_studio.compat.nautilus import BarType, InstrumentId, StrategyId
from nt_studio.strategies.adaptive_regime_breakout import (
    AdaptiveRegimeBreakoutConfig,
    AdaptiveRegimeBreakoutStrategy,
)
from nt_studio.strategies.funding_basis_carry import (
    FundingBasisCarryConfig,
    FundingBasisCarryStrategy,
)

INTERVAL_TO_BAR_SPEC: dict[str, str] = {
    "1m": "1-MINUTE-LAST-EXTERNAL",
    "5m": "5-MINUTE-LAST-EXTERNAL",
    "15m": "15-MINUTE-LAST-EXTERNAL",
    "30m": "30-MINUTE-LAST-EXTERNAL",
    "1h": "1-HOUR-LAST-EXTERNAL",
    "4h": "4-HOUR-LAST-EXTERNAL",
    "1d": "1-DAY-LAST-EXTERNAL",
}


class ParamFieldSpec(BaseModel):
    """Typed parameter specification with Chinese & English UI metadata."""

    name: str
    label_zh: str
    label_en: str
    description_zh: str
    description_en: str
    type: Literal["number", "integer", "boolean", "string", "enum"]
    default: Any
    min: float | int | None = None
    max: float | int | None = None
    step: float | int | None = None
    enum_values: list[str] | None = None
    unit: str = ""
    group: str = "general"


class StrategySpec(BaseModel):
    """Complete strategy catalog entry consumed by REST API, Backtest, and Web UI."""

    id: str
    class_name: str
    strategy_path: str
    config_path: str
    name_zh: str
    name_en: str
    subtitle_zh: str
    subtitle_en: str
    description_zh: str
    description_en: str
    category: str
    market_type: Literal["DUAL_SPOT_FUTURES", "USD_M_PERP"]
    markets: list[str] = Field(default_factory=list)
    default_symbols: list[str] = Field(default_factory=lambda: ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
    default_interval: str = "1h"
    params_schema: list[ParamFieldSpec] = Field(default_factory=list)
    json_schema: dict[str, Any] = Field(default_factory=dict)
    default_params: dict[str, Any] = Field(default_factory=dict)


def _build_json_schema(title: str, fields: list[ParamFieldSpec]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    required: list[str] = []
    for spec in fields:
        json_type = "string" if spec.type == "enum" else spec.type
        prop: dict[str, Any] = {
            "type": json_type,
            "title": spec.label_en,
            "description": spec.description_en,
            "default": spec.default,
            "x-label-zh": spec.label_zh,
            "x-label-en": spec.label_en,
            "x-description-zh": spec.description_zh,
            "x-description-en": spec.description_en,
            "x-unit": spec.unit,
            "x-group": spec.group,
        }
        if spec.min is not None:
            prop["minimum"] = spec.min
        if spec.max is not None:
            prop["maximum"] = spec.max
        if spec.step is not None:
            prop["multipleOf"] = spec.step
            prop["x-step"] = spec.step
        if spec.enum_values:
            prop["enum"] = list(spec.enum_values)
        properties[spec.name] = prop
        required.append(spec.name)

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": title,
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required,
    }


_FBC_FIELDS: list[ParamFieldSpec] = [
    ParamFieldSpec(
        name="target_notional_usdt",
        label_zh="单腿目标名义本金",
        label_en="Target Leg Notional",
        description_zh="现货多头与永续空头各自的目标持仓名义金额 (USDT)",
        description_en="Target notional exposure per leg (Spot long & Perp short) in USDT",
        type="number",
        default=10000.0,
        min=100.0,
        max=5000000.0,
        step=100.0,
        unit="USDT",
        group="sizing",
    ),
    ParamFieldSpec(
        name="slice_notional_usdt",
        label_zh="分批建仓单笔金额",
        label_en="Tranche Slice Notional",
        description_zh="降低冲击成本与瘸腿风险的单笔切片名义金额 (USDT)",
        description_en="Per-tranche notional slice size to minimize slippage and legging risk",
        type="number",
        default=2500.0,
        min=50.0,
        max=500000.0,
        step=50.0,
        unit="USDT",
        group="sizing",
    ),
    ParamFieldSpec(
        name="min_annual_funding_pct",
        label_zh="最低开仓年化资金费率",
        label_en="Min Annualized Funding",
        description_zh="EMA 平滑年化资金费率不低于该阈值才允许建立套利头寸",
        description_en="Minimum EMA-smoothed annualized funding rate (%) required to enter",
        type="number",
        default=12.0,
        min=0.0,
        max=300.0,
        step=0.5,
        unit="%",
        group="entry",
    ),
    ParamFieldSpec(
        name="exit_annual_funding_pct",
        label_zh="资金费率衰减离场阈值",
        label_en="Exit Annualized Funding",
        description_zh="平滑年化资金费率连续低于该值时触发双腿平仓",
        description_en="Smoothed annualized funding threshold (%) below which unwind triggers",
        type="number",
        default=3.0,
        min=-100.0,
        max=100.0,
        step=0.5,
        unit="%",
        group="exit",
    ),
    ParamFieldSpec(
        name="exit_confirm_periods",
        label_zh="离场连续确认周期数",
        label_en="Exit Confirm Periods",
        description_zh="连续多少次资金费率检查低于离场阈值后才确认平仓，避免噪音抖动",
        description_en="Consecutive low-funding checks required before unwinding both legs",
        type="integer",
        default=3,
        min=1,
        max=24,
        step=1,
        unit="次",
        group="exit",
    ),
    ParamFieldSpec(
        name="funding_ema_alpha",
        label_zh="资金费率 EMA 平滑系数",
        label_en="Funding EMA Alpha",
        description_zh="8小时资金费率指数移动平均权重系数 (0.05 ~ 1.0)",
        description_en="Exponential smoothing weight alpha for 8h funding rate observations",
        type="number",
        default=0.40,
        min=0.05,
        max=1.0,
        step=0.05,
        unit="",
        group="entry",
    ),
    ParamFieldSpec(
        name="min_entry_basis_bps",
        label_zh="最低入场正基差",
        label_en="Min Entry Basis",
        description_zh="(永续买一 - 现货卖一)/现货卖一 的最低入场基差要求 (bps)",
        description_en="Minimum perp-over-spot entry basis (bps) before opening carry",
        type="number",
        default=8.0,
        min=-50.0,
        max=200.0,
        step=1.0,
        unit="bps",
        group="entry",
    ),
    ParamFieldSpec(
        name="take_profit_basis_bps",
        label_zh="基差收敛止盈目标",
        label_en="Basis Take-Profit Target",
        description_zh="基差回落/倒挂至该 bps 以下时主动止盈锁利",
        description_en="Exit basis threshold (bps) for basis-compression take-profit",
        type="number",
        default=-5.0,
        min=-200.0,
        max=50.0,
        step=1.0,
        unit="bps",
        group="exit",
    ),
    ParamFieldSpec(
        name="estimated_roundtrip_cost_bps",
        label_zh="预估双边交易成本缓冲",
        label_en="Estimated Roundtrip Cost",
        description_zh="包含开平双腿手续费与滑点的成本安全垫 (bps)",
        description_en="Estimated roundtrip maker/taker fees plus slippage hurdle (bps)",
        type="number",
        default=14.0,
        min=0.0,
        max=100.0,
        step=1.0,
        unit="bps",
        group="entry",
    ),
    ParamFieldSpec(
        name="max_delta_drift_pct",
        label_zh="最大 Delta 偏离容忍度",
        label_en="Max Delta Drift",
        description_zh="现货与永续头寸数量偏离超过该百分比时自动在永续端对冲再平衡",
        description_en="Maximum tolerated unhedged leg drift (%) before auto-rebalancing",
        type="number",
        default=1.5,
        min=0.1,
        max=15.0,
        step=0.1,
        unit="%",
        group="risk",
    ),
    ParamFieldSpec(
        name="min_margin_ratio_pct",
        label_zh="永续最低保证金安全垫",
        label_en="Min Margin Cushion",
        description_zh="永续账户可用保证金占比低于该红线时强制安全平仓防强平",
        description_en="Minimum futures free-margin cushion (%) below which both legs unwind",
        type="number",
        default=20.0,
        min=5.0,
        max=80.0,
        step=1.0,
        unit="%",
        group="risk",
    ),
    ParamFieldSpec(
        name="use_post_only_primary",
        label_zh="主腿优先 Post-Only 挂单",
        label_en="Post-Only Primary Leg",
        description_zh="实盘报价模式下主腿优先采用 Maker 挂单降低手续费，回测自动回退 IOC",
        description_en="Prefer Post-Only maker limit orders on primary leg during live quote feeds",
        type="boolean",
        default=True,
        group="execution",
    ),
]

_ARB_FIELDS: list[ParamFieldSpec] = [
    ParamFieldSpec(
        name="efficiency_period",
        label_zh="方向效率比周期 (ER)",
        label_en="Efficiency Ratio Period",
        description_zh="考夫曼方向效率比 Rust 原生指标计算周期，用于识别震荡与趋势",
        description_en="Lookback bars for Rust-native Kaufman EfficiencyRatio regime filter",
        type="integer",
        default=14,
        min=5,
        max=60,
        step=1,
        unit="bars",
        group="regime",
    ),
    ParamFieldSpec(
        name="min_efficiency_ratio",
        label_zh="最低趋势效率阈值",
        label_en="Min Efficiency Ratio",
        description_zh="ER 低于该值判定为无序震荡市，策略保持空仓回避假突破",
        description_en="Minimum EfficiencyRatio required to classify market as trending",
        type="number",
        default=0.28,
        min=0.05,
        max=0.90,
        step=0.02,
        unit="",
        group="regime",
    ),
    ParamFieldSpec(
        name="fast_ema_period",
        label_zh="快速 EMA 周期",
        label_en="Fast EMA Period",
        description_zh="短期趋势与斜率确认均线周期",
        description_en="Fast ExponentialMovingAverage period for momentum slope alignment",
        type="integer",
        default=20,
        min=5,
        max=100,
        step=1,
        unit="bars",
        group="regime",
    ),
    ParamFieldSpec(
        name="slow_ema_period",
        label_zh="慢速 EMA 周期",
        label_en="Slow EMA Period",
        description_zh="主趋势多空分水岭均线周期",
        description_en="Slow ExponentialMovingAverage period defining primary trend direction",
        type="integer",
        default=60,
        min=15,
        max=300,
        step=5,
        unit="bars",
        group="regime",
    ),
    ParamFieldSpec(
        name="atr_period",
        label_zh="ATR 波动率周期",
        label_en="ATR Period",
        description_zh="真实波幅均值周期，用于波动率目标仓位计算与吊灯追踪止损",
        description_en="AverageTrueRange period for volatility sizing and Chandelier stops",
        type="integer",
        default=14,
        min=5,
        max=50,
        step=1,
        unit="bars",
        group="sizing",
    ),
    ParamFieldSpec(
        name="entry_lookback",
        label_zh="唐奇安突破回看周期",
        label_en="Donchian Breakout Lookback",
        description_zh="自适应突破通道的前期高低点回看 K 线数量",
        description_en="Number of prior bars for Donchian high/low breakout channel",
        type="integer",
        default=20,
        min=5,
        max=120,
        step=1,
        unit="bars",
        group="entry",
    ),
    ParamFieldSpec(
        name="min_volume_mult",
        label_zh="突破量能放大倍数",
        label_en="Min Volume Multiplier",
        description_zh="突破 K 线成交量须高于近期均量的倍数，过滤无量假突破",
        description_en="Minimum bar volume / rolling average volume ratio on breakout bar",
        type="number",
        default=1.10,
        min=0.50,
        max=5.00,
        step=0.05,
        unit="x",
        group="entry",
    ),
    ParamFieldSpec(
        name="max_long_funding_annual_pct",
        label_zh="做多资金费率过热上限",
        label_en="Max Long Funding Annual %",
        description_zh="年化资金费率高于该值时禁止追多，规避多头拥挤踩踏",
        description_en="Skip long entries when annualized funding exceeds this crowding cap (%)",
        type="number",
        default=60.0,
        min=5.0,
        max=300.0,
        step=5.0,
        unit="%",
        group="regime",
    ),
    ParamFieldSpec(
        name="min_short_funding_annual_pct",
        label_zh="做空资金费率过冷下限",
        label_en="Min Short Funding Annual %",
        description_zh="年化资金费率低于该负值时禁止追空，规避空头挤压",
        description_en="Skip short entries when annualized funding falls below this floor (%)",
        type="number",
        default=-40.0,
        min=-300.0,
        max=-5.0,
        step=5.0,
        unit="%",
        group="regime",
    ),
    ParamFieldSpec(
        name="risk_per_trade_pct",
        label_zh="单笔风险预算占比",
        label_en="Risk Per Trade",
        description_zh="按初始止损距离倒推仓位，单笔最大预期亏损占账户净值百分比",
        description_en="Account equity percentage risked to the initial ATR stop-loss",
        type="number",
        default=1.0,
        min=0.1,
        max=5.0,
        step=0.1,
        unit="%",
        group="sizing",
    ),
    ParamFieldSpec(
        name="stop_atr_mult",
        label_zh="初始硬止损 ATR 倍数",
        label_en="Initial Stop ATR Mult",
        description_zh="开仓即挂 reduce_only 硬止损单的距离 (ATR 倍数)",
        description_en="Initial hard STOP_MARKET distance in ATR multiples",
        type="number",
        default=2.2,
        min=0.8,
        max=6.0,
        step=0.1,
        unit="ATR",
        group="risk",
    ),
    ParamFieldSpec(
        name="breakeven_r_mult",
        label_zh="保本与部分止盈触发倍数",
        label_en="Breakeven Trigger (R)",
        description_zh="浮盈达到该 R 倍数时自动将止损推至开仓保本位并执行部分止盈",
        description_en="Profit R-multiple triggering breakeven stop move and partial TP",
        type="number",
        default=1.5,
        min=0.5,
        max=5.0,
        step=0.1,
        unit="R",
        group="exit",
    ),
    ParamFieldSpec(
        name="partial_tp_ratio",
        label_zh="1.5R 部分止盈平仓比例",
        label_en="Partial Take-Profit Ratio",
        description_zh="触发保本位时兑现利润的仓位比例 (0 表示关闭部分止盈)",
        description_en="Fraction of position closed at breakeven R-multiple (0 disables)",
        type="number",
        default=0.40,
        min=0.0,
        max=0.80,
        step=0.05,
        unit="",
        group="exit",
    ),
    ParamFieldSpec(
        name="trail_atr_mult",
        label_zh="吊灯 ATR 追踪止损倍数",
        label_en="Chandelier Trail ATR Mult",
        description_zh="从持仓极值回撤该 ATR 倍数时触发趋势追踪离场",
        description_en="Chandelier trailing stop distance from peak favorable extreme (ATR)",
        type="number",
        default=2.8,
        min=1.0,
        max=8.0,
        step=0.1,
        unit="ATR",
        group="exit",
    ),
    ParamFieldSpec(
        name="max_leverage",
        label_zh="策略最大有效杠杆上限",
        label_en="Max Effective Leverage",
        description_zh="单笔名义敞口不超过账户净值的最大杠杆倍数",
        description_en="Hard leverage cap applied to volatility-targeted position sizing",
        type="number",
        default=3.0,
        min=1.0,
        max=10.0,
        step=0.5,
        unit="x",
        group="risk",
    ),
    ParamFieldSpec(
        name="max_notional_usdt",
        label_zh="单笔最大名义敞口上限",
        label_en="Max Position Notional",
        description_zh="单策略持仓名义金额硬上限 (USDT)",
        description_en="Absolute cap on position notional exposure (USDT)",
        type="number",
        default=25000.0,
        min=100.0,
        max=5000000.0,
        step=500.0,
        unit="USDT",
        group="risk",
    ),
    ParamFieldSpec(
        name="algo_threshold_usdt",
        label_zh="大单拆单算法触发阈值",
        label_en="Exec Algo Threshold",
        description_zh="委托名义金额超过该值时自动启用 SPLIT/TWAP 算法拆单降低滑点",
        description_en="Order notional (USDT) above which SPLIT/TWAP execution algorithm activates",
        type="number",
        default=15000.0,
        min=500.0,
        max=2000000.0,
        step=500.0,
        unit="USDT",
        group="execution",
    ),
    ParamFieldSpec(
        name="exec_algorithm_type",
        label_zh="大单执行算法类型",
        label_en="Execution Algorithm",
        description_zh="超过大单阈值时选用的原生执行算法 (NONE / SPLIT / TWAP)",
        description_en="Execution algorithm used above threshold when registered on engine",
        type="enum",
        default="SPLIT",
        enum_values=["NONE", "SPLIT", "TWAP"],
        group="execution",
    ),
    ParamFieldSpec(
        name="allow_short",
        label_zh="启用做空危机阿尔法",
        label_en="Allow Short (Crisis Alpha)",
        description_zh="允许在下跌趋势中双向做空，捕捉暴跌行情危机收益",
        description_en="Enable short breakouts to capture bear-market crisis alpha",
        type="boolean",
        default=True,
        group="regime",
    ),
]


STRATEGY_REGISTRY: dict[str, StrategySpec] = {
    "funding_basis_carry": StrategySpec(
        id="funding_basis_carry",
        class_name="FundingBasisCarryStrategy",
        strategy_path="nt_studio.strategies.funding_basis_carry:FundingBasisCarryStrategy",
        config_path="nt_studio.strategies.funding_basis_carry:FundingBasisCarryConfig",
        name_zh="现货/永续资金费率与基差套利",
        name_en="Funding & Basis Cash-and-Carry",
        subtitle_zh="市场中性 · 现货多头 + USD-M 永续空头 · 自动 Delta 再平衡",
        subtitle_en="Market-Neutral Spot Long + USD-M Perp Short with Auto Delta Guard",
        description_zh=(
            "机构级现货与 USD-M 永续合约期现套利引擎：在年化资金费率与正基差覆盖双边成本时，"
            "分批切片建立现货多头 + 永续空头对冲头寸；主腿成交瞬间自动对冲对腿防瘸腿风险，"
            "持续监控 Delta 偏离与保证金安全垫，并在资金费率衰减或基差收敛时双腿平滑离场。"
        ),
        description_en=(
            "Institutional Spot + USD-M Perpetual cash-and-carry strategy harvesting positive "
            "funding rates and contango basis with tranche slicing, immediate fill-hedging, "
            "automatic delta-drift rebalancing, and margin safety unwinds."
        ),
        category="ARBITRAGE",
        market_type="DUAL_SPOT_FUTURES",
        markets=["SPOT", "USD_M"],
        default_symbols=["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        default_interval="1h",
        params_schema=_FBC_FIELDS,
        json_schema=_build_json_schema("FundingBasisCarryParams", _FBC_FIELDS),
        default_params={f.name: f.default for f in _FBC_FIELDS},
    ),
    "adaptive_regime_breakout": StrategySpec(
        id="adaptive_regime_breakout",
        class_name="AdaptiveRegimeBreakoutStrategy",
        strategy_path="nt_studio.strategies.adaptive_regime_breakout:AdaptiveRegimeBreakoutStrategy",
        config_path="nt_studio.strategies.adaptive_regime_breakout:AdaptiveRegimeBreakoutConfig",
        name_zh="多周期波动率目标趋势突破",
        name_en="Adaptive Regime Volatility-Targeted Breakout",
        subtitle_zh="双向多空 · Rust 原生三重体制过滤 · 1.5R 保本 + ATR 吊灯止损",
        subtitle_en="Bidirectional Long/Short · Rust Indicators · Vol Sizing + ATR Trail",
        description_zh=(
            "面向 Binance USD-M 永续合约的双向趋势突破与危机阿尔法引擎："
            "全部指标基于 Rust 原生零阻塞计算，结合方向效率比 (ER) 过滤震荡、"
            "快慢 EMA 趋势与斜率共振、量能放大及资金费率拥挤度三重风控过滤；"
            "按单笔风险预算与 ATR 倒推仓位，入场即挂 reduce_only 硬止损，"
            "1.5R 自动推保本并部分止盈，剩余头寸通过吊灯 ATR 追踪止损"
            "完整捕捉主升浪与暴跌行情。"
        ),
        description_en=(
            "Bidirectional USD-M Perpetual breakout strategy using Rust-native EfficiencyRatio, "
            "EMA alignment, volume & funding crowding filters, exact Decimal volatility-targeted "
            "sizing, hard STOP_MARKET stops, 1.5R breakeven/partial TP, and Chandelier ATR trail."
        ),
        category="TREND_BREAKOUT",
        market_type="USD_M_PERP",
        markets=["USD_M"],
        default_symbols=["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        default_interval="1h",
        params_schema=_ARB_FIELDS,
        json_schema=_build_json_schema("AdaptiveRegimeBreakoutParams", _ARB_FIELDS),
        default_params={f.name: f.default for f in _ARB_FIELDS},
    ),
}


def list_strategy_specs() -> list[StrategySpec]:
    """Return all registered studio strategy specifications."""
    return list(STRATEGY_REGISTRY.values())


def get_strategy_spec(strategy_id: str) -> StrategySpec:
    """Look up a strategy specification by canonical ID."""
    spec = STRATEGY_REGISTRY.get(strategy_id)
    if spec is None:
        available = ", ".join(sorted(STRATEGY_REGISTRY))
        raise KeyError(f"Unknown strategy_id '{strategy_id}'. Available: {available}")
    return spec


def validate_strategy_params(
    strategy_id: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and normalize strategy parameters against the registered schema."""
    spec = get_strategy_spec(strategy_id)
    merged: dict[str, Any] = dict(spec.default_params)
    field_map = {f.name: f for f in spec.params_schema}

    if params:
        unknown = sorted(set(params) - set(field_map))
        if unknown:
            raise ValueError(f"Unknown parameter(s) for '{strategy_id}': {', '.join(unknown)}")
        merged.update(params)

    validated: dict[str, Any] = {}
    for name, field in field_map.items():
        val = merged[name]
        if field.type == "boolean":
            if isinstance(val, str):
                val = val.strip().lower() in ("true", "1", "yes", "on")
            else:
                val = bool(val)
        elif field.type == "integer":
            if isinstance(val, bool):
                raise ValueError(f"Parameter '{name}' must be an integer, got boolean")
            val = int(val)
            if field.min is not None and val < field.min:
                raise ValueError(f"Parameter '{name}'={val} is below minimum {field.min}")
            if field.max is not None and val > field.max:
                raise ValueError(f"Parameter '{name}'={val} exceeds maximum {field.max}")
        elif field.type == "number":
            if isinstance(val, bool):
                raise ValueError(f"Parameter '{name}' must be a number, got boolean")
            val = float(Decimal(str(val)))
            if field.min is not None and val < field.min:
                raise ValueError(f"Parameter '{name}'={val} is below minimum {field.min}")
            if field.max is not None and val > field.max:
                raise ValueError(f"Parameter '{name}'={val} exceeds maximum {field.max}")
        elif field.type == "enum":
            val = str(val).upper()
            if field.enum_values and val not in field.enum_values:
                raise ValueError(
                    f"Parameter '{name}'='{val}' must be one of {field.enum_values}"
                )
        else:
            val = str(val)
        validated[name] = val

    # Cross-field domain invariants
    if strategy_id == "funding_basis_carry":
        if validated["slice_notional_usdt"] > validated["target_notional_usdt"]:
            validated["slice_notional_usdt"] = validated["target_notional_usdt"]
    elif (
        strategy_id == "adaptive_regime_breakout"
        and validated["fast_ema_period"] >= validated["slow_ema_period"]
    ):
        raise ValueError(
            "Parameter 'fast_ema_period' must be strictly less than 'slow_ema_period'"
        )

    return validated


def resolve_bar_type(instrument_id: InstrumentId | str, interval: str = "1h") -> BarType:
    """Build a canonical Nautilus EXTERNAL ``BarType`` for ``instrument_id`` and ``interval``."""
    spec = INTERVAL_TO_BAR_SPEC.get(interval)
    if spec is None:
        supported = ", ".join(INTERVAL_TO_BAR_SPEC)
        raise ValueError(f"Unsupported interval '{interval}'. Supported: {supported}")
    return BarType.from_str(f"{instrument_id}-{spec}")


def build_strategy_instance(
    strategy_id: str,
    *,
    symbol: str = "BTCUSDT",
    interval: str = "1h",
    params: dict[str, Any] | None = None,
    strategy_instance_id: str | None = None,
    venue: str = "BINANCE",
    subscribe_quotes: bool = False,
) -> tuple[FundingBasisCarryStrategy | AdaptiveRegimeBreakoutStrategy, Any]:
    """Instantiate a validated strategy and its v2 config for backtest or live execution."""
    clean_symbol = symbol.strip().upper().replace("/", "").replace("-", "")
    validated = validate_strategy_params(strategy_id, params)

    spot_id = InstrumentId.from_str(f"{clean_symbol}.{venue}")
    perp_id = InstrumentId.from_str(f"{clean_symbol}-PERP.{venue}")

    if strategy_id == "funding_basis_carry":
        sid = StrategyId(strategy_instance_id or f"FBC-{clean_symbol}-001")
        cfg = FundingBasisCarryConfig(
            strategy_id=sid,
            order_id_tag="FBC",
            spot_instrument_id=spot_id,
            perp_instrument_id=perp_id,
            spot_bar_type=resolve_bar_type(spot_id, interval),
            perp_bar_type=resolve_bar_type(perp_id, interval),
            subscribe_quotes=subscribe_quotes,
            **validated,
        )
        return FundingBasisCarryStrategy(cfg), cfg

    if strategy_id == "adaptive_regime_breakout":
        sid = StrategyId(strategy_instance_id or f"ARB-{clean_symbol}-001")
        cfg = AdaptiveRegimeBreakoutConfig(
            strategy_id=sid,
            order_id_tag="ARB",
            instrument_id=perp_id,
            bar_type=resolve_bar_type(perp_id, interval),
            **validated,
        )
        return AdaptiveRegimeBreakoutStrategy(cfg), cfg

    raise KeyError(f"Unknown strategy_id '{strategy_id}'")
