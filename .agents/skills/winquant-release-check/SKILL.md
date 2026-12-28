---
name: winquant-release-check
description: >-
  Execute the full pre-commit and pre-release quality, security, secrets
  hygiene, and build verification gate for WinQuant before committing, opening
  a pull request, or tagging a release.
---

# WinQuant Pre-Commit & Release Gate

Run every check below from the repository root and confirm zero failures before committing or cutting a release tag.

## 1. Backend Quality & Tests

```powershell
Set-Location backend
uv run ruff check src tests
uv run pytest -v
```

Verify:
- `TID251` passes (no direct `nautilus_trader` imports outside `compat/`).
- All contract, integration, and unit tests pass.

## 2. Frontend Quality & Production Build

```powershell
Set-Location frontend
pnpm.cmd typecheck
pnpm.cmd test
pnpm.cmd build
```

Verify:
- `0` TypeScript errors, all Vitest suites green, and `dist/` builds cleanly.

## 3. Secrets & Hygiene Audit

Check staged and tracked files to guarantee ZERO leakage:
- No `.env` (only `.env.example`), no `secrets.enc`, no `.vault.key`, no `*.db*`, no `data/catalog/*`, no `.venv/`, no `node_modules/`.
- No hardcoded API keys, tokens, personal local paths (`C:\Users\<user>\...`, `D:\workspace\...`), or private keys.

```powershell
git status --short
git diff --cached --stat
```

## 4. Release Tagging (Maintainers Only)

1. Update `CHANGELOG.md` and bump version in `backend/pyproject.toml` and `frontend/package.json`.
2. Ensure `main` CI is green.
3. Only when explicitly requested by the maintainer: create annotated tag `vX.Y.Z` and push to trigger `.github/workflows/release.yml`.
