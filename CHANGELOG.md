# Changelog

All notable changes to **WinQuant (稳赢量化)** are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-29

### Added
- **Standalone WinQuant Repository & Engineering Foundation**:
  - Antigravity-native hierarchical rules (`AGENTS.md`, `backend/AGENTS.md`, `frontend/AGENTS.md`), 4 project skills (`.agents/skills/`), and optional secret-guard hook template (`.agents/hooks.json`).
  - GitHub Actions CI (`ci.yml`), weekly upstream `nautilus-trader` contract monitor (`upstream-compat.yml`), tag-based release automation (`release.yml`), Dependabot, pre-commit config, and PR/Issue templates.
  - Source-available noncommercial licensing (`PolyForm-Noncommercial-1.0.0`), `NOTICE`, `THIRD_PARTY_NOTICES.md`, `SECURITY.md`, and `CONTRIBUTING.md`.
- **NautilusTrader v2 Anti-Corruption Backend (`backend/`)**:
  - Isolated `nt_studio.compat` facade (Ruff `TID251` enforced) wrapping pre-built `nautilus-trader` v2 wheels without local Rust builds.
  - Two built-in strategies: `FundingBasisCarryStrategy` (spot + USD-M perp neutral carry) and `AdaptiveRegimeBreakoutStrategy` (regime-filtered ATR breakout).
  - Isolated subprocess `BacktestEngine` runner with automatic Parquet ETL and 2x fee/slippage stress testing.
  - Fernet-encrypted credentials vault (`data/secrets.enc`), safe non-starting environment switcher (`POST /api/v1/system/environment`), portfolio risk guard, external watchdog, and Telegram/Feishu/Webhook alerts.
  - FastAPI + `orjson` + SQLite WAL / PostgreSQL control plane (`:28471`) with 100ms coalesced `/ws/telemetry`.
- **Apple Pro Web Trading Terminal (`frontend/`)**:
  - Bespoke **稳赢量化 / WinQuant** branding with brushed champagne-gold & titanium geometric `W` crest (`/brand-logo.png`).
  - Pure single-language i18n (`zh` default + `en`), Apple Pro Graphite Dark & Porcelain Light themes, `0.0px` full-fluid Bento layout alignment across `1920x1080` and `1440x900`, watermark-free TradingView Lightweight Charts v5, and bundled `Inter Variable` tabular numerals.
- **Production Deployment (`deploy/` & `scripts/`)**:
  - Docker Compose 5-service stack (`redis`, `postgres`, `nt-engine`, `nt-api`, `caddy`), Linux `systemd` units, `SERVER_SIZING.md`, and cross-platform Windows/Linux/macOS launch & upstream sync scripts.
