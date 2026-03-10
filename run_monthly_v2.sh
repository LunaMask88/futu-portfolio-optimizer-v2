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

# 1. 生成 10年净值曲线图（strategy_equity_10y.png）
echo "  [1/3] 生成净值曲线图..." >> "$LOG_FILE"
"$PYTHON" "$SCRIPT_DIR/plot_strategy_equity.py" >> "$LOG_FILE" 2>&1

# 2. 运行鲁棒回测（含参数敏感性），同时触发 tier_delivery.deliver_monthly
echo "  [2/3] 运行月度回测..." >> "$LOG_FILE"
"$PYTHON" "$PY_SCRIPT" --sensitivity >> "$LOG_FILE" 2>&1
EXIT_CODE=$?

# 3. 更新网站净值数据并推送 Cloudflare（仅在回测成功时执行）
if [ $EXIT_CODE -eq 0 ]; then
  echo "  [3/3] 更新网站数据 + 部署 Cloudflare..." >> "$LOG_FILE"
  "$PYTHON" "$SCRIPT_DIR/website/generate_nav.py" >> "$LOG_FILE" 2>&1
  mkdir -p /tmp/futu-deploy
  cp "$SCRIPT_DIR/website/index.html" "$SCRIPT_DIR/website/chart_data.js" /tmp/futu-deploy/
  [ -f "$SCRIPT_DIR/website/benchmark_data.js" ] && cp "$SCRIPT_DIR/website/benchmark_data.js" /tmp/futu-deploy/
  [ -f "$SCRIPT_DIR/website/tier1.html" ]        && cp "$SCRIPT_DIR/website/tier1.html"        /tmp/futu-deploy/
  [ -f "$SCRIPT_DIR/website/tier2.html" ]        && cp "$SCRIPT_DIR/website/tier2.html"        /tmp/futu-deploy/
  # 部署 Pages Functions（认证 + tier1 数据 API）
  if [ -d "$SCRIPT_DIR/website/functions" ]; then
    cp -r "$SCRIPT_DIR/website/functions" /tmp/futu-deploy/
  fi
  # 复制 wrangler.toml 并将输出目录设为当前目录（必须从 deploy 目录内运行才会编译 Functions）
  sed 's|pages_build_output_dir = "website"|pages_build_output_dir = "."|' \
    "$SCRIPT_DIR/wrangler.toml" > /tmp/futu-deploy/wrangler.toml
  cd /tmp/futu-deploy && npm_config_cache=/tmp/npm-cache npx --yes wrangler@latest pages deploy . \
    --project-name futu-portfolio-optimizer --branch main \
    --commit-dirty=true --commit-message="monthly update ${MONTH}" >> "$LOG_FILE" 2>&1
  cd /tmp
  rm -rf /tmp/futu-deploy /tmp/npm-cache
fi

{
  echo ""
  echo "  退出码: $EXIT_CODE  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 保留最近 12 个月的回测日志，删除更早的
find "$LOG_DIR" -name "backtest_*.log" -mtime +370 -delete 2>/dev/null

exit $EXIT_CODE
