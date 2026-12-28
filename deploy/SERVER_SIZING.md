# Nautilus Quant Studio 生产服务器选型、延迟调优与安全加固指南

> 适用版本：NautilusTrader v2（Rust 原生内核 + PyO3）+ Nautilus Quant Studio  
> 推荐基准操作系统：**Ubuntu 24.04 LTS (Noble Numbat) x86_64**（Linux Kernel 6.8+，glibc 2.39，可直接安装 `nautilus_trader` v2 官方 `manylinux` 预编译 Wheel，**零 Rust 编译**）。

---

## 1. 三档生产硬件配置与资源预算

NautilusTrader v2 采用**单线程确定性核心事件循环（Core Event Loop）+ 多线程 Tokio 异步网络 I/O（`NAUTILUS_WORKER_THREADS`）**架构。生产环境中必须将 `nt-engine`（独立 `LiveNode.run()` 进程）与 `nt-api`（FastAPI 控制台）、`Redis 8`、`PostgreSQL 18` 和重型历史回测任务做好资源隔离。

### 1.1 三档配置总览对比

| 规格档位 | 适用场景 | CPU / 内存 | 磁盘（NVMe） | 推荐云实例（AWS Tokyo） | 建议并行规模 | 预估月成本（按需 / 1年 Savings Plan） |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Tier 1：入门验证档** | Testnet/Demo 联调、单策略小资金实盘（低频 15m/1h/4h） | **2 vCPU / 4 GB RAM** | 40 GB gp3 NVMe（3,000 IOPS / 125 MB/s） | `t3.medium` 或 `c7i-flex.large` | 1–2 策略，1–3 交易对，仅 K 线/BBO | **$32–$45 / 月**（1年承诺约 **$21–$29 / 月**） |
| **Tier 2：主力实盘推荐档** | **24/7 双策略实盘**（现货/永续基差套利 + 趋势突破）+ Web 监控 + 审计库 | **4 vCPU / 8–16 GB RAM** | 100 GB gp3 NVMe（3,000–6,000 IOPS / 250 MB/s） | `c7i.xlarge`（4C8G）或 **`m7i.xlarge`（4C16G，推荐）** | 2–6 策略，3–10 交易对，现货 SBE + 永续 WS | **4C8G：$135–$155 / 月**<br>**4C16G：$170–$195 / 月**<br>（1年承诺约 **$90–$130 / 月**） |
| **Tier 3：高频多节点档** | 多策略矩阵、全档 L2 盘口深度、高频做市/套利、独立回测隔离 | **8 vCPU / 32 GB RAM**（或 4C8G 实盘 + 独立研究节点） | 300–500 GB gp3 NVMe（6,000–10,000 IOPS / 500 MB/s） | `m7i.2xlarge`（8C32G）或 `c7i.2xlarge`（8C16G 实盘） | 10+ 策略，10–30+ 交易对，L2 盘口 + 大规模 Parquet ETL | **$340–$420 / 月**（1年承诺约 **$220–$275 / 月**） |

> [!WARNING]
> **切勿在 Tier 1 (2C4G) 上与实盘同时跑大规模回测！**  
> 历史多月 Tick/分钟级回测（`BacktestEngine` 子进程）会瞬间拉满单核 CPU 并消耗 1.5–4 GB 内存。若必须在单台主机同时运行实盘和定时回测/ETL，请直接选择 **Tier 2 (4C16G)** 或将回测/ETL 放在本地工作站/独立研究机执行。

---

### 1.2 分档详细 CPU / RAM / NVMe IOPS 预算

#### Tier 1：入门验证档（2C / 4 GB RAM / 40 GB gp3）
- **CPU 分配**：Core 0 处理 Linux 内核中断 + `nt-api` + `Caddy` + `PostgreSQL`；Core 1 主供 `nt-engine`（设置 `NAUTILUS_WORKER_THREADS=1` 或 `2`）。
- **内存预算（总计 4,096 MB）**：
  - Ubuntu 24.04 + systemd + chrony：~420 MB
  - `nt-engine`（LiveNode，1–3 交易对，15 分钟定时 purge 已关闭订单/持仓）：~650–850 MB
  - `nt-api`（FastAPI + Uvicorn 单 worker + 100ms WS Hub）：~260–340 MB
  - `Redis 8`（`--maxmemory 512mb --maxmemory-policy noeviction` + AOF）：~560 MB
  - `PostgreSQL 18`（`shared_buffers=384MB`, `work_mem=8MB`, `max_connections=40`）：~520 MB
  - `Caddy 2`（HTTPS 反向代理）：~50 MB
  - **OS Page Cache 与安全余量**：~1,300 MB（防止 OOM Killer 误杀 `nt-engine`）
