---
name: winquant-upstream-sync
description: >-
  Upgrade the nautilus-trader v2 wheel, verify API compatibility through the
  anti-corruption contract test suite, and adapt nt_studio.compat cleanly when
  upstream NautilusTrader introduces breaking changes. Use when upgrading
  NautilusTrader or investigating upstream compatibility failures.
---

# WinQuant Upstream Sync & Compatibility Runbook

## When to Use

Activate this skill when updating `nautilus-trader` in `backend/pyproject.toml` / `backend/uv.lock`, diagnosing CI failures in `.github/workflows/upstream-compat.yml`, or auditing new NautilusTrader v2 capabilities.

## Procedure

1. **Dry-Run Baseline Check**
   - Windows:
     `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/sync_upstream.ps1 -DryRun`
   - Linux/macOS:
     `./scripts/sync_upstream.sh --dry-run`

2. **Upgrade Pre-Built Wheel & Lockfile**
   - Windows:
     `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/sync_upstream.ps1`
   - Linux/macOS:
     `./scripts/sync_upstream.sh`
   - Never remove `no-build-package = ["nautilus-trader"]` from `backend/pyproject.toml`.

3. **Handle RED Contract Reports**
   - Inspect failing assertions in `backend/tests/contract/test_upstream_compat.py`.
   - Adapt **ONLY** the anti-corruption facade:
     1. `backend/src/nt_studio/compat/nautilus.py`
     2. `backend/src/nt_studio/compat/capabilities.py`
   - Keep business modules (`strategies/`, `risk/`, `backtest/`, `api/`) insulated from raw upstream imports (verified by Ruff `TID251`).

4. **Full Verification**
   - From `backend/`:
     - `uv run ruff check src tests`
     - `uv run pytest -v`
   - Confirm all contract, integration, and unit tests pass before committing updated `backend/uv.lock` and compat changes.
