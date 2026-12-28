---
name: winquant-ui-qa
description: >-
  Perform multi-viewport visual, DOM bounding-box alignment, palette harmony,
  pure i18n, and runtime console/network QA on the WinQuant frontend. Use after
  UI layout, styling, charting, or brand changes.
---

# WinQuant Multi-Viewport UI QA Checklist

## Required Viewports & Modes

Audit the live dev server (`http://127.0.0.1:28472/` with backend on `:28471`) across:
1. `1920x1080` — Chinese (`zh`) Dark Mode (all 5 routes: Overview, Markets, Strategies, Activity, Settings)
2. `1920x1080` — Chinese (`zh`) Light Mode (Overview + Settings)
3. `1440x900` — Chinese (`zh`) & English (`en`) Dark Mode (Overview + Markets)

## Acceptance Thresholds

- **Pixel Alignment**: `Math.abs(headerRight - contentRight) <= 1px` and `Math.abs(headerLeft - contentLeft) <= 1px` on every page, including scrollable pages.
- **Zero Voids & Flush Columns**:
  - Wide-screen width utilization >= 95% (no artificial narrow containers leaving unused right voids).
  - Adjacent Bento grid cards (`items-stretch`) share flush bottom edges (`<= 1px` delta) with no internal empty chasms (`< 40px` slack).
  - K-line chart fills its container cleanly via `ResizeObserver` with zero bottom gap and zero TradingView watermark (`attributionLogo: false`).
- **Typography & Brand**:
  - Sidebar renders `/brand-logo.png` sharply next to `稳赢量化` (`zh`) / `WinQuant` (`en`) with zero truncation.
  - Tabular Inter Variable numerals (zero slashed zeros, zero `-0.00%` negative-zero display).
  - Pure single-language text (`zh`: zero English mashup subtitles; `en`: zero Chinese leakage except the `中` language toggle).
- **Runtime & Automated Checks**:
  - `consoleErrors === 0`, `pageErrors === 0`, `httpErrors === 0`, `horizontalOverflow === false`.
  - Mode switches (`模拟 / 测试网 / 实盘`) NEVER auto-start the trading engine.
  - `pnpm.cmd typecheck`, `pnpm.cmd test`, and `pnpm.cmd build` all exit `0`.
