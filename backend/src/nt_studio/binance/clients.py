"""Binance Spot + USD-M Futures dual-client builder, connectivity diagnostics, and REST snapshots.

All NautilusTrader v2 symbols are imported exclusively through ``nt_studio.compat.nautilus``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from nt_studio.binance.instruments import (
    BINANCE_VENUE_STR,
    FUTURES_ACCOUNT_ID,
    FUTURES_CLIENT_ID_STR,
    SPOT_ACCOUNT_ID,
    SPOT_CLIENT_ID_STR,
    build_pair_ids,
    normalize_raw_symbol,
)
from nt_studio.compat.nautilus import (
    AccountId,
    BinanceDataClientConfig,
    BinanceDataClientFactory,
    BinanceEnvironment,
    BinanceExecutionClientConfig,
    BinanceExecutionClientFactory,
    BinanceInstrumentProviderConfig,
    BinanceMarginType,
    BinanceProductType,
    BinanceSpotMarketDataMode,
    LiveNodeBuilder,
    OmsType,
    RoutingConfig,
)

DEFAULT_FUTURES_LEVERAGE: int = 3
MAX_SAFE_FUTURES_LEVERAGE: int = 3
FUNDING_INTERVALS_PER_YEAR: Decimal = Decimal(3 * 365)

# Official Binance REST endpoints aligned with upstream crates/adapters/binance/src/common/consts.rs
SPOT_HTTP_URLS: dict[str, str] = {
    "LIVE": "https://api.binance.com",
    "DEMO": "https://demo-api.binance.com",
    "TESTNET": "https://testnet.binance.vision",
}
FUTURES_HTTP_URLS: dict[str, str] = {
    "LIVE": "https://fapi.binance.com",
    "DEMO": "https://demo-fapi.binance.com",
    "TESTNET": "https://testnet.binancefuture.com",
}
BINANCE_US_SPOT_HTTP_URL: str = "https://api.binance.us"


@dataclass(frozen=True, slots=True)
class BinanceClientSpec:
    """Structured Data + Execution client bundle for one Binance product."""

    client_id: str
    product_type: BinanceProductType
    instrument_ids: list[str]
    data_factory: BinanceDataClientFactory
    data_config: BinanceDataClientConfig
    data_routing: RoutingConfig
    exec_factory: BinanceExecutionClientFactory
    exec_config: BinanceExecutionClientConfig
    exec_routing: RoutingConfig


@dataclass(frozen=True, slots=True)
class BinanceDualClientBundle:
    """Spot + USD-M Futures dual-client definitions ready to attach to ``LiveNodeBuilder``."""

    environment: BinanceEnvironment
    environment_name: str
    is_sandbox: bool
    symbols: list[str]
    spot_instrument_ids: list[str]
    futures_instrument_ids: list[str]
    spot: BinanceClientSpec | None = None
    futures: BinanceClientSpec | None = None

    def attach_to_builder(
        self,
        builder: LiveNodeBuilder,
        *,
        include_execution: bool = True,
    ) -> LiveNodeBuilder:
        """Attach configured Binance data (and optionally execution) clients to ``LiveNodeBuilder``.

        In ``SANDBOX`` mode callers pass ``include_execution=False`` so live Binance market data
        feeds a local ``SandboxExecutionClient`` without connecting to real venue order entry.
        """
        specs = [spec for spec in (self.spot, self.futures) if spec is not None]
        for spec in specs:
            builder = builder.add_data_client(
                spec.client_id,
                spec.data_factory,
                spec.data_config,
                routing=spec.data_routing,
            )
            if include_execution:
                builder = builder.add_exec_client(
                    spec.client_id,
                    spec.exec_factory,
                    spec.exec_config,
                    routing=spec.exec_routing,
                )
        return builder


def _binance_env_name(env: BinanceEnvironment) -> str:
    if env == BinanceEnvironment.LIVE:
        return "LIVE"
    if env == BinanceEnvironment.DEMO:
        return "DEMO"
    if env == BinanceEnvironment.TESTNET:
        return "TESTNET"
    return str(env).split(".")[-1].upper()


def resolve_binance_environment(
    environment: str | BinanceEnvironment | None,
) -> tuple[BinanceEnvironment, str, bool]:
    """Resolve Studio environment name or enum into ``(BinanceEnvironment, name, is_sandbox)``."""
    if isinstance(environment, BinanceEnvironment):
        return environment, _binance_env_name(environment), False

    raw = (environment or "TESTNET").strip().upper()
    if raw == "LIVE":
        return BinanceEnvironment.LIVE, "LIVE", False
    if raw == "DEMO":
        return BinanceEnvironment.DEMO, "DEMO", False
    if raw == "TESTNET":
        return BinanceEnvironment.TESTNET, "TESTNET", False
    if raw == "SANDBOX":
        # Sandbox paper trading streams public market data from LIVE Binance endpoints
        # while execution runs locally via SandboxExecutionClient.
        return BinanceEnvironment.LIVE, "SANDBOX", True
    raise ValueError(
        f"Unsupported Binance environment: {environment!r}. "
        "Expected one of LIVE, DEMO, TESTNET, SANDBOX."
    )


def get_rest_base_urls(
    environment: str | BinanceEnvironment = "LIVE",
    *,
    us: bool = False,
) -> tuple[str, str]:
    """Return ``(spot_base_url, futures_base_url)`` for the given Binance environment."""
    resolved, _, _ = resolve_binance_environment(environment)
    env_key = _binance_env_name(resolved)
    spot_url = (
        BINANCE_US_SPOT_HTTP_URL
        if us and resolved == BinanceEnvironment.LIVE
        else SPOT_HTTP_URLS[env_key]
    )
    futures_url = FUTURES_HTTP_URLS[env_key]
    return spot_url, futures_url


def _extract_attr(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj and obj[name] is not None:
                return obj[name]
        return default
    for name in names:
        val = getattr(obj, name, None)
        if val is not None:
            return val
    return default


def _normalize_margin_type(value: BinanceMarginType | str) -> BinanceMarginType:
    if isinstance(value, BinanceMarginType):
        return value
    norm = value.strip().upper()
    if norm == "CROSS":
        return BinanceMarginType.CROSS
    if norm == "ISOLATED":
        return BinanceMarginType.ISOLATED
    raise ValueError(f"Unsupported Binance margin type: {value!r}")


def _to_account_id(value: str | AccountId | None, default: AccountId) -> AccountId:
    if value is None:
        return default
    if isinstance(value, AccountId):
        return value
    return AccountId.from_str(value)


def build_binance_dual_clients(
    settings: Any | None = None,
    credentials: Mapping[str, Any] | Any | None = None,
    symbols: Sequence[str] | None = None,
    *,
    enable_spot: bool = True,
    enable_futures: bool = True,
    environment: str | BinanceEnvironment | None = None,
    sbe_enabled: bool | None = None,
    default_leverage: int = DEFAULT_FUTURES_LEVERAGE,
    max_leverage_cap: int = MAX_SAFE_FUTURES_LEVERAGE,
    futures_leverages: Mapping[str, int] | None = None,
    futures_margin_types: Mapping[str, BinanceMarginType | str] | None = None,
    default_margin_type: BinanceMarginType = BinanceMarginType.CROSS,
    oms_type: OmsType | None = None,
    use_ws_trading: bool = True,
    use_trade_lite: bool = True,
    proxy_url: str | None = None,
    spot_account_id: str | AccountId | None = None,
    futures_account_id: str | AccountId | None = None,
    us: bool = False,
) -> BinanceDualClientBundle:
    """Build structured Spot + USD-M Futures v2 client configs, factories, and routing.

    Explicitly separates ``RoutingConfig`` between ``BINANCE_SPOT`` and ``BINANCE_FUTURES`` so
    registering both clients on ``LiveNodeBuilder`` has zero venue routing ambiguity.
    """
    if not enable_spot and not enable_futures:
        raise ValueError("At least one of enable_spot or enable_futures must be True.")
    if max_leverage_cap < 1:
        raise ValueError(f"max_leverage_cap must be >= 1, got {max_leverage_cap}")

    raw_env = (
        environment
        if environment is not None
        else _extract_attr(settings, "binance_env", "environment")
        or _extract_attr(credentials, "environment")
        or "TESTNET"
    )
    binance_env, env_name, is_sandbox = resolve_binance_environment(raw_env)

    resolved_symbols = list(
        symbols
        if symbols is not None
        else _extract_attr(settings, "default_symbols", default=["BTCUSDT", "ETHUSDT", "SOLUSDT"])
    )
    if not resolved_symbols:
        resolved_symbols = ["BTCUSDT"]

    norm_symbols: list[str] = []
    seen: set[str] = set()
    for sym in resolved_symbols:
        norm = normalize_raw_symbol(sym)
        if norm not in seen:
            seen.add(norm)
            norm_symbols.append(norm)

    spot_ids, perp_ids = build_pair_ids(norm_symbols)

    api_key = _extract_attr(credentials, "api_key", default=None) or None
    api_secret = _extract_attr(credentials, "api_secret", default=None) or None
    if isinstance(api_key, str):
        api_key = api_key.strip() or None
    if isinstance(api_secret, str):
        api_secret = api_secret.strip() or None

    resolved_proxy = (
        proxy_url
        if proxy_url is not None
        else _extract_attr(credentials, "proxy_url")
        or _extract_attr(settings, "proxy_url")
        or None
    )
    if isinstance(resolved_proxy, str):
        resolved_proxy = resolved_proxy.strip() or None

    if sbe_enabled is None:
        cred_sbe = _extract_attr(credentials, "use_sbe", "sbe_enabled", "spot_sbe_enabled")
        resolved_sbe = bool(cred_sbe) if cred_sbe is not None else False
    else:
        resolved_sbe = bool(sbe_enabled)

    # Explicit venue routing separation:
    # When both Spot and Futures clients exist on venue BINANCE, exactly ONE owns the
    # default/BINANCE route (BINANCE_FUTURES) while BINANCE_SPOT uses explicit client_id routing.
    if enable_spot and enable_futures:
        spot_routing = RoutingConfig(default=False, venues=[])
        futures_routing = RoutingConfig(default=True, venues=[BINANCE_VENUE_STR])
    elif enable_spot:
        spot_routing = RoutingConfig(default=True, venues=[BINANCE_VENUE_STR])
        futures_routing = RoutingConfig(default=False, venues=[])
    else:
        spot_routing = RoutingConfig(default=False, venues=[])
        futures_routing = RoutingConfig(default=True, venues=[BINANCE_VENUE_STR])

    spot_spec: BinanceClientSpec | None = None
    if enable_spot:
        use_spot_sbe = (
            binance_env == BinanceEnvironment.LIVE
            and not is_sandbox
            and not us
            and bool(api_key)
            and resolved_sbe
        )
        spot_market_mode = (
            BinanceSpotMarketDataMode.Sbe if use_spot_sbe else BinanceSpotMarketDataMode.Json
        )
        spot_provider = BinanceInstrumentProviderConfig(
            load_all=False,
            load_ids=spot_ids,
        )
        spot_data_cfg = BinanceDataClientConfig(
            product_type=BinanceProductType.SPOT,
            environment=binance_env,
            api_key=api_key,
            api_secret=api_secret,
            spot_market_data_mode=spot_market_mode,
            instrument_provider=spot_provider,
            proxy_url=resolved_proxy,
            us=us,
        )
        spot_exec_cfg = BinanceExecutionClientConfig(
            account_id=_to_account_id(spot_account_id, SPOT_ACCOUNT_ID),
            product_type=BinanceProductType.SPOT,
            environment=binance_env,
            api_key=api_key,
            api_secret=api_secret,
            use_ws_trading=use_ws_trading and not us,
            instrument_provider=spot_provider,
            proxy_url=resolved_proxy,
            us=us,
        )
        spot_spec = BinanceClientSpec(
            client_id=SPOT_CLIENT_ID_STR,
            product_type=BinanceProductType.SPOT,
            instrument_ids=spot_ids,
            data_factory=BinanceDataClientFactory(),
            data_config=spot_data_cfg,
            data_routing=spot_routing,
            exec_factory=BinanceExecutionClientFactory(),
            exec_config=spot_exec_cfg,
            exec_routing=spot_routing,
        )

    futures_spec: BinanceClientSpec | None = None
    if enable_futures:
        capped_default_lev = max(1, min(int(default_leverage), max_leverage_cap))
        safe_leverages: dict[str, int] = {sym: capped_default_lev for sym in norm_symbols}
        if futures_leverages:
            for sym_key, lev_val in futures_leverages.items():
                norm_key = normalize_raw_symbol(sym_key)
                safe_leverages[norm_key] = max(1, min(int(lev_val), max_leverage_cap))

        resolved_margins: dict[str, BinanceMarginType] = {
            sym: default_margin_type for sym in norm_symbols
        }
        if futures_margin_types:
            for sym_key, margin_val in futures_margin_types.items():
                norm_key = normalize_raw_symbol(sym_key)
                resolved_margins[norm_key] = _normalize_margin_type(margin_val)

        futures_provider = BinanceInstrumentProviderConfig(
            load_all=False,
            load_ids=perp_ids,
        )
        futures_data_cfg = BinanceDataClientConfig(
            product_type=BinanceProductType.USD_M,
            environment=binance_env,
            api_key=api_key,
            api_secret=api_secret,
            instrument_provider=futures_provider,
            proxy_url=resolved_proxy,
        )
        futures_exec_cfg = BinanceExecutionClientConfig(
            account_id=_to_account_id(futures_account_id, FUTURES_ACCOUNT_ID),
            product_type=BinanceProductType.USD_M,
            environment=binance_env,
            api_key=api_key,
            api_secret=api_secret,
            use_ws_trading=use_ws_trading,
            use_trade_lite=use_trade_lite,
            oms_type=oms_type,
            futures_leverages=safe_leverages,
            futures_margin_types=resolved_margins,
            instrument_provider=futures_provider,
            proxy_url=resolved_proxy,
        )
        futures_spec = BinanceClientSpec(
            client_id=FUTURES_CLIENT_ID_STR,
            product_type=BinanceProductType.USD_M,
            instrument_ids=perp_ids,
            data_factory=BinanceDataClientFactory(),
            data_config=futures_data_cfg,
            data_routing=futures_routing,
            exec_factory=BinanceExecutionClientFactory(),
            exec_config=futures_exec_cfg,
            exec_routing=futures_routing,
        )

    return BinanceDualClientBundle(
        environment=binance_env,
        environment_name=env_name,
        is_sandbox=is_sandbox,
        symbols=norm_symbols,
        spot_instrument_ids=spot_ids if enable_spot else [],
        futures_instrument_ids=perp_ids if enable_futures else [],
        spot=spot_spec,
        futures=futures_spec,
    )


def _sign_binance_payload(query_string: str, api_secret: str) -> str:
    """Sign a Binance query payload using Ed25519 PEM (auto-detected) or HMAC-SHA256."""
    secret = api_secret.strip()
    if "-----BEGIN" in secret:
        private_key = load_pem_private_key(secret.encode("utf-8"), password=None)
        if not isinstance(private_key, Ed25519PrivateKey):
            raise ValueError(
                "Only unencrypted PKCS#8 Ed25519 PEM keys or HMAC secrets are supported."
            )
        sig_bytes = private_key.sign(query_string.encode("utf-8"))
        return base64.b64encode(sig_bytes).decode("ascii")
    return hmac.new(
        secret.encode("utf-8"),
        query_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _build_signed_query(params: Mapping[str, Any], api_secret: str) -> str:
    query = urlencode(list(params.items()))
    signature = _sign_binance_payload(query, api_secret)
    return f"{query}&signature={signature}"


def _extract_permissions(payload: Mapping[str, Any]) -> tuple[bool, list[str], dict[str, Any]]:
    """Extract normalized permission list and withdrawal risk warning from Binance response."""
    flags: dict[str, Any] = {}
    perm_list: list[str] = []
    withdraw_warning = False

    # Case 1: /api/v3/account/apiRestrictions or /sapi/v1/account/apiRestrictions boolean fields
    flag_labels = {
        "enableReading": "READING",
        "enableSpotAndMarginTrading": "SPOT_AND_MARGIN",
        "enableFutures": "FUTURES",
        "enableMargin": "MARGIN",
        "enableVanillaOptions": "OPTIONS",
        "enableWithdrawals": "WITHDRAWALS",
        "enableInternalTransfer": "INTERNAL_TRANSFER",
        "enablePortfolioMarginTrading": "PORTFOLIO_MARGIN",
        "permitsUniversalTransfer": "UNIVERSAL_TRANSFER",
        "ipRestrict": "IP_RESTRICTED",
    }
    for key, label in flag_labels.items():
        if key in payload:
            val = bool(payload[key])
            flags[key] = val
            if val:
                perm_list.append(label)

    if bool(payload.get("enableWithdrawals", False)):
        withdraw_warning = True

    # Case 2: /api/v3/account response with permissions list / permissionSets
    raw_perms = payload.get("permissions")
    if isinstance(raw_perms, list):
        for item in raw_perms:
            text = str(item).upper()
            if text not in perm_list:
                perm_list.append(text)
            if "WITHDRAW" in text:
                withdraw_warning = True

    if "canTrade" in payload:
        flags["canTrade"] = bool(payload["canTrade"])
    if "canWithdraw" in payload:
        flags["canWithdraw"] = bool(payload["canWithdraw"])
        if bool(payload["canWithdraw"]):
            withdraw_warning = True

    return withdraw_warning, perm_list, flags


async def _probe_product_connectivity(
    client: httpx.AsyncClient,
    base_url: str,
    ping_path: str,
    time_path: str,
) -> tuple[bool, float | None, int | None, str | None]:
    """Probe ``/ping`` and ``/time`` measuring round-trip latency and venue server time."""
    t0 = time.perf_counter()
    try:
        ping_resp = await client.get(f"{base_url}{ping_path}")
        ping_resp.raise_for_status()
        time_resp = await client.get(f"{base_url}{time_path}")
        time_resp.raise_for_status()
        rtt_ms = round((time.perf_counter() - t0) * 1000.0 / 2.0, 2)
        data = time_resp.json()
        server_time = (
            int(data["serverTime"])
            if isinstance(data, dict) and "serverTime" in data
            else None
        )
        return True, rtt_ms, server_time, None
    except Exception as exc:
        return False, None, None, str(exc)


async def test_binance_connection(
    api_key: str | None = None,
    api_secret: str | None = None,
    environment: str | BinanceEnvironment = "TESTNET",
    proxy_url: str | None = None,
    *,
    us: bool = False,
    timeout_secs: float = 10.0,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Probe Binance Spot & USD-M Futures connectivity, RTT, and API key withdrawal permissions.

    When ``api_key`` and ``api_secret`` are provided, performs a signed request against
    ``/api/v3/account/apiRestrictions`` (falling back to ``/sapi/v1/account/apiRestrictions``
    on Live or ``/api/v3/account`` on Testnet/Demo if unavailable) to surface any dangerous
    ``enableWithdrawals`` permission.
    """
    binance_env, env_name, _ = resolve_binance_environment(environment)
    spot_base, futures_base = get_rest_base_urls(binance_env, us=us)

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        proxy=proxy_url or None,
        timeout=httpx.Timeout(timeout_secs),
    )

    errors: list[str] = []
    try:
        spot_task = _probe_product_connectivity(client, spot_base, "/api/v3/ping", "/api/v3/time")
        futures_task = _probe_product_connectivity(
            client, futures_base, "/fapi/v1/ping", "/fapi/v1/time"
        )
        (spot_ok, spot_rtt, spot_time_ms, spot_err), (
            futures_ok,
            futures_rtt,
            futures_time_ms,
            futures_err,
        ) = await asyncio.gather(spot_task, futures_task)

        if spot_err:
            errors.append(f"spot: {spot_err}")
        if futures_err:
            errors.append(f"futures: {futures_err}")

        rtts = [r for r in (spot_rtt, futures_rtt) if r is not None]
        rtt_ms = round(sum(rtts) / len(rtts), 2) if rtts else None
        server_time_ms = spot_time_ms or futures_time_ms
        local_ms = int(time.time() * 1000)
        clock_offset_ms = (server_time_ms - local_ms) if server_time_ms is not None else None

        authenticated = False
        withdraw_warning = False
        permissions: list[str] = []
        permission_flags: dict[str, Any] = {}

        clean_key = (api_key or "").strip()
        clean_secret = (api_secret or "").strip()
        if clean_key and clean_secret and spot_ok:
            headers = {"X-MBX-APIKEY": clean_key}
            candidate_paths = ["/api/v3/account/apiRestrictions"]
            if binance_env == BinanceEnvironment.LIVE and not us:
                candidate_paths.append("/sapi/v1/account/apiRestrictions")
            candidate_paths.append("/api/v3/account")

            last_auth_error: str | None = None
            for path in candidate_paths:
                try:
                    ts_ms = server_time_ms or int(time.time() * 1000)
                    signed_qs = _build_signed_query(
                        {"timestamp": ts_ms, "recvWindow": 10000},
                        clean_secret,
                    )
                    resp = await client.get(f"{spot_base}{path}?{signed_qs}", headers=headers)
                    if resp.status_code == 404:
                        last_auth_error = f"{path} returned 404"
                        continue
                    resp.raise_for_status()
                    payload = resp.json()
                    if isinstance(payload, Mapping):
                        withdraw_warning, permissions, permission_flags = _extract_permissions(
                            payload
                        )
                        authenticated = True
                        last_auth_error = None
                        break
                except httpx.HTTPStatusError as exc:
                    body = exc.response.text[:240]
                    last_auth_error = f"auth {path} HTTP {exc.response.status_code}: {body}"
                    if exc.response.status_code in (401, 403):
                        break
                except Exception as exc:
                    last_auth_error = f"auth {path}: {exc}"
                    break

            if last_auth_error:
                errors.append(last_auth_error)

        return {
            "reachable": spot_ok or futures_ok,
            "rtt_ms": rtt_ms,
            "spot_ok": spot_ok,
            "futures_ok": futures_ok,
            "spot_rtt_ms": spot_rtt,
            "futures_rtt_ms": futures_rtt,
            "server_time_ms": server_time_ms,
            "clock_offset_ms": clock_offset_ms,
            "environment": env_name,
            "authenticated": authenticated,
            "withdraw_permission_warning": withdraw_warning,
            "permissions": permissions,
            "permission_flags": permission_flags,
            "error": "; ".join(errors) if errors else None,
        }
    finally:
        if owns_client:
            await client.aclose()