- **存储与 IOPS**：40 GB gp3（3,000 IOPS / 125 MB/s），足敷 Redis AOF `everysec` 与日均 < 200 MB 审计日志；Parquet 历史数据建议保留近 3–6 个月。
- **补充成本参考**：若仅用于 Testnet 长期验证，AWS Lightsail Tokyo 4 GB（~$24/月）或 Vultr Tokyo High Frequency 2C4G（~$28/月）可作为低成本过渡，但正式实盘优先选 **AWS EC2 `c7i`/`m7i`**（独享物理超线程 + 稳定低抖动网络 + 免费绑定 EIP）。

#### Tier 2：主力实盘推荐档（4C / 8–16 GB RAM / 100 GB gp3）— **最推荐**
- **CPU 拓扑建议（4 核严格分工）**：
  - Core 0：Linux 内核、网卡软中断（IRQ）、`Caddy`、`chrony`、`nt-watchdog`
  - Core 1：`nt-engine` 核心事件循环与策略回调（单线程低抖动）
  - Core 2：`nt-engine` Tokio 异步 I/O 线程池（`NAUTILUS_WORKER_THREADS=2`）+ `Redis 8`
  - Core 3：`PostgreSQL 18` + `nt-api`（FastAPI/WebSocket）+ 轻量级定时 ETL
- **内存预算（以 4C16G `m7i.xlarge` 为例，总计 16,384 MB；括号内为 4C8G `c7i.xlarge` 配置）**：
  - Ubuntu 24.04 + 系统守护进程：~550 MB
  - `nt-engine`（双策略：现货/永续基差套利 + 波动率突破，3–10 交易对）：~1.2–2.0 GB（4C8G：~1.2 GB）
  - `nt-api`（FastAPI + Uvicorn + 临时回测 API 控制面）：~400–600 MB
  - `Redis 8`（Cache + MessageBus Streams `autotrim_mins=30`）：`maxmemory 1536mb`（4C8G：`768mb`）
  - `PostgreSQL 18`（订单/成交/资金费率/风控审计账本）：`shared_buffers=2GB`（4C8G：`1GB`），总占用 ~2.8 GB（4C8G：~1.5 GB）
  - 独立子进程回测瞬时峰值预留：~2.5–4.0 GB（4C8G 建议在本地跑回测，实盘机仅留作缓冲）
  - **OS Page Cache（加速 Parquet 读取）与安全余量**：~5–6 GB（4C8G：~2.5 GB）
- **存储与 IOPS**：100 GB gp3 NVMe（建议配置 **4,000–6,000 IOPS / 250 MB/s**），轻松支撑 Redis AOF fsync、Postgres WAL 写入、Parquet Catalog 增量写入与日志轮转，避免磁盘写延迟传导至事件循环。

#### Tier 3：高频多节点档（8C / 32 GB RAM / 300–500 GB gp3）
- **适用场景**：同时运行 10+ 策略实例、订阅 10–30+ 交易对 L2 订单簿增量、开启 Binance Spot SBE 二进制行情流、长期留存多年度 Parquet Tick/Bar 数据与高频 Postgres 分区表。
- **架构建议**：
  - **单机隔离模式（`m7i.2xlarge`, 8C32G）**：通过 systemd `AllowedCPUs=1-3` 或 Docker `cpuset` 将 `nt-engine` 独占绑定至物理核 1–3（`NAUTILUS_WORKER_THREADS=4`），将回测子进程限制在核 5–7（`nice -n 10` / `taskset`），彻底消除 CPU 抢占。
  - **物理多节点分离模式（最高可靠性）**：1 台 `c7i.xlarge`（4C8G，纯 `nt-engine` + `Redis`）部署在 AWS Tokyo 主交易区；1 台 `m7i.xlarge`（4C16G，负责 `nt-api` + `PostgreSQL` + `Parquet` 历史 ETL + 回测研究），通过 VPC 私有子网互联。
- **内存与存储预算（32 GB）**：`nt-engine` 3–5 GB + `Redis 8` 4–6 GB + `PostgreSQL 18`（`shared_buffers=8GB`）~10 GB + 回测/ETL 弹性池 8 GB + Page Cache 余量 4–6 GB；300–500 GB gp3（6,000–10,000 IOPS / 500 MB/s）。

---

