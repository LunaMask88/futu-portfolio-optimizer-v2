# QuantEdge 项目 — Claude Code 上手指引

## 仓库位置
- **本地 git 仓库**：`/private/tmp/futu-portfolio-optimizer-v2`
- **GitHub**：`https://github.com/LunaMask88/futu-portfolio-optimizer-v2`（私有）
- **线上地址**：Cloudflare Pages 自动部署（push main 即生效，约 2 分钟）

## 推送规则（重要）
```bash
# 方式 1：本地 git（推荐）
cd /private/tmp/futu-portfolio-optimizer-v2
git add <file>
git commit -m "描述"
git push

# 方式 2：gh_push.sh（适合单文件快速推）
bash gh_push.sh website/tracker.html functions/api/tracker/summary.js -m "fix: ..."
```
**禁止** `npx wrangler pages deploy`（会触发双重部署）

## 技术栈
- **前端**：`website/` 静态 HTML（tracker.html / tier2.html / index.html）
- **后端**：`functions/api/tracker/*.js`（Cloudflare Pages Functions）
- **数据**：Python 脚本 → Cloudflare KV（namespace `a19249b2148042b38f7830b98b6f58aa`）
- **调度**：GitHub Actions cron（UTC 00:00 = HKT 08:00，周一至周六）

## ⚠️ 关键注意事项

### CF Pages Functions 目录
- `functions/` ← **这里**才是实际执行的 API（修改这里）
- `website/functions/` ← 静态文件，**不被执行**（修改无效）

### wrangler KV 操作必须加 --remote
```bash
wrangler kv key get --remote --namespace-id=a19249b2148042b38f7830b98b6f58aa "key"
```
不加 `--remote` 会写本地 dev KV，returncode=0 但线上不更新。

### KV 命名空间
- 生产：`a19249b2148042b38f7830b98b6f58aa`（binding: `TIER1_KV`）

---

## 项目功能概览

### tracker.html — 11 个 Tab（默认显示投资池）
| Tab | 数据来源 API | 说明 |
|-----|-------------|------|
| ⭐ 投资池 | `/api/tracker/summary` | 7信号源交叉计分推荐榜单（**默认Tab**） |
| 📈 市场情绪 | `/api/tracker/sentiment` | MA200综合信号+情绪仪表盘 |
| 内部人买入 | `/api/tracker/insider` | Form4 实时内幕交易 |
| 国会交易 | `/api/tracker/congress` | 议员 STOCK Act 申报 |
| Guru 持仓 | `/api/tracker/guru` | 知名基金 13F |
| 资金流向 | `/api/tracker/flows` | CME COT 持仓 |
| 💥 轧空扫描 | `/api/tracker/squeeze` | 空头比率+爆仓压力评分 |
| 🔄 板块轮动 | `/api/tracker/sectors` | 9大板块 ETF 动量排名 |
| 📊 期权信号 | `/api/tracker/options` | PCR + VIX分位 + Skew |
| 🚀 十倍股雷达 | `/api/tracker/tenx` | DeepSeek AI评分 |
| 📋 十倍股方法论 | — | 静态说明页 |

### 聪明钱投资池评分规则（summary.js / invest_pool_strategy.py 保持一致）
| 信号源 | 规则 | 分值 |
|--------|------|------|
| insider | signal 极强/强/中 | 3/2/1 |
| congress | ★★★/★★/★ | 3/2/1，bipartisan +0.5 |
| tenx | overall_score ≥8.5/≥7/≥5.5 | 3/2/1 |
| squeeze | **仅对已在池中标的叠加**（booster only） | ≥80=2, else=1 |
| guru | 持有基金数 min(N,3) | 1-3 |
| strategy | 权重 ≥10%/≥2% | 2/1 |

**持仓选择**：优先 2+源成员，不足补 1+源高分，总共 Top 8 等权

### IB Paper 组合（11个）
`STRATEGY_NAMES`（9个策略）+ `高股息低波动` + `投资池组合`  
投资池权重从 `invest_pool_positions.json` 读取（每周六更新）

