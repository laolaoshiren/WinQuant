---
name: winquant-strategy-dev
description: >-
  Author, configure, backtest (including 2x fee and slippage stress testing),
  and wire a new automated trading strategy into WinQuant backend, UI, i18n,
  and tests. Use when adding or modifying quantitative strategies.
---

# WinQuant Strategy Development Runbook

## Architectural Rules

- Inherit from `nt_studio.compat.nautilus.Strategy` and `StrategyConfig` — NEVER import `nautilus_trader` directly (`TID251`).
- Use `Decimal` / NautilusTrader domain types (`Price`, `Quantity`, `Money`) for sizing, stops, and fee calculations.
- Every strategy must enforce strict risk bounds (max leverage, stop-loss or delta-neutral hedge guard, stale-feed protection, and safe flatten on `on_stop`).

## Step-by-Step Workflow

1. **Implement Strategy & Config**
   - Create `backend/src/nt_studio/strategies/<strategy_name>.py` matching the patterns in `funding_basis_carry.py` and `adaptive_regime_breakout.py`.
   - Define validated Pydantic/dataclass config defaults and 3 user-friendly risk presets (`conservative`, `balanced`, `aggressive`).

2. **Register in Runtime & Backtest Subprocess**
   - Register the strategy factory and parameter schema in `backend/src/nt_studio/strategies/registry.py` (or existing strategy catalog) and wire it into `nt_studio.backtest.worker` and `nt_studio.api.routes`.

3. **Backtest & Stress Verification**
   - Write unit tests in `backend/tests/unit/` covering signal entry, exit, hedge/stop invariants, and edge cases (zero liquidity, NaN/stale bars, negative funding).
   - Run subprocess backtest validation including **2x fee/slippage stress test** before exposing as live-ready.

4. **Wire Pure i18n & Frontend Metadata**
   - Add pure Chinese (`frontend/src/i18n/zh.ts`) and pure English (`frontend/src/i18n/en.ts`) names, concise descriptions, logic bullet points, and parameter labels.

5. **Verify Full Stack**
   - `backend/`: `uv run ruff check src tests` and `uv run pytest -v`
   - `frontend/`: `pnpm.cmd typecheck`, `pnpm.cmd test`, `pnpm.cmd build`
