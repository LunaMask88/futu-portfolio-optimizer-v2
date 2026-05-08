# Futu Portfolio Optimizer V2

基于制度感知（Regime-Aware）的量化组合优化系统，面向零售投资者的 SaaS 产品。
系统每日自动运行 Walk-Forward 回测，融合 7 种配置策略 + 制度集成，输出当日最优持仓建议，并通过 Cloudflare Pages 向订阅用户推送仪表盘邮件。

网站：**https://www.quantedgefund.com**

---

## 核心特性

- **制度集成（Regime Ensemble）**：实时检测牛市低波/高波、熊市低波/高波、中性 5 种制度，动态调整 7 种策略混合权重
- **Walk-Forward 回测**：严格训练/测试分离，无未来数据泄漏，含交易成本
- **7 大配置策略**：最大分散化、收缩最大分散、HRP 层次风险平价、风险平价、最小波动、反转分散化、横截面动量
- **IB Paper Trading**：11 个模拟组合实盘跟踪（$30,000/组合），含投资池组合 + SPY 基准，每日自动更新净值
- **Tracker 聪明钱投资池**：汇聚内幕买入、国会交易、十倍股雷达、轧空扫描（作为技术确认）、Guru 持仓、制度策略持仓 6 大信号源，交叉计分，每周六自动选出 Top 8 等权持仓；Tracker 首页 ⭐ 投资池 Tab 实时展示完整榜单
- **多套餐 SaaS**：Free / Pro 两档，Stripe 支付，Magic Link 登录，Cloudflare Pages Functions 无服务器后端
- **全自动化**：macOS launchd 定时任务，每日 08:55 唤醒 → 网络就绪后开始优化 → 更新持仓 → 推送邮件 → 部署网站（`caffeinate` 防止中途休眠，`ulimit -n 4096` 防止 fd 耗尽）
- **注册渠道追踪**：新用户注册时自动记录 `reg_page`、`reg_referrer`、UTM 参数（utm_source/medium/campaign）、注册 IP（`CF-Connecting-IP`），存入 KV 用户记录，Admin 后台来源列可见，管理员通知邮件同步展示

---

## 文件结构

