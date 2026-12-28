<div align="center">
  <img src="docs/assets/winquant-logo.png" alt="WinQuant Logo" width="88" height="88" style="border-radius: 20px;" />

  # 稳赢量化 · WinQuant

  **基于 NautilusTrader v2（Rust 原生内核 + PyO3）打造的 Binance 全自动量化交易工作台**

  *Apple Pro 级交易终端 · 双内置互补策略 · 反腐层无缝适配上游 · 实盘硬风控与 24/7 看护*

  [![CI](https://github.com/laolaoshiren/WinQuant/actions/workflows/ci.yml/badge.svg)](https://github.com/laolaoshiren/WinQuant/actions/workflows/ci.yml)
  [![Upstream Compat](https://github.com/laolaoshiren/WinQuant/actions/workflows/upstream-compat.yml/badge.svg)](https://github.com/laolaoshiren/WinQuant/actions/workflows/upstream-compat.yml)
  [![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-gold.svg)](LICENSE)
  [![Python 3.13+](https://img.shields.io/badge/Python-3.13%2B-blue.svg)](backend/pyproject.toml)
  [![React 19](https://img.shields.io/badge/React-19-61dafb.svg)](frontend/package.json)
</div>

---

## 视觉预览 · Showcase

> 采用 Apple Pro 深空石墨（`#0D0E12`）与苹果陶瓷浅色（`#F5F5F7`）双主题设计，支持纯中文（默认）与纯英文一键切换，全站宽屏 `0.0px` 边缘对齐。

| 首页总览（深色石墨主题 · 1920×1080） | 首页总览（苹果陶瓷浅色 · 1920×1080） |
| :---: | :---: |
| ![Overview Dark](docs/assets/overview-dark.png) | ![Overview Light](docs/assets/overview-light.png) |

| 实时行情与深度盘口 | 策略配置与一键回测 | 交易所加密绑定与安全清单 |
| :---: | :---: | :---: |
| ![Markets](docs/assets/markets-dark.png) | ![Strategies](docs/assets/strategies-dark.png) | ![Settings](docs/assets/settings-dark.png) |

---

## 核心特性 · Highlights

- **极速内核 & 零 Rust 编译**：直接通过 `uv` 拉取 `nautilus-trader` v2 官方预编译 Wheel，全仓仅通过反腐层 `backend/src/nt_studio/compat/nautilus.py` 导入上游符号（Ruff `TID251` + 每周 GitHub Actions 契约测试自动守卫），上游迭代无痛升级。
- **双核心内置自研策略**：
  1. **资金费套利（稳健中性）** (`FundingBasisCarryStrategy`)：Binance 现货多头 + USD-M 永续空头中性对冲，自动赚取每 8 小时资金费与基差回归收益，内置瘸腿保护与 Delta 漂移再平衡。
  2. **趋势突破（顺势波段）** (`AdaptiveRegimeBreakoutStrategy`)：结合 Rust 原生效率比（ER）、EMA 体制过滤、ATR 波动率定仓、硬止损、1.5R 保本与 Chandelier 追踪止损。
- **隔离回测与实盘安全**：
  - 独立 OS 子进程运行 `BacktestEngine`，支持一键自动拉取 Parquet 历史数据与 **2x 手续费/滑点压力测试**。
  - 严格遵循 **模拟盘 (`SANDBOX`) → 测试网 (`TESTNET`) → 小资金实盘 (`LIVE`)** 渐进上线闸门；切换环境绝不误触发实盘引擎启动。
  - API 密钥使用本地 Fernet 加密存储（`data/secrets.enc`），绝不明文回传前端，内置无提现权限核验、组合级硬风控熔断、Watchdog 进程看护与 Telegram / 飞书 / Webhook 告警。
- **Antigravity 原生工程化**：内置层级化 `AGENTS.md`、4 套项目专属工作流 Skill（`.agents/skills/`）、密钥防误提交 Hook 模板（`.agents/hooks.json`）以及完整 GitHub Actions CI/CD。

---

## 项目结构 · Repository Layout

```text
WinQuant/
├── backend/              # Python 3.13+ (uv), FastAPI + orjson, NautilusTrader v2 反腐层、双策略、子进程回测、风控与 Watchdog
├── frontend/             # React 19 + Vite 6 + Tailwind v4 + Zustand + TradingView Lightweight Charts v5 交易终端
├── deploy/               # Docker Compose 生产 5 服务栈、Dockerfile、Caddyfile、systemd 单元与服务器选型指南
├── scripts/              # Windows / Linux / macOS 环境检测、一键启动与上游兼容升级脚本
├── docs/assets/          # 品牌徽标与界面截图资源
├── .agents/              # Antigravity 项目专属 Skills 与可选安全 Hook
└── .github/              # CI、每周上游契约巡检、Tag 自动发布与 PR/Issue 模板
```

---

## 快速开始 · Quickstart

### 前置依赖
- **Python 3.13+** 与 **[uv](https://docs.astral.sh/uv/)**（无需安装 Rust 编译器）
- **Node.js 20+** 与 **pnpm 12+**

### Windows（PowerShell 5.1+）

```powershell
# 1. 克隆仓库
git clone https://github.com/laolaoshiren/WinQuant.git
cd WinQuant

# 2. 安装后端依赖（预编译 nautilus-trader wheel）
cd backend; uv sync

# 3. 安装前端依赖
cd ..\frontend; pnpm.cmd install

# 4. 环境自检 & 一键启动（默认冷门端口：前端 28472 / 后端 28471）
cd ..
powershell -ExecutionPolicy Bypass -File scripts\check_env.ps1
powershell -ExecutionPolicy Bypass -File scripts\dev_start.ps1
```

### Linux / macOS

```bash
git clone https://github.com/laolaoshiren/WinQuant.git
cd WinQuant
./scripts/dev_start.sh --auto-install
```

启动完成后打开浏览器访问：
- **Web 量化交易终端**：`http://127.0.0.1:28472`
- **FastAPI 后端与 OpenAPI**：`http://127.0.0.1:28471/docs`
- **实时遥测 WebSocket**：`ws://127.0.0.1:28471/ws/telemetry`

---

## 实盘上线四阶段核对清单 · Live Rollout Checklist

1. **模拟盘（`SANDBOX`，默认）**：零风险体验实时行情、双策略信号、风控触发与一键回测。
2. **测试网（`TESTNET`）**：在设置页绑定币安测试网 API，实测挂单/撤单、启动对账与紧急熔断（`KILL`）清仓。
3. **实盘密钥与风控红线核验**：
   - 在币安子账户 API 中**严格关闭提现权限（Enable Withdrawals = OFF）**，并绑定固定服务器公网 IP 白名单。
   - 核对最大回撤、单日亏损上限、最大杠杆与保证金安全垫，并测试 Telegram / 飞书告警触达。
4. **小资金灰度实盘（`LIVE`）**：首周使用小比例资金平稳验证成交与资金费账单后再逐步加仓。

---

## 上游 NautilusTrader 升级与契约自检

```powershell
# 预演检查（不修改 uv.lock / .venv）
powershell -ExecutionPolicy Bypass -File scripts\sync_upstream.ps1 -DryRun

# 正式升级 nautilus-trader wheel 并运行契约测试
powershell -ExecutionPolicy Bypass -File scripts\sync_upstream.ps1
```

若上游引入破坏性 API 变更，契约测试将精准定位差异，只需维护 `backend/src/nt_studio/compat/{nautilus.py,capabilities.py}` 即可恢复全绿。

---

## 生产部署 · Production Deployment

详见 **[服务器选型、延迟调优与安全加固指南](deploy/SERVER_SIZING.md)**，支持两种生产部署方式：
- **Docker Compose 5 服务生产栈**：`deploy/docker-compose.prod.yml`（`redis` + `postgres` + `nt-engine` + `nt-api` + `caddy` 自动 HTTPS）。
- **Ubuntu 24.04 裸机 + `systemd`**：`deploy/systemd/{nt-api,nt-engine,nt-watchdog}.service`。

---

## 开源许可与重要声明 · License & Disclaimer

### 非商业源码可见许可（PolyForm Noncommercial License 1.0.0）
本项目采用 **[PolyForm Noncommercial License 1.0.0](LICENSE)** 发布（详见 [NOTICE](NOTICE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）：
- **允许**：个人学习、学术研究、代码审阅与**非商业用途**的本地自用。
- **严禁**：未经作者书面商业授权，**禁止任何形式的商业化使用**，包括但不限于：直接或二次修改后售卖源码/成品、提供收费 SaaS 托管/代管/带单/信号服务、捆绑至付费课程/收费社群、或用于企业/基金的商业运营；同时禁止冒用 `稳赢量化` / `WinQuant` 品牌商标或抹除版权声明。
- 如需商业授权或企业定制合作，请通过 GitHub 联系作者。

### 金融与交易风险免责声明
> [!WARNING]
> 本软件按“现状（AS IS）”提供，仅供量化技术研究与工程参考，**不构成任何投资建议或收益承诺**。数字资产及衍生品交易具有极高风险，策略回测表现不代表未来实盘收益。使用者需自行承担配置、运行、网络异常、交易所故障及实盘盈亏的全部风险与法律责任。
