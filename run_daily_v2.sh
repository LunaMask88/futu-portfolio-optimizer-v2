#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────
# Futu Portfolio Optimizer V2 · 每日定时启动脚本
# 用法：手动运行  →  bash run_daily_v2.sh
#       自动运行  →  由 launchd 每日 09:00 调用
# ─────────────────────────────────────────────────────────────────

# launchd 启动时 getcwd 可能失败，先切到安全目录
cd /tmp

# launchd 的 PATH 不含 node/npx，手动补上
export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:$PATH"

# 加载本地环境变量（API Key 等，不提交到 git）
SCRIPT_DIR_EARLY="/Users/10026259/Desktop/Futu Portfolio Optimizer V2"
if [[ -f "$SCRIPT_DIR_EARLY/.env.local" ]]; then
  set -a
  source "$SCRIPT_DIR_EARLY/.env.local"
  set +a
fi

SCRIPT_DIR="/Users/10026259/Desktop/Futu Portfolio Optimizer V2"
PYTHON="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3"
PY_SCRIPT="$SCRIPT_DIR/daily_record.py"
LOG_DIR="$SCRIPT_DIR/run_history_v2"
LOG_FILE="$LOG_DIR/run.log"

# 确保日志目录存在
mkdir -p "$LOG_DIR"

# 周末处理（date +%u: 1=周一 … 7=周日）
_DOW=$(date +%u)
if [[ $_DOW -eq 6 ]]; then
    # 周六：运行周度复盘推送
    echo "" >> "$LOG_FILE"
    echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"
    echo "  周度复盘推送  运行时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
    echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"
    "$PYTHON" "$SCRIPT_DIR/weekly_summary.py" >> "$LOG_FILE" 2>&1
    echo "  周度复盘完成: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
    exit 0
elif [[ $_DOW -eq 7 ]]; then
    # 周日：跳过（中期选举简报通过 Admin 后台手动发送）
    echo "$(date '+%Y-%m-%d %H:%M:%S')  [跳过] 今日为周日，不执行" >> "$LOG_FILE"
    exit 0
fi

# 写入分隔线 + 时间戳
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  V2 每日优化  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 运行主力优化器，stdout/stderr 均追加到日志
"$PYTHON" "$PY_SCRIPT" >> "$LOG_FILE" 2>&1
EXIT_CODE=$?

