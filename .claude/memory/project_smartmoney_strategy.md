---
name: 聪明钱精选策略
description: 第9个策略，内部key保持invest_pool，显示名已全局重命名为聪明钱精选，每周六更新
type: project
originSessionId: a360a6d8-cf61-4a0a-b24a-b07a273800f2
---
`聪明钱精选`（原名`投资池组合`）是第9个量化策略，2026-05-11 上线。

**Why:** 7个独立信号源交叉打分（SEC Form 4、STOCK Act、13F Guru、十倍股雷达、轧空扫描、制度集成等），筛选最高分的8只标的等权持有，每周六更新。

**内部 key 不变：** KV 键仍为 `tracker:invest_pool:latest`，文件仍为 `invest_pool_positions.json`，Python 脚本仍为 `invest_pool_strategy.py`。只有显示层重命名。

**How to apply:**
- 改显示名只改 display layer（HTML/JS/email）；不改 KV key、Python 文件名
- `invest_pool_positions.json` 已 commit 到 git，CI 可直接读取
- KV 兜底逻辑在 `ib_paper_portfolios.py` 的 `get_invest_pool_weights()`
- Download orders API：`functions/api/download-orders.js` 已支持聪明钱精选，价格来源为 `tier2:signal:latest` + paper portfolio 兜底
