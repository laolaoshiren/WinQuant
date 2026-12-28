## Summary

<!-- Briefly describe what this PR changes and why. -->

## Type of Change

- [ ] Feature (`feat`)
- [ ] Bug fix (`fix`)
- [ ] Strategy / Risk improvement
- [ ] UI / UX refinement
- [ ] Upstream `nautilus-trader` compat update
- [ ] Docs / CI / Chore

## Verification Checklist

- [ ] Backend Ruff lint passes (`cd backend && uv run ruff check src tests`, incl. `TID251`)
- [ ] Backend test suite passes (`cd backend && uv run pytest -v`)
- [ ] Frontend typecheck, tests & build pass (`cd frontend && pnpm typecheck && pnpm test && pnpm build`)
- [ ] No secrets, `.env`, `secrets.enc`, or local runtime data included
- [ ] UI changes verified in Dark & Light modes and pure `zh` / `en` i18n (if applicable)

## Risk & Safety Notes

<!-- If touching execution, risk guard, vault, or strategy sizing, explain how safety was verified in SANDBOX/TESTNET. -->