# 记录退出状态
{
  echo ""
  echo "  退出码: $EXIT_CODE  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 运行高股息低波动子模型（与主模型同步更新）
HK_SCRIPT="$SCRIPT_DIR/high_dividend_low_vol/daily_review.py"
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  高股息低波动模型  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

"$PYTHON" "$HK_SCRIPT" >> "$LOG_FILE" 2>&1
HK_EXIT_CODE=$?

{
  echo ""
  echo "  退出码: $HK_EXIT_CODE  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 更新 IB Paper Trading 组合 + 生成仪表盘 + 上传 KV
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  IB Paper Trading 每日更新  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

"$PYTHON" "$SCRIPT_DIR/ib_paper_portfolios.py" >> "$LOG_FILE" 2>&1
IB_EXIT=$?

"$PYTHON" "$SCRIPT_DIR/ib_dashboard.py" >> "$LOG_FILE" 2>&1
IB_DASH_EXIT=$?

{
  echo ""
  echo "  退出码: $IB_EXIT (portfolios) / $IB_DASH_EXIT (dashboard)  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 更新主页净值图（chart_data.js）并部署到 CF Pages
NAV_SCRIPT="$SCRIPT_DIR/website/generate_nav.py"
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  净值图表更新  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

"$PYTHON" "$NAV_SCRIPT" >> "$LOG_FILE" 2>&1
NAV_EXIT_CODE=$?

{
  echo ""
  echo "  退出码: $NAV_EXIT_CODE  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
} >> "$LOG_FILE"

# 部署更新后的 chart_data.js 到 Cloudflare Pages
NPX="/usr/local/bin/npx"
export npm_config_cache=/tmp/npm-cache
{
  echo ""
  echo "  [Deploy] 推送 chart_data.js 到 CF Pages..."
} >> "$LOG_FILE"

"$NPX" --yes wrangler@3 pages deploy \
  --cwd "$SCRIPT_DIR" \
  --project-name futu-portfolio-optimizer \
  --commit-dirty=true \
  --commit-message="Daily chart_data.js update $(date '+%Y-%m-%d')" \
  >> "$LOG_FILE" 2>&1
DEPLOY_EXIT=$?

{
  echo "  [Deploy] 退出码: $DEPLOY_EXIT  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# ── 故障告警（仅主任务失败时触发）────────────────────────────────────────────
# 每日邮件推送由 tier_delivery.py 内部的 _call_send_daily_emails() 完成。
# Shell 层只负责：主任务失败时向管理员发送故障通知。
# 从本地 .env.local 加载 ADMIN_SECRET（launchd 不读 ~/.zshrc）
if [ -f "$SCRIPT_DIR/.env.local" ]; then
  # shellcheck disable=SC1090
  source "$SCRIPT_DIR/.env.local"
fi

{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  故障检查  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

if [ -z "$ADMIN_SECRET" ]; then
  echo "  [告警] 跳过：ADMIN_SECRET 未设置（请在 .env.local 中配置）" >> "$LOG_FILE"
elif [ "$EXIT_CODE" -ne 0 ]; then
  # ── 主任务失败：发送故障通知给管理员 ──────────────────────────
  echo "  [告警] 主任务失败（退出码=$EXIT_CODE），发送管理员告警..." >> "$LOG_FILE"
  FAIL_BODY=$("$PYTHON" -c "
import json, sys
with open('$LOG_FILE') as f:
    tail = ''.join(f.readlines()[-20:])
print(json.dumps({
    'exit_code': $EXIT_CODE,
    'failed_step': 'daily_record.py',
    'run_date': '$(date +%Y-%m-%d)',
    'log_tail': tail,
}))
" 2>/dev/null || echo '{"exit_code":1,"failed_step":"daily_record.py","log_tail":"JSON build failed"}')
  FAIL_RESP=$(curl -s -X POST "https://www.quantedgefund.com/api/admin/send-failure-email" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    --max-time 30 \
    -d "$FAIL_BODY")
  echo "  [告警] 管理员告警结果: $FAIL_RESP  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
else
  echo "  [告警] 主任务成功，无需告警。每日邮件由 tier_delivery.py 处理。" >> "$LOG_FILE"
fi

# ── 部署失败单独告警（主任务成功但网站未更新）──────────────────
if [ "$DEPLOY_EXIT" -ne 0 ] && [ "$EXIT_CODE" -eq 0 ] && [ -n "$ADMIN_SECRET" ]; then
  echo "  [告警] CF Pages 部署失败（退出码=$DEPLOY_EXIT），发送告警..." >> "$LOG_FILE"
  DEPLOY_BODY=$("$PYTHON" -c "
import json
with open('$LOG_FILE') as f:
    tail = ''.join(f.readlines()[-20:])
print(json.dumps({
    'exit_code': $DEPLOY_EXIT,
    'failed_step': 'wrangler pages deploy',
    'run_date': '$(date +%Y-%m-%d)',
    'log_tail': tail,
}))
" 2>/dev/null || echo '{"exit_code":1,"failed_step":"wrangler pages deploy","log_tail":"JSON build failed"}')
  DEPLOY_RESP=$(curl -s -X POST "https://www.quantedgefund.com/api/admin/send-failure-email" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    --max-time 30 \
    -d "$DEPLOY_BODY")
  echo "  [告警] 部署告警结果: $DEPLOY_RESP  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
fi

echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"

# ── 每月1号：自动发送上月度绩效报告（仅 Pro 用户）──────────────────────────
_TODAY_DAY=$(date +%d)
if [[ "$_TODAY_DAY" == "01" ]] && [ -n "$ADMIN_SECRET" ]; then
  {
    echo ""
    echo "════════════════════════════════════════════════════════════════════════"
    echo "  月度绩效报告  运行时间: $(date '+%Y-%m-%d %H:%M:%S')  [每月1号自动触发，报告上月数据]"
    echo "════════════════════════════════════════════════════════════════════════"
  } >> "$LOG_FILE"
  MONTHLY_RESP=$(curl -s -X POST \
    "https://www.quantedgefund.com/api/admin/send-monthly-report" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    -d '{}' --max-time 120)
  echo "  [月报] 结果: $MONTHLY_RESP" >> "$LOG_FILE"
  echo "  [月报] 结束时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
  echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"
fi

# ── 每日：Pro 到期提醒（7天 / 3天 / 1天窗口，KV 去重）──────────────────────────
if [ -n "$ADMIN_SECRET" ]; then
  {
    echo ""
    echo "════════════════════════════════════════════════════════════════════════"
    echo "  Pro 到期提醒  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "════════════════════════════════════════════════════════════════════════"
  } >> "$LOG_FILE"
  EXPIRY_RESP=$(curl -s -X POST \
    "https://www.quantedgefund.com/api/admin/send-expiry-reminders" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    -d '{}' --max-time 60)
  echo "  [到期提醒] 结果: $EXPIRY_RESP" >> "$LOG_FILE"
  echo "  [到期提醒] 结束时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
  echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"
fi

exit $EXIT_CODE
