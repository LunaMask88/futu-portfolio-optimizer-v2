---
name: 日报邮件 & 数据质量检查
description: GitHub Actions 每日流程，质量检查逻辑，以及已知的排查经验
type: project
originSessionId: a360a6d8-cf61-4a0a-b24a-b07a273800f2
---
**每日流程（`run_daily_v2.sh` via GitHub Actions `daily.yml`，HKT 08:00）：**
1. Python 脚本生成信号 → 上传 KV
2. 质量检查（inline Python）
3. 通过则触发 `send-daily-emails.js`（发给所有 Pro 用户）
4. wrangler pages deploy 部署前端

**质量检查逻辑（2026-05-11 修改后）：**
```python
total_invested = sum(float(v) for k, v in positions.items() if k != 'CASH')
if cash >= 1.0:          # 全现金
    fail: all_cash
elif total_invested < 0.30:  # 投资权重不足30%
    fail: invested_too_low
else:
    ok: invested=X, n=N, spy=X, date=X
```
**Why:** 原检查是 `spy < 0.02`，当 SPY 权重正常偏低时（如分散到30+只标的）会误判。改为总投资权重 > 30% 更合理。

**邮件模板（`send-daily-emails.js`）：**
- STRATEGY_ORDER 决定邮件里策略显示顺序
- 聪明钱精选用粉色 💡 标注，制度集成用蓝色 ★ 标注
- 高股息低波动是单独的港股子策略，不参与 ensemble 评分

**How to apply:** 日报未收到时，先看 GitHub Actions 日志找质量检查输出行（`ok:` or `fail:`）；手动触发邮件用 Actions → Run workflow。
