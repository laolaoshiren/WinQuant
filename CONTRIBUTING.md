# Contributing to WinQuant (稳赢量化)

Thank you for your interest in improving **WinQuant (稳赢量化)**!

## Before You Start

1. Read [LICENSE](LICENSE) (`PolyForm-Noncommercial-1.0.0`) and [NOTICE](NOTICE). By submitting a Pull Request, you agree that your contributions may be distributed under the project's license terms.
2. Read [AGENTS.md](AGENTS.md) (plus [backend/AGENTS.md](backend/AGENTS.md) and [frontend/AGENTS.md](frontend/AGENTS.md)) — these files define the project's core invariants and are automatically loaded by Antigravity and compatible AI coding agents.

## Local Development Setup

```powershell
# 1. Check Windows toolchain (or use bash on Linux/macOS)
powershell -ExecutionPolicy Bypass -File scripts/check_env.ps1

# 2. Install backend dependencies (pre-built nautilus-trader wheel; no Rust compiler needed)
cd backend && uv sync

# 3. Install frontend dependencies
cd ../frontend && pnpm install

# 4. Launch backend (:28471) + frontend (:28472)
powershell -ExecutionPolicy Bypass -File scripts/dev_start.ps1
```

## Branching & Commit Convention

- `main`: Stable, verified releases only.
- `develop`: Default integration branch — base your feature branches on `develop` and target `develop` in PRs.
- Branch names: `feat/<topic>`, `fix/<topic>`, `perf/<topic>`, `docs/<topic>`, `chore/<topic>`.
- Commits: Conventional Commits (`feat(strategies): ...`, `fix(ui): ...`, `chore(ci): ...`).

## Required Local Checks Before Opening a PR

```powershell
# Backend (from backend/)
uv run ruff check src tests
uv run pytest -v

# Frontend (from frontend/)
pnpm typecheck
pnpm test
pnpm build
```

> **Anti-Corruption Rule (`TID251`)**: Never import `nautilus_trader` directly outside `backend/src/nt_studio/compat/`. All new NautilusTrader symbols must be wrapped in `nt_studio/compat/nautilus.py` with matching assertions in `backend/tests/contract/test_upstream_compat.py`.

## Optional Pre-Commit Hooks

```bash
pip install pre-commit
pre-commit install
pre-commit run --all-files
```
