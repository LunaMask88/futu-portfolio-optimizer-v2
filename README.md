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
├── 产品网站
│   ├── website/index.html        # 产品展示单页应用（简/繁/EN）
│   ├── website/chart_data.js     # 10年回测净值数据（自动生成）
│   └── website/generate_nav.py   # 生成 chart_data.js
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

# 重新部署网站到 Cloudflare Pages（数据更新后执行）
mkdir -p /tmp/futu-deploy && cp website/index.html website/chart_data.js /tmp/futu-deploy/
npm_config_cache=/tmp/npm-cache npx --yes wrangler@latest pages deploy /tmp/futu-deploy --project-name futu-portfolio-optimizer --branch main --commit-dirty=true --commit-message="update"
rm -rf /tmp/futu-deploy /tmp/npm-cache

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

## 文档

- `项目逻辑文档_V2.docx` — 完整系统设计文档（中文）
- `high_dividend_low_vol/高股息低波动模型框架说明_v3.docx` — 子模型框架说明
- `website/` — 产品展示网站（在线：https://futu-portfolio-optimizer.pages.dev）
- `sales_materials/` — 销售/融资材料（3份 HTML 文档）
