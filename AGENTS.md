---
description: Project-wide Antigravity engineering rules for WinQuant (稳赢量化).
---

# WinQuant (稳赢量化) — Agent Instructions

**WinQuant can execute live Binance spot and USD-M futures trades with real capital.**
Hold every change to institutional standards for correctness, financial precision, security, test coverage, and UI craft.

---

## 1. Repository Architecture

```text
winquant/
├── backend/              # Python 3.13+ (uv), FastAPI + orjson, NautilusTrader v2 compat, strategies, risk, backtest
├── frontend/             # React 19 + Vite 6 + Tailwind v4 + Zustand + TradingView Lightweight Charts v5
├── deploy/               # Production Docker Compose stack, Dockerfiles, Caddyfile, systemd units, SERVER_SIZING.md
├── scripts/              # Cross-platform env check, dev launcher, and upstream wheel sync scripts (.ps1 / .sh)
├── docs/                 # Documentation and UI showcase assets
├── data/                 # Local runtime storage (gitignored: SQLite WAL, Parquet catalog, Fernet secrets.enc)
├── .agents/              # Antigravity project skills and optional lifecycle hooks
└── .github/              # CI, weekly upstream compatibility check, release workflow, and PR/Issue templates
```

### Default Local Ports
- FastAPI Control Plane & WebSocket: `127.0.0.1:28471`
- Vite Frontend Dev Server: `127.0.0.1:28472`
- Vite Preview Server: `127.0.0.1:28473`

---

## 2. Hard Invariants (Never Violate)

1. **Anti-Corruption Layer (`TID251`)**:
   - NEVER import `nautilus_trader` directly outside `backend/src/nt_studio/compat/`.
   - All strategy, adapter, runtime, backtest, and API code MUST import NautilusTrader symbols exclusively via `nt_studio.compat.nautilus` (enforced by Ruff `TID251` in CI).
2. **Financial Arithmetic & Live Safety**:
   - Use `Decimal` or NautilusTrader domain types (`Price`, `Quantity`, `Money`) for prices, quantities, fees, PnL, and risk limits. Never introduce binary floating-point rounding drift in execution or accounting paths.
   - Default runtime environment is always `SANDBOX`.
   - Switching trading environment (`POST /api/v1/system/environment`) MUST NEVER auto-start the trading engine.
   - Live API secrets live strictly in the Fernet-encrypted vault (`data/secrets.enc`); NEVER return plaintext secrets over HTTP/WS, log them, or commit `.env`, `secrets.enc`, or `.vault.key`.
3. **Brand, i18n & Apple Pro UI/UX Standards**:
   - Locked brand names: **`稳赢量化`** (`zh`, default) and **`WinQuant`** (`en`). Brand emblem: `frontend/public/brand-logo.png`.
   - Pure single-language UI in both modes — NEVER render bilingual mashup subtitles in Chinese mode or leak Chinese strings into English mode.
   - Preserve Apple Pro Graphite (`#0D0E12` / `#14161C`) and Porcelain (`#F5F5F7` / `#FFFFFF`) palettes, monochrome high-contrast primary CTAs (zero neon-blue glow), `0.0px` header-to-content alignment across `1920x1080` and `1440x900`, and zero TradingView chart watermarks.
   - Do NOT re-introduce developer-only "Upstream Sync Matrix" UI panels into the trading frontend; upstream sync belongs in `scripts/sync_upstream.{ps1,sh}` and CI.
4. **No Test-Only Production Branches**:
   - Never weaken, skip, or delete existing tests just to get a green run. Fix the underlying bug and preserve all regression guards.

---

## 3. Environment & Cross-Platform Rules

- **Backend (`backend/`)**: Managed strictly by `uv` (`backend/.venv`). Always run Python commands from `backend/` via `uv run ...` (never create a root `.venv`). `nautilus-trader` is installed via pre-built wheel (`no-build-package = ["nautilus-trader"]`).
- **Frontend (`frontend/`)**: Managed by `pnpm`. On **Windows PowerShell 5.1**, execution policy blocks `.ps1` shims — always invoke `pnpm.cmd`, `npm.cmd`, `npx.cmd`, and launch scripts with `powershell -NoProfile -ExecutionPolicy Bypass -File ...`. Never use `&&` in Windows PowerShell 5.1 scripts (use `;` and check `$LASTEXITCODE`).
- **Portable Paths**: Use `pathlib.Path` in Python and cross-platform path helpers; never hardcode machine-local drive letters or user home paths.

---

## 4. Antigravity Project Customizations

Project-scoped skills are auto-discovered under `.agents/skills/`:
- `winquant-upstream-sync`: Upgrading `nautilus-trader` v2 wheel and fixing contract diffs in `compat/`.
- `winquant-strategy-dev`: Designing, backtesting (incl. 2x fee/slippage stress test), and registering new strategies.
- `winquant-ui-qa`: Multi-viewport (`1920x1080` Dark/Light + `1440x900` Dark + EN) visual & DOM alignment audit.
- `winquant-release-check`: Full pre-commit / pre-release validation and secrets hygiene gate.

An optional `PreToolUse` secret-guard hook template is shipped at `.agents/hooks.json` (`"enabled": false` by default). Set `"enabled": true` to actively block accidental edits or commits touching `.env`, `secrets.enc`, or private keys.

---

## 5. Verification Gates (Required Before Any Commit / PR)

Run all relevant checks locally before considering a change complete:

```powershell
# Backend (from backend/)
uv run ruff check src tests
uv run pytest -v

# Frontend (from frontend/)
pnpm.cmd typecheck
pnpm.cmd test
pnpm.cmd build
```

---

## 6. Git, Licensing & Public Interaction Rules

- **Branching**: `main` tracks verified stable releases; `develop` is the default integration branch for active feature work (`feat/*`, `fix/*`, `perf/*`, `docs/*`, `chore/*`).
- **Commit Messages**: Use concise Conventional Commits (`feat(strategies): ...`, `fix(ui): ...`, `chore(ci): ...`).
- **Safety**: NEVER commit, amend, force-push, tag, or modify remote GitHub state unless explicitly requested by the user.
- **License**: Distributed under the **PolyForm Noncommercial License 1.0.0** (`LICENSE`). Keep `THIRD_PARTY_NOTICES.md` accurate whenever adding or updating major dependencies (especially LGPL-3.0 `nautilus-trader`).