## 2. 地域与网络延迟分析（为什么 AWS Tokyo 吊打异地高配机）

Binance 现货（Spot）与 U 本位永续（USD-M Futures）核心撮合引擎、低延迟 REST/WS 接入点及 Spot SBE 二进制行情服务均高度集中部署在 **AWS 东京区域（`ap-northeast-1`）**。

### 2.1 各地域至 Binance 实测 RTT 延迟对比

| 服务器地域 | 至 Binance Spot / USD-M 典型 TCP/WS RTT | 抖动（P99 Jitter） | Spot SBE 适配性 | 适用评价 |
| :--- | :--- | :--- | :--- | :--- |
| **AWS Tokyo (`ap-northeast-1`)** | **~1 – 5 ms**（同区域优质 AZ 可达 1–2 ms） | 极低（< 2 ms） | **最佳**（强烈推荐） | **绝对首选**：基差套利双腿对齐与 Post-Only 挂单排队优势最大 |
| **AWS Singapore (`ap-southeast-1`)** | **~65 – 85 ms** | 低（5–12 ms） | 可用，但优势衰减 | **次选备灾区**：适合 15m/1h/4h 趋势突破策略，或同时接入东南亚所 |
| **AWS Hong Kong (`ap-east-1`)** | ~45 – 65 ms | 中 | 注意区域合规限制 | 不建议主选（需留意交易所 IP 地区政策） |
| **欧洲 Frankfurt (`eu-central-1`)** | ~220 – 260 ms | 中高（15–40 ms） | 不推荐 | 仅适合超低频日线策略，套利腿滑点风险高 |
| **美国东部 (`us-east-1`)** | ~150 – 185 ms | 中高 | **禁止**（Binance 全球站屏蔽美国 IP） | **不可用于 Binance.com 全球站** |
| **中国大陆 VPS + 代理中转** | ~60 – 180 ms+ | **极高（断流/丢包/代理重启）** | 不可靠 | **严禁实盘**：断线重连与代理抖动会导致撤单/补腿失败 |

### 2.2 为什么「东京 4C8G（2 ms）」完胜「异地 8C32G（150 ms）」

1. **基差套利双腿瘸腿风险（Legging Risk）**：`FundingBasisCarryStrategy` 在现货腿成交后需毫秒级向永续腿发出 IOC 对冲单。2 ms RTT 下单程仅 1 ms，盘口变动概率极低；150 ms RTT 下盘口可能已滑移 3–8 bps，直接吞噬整周资金费率收益。
2. **Post-Only 挂单队列优先级与逆向选择**：在 1–5 ms 延迟下，挂单被撤单重挂或抢占盘口一档的响应速度比异地快 30–100 倍，大幅降低在剧烈行情中被“穿仓式扫单”的逆向选择损耗。
3. **WS Trading API 与 Spot SBE 收益最大化**：NautilusTrader v2 支持 Binance WebSocket 下单（`use_ws_trading=True`）及现货 SBE 二进制流（`spot_market_data_mode=Sbe`），这些微秒/毫秒级优化在 1–5 ms 物理链路上才能发挥完整价值，而在 150 ms 跨洋链路上完全被光速传播延迟淹没。
4. **合规提醒**：部署前请确认所选 AWS 东京/新加坡 EIP 未被 Binance 风控地区封锁，并优先申请 **AWS 独立弹性公网 IP（Elastic IP, EIP）** 绑定到实例，切勿使用随时变化的临时公网 IP。

---

## 3. Linux 内核与运行时调优清单（Ubuntu 24.04 LTS）

### 3.1 Python / Rust 运行时参数

1. **启用 `uvloop`（Linux 生产标配）**：
   - 本项目 `studio/backend/pyproject.toml` 已内置 `prod` 扩展组（包含 `uvloop` 与 `asyncpg`）。生产环境同步依赖时务必执行：
     ```bash
     cd /opt/winquant/backend
     uv sync --frozen --no-dev --extra prod
     ```
   - `uvicorn[standard]` 检测到 `uvloop` 与 `httptools` 后会自动启用高性能事件循环，降低 API 与 100ms WebSocket 聚合推送的 CPU 占用。
