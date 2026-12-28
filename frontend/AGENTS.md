---
description: Frontend-specific Antigravity rules for WinQuant React 19 / Vite 6 / Apple Pro UI code.
---

# WinQuant Frontend (`frontend/`) Rules

- **Toolchain**: Use `pnpm.cmd` on Windows (`pnpm` on Linux/macOS). Run `pnpm.cmd typecheck`, `pnpm.cmd test`, and `pnpm.cmd build` before finishing any UI change.
- **Brand & Pure i18n**:
  - Chinese (`zh`, default): **`稳赢量化`** — pure Chinese throughout, zero English bilingual mashup subtitles.
  - English (`en`): **`WinQuant`** — pure English throughout (only the `中` language toggle contains CJK).
  - Always add new keys to BOTH `src/i18n/zh.ts` and `src/i18n/en.ts` together.
  - Logo asset is `/brand-logo.png` (keep `BrandLogo` and legacy alias `HelixLogo` exported from `src/components/icons/BrandIcons.tsx` unless refactoring all imports/tests).
- **Apple Pro Visual Standards**:
  - Preserve Dark Graphite (`#0D0E12` / `#14161C` / `#111318`) and Light Porcelain (`#F5F5F7` / `#FFFFFF`) tokens in `src/index.css`.
  - Keep `.btn-primary` monochrome high-contrast (white on dark, `#1D1D1F` on light); do NOT re-add glowing neon-blue buttons or rainbow background meshes.
  - Keep `<TopCommandBar />` and `<main>` inside the SAME scroll container (`AppShell.tsx`) with identical horizontal padding so `Math.abs(headerRight - contentRight) <= 1px` across both `1920x1080` and `1440x900`.
  - Use bundled `@fontsource-variable/inter` with `tabular-nums` (`.font-mono-num`) — NEVER link external Google Fonts CDNs.
  - Disable TradingView watermark (`attributionLogo: false`) on Lightweight Charts v5 instances and use `ResizeObserver` for responsive full-height charts.
- **Concurrency & Safety**:
  - Guard all market/data polling and symbol/interval switches with `AbortController`, monotonic request IDs, and `document.visibilityState` checks.
  - High-risk actions (Live switch, Kill Switch, Flatten) require explicit `ConfirmDialog` confirmation.
