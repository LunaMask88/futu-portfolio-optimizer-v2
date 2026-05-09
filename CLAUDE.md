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
- 修改 `functions/` 下的 CF Pages API 文件后，必须同步推送对应的 `website/functions/` 文件
- CI 环境（GitHub Actions）内部直接用 `git push`，不受限制
