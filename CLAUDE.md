# Futu Portfolio Optimizer V2 — Claude 指令

## 目录架构（重要）

**CF Pages 只执行根目录 `functions/api/`**，`website/functions/api/` 是静态资源，不会被 CF Pages 当作 API 执行。

- ✅ API 源码（CF Pages 执行）：`functions/api/*.js`、`functions/api/admin/*.js`
- ❌ 静态资源（不执行）：`website/functions/api/` — 仅供参考，不推送、不修改

**修改 API 时必须改根目录的 `functions/` 文件**，与 `website/functions/` 保持同步。

## Git Push 规则

**禁止使用 `git push`**，始终使用 `gh_push.sh` 推送文件：

```bash
bash gh_push.sh <file1> [file2] ... -m "commit message"
```

原因：本地网络屏蔽 git 协议，`gh_push.sh` 通过 GitHub REST API 上传，绕过限制。

### 注意事项
- `gh auth` token 可能过期，过期后运行 `gh auth logout && gh auth login -h github.com -p https -w`
- `website/functions/` 不需要手动同步，那里是静态资源不被执行（见"目录架构"）
- CI 环境（GitHub Actions）内部直接用 `git push`，不受限制

## CF Pages 部署机制（重要）

**CF Pages 不监听 GitHub push 事件**，只通过 `run_daily_v2.sh` 中的 wrangler 命令每天 HKT 08:00 自动部署一次：

```bash
npx wrangler pages deploy website --project-name futu-portfolio-optimizer --commit-dirty=true
```

- `gh_push.sh` 只把文件推到 GitHub，**不会触发 CF Pages 部署**
- 需要立即上线时，在 `/private/tmp/futu-portfolio-optimizer-v2` 运行上述命令手动部署
- wrangler 需已登录（`npx wrangler login`）或设置 `CLOUDFLARE_API_TOKEN`

### 新页面路由选择
- **静态资源**（`website/*.html`）：走 clean URL，但要等每日部署才上线
- **需要立即上线的页面**：写成 `functions/xxx.js`（CF Pages Function），会随 wrangler deploy 一起部署

## KV 操作必须加 --remote

`wrangler kv` 不加 `--remote` 会写**本地 dev KV**，命令返回 0 但线上完全没有变化：

```bash
# ❌ 写本地，线上无效
wrangler kv key put --binding=TIER1_KV "key" "value"

# ✅ 写线上
wrangler kv key put --binding=TIER1_KV --remote "key" "value"
```

## 本地 Git 仓库位置

实际 git 仓库在 `/private/tmp/futu-portfolio-optimizer-v2`（不是 Desktop）。

⚠️ `/tmp` 目录重启后可能被清空，重要改动及时推 GitHub，或重新 `git clone`。

## Design System

**所有 UI 决策前必须先读 `DESIGN.md`。**

关键规则速查：
- 字体：标题用 `Plus Jakarta Sans`，正文用 `DM Sans`，数字/表格用 `JetBrains Mono`
- 圆角：数据单元 4px / 卡片 8px / 弹窗 16px / 按钮&标签 9999px
- Gold `#F59E0B` **只用于机构信号事件**（内部人买入、国会交易、Guru 仓位）
- 间距基准 4px（`--sp-1` 至 `--sp-16`）
- 动效：最小功能型，禁止 bounce/spring，任何过渡不超过 400ms

---

## 待处理事项

- [ ] 移动端 Tab 溢出修复：已有本地改动（`/private/tmp/cf_deploy2/website/tracker.html`），尚未推 GitHub。建议从 git 仓库版本重新修改后推送。
- [ ] `ADMIN_NOTIFY_EMAIL` 需在 CF Pages 控制台设置环境变量（当前有硬编码兜底 `herman426@qq.com`，不紧急）