```
Futu Portfolio Optimizer V2/
│
├── 核心量化模块
│   ├── config_v2.py              # 全局参数（风险目标、策略权重、制度阈值等）
│   ├── data_v2.py                # 数据下载、流动性过滤、因子计算（< 200 只时保护旧缓存不被覆盖）
│   ├── strategies_v2.py          # 7 种配置策略实现
│   ├── backtest_v2.py            # Walk-Forward 回测引擎
│   ├── optimizer_v2.py           # 制度集成优化器（每日核心；制度箭头用 startswith('bear') 匹配子制度）
│   └── daily_record.py           # 每日主程序：优化 → Excel 持仓报表 → tier_delivery
│
├── 月度报告
│   ├── monthly_report.py         # 月度综合回测（每月1日自动运行）
│   └── plot_strategy_equity.py   # 策略净值曲线图生成
│
├── IB Paper Trading
│   ├── ib_paper_portfolios.py    # 11 个模拟组合每日更新（价格/净值/调仓信号，含投资池组合）
│   └── ib_dashboard.py           # 生成 paper-dashboard.html + 上传 KV
│
├── 数据交付
│   ├── tier_delivery.py          # deliver_daily() / deliver_monthly() / deliver_hk()
│   └── delivery/
│       ├── tier1_free/           # 制度 JSON + monthly_top5 JSON
│       ├── tier2_pro/            # 完整每日仓位 + 信号 JSON + 高股息 Excel
│       └── tier3_inst/           # tier2 全量 + 月报 Excel + 净值图 + Word 报告
│
├── 高股息低波动子模型
│   └── high_dividend_low_vol/
│       ├── daily_review.py       # 每日港股高股息复盘
│       ├── build_excel_v2.py     # Excel 报表生成
│       ├── populate_stocks_v2.py # 股票池更新
│       ├── score_rank.py         # 综合评分排名
│       ├── backtest.py           # 子模型回测
│       └── build_word.py         # Word 研究报告生成
│
├── 聪明钱投资池
│   └── invest_pool_strategy.py   # 每周六运行：读 7 个 KV 信号源 → 交叉计分 → 选 Top 8 等权
│                                 # 输出 invest_pool_positions.json + KV tracker:invest_pool:latest
│
├── 周报
│   └── weekly_summary.py         # 每周六汇总 5 个交易日 → 推 KV → send-weekly-emails
│
├── 自动化脚本
│   ├── run_daily_v2.sh           # 主日任务（周一~五 09:00，见下方流程图）
│   ├── run_monthly_v2.sh         # 月度回测脚本（每月1日 10:05）
│   ├── com.user.sp500v2.plist    # launchd 日任务配置
│   ├── com.user.sp500v2monthly.plist  # launchd 月任务配置
│   └── com.user.dailyreview.plist     # launchd 高股息复盘配置（20:00）
│
├── 产品网站（Cloudflare Pages）
│   ├── website/index.html        # 产品主页（简/繁/EN 三语）
│   ├── website/tier1.html        # Free 仪表盘（Magic Link + 制度/Top5）
│   ├── website/tier2.html        # Pro 仪表盘（完整信号 + 持仓详情）
│   ├── website/paper-trading.html # IB Paper Trading 介绍页
│   ├── website/paper-dashboard.html # IB Paper 净值仪表盘（三语）
│   ├── website/admin.html        # 管理员后台（Bearer 鉴权）
│   ├── website/chart_data.js     # 10年回测净值数据（自动生成）
│   ├── website/benchmark_data.js # 对标比较数据（自动生成）
│   └── website/generate_nav.py  # 生成 chart_data.js / benchmark_data.js
│
├── Cloudflare Pages Functions（⚠️ 实际部署源是根目录 /functions/，见部署说明）
│   └── functions/api/
│       ├── _middleware.js        # CORS 中间件（所有 /api/* 路由）
│       ├── auth-send.js          # POST /api/auth-send    — Magic Link 发送
│       ├── auth-verify.js        # POST /api/auth-verify  — token 验证 → session
│       ├── tier1-data.js         # GET  /api/tier1-data   — Free 制度+Top5 数据
│       ├── tier2-data.js         # GET  /api/tier2-data   — Pro 完整信号数据
│       ├── tier2-download.js     # GET  /api/tier2-download — 文件下载
│       ├── download-orders.js    # GET  /api/download-orders — 订单导出
│       ├── paper-portfolios.js   # GET  /api/paper-portfolios — 纸面交易组合
│       ├── stripe-checkout.js    # POST /api/stripe-checkout — 创建结账 Session
│       ├── stripe-portal.js      # POST /api/stripe-portal  — 客户门户
│       ├── stripe-verify.js      # POST /api/stripe-verify  — 验证订阅状态
│       ├── stripe-webhook.js     # POST /api/stripe-webhook — Stripe 事件处理
│       ├── unsubscribe.js        # POST /api/unsubscribe    — 退订邮件
│       ├── logout.js             # POST /api/logout         — 清除 session
│       └── tracker/
│           ├── summary.js        # GET  /api/tracker/summary — 聪明钱投资池汇总（6信号源交叉计分）
│           ├── insider.js        # GET  /api/tracker/insider — 内幕买入
│           ├── congress.js       # GET  /api/tracker/congress — 国会交易
│           ├── tenx.js           # GET  /api/tracker/tenx   — 十倍股雷达
│           ├── squeeze.js        # GET  /api/tracker/squeeze — 轧空扫描
│           ├── guru.js           # GET  /api/tracker/guru   — Guru 持仓
│           └── ...               # 其他 tracker 信号 API
│       └── admin/
│           ├── users.js              # GET  — 列出所有用户（含 tier/到期/日报状态）
│           ├── set-tier.js           # POST — 手动设置用户套餐
│           ├── create-user.js        # POST — 手动创建用户
│           ├── delete-user.js        # POST — 删除用户及关联 KV 记录
│           ├── set-daily-email.js    # POST — 控制用户是否接收日报
│           ├── send-daily-emails.js  # POST — 触发当日邮件推送（由 run_daily_v2.sh 调用）
│           ├── send-weekly-emails.js # POST — 触发周报推送
│           ├── send-monthly-report.js # POST — 触发月报推送（Pro 用户）
│           ├── send-expiry-reminders.js # POST — Pro 到期提醒（7/3/1天）
│           ├── send-failure-email.js  # POST — 主任务失败管理员告警
│           ├── send-trial-emails.js  # POST — 试用期引导邮件
│           ├── send-midterm-email.js # POST — 中期促销邮件
│           ├── send-model-update-email.js # POST — 模型更新通知邮件
│           ├── send-history.js       # GET  — 邮件发送历史查询
│           └── preview-email.js      # GET  — 邮件预览
│
├── Cloudflare 配置
│   └── wrangler.toml             # Pages 项目名 + KV 绑定 + 公开变量
│
└── 主要输出文件
    ├── daily_positions.xlsx      # 每日持仓报表（多 sheet，含投资池 Sheet）
    ├── ib_paper_state.json       # IB Paper Trading 组合状态
    ├── invest_pool_positions.json # 投资池最新持仓（每周六更新，供 IB / Excel 读取）
    ├── monthly_report_YYYYMM.xlsx
    └── run_history_v2/           # 每日快照 JSON + 运行日志
```

