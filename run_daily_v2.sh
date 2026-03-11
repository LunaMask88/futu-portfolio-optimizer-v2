#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────
# Futu Portfolio Optimizer V2 · 每日定时启动脚本
# 用法：手动运行  →  bash run_daily_v2.sh
#       自动运行  →  由 launchd 每日 09:00 调用
# ─────────────────────────────────────────────────────────────────

# launchd 启动时 getcwd 可能失败，先切到安全目录
cd /tmp

SCRIPT_DIR="/Users/10026259/Desktop/Futu Portfolio Optimizer V2"
PYTHON="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3"
PY_SCRIPT="$SCRIPT_DIR/daily_record.py"
LOG_DIR="$SCRIPT_DIR/run_history_v2"
LOG_FILE="$LOG_DIR/run.log"

# 确保日志目录存在
mkdir -p "$LOG_DIR"

# 周末跳过（date +%u: 1=周一 … 7=周日）
if [[ $(date +%u) -gt 5 ]]; then
    echo "$(date '+%Y-%m-%d %H:%M:%S')  [跳过] 今日为周末，不执行" >> "$LOG_FILE"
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

exit $EXIT_CODE
