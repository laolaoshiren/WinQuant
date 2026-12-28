# Third-Party Notices

WinQuant (稳赢量化) integrates and depends on open-source software packages installed
via standard package managers (`uv` / PyPI and `pnpm` / npm). All third-party
licenses remain in full effect for their respective components.

## Core Quant Engine Dependency

- **NautilusTrader** (`nautilus-trader`)
  - Upstream Repository: <https://github.com/nautechsystems/nautilus_trader>
  - License: **GNU Lesser General Public License v3.0 or later (LGPL-3.0-or-later)**
  - Usage: WinQuant dynamically imports unmodified pre-built `nautilus-trader`
    wheels exclusively through its anti-corruption facade
    (`backend/src/nt_studio/compat/nautilus.py`). Users are free to swap,
    upgrade, or debug `nautilus-trader` independently via `uv` in full
    accordance with LGPL-3.0 Section 4.

## Key Backend & Frontend Open-Source Libraries

| Package | License | Role |
| :--- | :--- | :--- |
| FastAPI / Starlette / Uvicorn | MIT / BSD-3-Clause | Control-plane REST & WebSocket API |
| Pydantic / pydantic-settings | MIT | Configuration & API schema validation |
| SQLAlchemy / aiosqlite / asyncpg | MIT / Apache-2.0 | Local SQLite WAL & production Postgres ledger |
| orjson | Apache-2.0 / MIT | High-throughput JSON serialization |
| cryptography (Fernet) | Apache-2.0 / BSD-3-Clause | Local encrypted exchange credentials vault |
| React / React DOM | MIT | Web terminal UI framework |
| Vite / Vitest / TypeScript | MIT / Apache-2.0 | Frontend build, HMR, and unit testing |
| Tailwind CSS | MIT | Utility-first styling engine |
| TradingView Lightweight Charts v5 | Apache-2.0 | Interactive K-line, equity & drawdown charting |
| Zustand / TanStack Table & Virtual | MIT | Client state and virtualized ledger tables |
| Lucide Icons / Inter Variable Font | ISC / SIL OFL 1.1 | Iconography and bundled tabular typography |