---

## 每日自动化流程（run_daily_v2.sh）

```
09:00 触发（launchd · com.user.sp500v2.plist）
│
├─ [周六] weekly_summary.py → 推 KV → send-weekly-emails
│          tenx_screener.py → 十倍股雷达（≤15min）
│          invest_pool_strategy.py → 读 7 个 KV 信号源 → 计分 → 选 Top 8 → invest_pool_positions.json + KV → 结束
├─ [周日] 跳过
│
└─ [周一~五]
    │
    ├─ 0. 网络就绪检测           → curl HTTPS yahoo 连续 3 次成功，最多等 180s
    │
    ├─ 1. daily_record.py        → run_history_v2/YYYYMMDD_HHMMss.json
    │       ├── data_v2.py         → 价格/成交量缓存（< 200 只时沿用旧缓存）
    │       ├── optimizer_v2.py    → 7 策略 + 制度集成
    │       └── tier_delivery.py   → delivery/ JSON + 推 KV
    │                                 KV: tier2:signal, tier2:regime
    │                                 KV: meta:regime_changed_today（制度切换时写入）
    │
    ├─ 2. daily_review.py        → 高股息低波动.xlsx 更新
    │
    ├─ 3. ib_paper_portfolios.py → ib_paper_state.json（11 组合净值，含投资池组合）
    │
    ├─ 4. ib_dashboard.py        → paper-dashboard.html 重新生成
    │
    ├─ 5. generate_nav.py        → chart_data.js + benchmark_data.js（600s watchdog）
    │
    ├─ 6. wrangler pages deploy  → CF Pages 部署（先于邮件，保证用户点击时看到最新数据）
    │
    ├─ 7. 数据质检               → 今日 signal 文件存在 + run_date 匹配 + SPY ≥ 2%，否则跳过日报发管理员告警
    │
    ├─ 7b. 主任务失败自动重试     → 等待 180s 后重跑一次，覆盖网络抖动场景
    ├─ 8. send-daily-emails API  → 每日仪表盘邮件（Free 简版 / Pro 完整版 / Nurture）
    │
    ├─ [失败时]    send-failure-email API → 管理员告警
    ├─ [月初 1 号] send-monthly-report API
    └─ [每日]      send-expiry-reminders API（Pro 7/3/1 天到期提醒，KV 去重）
```

**月度任务**（每月1日 10:05，`run_monthly_v2.sh`）：
清缓存 → `plot_strategy_equity.py` → `monthly_report.py --sensitivity` → `generate_nav.py` → `wrangler deploy`

**高股息复盘**（每日 20:00，`com.user.dailyreview.plist`）：
`high_dividend_low_vol/daily_review.py`（独立 launchd，与主任务分开）

---

## 自动化调度

### 调度层级（三层冗余）