2. **精确限制 `NAUTILUS_WORKER_THREADS`**：
   - 参考上游 `crates/common/src/live/runtime.rs`：若未设置 `NAUTILUS_WORKER_THREADS`，Tokio 默认按主机全部逻辑 CPU 核心数创建工作线程。
   - **生产建议**：
     - Tier 1 (2C4G)：`NAUTILUS_WORKER_THREADS=2`
     - Tier 2 (4C8G / 4C16G)：`NAUTILUS_WORKER_THREADS=2`（多策略高吞吐可设为 `3`）
     - Tier 3 (8C32G)：`NAUTILUS_WORKER_THREADS=4`
   - 避免 Tokio 线程池过度膨胀，确保 Nautilus 确定性主事件循环线程与 Postgres/Redis 拥有稳定 CPU 时间片。
3. **优雅停机时间窗对齐（防止未完成撤单被强杀）**：
   - `LiveNode` 停止时会经历 `delay_post_stop_secs`（默认 10s）与 `timeout_disconnection` 处理残余回报，再执行 `node.dispose()`。
   - 因此容器层必须设置 `STOPSIGNAL SIGTERM` + `stop_grace_period: 30s`，systemd 单元必须设置 `TimeoutStopSec=45`，保证任何停机或重启都能完整执行撤单、状态落盘与连接释放。

### 3.2 文件描述符上限（`ulimit -n`）

WebSocket 连接、HTTP 连接池、Parquet 文件句柄、Redis/Postgres 连接与日志句柄需要足够高的 FD 限额（至少 `65536`）：

```bash
sudo tee /etc/security/limits.d/99-nautilus.conf <<'EOF'
nautilus soft nofile 65536
nautilus hard nofile 65536
root     soft nofile 65536
root     hard nofile 65536
EOF
```

systemd 服务同时在单元中显式声明 `LimitNOFILE=65536`；Docker Compose 服务显式声明 `ulimits.nofile: 65536`。验证命令：`su - nautilus -c "ulimit -n"`。

### 3.3 TCP 低延迟与保活内核参数（`/etc/sysctl.d/99-nautilus-studio.conf`）

> 注：应用层 `TCP_NODELAY` 由 Rust `tokio-tungstenite` / `reqwest` 及 Python `uvicorn` 默认开启，内核层配合 BBR、快速保活与充足缓冲区以防止长连接静默假死（Silent Half-Open Socket）。

```bash
sudo tee /etc/sysctl.d/99-nautilus-studio.conf <<'EOF'
# --- TCP 低延迟与拥塞控制 ---
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
net.ipv4.tcp_low_latency = 1
net.ipv4.tcp_slow_start_after_idle = 0
net.ipv4.tcp_tw_reuse = 1

# --- 快速检测 WebSocket / Exchange 长连接断链 ---
net.ipv4.tcp_keepalive_time = 60
net.ipv4.tcp_keepalive_intvl = 10
net.ipv4.tcp_keepalive_probes = 6

# --- Socket 队列与收发缓冲区 ---
net.core.somaxconn = 4096
net.core.netdev_max_backlog = 8192
net.core.rmem_max = 16777216
net.core.wmem_max = 16777216
net.ipv4.tcp_rmem = 4096 87380 16777216
net.ipv4.tcp_wmem = 4096 65536 16777216

# --- 内存与 Redis 持久化安全 ---
vm.swappiness = 1
vm.overcommit_memory = 1
EOF

sudo sysctl --system
```

### 3.4 高精度时间同步（`chrony` NTP）

Binance 签名请求严格校验时间戳（默认 `recvWindow=5000ms`），时钟漂移超限会触发 `-1021 Timestamp for this request is outside of the recvWindow` 拒单，并污染 K 线/成交纳秒对账时间戳。

```bash
sudo apt-get update && sudo apt-get install -y chrony

# 若部署在 AWS EC2，务必优先使用 AWS 链路本地硬件原子钟（亚毫秒精度，零公网抖动）
sudo sed -i '1i server 169.254.169.123 prefer iburst minpoll 4 maxpoll 4' /etc/chrony/chrony.conf
sudo systemctl enable --now chrony
sudo systemctl restart chrony

# 验证同步精度（System time 偏差应 < 0.001 seconds）
chronyc tracking
chronyc sources -v
```

### 3.5 Swap 安全与透明大页（THP）

1. **Swap 策略**：实盘节点**不要将 `swappiness` 保持在默认 60**（高频内存换出会导致数秒级 STW 延迟尖刺）。建议设置 `vm.swappiness=1` 并仅挂载 **2 GB NVMe 应急 Swap**（防止偶发峰值直接 OOM），同时配置 `vm.overcommit_memory=1` 保障 Redis AOF 重写 `fork()` 不失败。
   ```bash
   sudo fallocate -l 2G /swapfile
   sudo chmod 600 /swapfile
   sudo mkswap /swapfile
   sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   ```
