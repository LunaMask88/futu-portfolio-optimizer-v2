---
name: CF Pages 部署机制
description: CF Pages 不监听 GitHub push，靠每日 wrangler 定时部署；立即上线需手动执行命令
type: project
originSessionId: c6d15c97-5cb4-44a7-a634-8f4c4b7b7611
---
CF Pages 通过 `run_daily_v2.sh` 中的 wrangler 命令每天 HKT 08:00 自动部署，不监听 GitHub push 事件。

**Why:** `gh_push.sh` 用 GitHub REST API 创建 commit，这不会触发 CF Pages webhook。只有 `wrangler pages deploy` 才触发实际部署。

**How to apply:** 修改文件后若需立即上线，必须手动运行：
```bash
cd /private/tmp/futu-portfolio-optimizer-v2
npx wrangler pages deploy website --project-name futu-portfolio-optimizer --commit-dirty=true
```
wrangler 需已登录（`npx wrangler login`）。新页面若需立即上线，优先写成 `functions/xxx.js`（CF Function），随 wrangler deploy 一起部署，比 `website/xxx.html` 静态文件更可靠。