| 优先级 | 时间 | 触发方式 | 说明 |
|--------|------|---------|------|
| 1（主） | 每日 08:00 HKT | GitHub Actions（云端） | 仓库 `.github/workflows/daily.yml`，无需 Mac 开机 |
| 2（备） | 每日 08:55 | macOS launchd | `com.user.sp500v2.plist`，Mac 需开机 |
| 3（备备） | 每日 12:00 | macOS launchd | `com.user.sp500v2-retry.plist`，补跑兜底 |
| - | 每日 20:00 | macOS launchd | 高股息低波动复盘（独立任务） |
| - | 每月1日 10:05 | macOS launchd | 月度综合回测（CI 暂无此任务） |

服务端 KV 去重（`sent:daily:{date}`，TTL 26h）防止三层同日重复发邮件。

### GitHub Actions 配置

- 仓库：`LunaMask88/futu-portfolio-optimizer-v2`（私有）
- Secrets：`ADMIN_SECRET` / `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` / `DEEPSEEK_API_KEY` / `GH_PAT`
- Price CSV 缓存：通过 `actions/cache` 在 runner 间传递，不提交到 git（避免 repo 每天膨胀 36MB+）
- 手动补跑：仓库页面 → Actions → Daily Pipeline → Run workflow

### 本地 launchd 任务

**安装/更新**：
```bash
cp com.user.sp500v2.plist ~/Library/LaunchAgents/
cp com.user.sp500v2monthly.plist ~/Library/LaunchAgents/
launchctl unload ~/Library/LaunchAgents/com.user.sp500v2.plist
launchctl load   ~/Library/LaunchAgents/com.user.sp500v2.plist
```

**⚠️ macOS 权限**：launchd 需要 `/bin/bash` 有「完全磁盘访问权限」才能读取 Desktop 目录下的脚本。
路径：系统设置 → 隐私与安全性 → 完全磁盘访问权限 → 添加 `/bin/bash`。

---

## 安装与环境

**Python 版本**：3.11+（开发环境：3.14，路径：`/Library/Frameworks/Python.framework/Versions/3.14/bin/python3`）

```bash
pip3 install -r requirements.txt
```

**Node.js / Wrangler**：部署 Cloudflare Pages 需要 `npx wrangler@4`，`/usr/local/bin/npx`。

**环境变量**：
- `~/.bash_profile`：本地 Python 脚本使用
- `.env.local`（项目根目录）：`run_daily_v2.sh` 和 `tier_delivery.py` 在 launchd 环境下读取

---

## 手动运行

```bash
SDIR="/Users/10026259/Desktop/Futu Portfolio Optimizer V2"

# 每日优化（含 tier_delivery 数据推送）
python3 "$SDIR/daily_record.py"

# IB Paper Trading 更新 + 仪表盘生成
python3 "$SDIR/ib_paper_portfolios.py"
python3 "$SDIR/ib_dashboard.py"

# 高股息低波动复盘
python3 "$SDIR/high_dividend_low_vol/daily_review.py"

# 月度综合回测
python3 "$SDIR/monthly_report.py" --sensitivity

# 10年回测净值图
python3 "$SDIR/plot_strategy_equity.py"

# 更新主页净值图 + IB Paper 数据
python3 "$SDIR/website/generate_nav.py"

# 部署到 Cloudflare Pages（⚠️ 必须从项目根目录运行，不要加 website 参数）
cd "$SDIR"
npx wrangler@4 pages deploy \
  --project-name futu-portfolio-optimizer \
  --commit-dirty=true

# 手动触发每日邮件（需要 ADMIN_SECRET）
curl -X POST https://www.quantedgefund.com/api/admin/send-daily-emails \
  -H "Authorization: Bearer $ADMIN_SECRET" \
  -H "Content-Type: application/json" -d '{}'
```

---

## 部署说明（重要）

**⚠️ Functions 目录说明**

项目有两个 `functions/` 目录：

| 目录 | 用途 |
|------|------|
| `functions/` （根目录） | **实际部署源**，`wrangler pages deploy` 读取此处 |
| `website/functions/` | 镜像副本，用于代码编辑参考 |

`wrangler.toml` 中 `pages_build_output_dir = "website"` 使得 wrangler 读取根目录 `functions/` 作为 Pages Functions 源，静态文件来自 `website/`。

**新增或修改 Functions 文件时，必须同步更新根目录 `functions/` 下对应文件，否则部署后不生效。**