---

## 关键文件速查

### 数据推送（Python）
| 文件 | 运行时机 | 推送 KV Key |
|------|---------|------------|
| `sp500_signal_push.py` | 每日 | `signal:ma200:latest` |
| `market_sentiment.py` | 每日 | `tracker:sentiment:latest` |
| `sector_rotation_push.py` | 每日 | `tracker:sectors:latest` |
| `short_squeeze_push.py` | 每日 | `tracker:squeeze:latest` |
| `options_signal_push.py` | 每日 | `signal:options:latest` |
| `signal_tracker.py` | 每日 | `tracker:signal_perf:latest` |
| `macro_calendar.py` | 每日 | `signal:macro:latest` |
| `flow_tracker.py` | 每日 | `tracker:flows:latest`（COT） |
| `cme_oi_push.py` | 每日 | CME 持仓 |
| `tenx_screener.py` | 每周六 | `tracker:tenx:latest` |
| `invest_pool_strategy.py` | 每周六 | `tracker:invest_pool:latest` + `invest_pool_positions.json` |
| `ib_paper_portfolios.py` | 每日 | `paper:portfolios:latest` |
| `daily_record.py` | 每日 | `daily_positions.xlsx`（11条NAV曲线） |

### Cloudflare API（functions/api/tracker/）
- `summary.js` — 投资池 7信号汇总（认证: tier1_session Cookie）
- `squeeze.js` — 轧空（认证: tier，free=5条/pro=20条）
- `tenx.js` — 十倍股（认证同上）
- `sentiment.js` — 情绪（**无门控**，30min 缓存）

### 前端
- `website/tracker.html` — 主页（11 Tab，5794行）
- `website/tier2.html` — Pro 仪表盘
- `website/index.html` — 登录主页

---

## 调度架构
```
GitHub Actions (UTC 00:00 = HKT 08:00, 周一至周六)
  ├── 每日：MA200/情绪/板块/轧空/期权/信号追踪/宏观/COT/邮件
  └── 每周六额外：十倍股雷达 + 投资池策略计算

本地 LaunchAgent 备份：com.user.sp500v2.plist（HKT 08:00）
```

---

## 近期改动记录（2026-05-08 本次 session）

### 新增功能
1. **聪明钱投资池 Summary Tab**（tracker.html 默认Tab）
   - 7信号源交叉计分：insider / congress / tenx / squeeze(booster) / guru / strategy
   - 筛选：全部 / Pool成员(2+源) / 极强共振(3+源)
2. **invest_pool_strategy.py**（新文件）— 周六批量计算选出 Top 8 等权持仓
3. **IB Paper 投资池组合**（ib_paper_portfolios.py）— 第 11 个组合
4. **daily_record.py** — 新增投资池 NAV 曲线（橙色）

### 设计变更
- **轧空改为 booster 模式**：squeeze 只对已在池中标的加分，不单独进池（防止高空头比率股票干扰池子）

### Bug 修复（tracker.html）
- `applySearch()` 搜索列索引错误（cells[0]→cells[1] ticker，cells[1]→cells[2] owner）
- 3个升级链接指向错误（`"/"` / `"/pricing"` → `"/tier2.html"`）
- 移动端 Tab 横向溢出（`.tabs` 加 `overflow-x:auto`，Tab 加 `white-space:nowrap`）
- summary.js 注释编号重复（6→7）

---

## 待办 / 已知问题

- [ ] 移动端 Tab 溢出修复已写好本地，**尚未推送 GitHub**（等待确认）
- [ ] summary 前端 `gSummaryLoaded` 懒加载标志位（切换Tab不重复请求）已实现，可验证
- [ ] invest_pool_positions.json 本地初始化（首次运行前需手动跑一次 invest_pool_strategy.py）

---

## GitHub Secrets（CI 需要）
`ADMIN_SECRET` / `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` / `DEEPSEEK_API_KEY` / `GH_PAT` / `RESEND_API_KEY`

## 测试账号
- `herman4326@qq.com`（pro）
- `358751434@qq.com`（pro）
