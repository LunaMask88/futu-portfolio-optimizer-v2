# Futu Portfolio Optimizer V2

基于制度感知（Regime-Aware）的量化组合优化系统，专为富途 OpenAPI 设计。
系统每日自动运行 Walk-Forward 回测，融合 7 种配置策略 + 制度集成，输出当日最优持仓建议。

---

## 核心特性

- **制度集成（Regime Ensemble）**：实时检测牛市 / 熊市 / 震荡 / 高波动 4 种制度状态，动态调整 7 种策略的混合权重，实现熊市保护与牛市增值
- **Walk-Forward 回测**：严格训练 / 测试分离，无未来数据泄漏，含交易成本
- **7 大配置策略**：最大分散化、收缩最大分散、HRP 层次风险平价、风险平价、最小波动、反转分散化、横截面动量
- **全自动化**：macOS launchd 定时任务，每日 09:00 自动优化 + 更新 Excel 持仓表
- **多模块输出**：每日 Excel 持仓报表 / 月度 Word 研究报告 / 高股息低波动子模型 / 产品展示网站

---

## 文件结构

```
Futu Portfolio Optimizer V2/
│
├── 核心模块
│   ├── config_v2.py              # 全局参数配置（风险目标、策略权重、制度阈值等）
│   ├── data_v2.py                # 数据下载、流动性过滤、因子计算
│   ├── strategies_v2.py          # 7 种配置策略实现
│   ├── backtest_v2.py            # Walk-Forward 回测引擎
│   ├── optimizer_v2.py           # 制度集成优化器（每日核心）
│   └── daily_record.py           # 每日主程序：优化 → Excel 持仓报表
│
├── 月度报告
│   ├── monthly_report.py         # 月度综合回测报告（每月1日自动运行）
│   └── plot_strategy_equity.py   # 策略净值曲线图生成
│
├── 数据交付（tier_delivery.py）
│   ├── deliver_daily()           # 每日推送：tier1 制度数据 → CF KV + 本地 delivery/
│   ├── deliver_monthly()         # 月度推送：tier1 Top5 + tier3 月报/净值图 → CF KV + 本地
│   └── delivery/
│       ├── tier1_free/           # 制度 JSON + monthly_top5 JSON + nav_chart_data.js
│       ├── tier2_pro/            # 完整每日仓位信号 JSON
│       └── tier3_inst/           # 月度 Excel 报告 + 净值图 + 港股模型 Word 报告
│
├── 高股息低波动子模型
│   └── high_dividend_low_vol/
│       ├── daily_review.py       # 每日20:00 港股高股息模型复盘
│       ├── build_excel_v2.py     # Excel 报表生成（V2 当前版本）
│       ├── populate_stocks_v2.py # 股票池更新（V2 当前版本）
│       ├── score_rank.py         # 综合评分排名
│       ├── backtest.py           # 子模型回测
│       └── build_word.py         # Word 研究报告生成
│
├── Alpha Picks Tracker
│   └── alpha_picks_tracker/      # Futu Alpha 选股跟踪（浏览器自动化）
│
├── 自动化脚本
│   ├── run_daily_v2.sh           # 每日定时脚本（周一~五 09:00）
│   ├── run_monthly_v2.sh         # 月度回测脚本（每月1日 10:05）
│   ├── com.user.sp500v2.plist    # launchd 日任务配置
│   └── com.user.sp500v2monthly.plist  # launchd 月任务配置
│
├── 产品网站（Cloudflare Pages）
│   ├── website/index.html        # 产品展示单页应用（简/繁/EN）
│   ├── website/tier1.html        # 免费版仪表盘（Magic Link 登录 + 制度/Top5 饼图）
│   ├── website/chart_data.js     # 10年回测净值数据（自动生成）
│   ├── website/generate_nav.py   # 生成 chart_data.js
│   └── website/functions/api/    # Cloudflare Pages Functions（无服务器后端）
│       ├── auth-send.js          # POST /api/auth-send   — 发送 Magic Link（Resend）
│       ├── auth-verify.js        # POST /api/auth-verify — 验证 token → 返回 session
│       ├── tier1-data.js         # GET  /api/tier1-data  — 返回 KV 制度+持仓数据
│       └── logout.js             # POST /api/logout      — 清除 session
│
├── Cloudflare 配置
│   └── wrangler.toml             # Pages 项目名 + KV 命名空间绑定（TIER1_KV）
│
├── 销售材料
│   └── sales_materials/
│       ├── 01_onepager.html      # A4 单页介绍（可打印）
│       ├── 02_pitch_deck.html    # 8页演示文稿
│       └── 03_performance_report.html  # 机构风格业绩报告
│
└── 主要输出文件
    ├── daily_positions.xlsx      # 每日持仓报表（版本控制）
    ├── monthly_report_YYYYMM.xlsx
    └── run_history_v2/           # 运行日志 + 制度切换记录
```

---

## 安装与环境配置

**Python 版本**：3.11+（开发环境：3.14）

```bash
pip3 install -r requirements.txt

# Playwright 还需额外安装浏览器内核（仅 alpha_picks_tracker 需要）
python3 -m playwright install chromium
```

**富途 OpenAPI**：需在本机运行 Futu OpenD（桌面客户端或守护进程），系统通过本地 API 获取实时行情。

---

## 自动化调度

| 时间 | 任务 | plist |
|------|------|-------|
| 每日 08:00 | Alpha Picks 追踪（Futu 网页数据采集） | com.alphapicks.tracker.plist |
| 每日 09:00 | 日度优化 + 更新 daily_positions.xlsx | com.user.sp500v2.plist |
| 每日 20:00 | 高股息低波动模型复盘 | com.user.dailyreview.plist |
| 每月1日 10:05 | 月度综合回测 + 敏感性分析 | com.user.sp500v2monthly.plist |