```bash
# 示例：新增 admin API 后同步
cp website/functions/api/admin/new-func.js functions/api/admin/new-func.js
```

---

## Cloudflare 基础设施

### 服务依赖

| 服务 | 用途 |
|------|------|
| **Cloudflare Pages** | 静态网站 + Pages Functions（无服务器后端） |
| **Cloudflare KV**（TIER1_KV） | 用户数据、session、magic token、信号数据 |
| **Resend** | 所有外发邮件（Magic Link / 日报 / 周报 / 月报 / 到期提醒） |
| **Stripe** | Pro 订阅付款（月付 / 年付 / 7天 Pass） |
| **PostHog** | 用户行为分析 |

### KV 数据结构

| Key | 内容 | 写入时机 |
|-----|------|---------|
| `user:{email}` | `{email, tier, registered, pro_expires_at, daily_email_opt_out, reg_page, reg_referrer, reg_utm_source/medium/campaign, reg_ip, ...}` | 首次登录 / 管理员创建 / Stripe 付款 |
| `token:{uuid}` | `{email, expires}` TTL 30min | 用户请求 Magic Link |
| `session:{uuid}` | `{email, tier, expires}` TTL 7天 | 验证 Magic Link 后 |
| `tier1:regime:latest` | `{date, regime, vix, vol_scale, rebal_signal}` | `tier_delivery.deliver_daily()` |
| `tier2:signal:latest` | 完整信号 JSON（仓位 + 信号 + 策略分解 + `prices` 当日收盘价） | `tier_delivery.deliver_daily()` |
| `paper:portfolios:latest` | 11 个纸面组合净值/持仓 | `ib_paper_portfolios.py` |
| `tracker:insider:latest` | 内幕买入信号（Form 4，近 5 交易日，≥$50K，含 signalScore） | `run_daily_v2.sh` EDGAR 抓取 |
| `tracker:insider:sells:latest` | 内幕卖出信号（S/D 码，近 5 交易日，≥$50K） | `run_daily_v2.sh` EDGAR 抓取 |
| `tracker:congress:latest` | 国会交易信号（Capitol Trades，含 bipartisan 标记） | `refresh-congress` Worker API |
| `tracker:tenx:latest` | 十倍股雷达评分结果（每周六，DeepSeek 分析） | `tenx_screener.py` |
| `tracker:squeeze:latest` | 轧空扫描结果（每交易日，score/short_float 等） | `short_squeeze_push.py` |
| `tracker:guru:latest` | 大师持仓（13F，季度月更新） | `refresh-guru` Worker API |
| `tracker:invest_pool:latest` | 聪明钱投资池（Top 8 等权，每周六更新） | `invest_pool_strategy.py` |
| `meta:regime_changed_today` | `{old, new, date}` JSON | 制度切换当日由 tier_delivery.py 写入，send-daily-emails.js 读取以显示切换横幅 |
| `week:summary:latest` | 本周 5 日汇总数据 | `weekly_summary.py` |
| `nurture:{email}` | `{day3, day7, day14}` 转化邮件发送记录 | `send-daily-emails.js` |
| `unsubscribed:{email}` | `"1"` | 用户点击退订链接 |
| `ratelimit:{email}` | `"1"` TTL 5min | 防频繁发 Magic Link |
| `expiry_reminder:{email}:{days}` | `"1"` TTL 48h | Pro 到期提醒去重 |

### Magic Link 认证流程

```
用户输入邮箱
  → POST /api/auth-send → 生成 token → KV TTL30min → Resend 发邮件
邮件链接：/tier1?token=UUID  （页面 URL，防止 iOS Mail 预抓取消耗 token）
  → 页面 JS 检测 ?token= → POST /api/auth-verify → 验证 KV → 生成 session
  → session 存 sessionStorage → Bearer 头 → GET /api/tier1-data
  → 返回制度 + Top5 → 渲染仪表盘
```

### 邮件系统