2. **禁用 Redis 透明大页（THP）延迟抖动**：
   ```bash
   echo madvise | sudo tee /sys/kernel/mm/transparent_hugepage/enabled
   echo madvise | sudo tee /sys/kernel/mm/transparent_hugepage/defrag
   ```

---

## 4. 实盘安全加固核对清单（Security Hardening Checklist）

> [!CAUTION]
> 实盘系统管理真实加密资产。**上线前必须逐条完成并签核以下全部安全项，缺一不可。**

### 4.1 Binance API 密钥与固定 EIP 白名单

- [ ] **绑定固定静态 EIP**：在 AWS VPC 为交易主机分配并绑定独立 Elastic IP，在终端执行 `curl -4 ifconfig.me` 确认出口 IP 固定不变。
- [ ] **开启严格 IP 访问限制**：在 Binance API 管理后台选择 **「仅限受信任 IP 访问（Restrict access to trusted IPs only）」**，**仅填入该单台实盘主机的静态 EIP**（注：不绑 IP 的 API Key 不仅极高危，且 Binance 会在 90 天后自动失效）。
- [ ] **严禁开启提现与划转权限**：
  - 允许：`Enable Reading`、`Enable Spot & Margin Trading`、`Enable Futures`
  - **严格关闭**：`Enable Withdrawals`（提现）、`Permits Universal Transfer`（万向划转）、`Enable Margin Loan, Repay & Transfer`
- [ ] **使用 Studio 内置安全自检**：在 Web UI「系统运维」页点击 **「测试连通性与提现权限检测」**（`POST /api/v1/ops/credentials/test`），确认返回 `withdraw_permission_warning: false` 且延迟处于预期区间。
- [ ] **推荐 Ed25519 API 密钥**：若开启 Binance Spot SBE 二进制行情流并追求更低签名开销，优先在 Binance 生成 **Ed25519** 类型密钥。
- [ ] **分账户风控隔离**：使用 Binance **子账户（Sub-Account）** 专户专用运行量化策略，仅转入策略预算资金，与主冷钱包物理隔离。

### 4.2 Fernet 密钥保险库与文件权限隔离

Nautilus Quant Studio 使用 `cryptography.fernet.Fernet`（AES-128-CBC + HMAC-SHA256）加密保存交易所 API 密钥与告警 Webhook 至 `studio/data/secrets.enc`。

- [ ] **专用低权限系统用户**：创建无登录 Shell 的专用用户 `nautilus` 运行服务（容器内使用 UID `10001`）：
  ```bash
  sudo useradd --system --create-home --home-dir /home/nautilus --shell /usr/sbin/nologin nautilus
  ```
- [ ] **严格限制密钥与环境文件权限为 `600`（目录 `700` / `750`）**：
  ```bash
  sudo chown -R nautilus:nautilus /opt/winquant/data /opt/winquant/backend/.env
  sudo chmod 700 /opt/winquant/data
  sudo chmod 600 /opt/winquant/data/.vault.key \
                 /opt/winquant/data/secrets.enc \
                 /opt/winquant/backend/.env
  ```
- [ ] **密钥离线冷备**：将 `.vault.key`（或环境变量 `STUDIO_VAULT_KEY`）与 `STUDIO_API_TOKEN` 备份到离线密码管理器（如 1Password / KeePassXC），**严禁写入 Git、Docker 镜像层或聊天记录**。
- [ ] **强随机 API Token**：生产模式（`STUDIO_MODE=production`）强制校验 Bearer Token，请使用高熵随机密钥：
  ```bash
  openssl rand -hex 32
  ```

### 4.3 网络零暴露：Tailscale / WireGuard 私有访问 Web 控制台

**绝对禁止将 FastAPI（`:28471`）、Redis（`:6379`）、PostgreSQL（`:5432`）或裸奔的 HTTP 控制台端口暴露到公网 `0.0.0.0/0`！**

推荐采用 **Tailscale（基于 WireGuard 的零配置内网穿透）+ Caddy HTTPS** 访问 Web 控制台：

