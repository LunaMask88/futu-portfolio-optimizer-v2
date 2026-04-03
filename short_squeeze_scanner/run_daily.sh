#!/bin/bash
# 每日自动扫描脚本
# 日志保存在 output/run.log

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON=/Library/Frameworks/Python.framework/Versions/3.14/bin/python3
LOG="$PROJECT_DIR/output/run.log"

mkdir -p "$PROJECT_DIR/output"

echo "======================================" >> "$LOG"
echo "运行时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG"
echo "======================================" >> "$LOG"

cd "$PROJECT_DIR"

echo "── scanner ──────────────────────────" >> "$LOG"
$PYTHON scanner.py >> "$LOG" 2>&1
echo "退出码: $?" >> "$LOG"

echo "" >> "$LOG"
echo "── paper_trade ──────────────────────" >> "$LOG"
$PYTHON paper_trade.py >> "$LOG" 2>&1
echo "退出码: $?" >> "$LOG"
echo "" >> "$LOG"
