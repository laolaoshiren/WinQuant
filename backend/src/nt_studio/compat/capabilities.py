"""Runtime capability probing for the installed NautilusTrader v2 wheel and upstream checkout."""

from __future__ import annotations

import platform
import subprocess
from pathlib import Path
from typing import TypedDict

from nt_studio.compat import nautilus as nt_compat


class UpstreamCapabilities(TypedDict):
    """Structured capability report for the installed NautilusTrader v2 runtime."""

    nautilus_version: str
    python_version: str
    platform: str
    upstream_repo_root: str | None
    upstream_git_head: str | None
    upstream_git_branch: str | None
    upstream_git_dirty: bool | None
    binance_sbe_available: bool
    binance_ws_trading_available: bool
    binance_sandbox_available: bool
    controller_available: bool
    redis_available: bool
    postgres_available: bool
    twap_algorithm_available: bool
    split_algorithm_available: bool
    required_exports_count: int
    missing_required_exports: list[str]
    missing_optional_exports: list[str]
    version_differences: list[str]
    compatible: bool


def _find_upstream_repo_root(start: Path | None = None) -> Path | None:
    """Locate the enclosing upstream nautilus_trader git checkout if present."""
    origin = (start or Path(__file__)).resolve()
    for parent in (origin, *origin.parents):
        if (
            (parent / ".git").exists()
            and (parent / "Cargo.toml").exists()
            and (parent / "crates").is_dir()
        ):
            return parent
    return None


def _run_git(repo_root: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _probe_ws_trading_available() -> bool:
    try:
        cfg = nt_compat.BinanceExecutionClientConfig(
            account_id=nt_compat.AccountId("BINANCE-001"),
            product_type=nt_compat.BinanceProductType.SPOT,
            environment=nt_compat.BinanceEnvironment.TESTNET,
            use_ws_trading=True,
        )
        return bool(getattr(cfg, "use_ws_trading", False))
    except Exception:
        return False


def probe_upstream_capabilities(repo_root: Path | None = None) -> UpstreamCapabilities:
    """Inspect installed NautilusTrader v2 features, optional symbols, and upstream git state."""
    detected_root = repo_root or _find_upstream_repo_root()
    git_head: str | None = None
    git_branch: str | None = None
    git_dirty: bool | None = None

    if detected_root is not None:
        git_head = _run_git(detected_root, "rev-parse", "HEAD")
        git_branch = _run_git(detected_root, "rev-parse", "--abbrev-ref", "HEAD")
        porcelain = _run_git(detected_root, "status", "--porcelain")
        if porcelain is not None:
            git_dirty = len(porcelain) > 0

    missing_required = [
        name for name in nt_compat.REQUIRED_EXPORTS if getattr(nt_compat, name, None) is None
    ]
    missing_optional = [
        name for name in nt_compat.OPTIONAL_EXPORTS if getattr(nt_compat, name, None) is None
    ]

    binance_sbe_available = hasattr(nt_compat.BinanceSpotMarketDataMode, "Sbe")
    binance_ws_trading_available = _probe_ws_trading_available()
    binance_sandbox_available = (
        getattr(nt_compat, "SandboxExecutionClientConfig", None) is not None
        and getattr(nt_compat, "SandboxExecutionClientFactory", None) is not None
    )
    controller_available = (
        getattr(nt_compat, "Controller", None) is not None
        and getattr(nt_compat, "ImportableControllerConfig", None) is not None
        and hasattr(nt_compat.LiveNodeBuilder, "with_controller")
    )
    redis_available = (
        getattr(nt_compat, "RedisCacheConfig", None) is not None
        and getattr(nt_compat, "RedisMessageBusConfig", None) is not None
        and getattr(nt_compat, "RedisMessageBusFactory", None) is not None
    )
    postgres_available = (
        getattr(nt_compat, "PostgresCacheConfig", None) is not None
        and getattr(nt_compat, "PostgresConnectOptions", None) is not None
    )
    twap_available = nt_compat.TwapAlgorithm is not None
    split_available = nt_compat.SplitAlgorithm is not None

    version_differences: list[str] = []
    if not twap_available:
        version_differences.append(
            f"TwapAlgorithm is not exported by nautilus_trader {nt_compat.NAUTILUS_VERSION}; "
            "strategies should fall back to built-in slicing or custom ExecutionAlgorithm."
        )
    if not split_available:
        version_differences.append(
            f"SplitAlgorithm is not exported by nautilus_trader {nt_compat.NAUTILUS_VERSION}; "
            "strategies should fall back to built-in slicing or custom ExecutionAlgorithm."
        )

    return UpstreamCapabilities(
        nautilus_version=nt_compat.NAUTILUS_VERSION,
        python_version=platform.python_version(),
        platform=platform.platform(),
        upstream_repo_root=str(detected_root) if detected_root is not None else None,
        upstream_git_head=git_head,
        upstream_git_branch=git_branch,
        upstream_git_dirty=git_dirty,
        binance_sbe_available=binance_sbe_available,
        binance_ws_trading_available=binance_ws_trading_available,
        binance_sandbox_available=binance_sandbox_available,
        controller_available=controller_available,
        redis_available=redis_available,
        postgres_available=postgres_available,
        twap_algorithm_available=twap_available,
        split_algorithm_available=split_available,
        required_exports_count=len(nt_compat.REQUIRED_EXPORTS),
        missing_required_exports=missing_required,
        missing_optional_exports=missing_optional,
        version_differences=version_differences,
        compatible=len(missing_required) == 0,
    )