1. **在服务器与个人电脑/手机安装 Tailscale**：
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up --ssh=false
   tailscale ip -4   # 记录分配的私有 IP，例如 100.88.12.34
   ```
2. **绑定 Caddy 仅监听 Tailscale 私有 IP**（在 `studio/deploy/.env.prod` 中配置）：
   ```dotenv
   CADDY_BIND_IP=100.88.12.34
   STUDIO_DOMAIN=100.88.12.34
   ```
   如此一来，即使不开放任何 AWS Security Group 入站端口（除必要维护入口外），你也可以在连接 Tailscale 后直接通过加密通道访问控制台，彻底消除公网扫描与暴力破解面！
3. **AWS Security Group & UFW 防火墙基线**：
   ```bash
   sudo ufw default deny incoming
   sudo ufw default allow outgoing
   # 仅允许通过 Tailscale 网卡访问控制台与 SSH（确认 Tailscale 已连通再关闭公网 22！）
   sudo ufw allow in on tailscale0 to any port 443 proto tcp
   sudo ufw allow in on tailscale0 to any port 22 proto tcp
   # 如必须保留公网应急 SSH，请严格限定个人固定跳板机 IP
   # sudo ufw allow from <YOUR_STATIC_OFFICE_IP>/32 to any port 22 proto tcp
   sudo ufw enable
   sudo ufw status verbose
   ```
4. **禁用 SSH 密码与 Root 登录 + 自动更新策略**：
   - `/etc/ssh/sshd_config` 设置 `PermitRootLogin no`、`PasswordAuthentication no`。
   - 安装 `fail2ban` 保护 SSH。
   - 若启用 `unattended-upgrades`，**务必设置 `Unattended-Upgrade::Automatic-Reboot "false";`**，避免系统半夜自动重启中断持仓监控！

### 4.4 加密每日自动备份（PostgreSQL / SQLite + 密钥库）

建议每日 UTC 00:15 自动执行加密备份并同步至私有加密对象存储（如 AWS S3 开启 SSE-S3 / Block Public Access，开启 30 天生命周期管理）。

1. **安装加密与上传工具**：
   ```bash
   sudo apt-get install -y age awscli   # 或使用 gpg / rclone
   # 生成独立离线加密密钥对（将私钥妥善保存到离线密码库，服务器上仅放公钥！）
   age-keygen -o /tmp/backup-key.txt
   # 复制公钥 age1xxxx... 到脚本中，然后立即 shred -u /tmp/backup-key.txt
   ```
2. **创建每日备份脚本 `/usr/local/bin/nt-studio-backup.sh`**：
   ```bash
   #!/usr/bin/env bash
   set -euo pipefail

   TS="$(date -u +%Y%m%dT%H%M%SZ)"
   WORK_DIR="$(mktemp -d)"
   trap 'rm -rf "$WORK_DIR"' EXIT

   AGE_RECIPIENT="age1REPLACE_WITH_YOUR_PUBLIC_KEY"
   S3_BUCKET="s3://your-private-nt-studio-backups/daily"

   # 1. PostgreSQL 逻辑一致性备份（Docker Compose 模式）
   docker compose -f /opt/winquant/deploy/docker-compose.prod.yml \
     exec -T postgres pg_dump -U "${POSTGRES_USER:-nautilus}" -Fc "${POSTGRES_DB:-nautilus}" \
     > "${WORK_DIR}/postgres_${TS}.dump"

   # 若为 SQLite 本地模式，请改用在线一致快照（严禁直接 cp 正在写入的 WAL 文件）：
   # sqlite3 /opt/winquant/data/studio.db ".backup '${WORK_DIR}/studio_${TS}.db'"

   # 2. 打包加密后的 secrets.enc 与配置模板（不含明文 .vault.key！）
   tar -czf "${WORK_DIR}/studio_backup_${TS}.tar.gz" \
     -C "${WORK_DIR}" "postgres_${TS}.dump" \
     -C /opt/winquant/data secrets.enc

   # 3. 使用 age 公钥强加密（即使服务器或 S3 泄露，攻击者也无法解密）
   age -r "${AGE_RECIPIENT}" \
     -o "${WORK_DIR}/studio_backup_${TS}.tar.gz.age" \
     "${WORK_DIR}/studio_backup_${TS}.tar.gz"

   # 4. 上传至私有 S3（启用服务端加密）
   aws s3 cp "${WORK_DIR}/studio_backup_${TS}.tar.gz.age" \
     "${S3_BUCKET}/studio_backup_${TS}.tar.gz.age" \
     --sse AES256 --only-show-errors

   echo "[OK] Encrypted backup uploaded: studio_backup_${TS}.tar.gz.age"
   ```
3. **每月定期演练恢复**：备份未验证等于没有备份。每月至少在本地或 Testnet 实例执行一次 `age -d` + `pg_restore` 验证账本与策略配置可完整恢复。