| 类型 | 触发 | 受众 |
|------|------|------|
| 每日仪表盘邮件 | 09:00 自动（`run_daily_v2.sh` curl） | Free + Pro |
| 制度切换告警（Block A） | 当日 KV `meta:regime_changed_today` 存在（含 old/new/date） | Free + Pro |
| Nurture 转化邮件（Block C） | Day 3 / 7 / 14（日报内嵌，KV 去重） | Free 未升级 |
| 周报 | 每周六 09:00 | Free + Pro |
| 月度绩效报告 | 每月1日 09:00 | Pro |
| Pro 到期提醒 | 每日 09:00（7/3/1天窗口） | Pro 即将到期 |
| 故障告警 | 主任务失败时 | 管理员 |

### 管理员后台（https://www.quantedgefund.com/admin）

鉴权：HTTP 请求头 `Authorization: Bearer {ADMIN_SECRET}`

| 功能 | API | 说明 |
|------|-----|------|
| 列出所有用户 | `GET /api/admin/users` | 含 tier、到期日、日报开关、注册来源/IP |
| 设置套餐 | `POST /api/admin/set-tier` | `{email, tier, expires_at}` |
| 创建用户 | `POST /api/admin/create-user` | `{email, tier, expires_at}` |
| 删除用户 | `POST /api/admin/delete-user` | 同时清理 nurture/unsubscribed |
| 日报开关 | `POST /api/admin/set-daily-email` | `{email, enabled}` |
| 触发每日邮件 | `POST /api/admin/send-daily-emails` | `{}` |
| 触发周报 | `POST /api/admin/send-weekly-emails` | `{}` |
| 触发月报 | `POST /api/admin/send-monthly-report` | `{}` |

---

## 回测业绩（2016-02 ~ 2026-02，Walk-Forward）

| 指标 | 制度集成 | SPY 买入持有 |
|------|---------|------------|
| 累计收益 | +825% | +315% |
| 年化收益 | ~26% | ~15% |
| 最大回撤 | ~-25% | ~-34% |
| 夏普比率 | ~1.4 | ~0.9 |

> 含交易成本，不代表未来收益。2026-03-01 起主页净值图切换为 IB Paper Trading 实盘数据。

---

## 已知问题与修复记录

