# Intune / macOS 升级应对指南

> 适用场景：公司 IT 推送 macOS 15.6.1 + Intune MDM 强制注册
> 文档创建：2026-04-10

---

## 一、已备份内容

备份位置：`~/Desktop/intune_backup_20260410/`

| 文件 | 说明 |
|------|------|
| `com.user.sp500v2.plist` | 主定时任务（每日 08:00 触发） |
| `com.user.sp500v2-retry.plist` | 补跑任务（每日 12:00 触发） |
| `.bash_profile.bak` | 所有 API Key 及环境变量 |
| `brew_list.txt` | Homebrew 已安装包清单 |
| `brew_cask_list.txt` | Homebrew Cask 应用清单 |
| `pip_key_packages.txt` | Python 关键包版本（yfinance/pandas/openpyxl） |
| `paths.txt` | 各工具路径 + 版本号（升级前快照） |
| `launchd_status.txt` | launchctl 任务状态（升级前快照） |

---

## 二、升级前向 IT 确认的三个问题

请发邮件或 Slack 给 IT，询问以下三点：

1. **launchd 自定义任务**：升级 + Intune 注册后，`~/Library/LaunchAgents/` 下的自定义 `.plist` 文件是否会被清除或限制执行？
2. **Homebrew**：`/opt/homebrew/` 目录是否在白名单中？coreutils（gtimeout 依赖）是否可以继续使用？
3. **网络代理**：Intune 是否会启用全局代理或 VPN？是否会影响对外 API 调用（yfinance、Cloudflare、Resend）？

---

## 三、升级后立即验证清单

升级完成后按顺序执行以下检查：

### 3.1 launchd 任务
```bash
launchctl list | grep sp500
```
期望输出（两行）：
```
-  0  com.user.sp500v2
-  0  com.user.sp500v2-retry
```
如果为空 → 执行恢复步骤（见第四节）。

### 3.2 关键工具路径
```bash
which gtimeout   # 期望: /opt/homebrew/bin/gtimeout
which python3    # 期望: /Library/Frameworks/Python.framework/Versions/3.14/bin/python3
which npx        # 期望: /usr/local/bin/npx
which node       # 期望: /usr/local/bin/node
```

### 3.3 环境变量
```bash
echo $CLOUDFLARE_API_TOKEN
echo $RESEND_API_KEY
```
如果为空 → `.bash_profile` 没有被加载，见下方修复。

### 3.4 Python 包
```bash
python3 -c "import yfinance; print(yfinance.__version__)"
python3 -c "import pandas; print(pandas.__version__)"
```

### 3.5 端到端测试
```bash
cd "/Users/10026259/Desktop/Futu Portfolio Optimizer V2"
python3 market_sentiment.py
```
如果正常返回情绪分数，说明 Python + 网络均正常。

---

## 四、恢复步骤（如果升级破坏了配置）

### 4.1 恢复 launchd 任务
```bash
cp ~/Desktop/intune_backup_20260410/com.user.sp500v2.plist ~/Library/LaunchAgents/
cp ~/Desktop/intune_backup_20260410/com.user.sp500v2-retry.plist ~/Library/LaunchAgents/

launchctl load ~/Library/LaunchAgents/com.user.sp500v2.plist
launchctl load ~/Library/LaunchAgents/com.user.sp500v2-retry.plist

# 验证
launchctl list | grep sp500
```

### 4.2 恢复环境变量（如果 .bash_profile 被重置）
```bash
cp ~/Desktop/intune_backup_20260410/.bash_profile.bak ~/.bash_profile
source ~/.bash_profile
```

### 4.3 恢复 Homebrew / gtimeout（如果 Homebrew 被删除）
```bash
# 重装 Homebrew
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

# 重装关键包
brew install coreutils git gh node

# 验证
which gtimeout
```

### 4.4 恢复 Python 包（如果 pip 包被清除）
```bash
pip3 install yfinance pandas openpyxl requests numpy
```

---

## 五、风险等级评估

| 组件 | 风险 | 原因 |
|------|------|------|
| launchd 自定义任务 | 🔴 高 | MDM 策略可能清除或禁止用户自定义 agent |
| Homebrew / gtimeout | 🔴 高 | `/opt/homebrew` 属于用户安装，MDM 可能限制或删除 |
| Python 3.14 (官方安装器) | 🟡 中 | `/Library/Frameworks/` 目录 MDM 通常保留，但不保证 |
| Python 包 (yfinance 等) | 🟡 中 | 用户目录下，通常保留 |
| Node.js / npm / npx | 🟡 中 | `/usr/local/bin/` 目录，MDM 一般不动 |
| .bash_profile 环境变量 | 🟢 低 | 用户 home 目录，MDM 极少修改 |
| wrangler (npm 全局包) | 🟢 低 | npm global，跟随 Node.js |
| 项目文件 | 🟢 低 | Desktop 用户文件，MDM 不会动 |

---

## 六、最终兜底方案（如果 Intune 管控严格）

如果升级后 launchd 被彻底限制，考虑把每日 pipeline 迁移到 **GitHub Actions**：

- 触发方式：`cron: '0 0 * * 1-5'`（UTC 00:00 = HKT 08:00）
- 执行环境：GitHub Actions runner（预装 Python、Node.js）
- KV 写入：`cloudflare/wrangler-action@v3`
- 好处：完全脱离本地 Mac，不受任何 MDM 管控

> 具体迁移工作量约 1-2 天，等 IT 确认策略后再决定是否需要迁移。

---

*文档最后更新：2026-04-10*
