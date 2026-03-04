#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────
# Futu Portfolio Optimizer V2 · 月度综合回测脚本
# 用法：手动运行 → bash run_monthly_v2.sh
#       自动运行 → 由 com.user.sp500v2monthly 每月1日 10:05 调用
# ─────────────────────────────────────────────────────────────────

# launchd 启动时 getcwd 可能失败，先切到安全目录
cd /tmp

SCRIPT_DIR="/Users/10026259/Desktop/Futu Portfolio Optimizer V2"
PYTHON="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3"
PY_SCRIPT="$SCRIPT_DIR/monthly_report.py"
LOG_DIR="$SCRIPT_DIR/run_history_v2"
MONTH=$(date '+%Y%m')
LOG_FILE="$LOG_DIR/backtest_${MONTH}.log"

mkdir -p "$LOG_DIR"

{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  V2 月度回测  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} > "$LOG_FILE"   # 每月覆盖写入

# 删除 V2 价格缓存，强制重新下载最新数据
echo "  [准备] 清除 V2 价格缓存，重新下载最新数据..." >> "$LOG_FILE"
rm -f "$SCRIPT_DIR/universe_price_cache_v2.csv" "$SCRIPT_DIR/universe_price_cache_v2_volume.csv"

# 运行鲁棒回测（含参数敏感性）
"$PYTHON" "$PY_SCRIPT" --sensitivity >> "$LOG_FILE" 2>&1
EXIT_CODE=$?

{
  echo ""
  echo "  退出码: $EXIT_CODE  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 保留最近 12 个月的回测日志，删除更早的
find "$LOG_DIR" -name "backtest_*.log" -mtime +370 -delete 2>/dev/null

exit $EXIT_CODE
