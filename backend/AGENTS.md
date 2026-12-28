---
description: Backend-specific Antigravity rules for WinQuant Python / FastAPI / NautilusTrader v2 code.
---

# WinQuant Backend (`backend/`) Rules

- **Toolchain**: Run all commands from `backend/` using `uv run ...` (Python 3.13+, `uv.lock` committed). Never build `nautilus-trader` from source (`no-build-package = ["nautilus-trader"]`).
- **Anti-Corruption Boundary**: Import `nautilus_trader` ONLY inside `src/nt_studio/compat/`. Keep `tests/contract/test_upstream_compat.py` comprehensive whenever new NautilusTrader symbols are wrapped.
- **Exact Arithmetic**: Use `Decimal` or NautilusTrader value objects (`Price`, `Quantity`, `Money`) for balances, sizing, fees, slippage, funding rates, and risk thresholds.
- **Process Isolation**:
  - Backtests MUST execute inside isolated child processes (`nt_studio.backtest.worker`) so heavy runs never block the FastAPI event loop or live engine.
  - Keep `POST /api/v1/system/environment` strictly side-effect-free with respect to engine startup (switching `SANDBOX`/`TESTNET`/`LIVE` must never auto-start trading).
- **Secrets & Persistence**:
  - Store exchange credentials exclusively via `SecretsVault` (Fernet) in `data/secrets.enc`; API responses must expose masked metadata only (`has_api_key`, `masked_key`), never raw secrets.
  - Resolve project/data paths dynamically via `StudioSettings` (`config/settings.py`), never hardcode directory names like `studio/`.
- **Validation**: Before finishing backend changes, run:
  - `uv run ruff check src tests`
  - `uv run pytest -v`
