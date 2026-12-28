"""Binance Spot & USD-M Futures symbol mapping, BarType builders, and reference instruments.

All NautilusTrader v2 symbols are imported exclusively through ``nt_studio.compat.nautilus``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Literal

from nt_studio.compat.nautilus import (
    BINANCE,
    BINANCE_VENUE,
    AccountId,
    AggregationSource,
    BarAggregation,
    BarSpecification,
    BarType,
    BinanceProductType,
    ClientId,
    CryptoPerpetual,
    Currency,
    CurrencyPair,
    InstrumentId,
    Money,
    Price,
    PriceType,
    Quantity,
    Symbol,
)

ProductName = Literal["SPOT", "USD_M"]

BINANCE_VENUE_STR: str = BINANCE
SPOT_CLIENT_ID_STR: str = "BINANCE_SPOT"
FUTURES_CLIENT_ID_STR: str = "BINANCE_FUTURES"
SPOT_CLIENT_ID: ClientId = ClientId.from_str(SPOT_CLIENT_ID_STR)
FUTURES_CLIENT_ID: ClientId = ClientId.from_str(FUTURES_CLIENT_ID_STR)
SPOT_ACCOUNT_ID: AccountId = AccountId.from_str("BINANCE_SPOT-001")
FUTURES_ACCOUNT_ID: AccountId = AccountId.from_str("BINANCE_FUTURES-001")

# Ordered longest-first so quote suffix matching prefers e.g. USDT over USD.
_KNOWN_QUOTES: tuple[str, ...] = (
    "USDT",
    "USDC",
    "FDUSD",
    "TUSD",
    "BUSD",
    "USDP",
    "BTC",
    "ETH",
    "BNB",
    "EUR",
    "TRY",
    "USD",
)

# Binance REST kline interval -> (step, BarAggregation, interval_seconds)
INTERVAL_MAP: dict[str, tuple[int, BarAggregation, int]] = {
    "1s": (1, BarAggregation.SECOND, 1),
    "1m": (1, BarAggregation.MINUTE, 60),
    "3m": (3, BarAggregation.MINUTE, 180),
    "5m": (5, BarAggregation.MINUTE, 300),
    "15m": (15, BarAggregation.MINUTE, 900),
    "30m": (30, BarAggregation.MINUTE, 1800),
    "1h": (1, BarAggregation.HOUR, 3600),
    "2h": (2, BarAggregation.HOUR, 7200),
    "4h": (4, BarAggregation.HOUR, 14400),
    "6h": (6, BarAggregation.HOUR, 21600),
    "8h": (8, BarAggregation.HOUR, 28800),
    "12h": (12, BarAggregation.HOUR, 43200),
    "1d": (1, BarAggregation.DAY, 86400),
    "3d": (3, BarAggregation.DAY, 259200),
    "1w": (1, BarAggregation.WEEK, 604800),
}

_AGGREGATION_TO_UNIT: dict[BarAggregation, str] = {
    BarAggregation.SECOND: "s",
    BarAggregation.MINUTE: "m",
    BarAggregation.HOUR: "h",
    BarAggregation.DAY: "d",
    BarAggregation.WEEK: "w",
}

_UNIT_TO_AGGREGATION: dict[str, BarAggregation] = {
    "SECOND": BarAggregation.SECOND,
    "MINUTE": BarAggregation.MINUTE,
    "HOUR": BarAggregation.HOUR,
    "DAY": BarAggregation.DAY,
    "WEEK": BarAggregation.WEEK,
}


@dataclass(frozen=True, slots=True)
class ReferenceInstrumentSpec:
    """Offline Binance precision, tick, lot, and margin spec for deterministic backtests."""

    raw_symbol: str
    spot_price_precision: int
    spot_size_precision: int
    futures_price_precision: int
    futures_size_precision: int
    min_notional: Decimal = Decimal("5.00")
    futures_margin_init: Decimal = Decimal("0.05")
    futures_margin_maint: Decimal = Decimal("0.005")
    reference_price: Decimal = Decimal("100.00")


REFERENCE_SPECS: dict[str, ReferenceInstrumentSpec] = {
    "BTCUSDT": ReferenceInstrumentSpec(
        raw_symbol="BTCUSDT",
        spot_price_precision=2,
        spot_size_precision=5,
        futures_price_precision=1,
        futures_size_precision=3,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.004"),
        reference_price=Decimal("85000.00"),
    ),
    "ETHUSDT": ReferenceInstrumentSpec(
        raw_symbol="ETHUSDT",
        spot_price_precision=2,
        spot_size_precision=4,
        futures_price_precision=2,
        futures_size_precision=3,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.005"),
        reference_price=Decimal("3200.00"),
    ),
    "SOLUSDT": ReferenceInstrumentSpec(
        raw_symbol="SOLUSDT",
        spot_price_precision=2,
        spot_size_precision=3,
        futures_price_precision=2,
        futures_size_precision=2,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.005"),
        reference_price=Decimal("180.00"),
    ),
    "BNBUSDT": ReferenceInstrumentSpec(
        raw_symbol="BNBUSDT",
        spot_price_precision=2,
        spot_size_precision=3,
        futures_price_precision=2,
        futures_size_precision=2,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.005"),
        reference_price=Decimal("620.00"),
    ),
    "XRPUSDT": ReferenceInstrumentSpec(
        raw_symbol="XRPUSDT",
        spot_price_precision=4,
        spot_size_precision=1,
        futures_price_precision=4,
        futures_size_precision=1,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.005"),
        reference_price=Decimal("2.10"),
    ),
    "DOGEUSDT": ReferenceInstrumentSpec(
        raw_symbol="DOGEUSDT",
        spot_price_precision=5,
        spot_size_precision=0,
        futures_price_precision=5,
        futures_size_precision=0,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.005"),
        reference_price=Decimal("0.22"),
    ),
    "AVAXUSDT": ReferenceInstrumentSpec(
        raw_symbol="AVAXUSDT",
        spot_price_precision=2,
        spot_size_precision=2,
        futures_price_precision=3,
        futures_size_precision=1,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.005"),
        reference_price=Decimal("32.00"),
    ),
    "LINKUSDT": ReferenceInstrumentSpec(
        raw_symbol="LINKUSDT",
        spot_price_precision=2,
        spot_size_precision=2,
        futures_price_precision=3,
        futures_size_precision=2,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.005"),
        reference_price=Decimal("18.50"),
    ),
    "ARBUSDT": ReferenceInstrumentSpec(
        raw_symbol="ARBUSDT",
        spot_price_precision=4,
        spot_size_precision=1,
        futures_price_precision=4,
        futures_size_precision=1,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.005"),
        reference_price=Decimal("0.85"),
    ),
    "SUIUSDT": ReferenceInstrumentSpec(
        raw_symbol="SUIUSDT",
        spot_price_precision=4,
        spot_size_precision=1,
        futures_price_precision=4,
        futures_size_precision=1,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.005"),
        reference_price=Decimal("3.40"),
    ),
}


def normalize_product(product: str | BinanceProductType) -> BinanceProductType:
    """Normalize a product name or enum into ``BinanceProductType.SPOT`` or ``USD_M``."""
    if isinstance(product, BinanceProductType):
        if product in (BinanceProductType.SPOT, BinanceProductType.USD_M):
            return product
        raise ValueError(f"Unsupported Binance product type for Studio: {product!r}")

    key = product.strip().upper().replace("-", "_")
    if key in ("SPOT", "BINANCE_SPOT"):
        return BinanceProductType.SPOT
    if key in ("USD_M", "USDM", "FUTURES", "PERP", "USDT_M", "BINANCE_FUTURES"):
        return BinanceProductType.USD_M
    raise ValueError(f"Unknown Binance product type: {product!r}")


def product_to_str(product: str | BinanceProductType) -> ProductName:
    """Return canonical Studio product string (``'SPOT'`` or ``'USD_M'``)."""
    resolved = normalize_product(product)
    return "SPOT" if resolved == BinanceProductType.SPOT else "USD_M"


def client_id_for_product(product: str | BinanceProductType) -> ClientId:
    """Return canonical Nautilus ``ClientId`` (``BINANCE_SPOT`` or ``BINANCE_FUTURES``)."""
    resolved = normalize_product(product)
    return SPOT_CLIENT_ID if resolved == BinanceProductType.SPOT else FUTURES_CLIENT_ID


def client_name_for_product(product: str | BinanceProductType) -> str:
    """Return canonical client name string (``'BINANCE_SPOT'`` or ``'BINANCE_FUTURES'``)."""
    resolved = normalize_product(product)
    return SPOT_CLIENT_ID_STR if resolved == BinanceProductType.SPOT else FUTURES_CLIENT_ID_STR


def normalize_raw_symbol(symbol: str | InstrumentId) -> str:
    """Normalize a user symbol or Nautilus InstrumentId to Binance raw format (e.g. ``BTCUSDT``)."""
    raw = str(symbol).strip().upper()
    if not raw:
        raise ValueError("Symbol must not be empty.")
    if "." in raw:
        raw = raw.split(".", 1)[0]
    if raw.endswith("-PERP"):
        raw = raw[: -len("-PERP")]
    raw = raw.replace("/", "").replace("-", "").replace("_", "")
    if not raw.isalnum():
        raise ValueError(f"Invalid Binance symbol: {symbol!r}")
    return raw


def split_base_quote(raw_symbol: str) -> tuple[str, str]:
    """Split a canonical Binance symbol like ``BTCUSDT`` into ``('BTC', 'USDT')``."""
    sym = normalize_raw_symbol(raw_symbol)
    for quote in _KNOWN_QUOTES:
        if sym.endswith(quote) and len(sym) > len(quote):
            return sym[: -len(quote)], quote
    raise ValueError(f"Cannot infer base/quote currencies for Binance symbol {raw_symbol!r}.")


def to_spot_instrument_id(symbol: str | InstrumentId) -> InstrumentId:
    """Map a pair like ``BTCUSDT`` to Nautilus v2 Spot ``BTCUSDT.BINANCE``."""
    raw = normalize_raw_symbol(symbol)
    return InstrumentId.from_str(f"{raw}.{BINANCE_VENUE_STR}")


def to_futures_instrument_id(symbol: str | InstrumentId) -> InstrumentId:
    """Map a pair like ``BTCUSDT`` to Nautilus v2 USD-M Perpetual ``BTCUSDT-PERP.BINANCE``."""
    raw = normalize_raw_symbol(symbol)
    return InstrumentId.from_str(f"{raw}-PERP.{BINANCE_VENUE_STR}")


def to_instrument_id(
    symbol: str | InstrumentId,
    product: str | BinanceProductType = "SPOT",
) -> InstrumentId:
    """Map a pair and product into the canonical Nautilus v2 ``InstrumentId``."""
    resolved = normalize_product(product)
    if resolved == BinanceProductType.SPOT:
        return to_spot_instrument_id(symbol)
    return to_futures_instrument_id(symbol)


def to_instrument_id_str(
    symbol: str | InstrumentId,
    product: str | BinanceProductType = "SPOT",
) -> str:
    """Return canonical Nautilus v2 instrument ID string."""
    return str(to_instrument_id(symbol, product))


def instrument_id_to_binance_symbol(instrument_id: str | InstrumentId) -> str:
    """Convert ``BTCUSDT.BINANCE`` or ``BTCUSDT-PERP.BINANCE`` back to ``BTCUSDT``."""
    return normalize_raw_symbol(instrument_id)


def infer_product_from_instrument_id(instrument_id: str | InstrumentId) -> BinanceProductType:
    """Infer whether an instrument ID belongs to Spot or USD-M Perpetual Futures."""
    text = str(instrument_id).strip().upper()
    sym_part = text.split(".", 1)[0]
    if sym_part.endswith("-PERP"):
        return BinanceProductType.USD_M
    return BinanceProductType.SPOT


def build_pair_ids(symbols: Sequence[str]) -> tuple[list[str], list[str]]:
    """Build deduplicated ``(spot_ids, futures_ids)`` lists preserving input order."""
    spot_ids: list[str] = []
    futures_ids: list[str] = []
    seen: set[str] = set()
    for sym in symbols:
        raw = normalize_raw_symbol(sym)
        if raw in seen:
            continue
        seen.add(raw)
        spot_ids.append(f"{raw}.{BINANCE_VENUE_STR}")
        futures_ids.append(f"{raw}-PERP.{BINANCE_VENUE_STR}")
    return spot_ids, futures_ids


def get_supported_intervals() -> list[str]:
    """Return supported Binance kline interval strings."""
    return list(INTERVAL_MAP.keys())


def parse_interval(interval: str) -> tuple[int, BarAggregation, int]:
    """Parse a Binance interval string (e.g. ``'15m'``, ``'1h'``) into ``(step, agg, secs)``."""
    raw = interval.strip()
    if raw in INTERVAL_MAP:
        return INTERVAL_MAP[raw]
    lower = raw.lower()
    if lower in INTERVAL_MAP:
        return INTERVAL_MAP[lower]
    # Also accept Nautilus style e.g. "15-MINUTE" or "1-HOUR"
    upper = raw.upper()
    if "-" in upper:
        parts = upper.split("-", 1)
        if parts[0].isdigit() and parts[1] in _UNIT_TO_AGGREGATION:
            step = int(parts[0])
            agg = _UNIT_TO_AGGREGATION[parts[1]]
            unit = _AGGREGATION_TO_UNIT[agg]
            key = f"{step}{unit}"
            if key in INTERVAL_MAP:
                return INTERVAL_MAP[key]
            unit_secs = {
                BarAggregation.SECOND: 1,
                BarAggregation.MINUTE: 60,
                BarAggregation.HOUR: 3600,
                BarAggregation.DAY: 86400,
                BarAggregation.WEEK: 604800,
            }[agg]
            return (step, agg, step * unit_secs)
    raise ValueError(
        f"Unsupported Binance kline interval: {interval!r}. "
        f"Supported: {', '.join(INTERVAL_MAP.keys())}."
    )


def interval_to_ms(interval: str) -> int:
    """Return interval duration in milliseconds."""
    _, _, secs = parse_interval(interval)
    return secs * 1_000


def interval_to_ns(interval: str) -> int:
    """Return interval duration in nanoseconds."""
    _, _, secs = parse_interval(interval)
    return secs * 1_000_000_000


def build_bar_type(
    symbol_or_id: str | InstrumentId,
    interval: str = "1h",
    *,
    product: str | BinanceProductType | None = None,
    price_type: PriceType = PriceType.LAST,
    aggregation_source: AggregationSource = AggregationSource.EXTERNAL,
) -> BarType:
    """Build a canonical Nautilus v2 ``BarType``: ``{instrument_id}-{step}-{agg}-LAST-EXTERNAL``.

    Accepts either a raw pair (``'BTCUSDT'`` with ``product``) or a full ``InstrumentId``
    (``'BTCUSDT-PERP.BINANCE'``). Rejects ``1s`` bars on USD-M Futures because Binance Futures
    does not support 1-second klines.
    """
    if isinstance(symbol_or_id, InstrumentId):
        instrument_id = symbol_or_id
        resolved_product = (
            normalize_product(product)
            if product is not None
            else infer_product_from_instrument_id(instrument_id)
        )
    else:
        text = symbol_or_id.strip()
        if "." in text:
            instrument_id = InstrumentId.from_str(text.upper())
            resolved_product = (
                normalize_product(product)
                if product is not None
                else infer_product_from_instrument_id(instrument_id)
            )
        else:
            resolved_product = (
                normalize_product(product) if product is not None else BinanceProductType.SPOT
            )
            instrument_id = to_instrument_id(text, resolved_product)

    step, aggregation, _ = parse_interval(interval)
    if resolved_product == BinanceProductType.USD_M and aggregation == BarAggregation.SECOND:
        raise ValueError("Binance USD-M Futures does not support second-level klines (e.g. 1s).")

    spec = BarSpecification(step=step, aggregation=aggregation, price_type=price_type)
    return BarType(
        instrument_id=instrument_id,
        spec=spec,
        aggregation_source=aggregation_source,
    )


def bar_type_to_interval(bar_type: str | BarType) -> str:
    """Convert a Nautilus ``BarType`` back to a Binance interval string (e.g. ``'15m'``)."""
    bt = BarType.from_str(bar_type) if isinstance(bar_type, str) else bar_type
    unit = _AGGREGATION_TO_UNIT.get(bt.spec.aggregation)
    if unit is None:
        return f"{bt.spec.step}-{bt.spec.aggregation.name}"
    return f"{bt.spec.step}{unit}"


def get_reference_spec(symbol: str | InstrumentId) -> ReferenceInstrumentSpec:
    """Return offline reference instrument spec for ``symbol`` with a safe generic fallback."""
    raw = normalize_raw_symbol(symbol)
    if raw in REFERENCE_SPECS:
        return REFERENCE_SPECS[raw]
    return ReferenceInstrumentSpec(
        raw_symbol=raw,
        spot_price_precision=4,
        spot_size_precision=2,
        futures_price_precision=4,
        futures_size_precision=2,
        min_notional=Decimal("5.00"),
        futures_margin_init=Decimal("0.05"),
        futures_margin_maint=Decimal("0.005"),
        reference_price=Decimal("10.00"),
    )


def _increment_str(precision: int) -> str:
    if precision < 0:
        raise ValueError(f"Precision must be >= 0, got {precision}")
    if precision == 0:
        return "1"
    return f"0.{'0' * (precision - 1)}1"


def quantize_decimal(
    value: Decimal | str | float | int,
    precision: int,
    *,
    round_down: bool = False,
) -> Decimal:
    """Quantize a numeric value to exact ``precision`` decimal places without float drift."""
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    quantum = Decimal(1) if precision == 0 else Decimal(f"1e-{precision}")
    rounding = ROUND_DOWN if round_down else ROUND_HALF_UP
    return dec.quantize(quantum, rounding=rounding)


def make_price_from_decimal(
    instrument: CurrencyPair | CryptoPerpetual,
    value: Decimal | str | float,
) -> Price:
    """Create a Nautilus ``Price`` aligned to ``instrument.price_precision`` via ``Decimal``."""
    dec = quantize_decimal(value, instrument.price_precision)
    return instrument.make_price(dec)


def make_qty_from_decimal(
    instrument: CurrencyPair | CryptoPerpetual,
    value: Decimal | str | float,
    *,
    round_down: bool = False,
) -> Quantity:
    """Create a Nautilus ``Quantity`` aligned to ``instrument.size_precision`` via ``Decimal``."""
    dec = quantize_decimal(value, instrument.size_precision, round_down=round_down)
    if dec < Decimal(0):
        dec = Decimal(0)
    return instrument.make_qty(dec, round_down=round_down)


def make_spot_instrument(
    symbol: str,
    *,
    price_precision: int | None = None,
    size_precision: int | None = None,
    min_quantity: Decimal | None = None,
    min_notional: Decimal | None = None,
    maker_fee: Decimal = Decimal("0.0010"),
    taker_fee: Decimal = Decimal("0.0010"),
    ts_event: int = 0,
    ts_init: int = 0,
) -> CurrencyPair:
    """Build a deterministic offline Binance Spot ``CurrencyPair`` instrument."""
    raw = normalize_raw_symbol(symbol)
    base_code, quote_code = split_base_quote(raw)
    spec = get_reference_spec(raw)

    px_prec = spec.spot_price_precision if price_precision is None else price_precision
    sz_prec = spec.spot_size_precision if size_precision is None else size_precision
    price_inc = Price.from_str(_increment_str(px_prec))
    size_inc = Quantity.from_str(_increment_str(sz_prec))

    base_ccy = Currency.from_str(base_code, strict=False)
    quote_ccy = Currency.from_str(quote_code, strict=False)
    min_qty_val = (
        Quantity.from_decimal_dp(quantize_decimal(min_quantity, sz_prec), sz_prec)
        if min_quantity is not None
        else size_inc
    )
    notional_dec = spec.min_notional if min_notional is None else min_notional
    min_notional_money = Money.from_str(f"{notional_dec:.2f} {quote_ccy.code}")

    return CurrencyPair(
        instrument_id=to_spot_instrument_id(raw),
        raw_symbol=Symbol(raw),
        base_currency=base_ccy,
        quote_currency=quote_ccy,
        price_precision=px_prec,
        size_precision=sz_prec,
        price_increment=price_inc,
        size_increment=size_inc,
        ts_event=ts_event,
        ts_init=ts_init,
        lot_size=size_inc,
        min_quantity=min_qty_val,
        min_notional=min_notional_money,
        info={
            "product_type": "SPOT",
            "maker_fee": str(maker_fee),
            "taker_fee": str(taker_fee),
            "source": "studio_reference",
        },
    )


def make_futures_instrument(
    symbol: str,
    *,
    price_precision: int | None = None,
    size_precision: int | None = None,
    min_quantity: Decimal | None = None,
    min_notional: Decimal | None = None,
    margin_init: Decimal | None = None,
    margin_maint: Decimal | None = None,
    maker_fee: Decimal = Decimal("0.0002"),
    taker_fee: Decimal = Decimal("0.0005"),
    ts_event: int = 0,
    ts_init: int = 0,
) -> CryptoPerpetual:
    """Build a deterministic offline Binance USD-M Perpetual ``CryptoPerpetual`` instrument."""
    raw = normalize_raw_symbol(symbol)
    base_code, quote_code = split_base_quote(raw)
    spec = get_reference_spec(raw)

    px_prec = spec.futures_price_precision if price_precision is None else price_precision
    sz_prec = spec.futures_size_precision if size_precision is None else size_precision
    price_inc = Price.from_str(_increment_str(px_prec))
    size_inc = Quantity.from_str(_increment_str(sz_prec))

    base_ccy = Currency.from_str(base_code, strict=False)
    quote_ccy = Currency.from_str(quote_code, strict=False)
    min_qty_val = (
        Quantity.from_decimal_dp(quantize_decimal(min_quantity, sz_prec), sz_prec)
        if min_quantity is not None
        else size_inc
    )
    notional_dec = spec.min_notional if min_notional is None else min_notional
    min_notional_money = Money.from_str(f"{notional_dec:.2f} {quote_ccy.code}")

    return CryptoPerpetual(
        instrument_id=to_futures_instrument_id(raw),
        raw_symbol=Symbol(raw),
        base_currency=base_ccy,
        quote_currency=quote_ccy,
        settlement_currency=quote_ccy,
        is_inverse=False,
        price_precision=px_prec,
        size_precision=sz_prec,
        price_increment=price_inc,
        size_increment=size_inc,
        ts_event=ts_event,
        ts_init=ts_init,
        multiplier=Quantity.from_int(1),
        lot_size=size_inc,
        min_quantity=min_qty_val,
        min_notional=min_notional_money,
        margin_init=spec.futures_margin_init if margin_init is None else margin_init,
        margin_maint=spec.futures_margin_maint if margin_maint is None else margin_maint,
        info={
            "product_type": "USD_M",
            "maker_fee": str(maker_fee),
            "taker_fee": str(taker_fee),
            "source": "studio_reference",
        },
    )


def make_binance_instrument(
    symbol: str,
    product: str | BinanceProductType = "SPOT",
    **kwargs: object,
) -> CurrencyPair | CryptoPerpetual:
    """Factory creating either a Binance Spot ``CurrencyPair`` or USD-M ``CryptoPerpetual``."""
    resolved = normalize_product(product)
    if resolved == BinanceProductType.SPOT:
        return make_spot_instrument(symbol, **kwargs)  # type: ignore[arg-type]
    return make_futures_instrument(symbol, **kwargs)  # type: ignore[arg-type]


def make_reference_instruments(
    symbols: Sequence[str] = ("BTCUSDT", "ETHUSDT", "SOLUSDT"),
    *,
    include_spot: bool = True,
    include_futures: bool = True,
) -> dict[str, CurrencyPair | CryptoPerpetual]:
    """Build a keyed dict of offline Spot + USD-M instruments indexed by InstrumentId string."""
    result: dict[str, CurrencyPair | CryptoPerpetual] = {}
    for sym in symbols:
        raw = normalize_raw_symbol(sym)
        if include_spot:
            spot = make_spot_instrument(raw)
            result[str(spot.id)] = spot
        if include_futures:
            perp = make_futures_instrument(raw)
            result[str(perp.id)] = perp
    return result


__all__ = [
    "BINANCE_VENUE",
    "BINANCE_VENUE_STR",
    "FUTURES_ACCOUNT_ID",
    "FUTURES_CLIENT_ID",
    "FUTURES_CLIENT_ID_STR",
    "INTERVAL_MAP",
    "REFERENCE_SPECS",
    "SPOT_ACCOUNT_ID",
    "SPOT_CLIENT_ID",
    "SPOT_CLIENT_ID_STR",
    "ProductName",
    "ReferenceInstrumentSpec",
    "bar_type_to_interval",
    "build_bar_type",
    "build_pair_ids",
    "client_id_for_product",
    "client_name_for_product",
    "get_reference_spec",
    "get_supported_intervals",
    "infer_product_from_instrument_id",
    "instrument_id_to_binance_symbol",
    "interval_to_ms",
    "interval_to_ns",
    "make_binance_instrument",
    "make_futures_instrument",
    "make_price_from_decimal",
    "make_qty_from_decimal",
    "make_reference_instruments",
    "make_spot_instrument",
    "normalize_product",
    "normalize_raw_symbol",
    "parse_interval",
    "product_to_str",
    "quantize_decimal",
    "split_base_quote",
    "to_futures_instrument_id",
    "to_instrument_id",
    "to_instrument_id_str",
    "to_spot_instrument_id",
]