**安装/更新 launchd 任务**（项目路径变更时执行）：

```bash
cp com.user.sp500v2.plist ~/Library/LaunchAgents/
cp com.user.sp500v2monthly.plist ~/Library/LaunchAgents/
launchctl unload ~/Library/LaunchAgents/com.user.sp500v2.plist
launchctl load   ~/Library/LaunchAgents/com.user.sp500v2.plist
```

---

## 手动运行

```bash
cd "Futu Portfolio Optimizer V2"

# 每日优化（生成当日持仓建议）
python3 daily_record.py

# 月度综合回测
python3 monthly_report.py --sensitivity

# 10年回测净值图
python3 plot_strategy_equity.py

# 更新网站数据（本地）
python3 website/generate_nav.py

# 重新部署网站到 Cloudflare Pages（含 Functions + tier1.html）
# ⚠️ 必须从 /tmp/futu-deploy 目录内运行 wrangler，Functions 才会被编译
mkdir -p /tmp/futu-deploy
cp website/index.html website/tier1.html website/chart_data.js website/benchmark_data.js /tmp/futu-deploy/
cp -r website/functions /tmp/futu-deploy/
sed 's|pages_build_output_dir = "website"|pages_build_output_dir = "."|' wrangler.toml > /tmp/futu-deploy/wrangler.toml
cd /tmp/futu-deploy && npm_config_cache=/tmp/npm-cache npx --yes wrangler@latest pages deploy . \
  --project-name futu-portfolio-optimizer --branch main --commit-dirty=true --commit-message="update"
cd /tmp && rm -rf /tmp/futu-deploy /tmp/npm-cache

# 手动推送 tier1 数据到 Cloudflare KV（每日/月度由 tier_delivery.py 自动执行）
cd /tmp/futu-deploy  # 需在含 wrangler.toml 的目录中运行
npm_config_cache=/tmp/npm-cache npx --yes wrangler@latest kv key put \
  --binding=TIER1_KV --preview false --remote \
  "tier1:regime:latest" "$(cat delivery/tier1_free/regime_YYYYMMDD.json)"

# 高股息低波动复盘
python3 high_dividend_low_vol/daily_review.py
```

---

## 回测业绩（2016-02 ~ 2026-02）

| 指标 | 制度集成 | SPY 买入持有 |
|------|---------|------------|
| 累计收益 | +825% | +315% |
| 年化收益 | ~26% | ~15% |
| 最大回撤 | ~-25% | ~-34% |
| 夏普比率 | ~1.4 | ~0.9 |

> 以上数据来自 Walk-Forward 回测，含交易成本，不代表未来收益。

---

## Cloudflare 基础设施（Tier1 免费仪表盘）

### 依赖服务

| 服务 | 用途 | 配置位置 |
|------|------|---------|
| **Cloudflare Pages** | 静态网站 + Pages Functions | `wrangler.toml` |
| **Cloudflare KV**（TIER1_KV） | 用户 session、magic token、tier1 数据 | wrangler.toml + CF Dashboard |
| **Resend** | 发送 Magic Link 登录邮件 | CF Pages 环境变量 |

### KV 命名空间

- Production ID：`a19249b2148042b38f7830b98b6f58aa`
- Preview ID：`0e93367923c04e9dad1044a380217c42`

### CF Pages 环境变量（在 Dashboard → Settings → Environment Variables 中设置）

| 变量名 | 说明 |
|--------|------|
| `RESEND_API_KEY` | Resend API 密钥（仅 send 权限） |
| `RESEND_FROM` | 发件人地址，如 `QuantEdge <noreply@quantedgefund.com>` |

### KV 数据结构

| Key | 内容 | 写入时机 |
|-----|------|---------|
| `tier1:regime:latest` | `{date, regime, vix, vol_scale}` | `tier_delivery.deliver_daily()` |
| `tier1:top5:latest` | `{month, cash_pct, top5_holdings[]}` | `tier_delivery.deliver_monthly()` |
| `token:{uuid}` | `{email, expires}` TTL 30min | 用户请求登录时 |
| `session:{uuid}` | `{email, expires}` TTL 7天 | 用户验证 magic link 后 |
| `user:{email}` | `{email, registered, tier}` | 首次登录时自动注册 |
| `ratelimit:{email}` | `"1"` TTL 5min | 防止同一邮箱频繁发送 |

### Magic Link 认证流程

```
用户输入邮箱
    → POST /api/auth-send → 生成 token → 存入 KV → Resend 发邮件
                                ↓
邮件链接：/tier1?token=UUID（页面 URL，非 API，防止 iOS Mail 预抓取消耗 token）
                                ↓
页面 JS 检测 ?token= → POST /api/auth-verify → 验证 KV token → 生成 session
                                ↓
session 存入 sessionStorage → Authorization: Bearer 头部 → GET /api/tier1-data
                                ↓
返回制度状态 + Top5 持仓数据 → 渲染仪表盘（环形饼图）
```

### 域名

- 主域名：`https://www.quantedgefund.com`
- Pages 直链：`https://futu-portfolio-optimizer.pages.dev`

---

## 文档

- `项目逻辑文档_V2.docx` — 完整系统设计文档（中文，V2.9）
- `high_dividend_low_vol/高股息低波动模型框架说明_v3.docx` — 子模型框架说明
- `website/` — 产品展示网站（在线：https://www.quantedgefund.com）
- `sales_materials/` — 销售/融资材料（3份 HTML 文档）