| 日期 | 问题 | 根因 | 修复方案 |
|------|------|------|---------|
| 2026-03-23 | `generate_nav.py` 被 launchd 中断 | macOS 无内置 `timeout` 命令，进程运行超时被 kill | `run_daily_v2.sh` 改用后台 PID + `kill -0` 轮询 watchdog；3/24 连续超时后上限从 180s 延长至 300s |
| 2026-03-23 | 价格缓存只有 48/1090 只 | launchd 09:01 启动时网络未就绪，yfinance 内部 SQLite 锁冲突，批量下载失败 | 在主任务前加 DNS 网络等待（最多 180s）；`data_v2.py` 加 `MIN_TICKERS=200` 保护，下载不足时沿用旧缓存 |
| 2026-03-23 | 坏数据日报已发出，无法召回 | 无发送前数据质检，数据异常时仍触发邮件 | `run_daily_v2.sh` 在发邮件前检查 SPY 权重 ≥ 2%，不满足则跳过日报改发管理员告警 |
| 2026-03-23 | 制度切换箭头方向反（terminal 输出） | `to_r == 'bear'` 不匹配 `'bear_lv'` 等子制度字符串 | `optimizer_v2.py` 改为 `to_r.startswith('bear')` |
| 2026-03-23 | 邮件制度切换横幅显示旧制度不清晰 | `blockRegimeAlert` 布局为 `旧 → 新` 同行，用户误读旧制度为当前 | 改为纵向布局：`当前制度已切换至 / 新制度（大字）/ 原制度：旧制度（小字）` |
| 2026-03-23 | 邮件内 KV 存的制度切换数据为错误值 | 09:01 坏数据跑写入 `bull_hv→bull_lv`，11:10 重跑 optimizer 未覆盖 KV | 手动 PUT CF KV API 修正为 `bull_lv→bear_lv`；后续需确保完整 pipeline（含 tier_delivery）运行才会正确写 KV |
| 2026-03-24 | `0011.HK`（恒生银行）无数据警告 | Yahoo Finance 找不到行情，疑似退市或代码变更 | 从 `data_v2.py` universe、`high_dividend_low_vol/daily_review.py`、`backtest.py`、`build_word.py` 中彻底删除 |
| 2026-03-25 | `generate_nav.py` 在待机唤醒后连续超时（退出码 124） | launchd 从休眠唤醒后 CPU 受限，后台进程优先级低，506 周计算超过 180s | `run_daily_v2.sh` 启动时执行 `caffeinate -i -s` 阻止 pipeline 运行期间重新休眠，同时 watchdog 上限延长至 300s |
| 2026-03-26 | 网络未就绪导致下载失败 + `Too many open files` crash | launchd 09:00 同时唤醒 Mac 和启动脚本，网络栈未初始化；yfinance 并发失败未释放 fd 耗尽 256 上限 | launchd 提前到 08:55 唤醒，脚本内 caffeinate 防止再次休眠；网络检测改为 curl HTTPS 连续 3 次；`ulimit -n 4096`；邮件条件加 `EXIT_CODE -eq 0` |
| 2026-03-27 | `generate_nav.py` 连续超时（退出码 124） | 待机唤醒后 506 周 NAV 计算超过 300s watchdog 上限 | `run_daily_v2.sh` watchdog 从 300s 延长至 600s |
| 2026-03-27 | 跟买调仓文件价格全部缺失，资金利用率 3.8% | `download-orders.js` 从 `paper:portfolios:latest` 取价，但 paper 持仓为旧股（MCD/CVX/WMT），与当日信号持仓完全不同；另 `universe_price_cache_v2.csv` 最后一行美股全为 NaN（港股先更新）需 ffill | `daily_record.py` 在调用 `deliver_daily` 前用 `ffill` 读取价格缓存注入 `data['prices']`；`tier_delivery.py` 将 `prices` 写入 `tier2:signal:latest` KV；`download-orders.js` 优先从 `signal.prices` 取价（paper 持仓仅作兜底） |
| 2026-04-14 | GitHub Actions CI `ModuleNotFoundError: No module named 'numpy'` | 脚本开头 `export PATH="/usr/local/bin:..."` 把系统 Python 排到 setup-python 前面 | workflow env 加 `PYTHON: ${{ env.pythonLocation }}/bin/python3`；脚本改为 `PYTHON="${PYTHON:-python3}"` |
| 2026-04-14 | CI 质检失败 `signal_file_missing`，跳过日报邮件 | 质检 heredoc 硬编码 `/Users/10026259/Desktop/...`，CI 路径不同 | 改为 `os.environ.get('SCRIPT_DIR')`，heredoc 前传入 `SCRIPT_DIR="$SCRIPT_DIR"` |
| 2026-04-14 | launchd 日任务一直失败（exit 78） | Desktop 目录受 macOS TCC 保护，launchd 无访问权限 | 系统设置给 `/bin/bash` 授予完全磁盘访问权限 |

---

## 模型迭代流程

### 改参数（`config_v2.py`）
```bash
# 1. 修改参数后本地验证
python3 daily_record.py --no-run   # 只读最新 JSON，不重跑优化器

# 2. 推送（gh_push.sh 通过 GitHub REST API 上传，无需 git push）
bash gh_push.sh config_v2.py -m "tune: adjust vol target"
```

### 改策略逻辑（`strategies_v2.py` / `optimizer_v2.py`）
```bash
# 1. 回测验证
python3 backtest_v2.py

# 2. 本地完整跑一次
python3 daily_record.py

# 3. 推送多个文件
bash gh_push.sh optimizer_v2.py strategies_v2.py -m "feat: new momentum signal"
```

推送后次日 CI 08:00 自动使用新代码。`gh_push.sh` 需要 `gh auth login` 登录（token 会过期，过期后重新 `gh auth login` 即可）。

---

## 文档

- `KEYS.md` — API Keys 及环境变量速查（⚠️ 含敏感信息，勿 Git 提交）
- `项目逻辑文档_V2.docx` — 完整系统设计文档（中文）
- `high_dividend_low_vol/高股息低波动模型框架说明_v3.docx` — 子模型说明
- `high_dividend_low_vol/评分规则速查表.md` — 评分规则速查
- `sales_materials/` — 销售/融资材料（HTML 格式）