# Prevent pytest from collecting this diagnostic helper when imported in test modules.
test_binance_connection.__test__ = False  # type: ignore[attr-defined]


def _parse_depth_levels(raw_levels: Sequence[Sequence[Any]]) -> list[dict[str, float]]:
    levels: list[dict[str, float]] = []
    cumulative = Decimal("0")
    for row in raw_levels:
        if len(row) < 2:
            continue
        price = Decimal(str(row[0]))
        qty = Decimal(str(row[1]))
        cumulative += qty
        levels.append(
            {
                "price": float(price),
                "qty": float(qty),
                "total": float(cumulative),
            }
        )
    return levels


def _parse_rest_klines_for_snapshot(raw_klines: Sequence[Sequence[Any]]) -> list[dict[str, Any]]:
    bars: list[dict[str, Any]] = []
    for row in raw_klines:
        if len(row) < 7:
            continue
        open_ms = int(row[0])
        close_ms = int(row[6])
        ts_ns = close_ms * 1_000_000
        ts_iso = datetime.fromtimestamp(close_ms / 1000.0, tz=UTC).isoformat()
        bars.append(
            {
                "time": open_ms // 1000,
                "open": float(Decimal(str(row[1]))),
                "high": float(Decimal(str(row[2]))),
                "low": float(Decimal(str(row[3]))),
                "close": float(Decimal(str(row[4]))),
                "volume": float(Decimal(str(row[5]))),
                "ts_ns": ts_ns,
                "ts_event_ns": ts_ns,
                "ts_init_ns": (close_ms + 1) * 1_000_000,
                "ts_iso": ts_iso,
            }
        )
    return bars


