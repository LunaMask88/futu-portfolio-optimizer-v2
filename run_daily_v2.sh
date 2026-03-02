#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────
# Futu Portfolio Optimizer V2 · 每日定时启动脚本
# 用法：手动运行  →  bash run_daily_v2.sh
#       自动运行  →  由 launchd 每日 08:35 调用
# ─────────────────────────────────────────────────────────────────

# launchd 启动时 getcwd 可能失败，先切到安全目录
cd /tmp

SCRIPT_DIR="/Users/10026259/Desktop/Futu Portfolio Optimizer V2"
PYTHON="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3"
PY_SCRIPT="$SCRIPT_DIR/optimizer_v2.py"
LOG_DIR="$SCRIPT_DIR/run_history_v2"
LOG_FILE="$LOG_DIR/run.log"

# 确保日志目录存在
mkdir -p "$LOG_DIR"

# 写入分隔线 + 时间戳
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  V2 每日优化  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 运行优化器，stdout/stderr 均追加到日志
"$PYTHON" "$PY_SCRIPT" >> "$LOG_FILE" 2>&1
EXIT_CODE=$?

# 记录退出状态
{
  echo ""
  echo "  退出码: $EXIT_CODE  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

exit $EXIT_CODE