async def fetch_live_market_snapshot(
    symbol: str = "BTCUSDT",
    environment: str | BinanceEnvironment = "LIVE",
    proxy_url: str | None = None,
    *,
    kline_interval: str = "15m",
    kline_limit: int = 100,
    depth_limit: int = 20,
    us: bool = False,
    timeout_secs: float = 10.0,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Fetch a lightweight public REST market snapshot for instant UI display.

    Pulls Spot BBO, USD-M Futures BBO, Futures ``premiumIndex`` (mark/index/funding),
    top-N orderbook depth, and recent klines concurrently without requiring a running ``LiveNode``.
    """
    raw_symbol = normalize_raw_symbol(symbol)
    binance_env, env_name, _ = resolve_binance_environment(environment)
    spot_base, futures_base = get_rest_base_urls(binance_env, us=us)

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        proxy=proxy_url or None,
        timeout=httpx.Timeout(timeout_secs),
    )

    async def _get_json(url: str, params: dict[str, Any]) -> Any:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()

    try:
        results = await asyncio.gather(
            _get_json(f"{spot_base}/api/v3/ticker/bookTicker", {"symbol": raw_symbol}),
            _get_json(f"{futures_base}/fapi/v1/ticker/bookTicker", {"symbol": raw_symbol}),
            _get_json(f"{futures_base}/fapi/v1/premiumIndex", {"symbol": raw_symbol}),
            _get_json(
                f"{futures_base}/fapi/v1/depth",
                {"symbol": raw_symbol, "limit": depth_limit},
            ),
            _get_json(
                f"{futures_base}/fapi/v1/klines",
                {"symbol": raw_symbol, "interval": kline_interval, "limit": kline_limit},
            ),
            return_exceptions=True,
        )
        spot_bbo_raw, fut_bbo_raw, prem_raw, depth_raw, klines_raw = results

        errors: dict[str, str] = {}
        if isinstance(spot_bbo_raw, Exception):
            errors["spot_bbo"] = str(spot_bbo_raw)
            spot_bbo_raw = {}
        if isinstance(fut_bbo_raw, Exception):
            errors["futures_bbo"] = str(fut_bbo_raw)
            fut_bbo_raw = {}
        if isinstance(prem_raw, Exception):
            errors["premium_index"] = str(prem_raw)
            prem_raw = {}
        if isinstance(depth_raw, Exception):
            errors["depth"] = str(depth_raw)
            # Fall back to Spot orderbook depth if Futures depth failed
            try:
                depth_raw = await _get_json(
                    f"{spot_base}/api/v3/depth",
                    {"symbol": raw_symbol, "limit": depth_limit},
                )
            except Exception:
                depth_raw = {}
        if isinstance(klines_raw, Exception):
            errors["klines"] = str(klines_raw)
            try:
                klines_raw = await _get_json(
                    f"{spot_base}/api/v3/klines",
                    {"symbol": raw_symbol, "interval": kline_interval, "limit": kline_limit},
                )
            except Exception:
                klines_raw = []

        if not spot_bbo_raw and not fut_bbo_raw and not prem_raw:
            raise RuntimeError(
                f"Failed to fetch live Binance market snapshot for {raw_symbol}: {errors}"
            )

        spot_bid = Decimal(str(spot_bbo_raw.get("bidPrice", "0")))
        spot_ask = Decimal(str(spot_bbo_raw.get("askPrice", "0")))
        spot_mid = (
            (spot_bid + spot_ask) / Decimal("2")
            if (spot_bid > 0 and spot_ask > 0)
            else spot_bid
        )

        perp_bid = Decimal(str(fut_bbo_raw.get("bidPrice", "0")))
        perp_ask = Decimal(str(fut_bbo_raw.get("askPrice", "0")))
        perp_mid = (
            (perp_bid + perp_ask) / Decimal("2")
            if (perp_bid > 0 and perp_ask > 0)
            else perp_bid
        )

        mark_price = Decimal(str(prem_raw.get("markPrice", perp_mid or spot_mid)))
        index_price = Decimal(str(prem_raw.get("indexPrice", spot_mid or mark_price)))
        last_funding_rate = Decimal(str(prem_raw.get("lastFundingRate", "0")))
        next_funding_ms = int(prem_raw.get("nextFundingTime", 0) or 0)

        if spot_mid == 0 and index_price > 0:
            spot_mid = index_price
            spot_bid = spot_mid
            spot_ask = spot_mid
        if perp_mid == 0 and mark_price > 0:
            perp_mid = mark_price
            perp_bid = perp_mid
            perp_ask = perp_mid

        basis_usdt = perp_mid - spot_mid
        basis_bps = (
            (basis_usdt / spot_mid) * Decimal("10000")
            if spot_mid > 0
            else Decimal("0")
        )
        entry_basis_bps = (
            ((perp_bid - spot_ask) / spot_ask) * Decimal("10000")
            if spot_ask > 0
            else Decimal("0")
        )
        funding_rate_pct = last_funding_rate * Decimal("100")
        annual_funding_pct = last_funding_rate * FUNDING_INTERVALS_PER_YEAR * Decimal("100")

        now_ns = time.time_ns()
        now_ms = now_ns // 1_000_000
        countdown_secs = max(0, (next_funding_ms - now_ms) // 1000) if next_funding_ms > 0 else 0

        depth_dict = depth_raw if isinstance(depth_raw, dict) else {}
        orderbook = {
            "bids": _parse_depth_levels(depth_dict.get("bids", [])),
            "asks": _parse_depth_levels(depth_dict.get("asks", [])),
        }
        klines = _parse_rest_klines_for_snapshot(klines_raw) if isinstance(klines_raw, list) else []

        return {
            "symbol": raw_symbol,
            "environment": env_name,
            "source": "binance_live",
            "ts_ns": now_ns,
            "ts_iso": datetime.fromtimestamp(now_ns / 1e9, tz=UTC).isoformat(),
            "spot_bid": float(spot_bid),
            "spot_ask": float(spot_ask),
            "spot_last": float(spot_mid),
            "spot_bid_qty": float(Decimal(str(spot_bbo_raw.get("bidQty", "0")))),
            "spot_ask_qty": float(Decimal(str(spot_bbo_raw.get("askQty", "0")))),
            "perp_bid": float(perp_bid),
            "perp_ask": float(perp_ask),
            "perp_last": float(perp_mid),
            "perp_bid_qty": float(Decimal(str(fut_bbo_raw.get("bidQty", "0")))),
            "perp_ask_qty": float(Decimal(str(fut_bbo_raw.get("askQty", "0")))),
            "mark_price": float(mark_price),
            "index_price": float(index_price),
            "basis_usdt": float(basis_usdt.quantize(Decimal("0.0001"))),
            "basis_bps": float(basis_bps.quantize(Decimal("0.01"))),
            "entry_basis_bps": float(entry_basis_bps.quantize(Decimal("0.01"))),
            "funding_rate": float(last_funding_rate),
            "funding_rate_pct": float(funding_rate_pct.quantize(Decimal("0.0001"))),
            "annual_funding_pct": float(annual_funding_pct.quantize(Decimal("0.01"))),
            "next_funding_ms": next_funding_ms,
            "next_funding_countdown_secs": int(countdown_secs),
            "orderbook": orderbook,
            "klines": klines,
            "errors": errors,
        }
    finally:
        if owns_client:
            await client.aclose()


__all__ = [
    "BINANCE_US_SPOT_HTTP_URL",
    "DEFAULT_FUTURES_LEVERAGE",
    "FUTURES_HTTP_URLS",
    "MAX_SAFE_FUTURES_LEVERAGE",
    "SPOT_HTTP_URLS",
    "BinanceClientSpec",
    "BinanceDualClientBundle",
    "build_binance_dual_clients",
    "fetch_live_market_snapshot",
    "get_rest_base_urls",
    "resolve_binance_environment",
    "test_binance_connection",
]
