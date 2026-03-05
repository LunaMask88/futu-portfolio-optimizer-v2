"""
daily_record.py — 每日仓位 Excel 记录工具
==========================================
用法：
  python3 daily_record.py          # 运行优化器 + 更新 daily_positions.xlsx
  python3 daily_record.py --no-run # 只读最新 JSON（跳过优化器）
"""

import os
import sys
import json
import argparse
from datetime import datetime

try:
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import PatternFill, Font, Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.chart import BarChart, Reference
except ImportError:
    print("请先安装 openpyxl：pip install openpyxl")
    sys.exit(1)

_BASE      = os.path.dirname(os.path.abspath(__file__))
HIST_DIR   = os.path.join(_BASE, "run_history_v2")
EXCEL_PATH = os.path.join(_BASE, "daily_positions.xlsx")

# 策略名称顺序（与 STRATEGIES_V2 保持一致）
STRATEGY_NAMES = [
    "最大分散化", "收缩最大分散", "HRP层次RP",
    "风险平价", "最小波动", "反转分散化", "横截面动量", "制度集成",
]

# 样式
HEADER_FILL  = PatternFill("solid", fgColor="D9E1F2")   # 浅蓝（表头）
PINK_FILL    = PatternFill("solid", fgColor="FCE4D6")   # 仓位 ≥5%
ORANGE_FILL  = PatternFill("solid", fgColor="F4B942")   # 仓位 ≥10%
NO_FILL      = PatternFill(fill_type=None)
HEADER_FONT  = Font(bold=True)
SCORE_HIGH   = PatternFill("solid", fgColor="63BE7B")   # 评分 ≥0.75 深绿
SCORE_MID    = PatternFill("solid", fgColor="C6EFCE")   # 评分 0.50-0.75 浅绿
SCORE_LOW    = PatternFill("solid", fgColor="FFC7CE")   # 评分 <0.40 浅红
REGIME_BULL  = PatternFill("solid", fgColor="E2EFDA")   # 牛市浅绿
REGIME_BEAR  = PatternFill("solid", fgColor="FCE4D6")   # 熊市浅橙
POS_LIGHT    = PatternFill("solid", fgColor="D6EAF8")   # 仓位 <5% 浅蓝


# ─────────────────────────────────────────────────────────
#  工具函数
# ─────────────────────────────────────────────────────────

def _load_latest_json() -> dict:
    if not os.path.isdir(HIST_DIR):
        raise FileNotFoundError(f"目录不存在：{HIST_DIR}")
    files = sorted(f for f in os.listdir(HIST_DIR)
                   if f.endswith(".json") and f[0].isdigit())
    if not files:
        raise FileNotFoundError("run_history_v2/ 中找不到 JSON 文件")
    fpath = os.path.join(HIST_DIR, files[-1])
    print(f"  读取：{files[-1]}")
    with open(fpath, encoding="utf-8") as f:
        return json.load(f)


def _apply_header_style(ws, row: int) -> None:
    for cell in ws[row]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center")


def _find_row_by_date(ws, date_str: str) -> int | None:
    for row in ws.iter_rows(min_row=2, max_col=1):
        cell = row[0]
        if str(cell.value) == date_str:
            return cell.row
    return None


def _auto_col_widths(ws) -> None:
    for col in ws.columns:
        max_len = max((len(str(c.value)) for c in col if c.value is not None), default=6)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max_len + 2, 22)


# ─────────────────────────────────────────────────────────
#  Sheet "元信息"
# ─────────────────────────────────────────────────────────

def _update_meta_sheet(ws, data: dict) -> None:
    run_date  = data.get("run_date", datetime.now().strftime("%Y-%m-%d"))
    regime    = data.get("regime", "N/A")
    vix       = data.get("vix")
    vol_scale = data.get("vol_scale", 1.0)
    port_dd   = data.get("port_drawdown", 0.0)
    cb        = data.get("cb_triggered", False)
    composite = data.get("composite", {})

    # 确保表头
    if ws.max_row < 1 or ws.cell(1, 1).value != "日期":
        headers = (["日期", "制度", "VIX", "Vol缩放", "组合回撤", "CB触发"]
                   + [f"{n}_分" for n in STRATEGY_NAMES])
        for ci, h in enumerate(headers, 1):
            ws.cell(1, ci).value = h
        _apply_header_style(ws, 1)
        ws.freeze_panes = "B2"

    # 读取当前表头（按列号顺序）
    header = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]

    def _ensure_col(name: str) -> int:
        if name in header:
            return header.index(name) + 1
        ci = len(header) + 1
        ws.cell(1, ci).value = name
        ws.cell(1, ci).fill = HEADER_FILL
        ws.cell(1, ci).font = HEADER_FONT
        header.append(name)
        return ci

    row = _find_row_by_date(ws, run_date)
    if row is None:
        row = ws.max_row + 1

    def _set(col_name, val):
        ci = _ensure_col(col_name)
        ws.cell(row, ci).value = val

    _set("日期",    run_date)
    _set("制度",    regime)
    _set("VIX",     round(vix, 2) if vix is not None else "N/A")
    _set("Vol缩放", round(vol_scale, 4))
    _set("组合回撤", f"{port_dd:.2%}")
    _set("CB触发",  "是" if cb else "否")

    for sname in STRATEGY_NAMES:
        sc = composite.get(sname)
        val = round(float(sc), 4) if sc is not None else "N/A"
        _set(f"{sname}_分", val)


# ─────────────────────────────────────────────────────────
#  策略仓位 Sheet
# ─────────────────────────────────────────────────────────

def _update_strategy_sheet(ws, date_str: str, weights: dict) -> None:
    # 确保表头（首列 = 日期）
    if ws.max_row < 1 or ws.cell(1, 1).value != "日期":
        ws.cell(1, 1).value = "日期"
        ws.cell(1, 1).fill = HEADER_FILL
        ws.cell(1, 1).font = HEADER_FONT
        ws.freeze_panes = "B2"

    # 读取现有 ticker 列
    header = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]

    # 补充新 ticker 列
    for ticker in sorted(weights.keys()):
        if ticker not in header:
            ci = len(header) + 1
            ws.cell(1, ci).value = ticker
            ws.cell(1, ci).fill = HEADER_FILL
            ws.cell(1, ci).font = HEADER_FONT
            header.append(ticker)

    all_tickers = header[1:]   # 跳过"日期"

    # 查找或追加行
    row = _find_row_by_date(ws, date_str)
    if row is None:
        row = ws.max_row + 1

    ws.cell(row, 1).value = date_str
    ws.cell(row, 1).alignment = Alignment(horizontal="center")

    for i, ticker in enumerate(all_tickers, 2):
        w_val = weights.get(ticker, 0.0)
        cell  = ws.cell(row, i)
        cell.value         = w_val
        cell.number_format = "0.0%"
        cell.alignment     = Alignment(horizontal="right")
        # 条件格式
        if w_val >= 0.10:
            cell.fill = ORANGE_FILL
        elif w_val >= 0.05:
            cell.fill = PINK_FILL
        else:
            cell.fill = NO_FILL


# ─────────────────────────────────────────────────────────
#  Sheet "汇总"
# ─────────────────────────────────────────────────────────

# 汇总表列宽上限（持仓字符串列宽较大）
_SUMMARY_HOLDING_WIDTH = 52
_SUMMARY_SCORE_WIDTH   = 10

_REGIME_LABELS = {
    'bull_lv': "牛市低波", 'bull_hv': "牛市高波",
    'bear_lv': "熊市低波", 'bear_hv': "熊市高波",
    'bull':    "牛市",     'bear':    "熊市",
}


def _top5_str(weights: dict) -> str:
    """取非CASH前5持仓，格式：HWM 11.6%  SCGLY 6.0%  ..."""
    top = sorted(
        [(t, w) for t, w in weights.items() if t != "CASH" and w >= 0.005],
        key=lambda x: x[1], reverse=True,
    )[:5]
    return "  ".join(f"{t} {w:.1%}" for t, w in top)


def _update_summary_sheet(ws, data: dict) -> None:
    """汇总 Sheet：每行=一天，展示市场状态 + 各策略评分/前5持仓 + 最终集成仓位"""
    run_date       = data.get("run_date", datetime.now().strftime("%Y-%m-%d"))
    regime         = data.get("regime", "N/A")
    vix            = data.get("vix")
    vol_scale      = data.get("vol_scale", 1.0)
    port_dd        = data.get("port_drawdown", 0.0)
    cb             = data.get("cb_triggered", False)
    cost_bps       = data.get("cost_bps", 0.0)
    composite      = data.get("composite", {})
    all_strategies = data.get("all_strategies", {})
    positions      = data.get("positions", {})

    # ── 表头定义 ───────────────────────────────────────────────────
    base_hdrs = ["日期", "制度", "VIX", "Vol缩放", "回撤", "CB", "成本(bps)"]
    strat_hdrs = []
    for sname in STRATEGY_NAMES:
        strat_hdrs += [f"{sname}_分", f"{sname}_前5持仓"]
    all_headers = base_hdrs + strat_hdrs + ["最终集成_前5持仓"]

    # ── 初始化表头（首次创建）─────────────────────────────────────
    if ws.max_row < 1 or ws.cell(1, 1).value != "日期":
        for ci, h in enumerate(all_headers, 1):
            cell = ws.cell(1, ci)
            cell.value     = h
            cell.fill      = HEADER_FILL
            cell.font      = HEADER_FONT
            cell.alignment = Alignment(horizontal="center")
        ws.freeze_panes = "B2"

    # ── 读取当前表头（支持动态扩列）──────────────────────────────
    header = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]

    def _ensure_col(name: str) -> int:
        if name in header:
            return header.index(name) + 1
        ci = len(header) + 1
        cell = ws.cell(1, ci)
        cell.value     = name
        cell.fill      = HEADER_FILL
        cell.font      = HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
        header.append(name)
        return ci

    # ── 查找或追加行 ──────────────────────────────────────────────
    row = _find_row_by_date(ws, run_date)
    if row is None:
        row = ws.max_row + 1

    def _set(col_name, val, fill=None):
        ci    = _ensure_col(col_name)
        cell  = ws.cell(row, ci)
        cell.value     = val
        cell.alignment = Alignment(horizontal="center")
        if fill:
            cell.fill = fill

    # ── 市场状态列 ────────────────────────────────────────────────
    regime_label = _REGIME_LABELS.get(regime, regime)
    r_fill = REGIME_BULL if str(regime).startswith("bull") else REGIME_BEAR
    _set("日期",       run_date)
    _set("制度",       regime_label, fill=r_fill)
    _set("VIX",        round(vix, 1) if vix is not None else "N/A")
    _set("Vol缩放",    round(vol_scale, 2))
    _set("回撤",       f"{port_dd:.2%}")
    _set("CB",         "是" if cb else "否")
    _set("成本(bps)",  round(cost_bps, 1))

    # ── 各策略：评分（带颜色）+ 前5持仓 ──────────────────────────
    for sname in STRATEGY_NAMES:
        sc = composite.get(sname)
        if sc is not None:
            sc_val  = round(float(sc), 4)
            sc_fill = (SCORE_HIGH if sc_val >= 0.75 else
                       SCORE_MID  if sc_val >= 0.40 else
                       SCORE_LOW)
        else:
            sc_val, sc_fill = "N/A", None
        _set(f"{sname}_分", sc_val, fill=sc_fill)
        _set(f"{sname}_前5持仓", _top5_str(all_strategies.get(sname, {})))

    # ── 最终集成仓位 ──────────────────────────────────────────────
    _set("最终集成_前5持仓", _top5_str(positions))


def _auto_col_widths_summary(ws) -> None:
    """汇总 Sheet 专用列宽：评分列窄，持仓列宽"""
    for col in ws.columns:
        header_val = str(ws.cell(1, col[0].column).value or "")
        if "前5持仓" in header_val:
            max_len = max(
                (len(str(c.value)) for c in col if c.value is not None), default=20
            )
            ws.column_dimensions[get_column_letter(col[0].column)].width = min(
                max_len + 2, _SUMMARY_HOLDING_WIDTH
            )
        else:
            max_len = max(
                (len(str(c.value)) for c in col if c.value is not None), default=6
            )
            ws.column_dimensions[get_column_letter(col[0].column)].width = min(
                max_len + 2, _SUMMARY_SCORE_WIDTH
            )


def _backfill_summary(wb) -> None:
    """首次创建汇总 Sheet 时，从 run_history_v2/ 回填所有历史记录"""
    if not os.path.isdir(HIST_DIR):
        return
    files = sorted(
        f for f in os.listdir(HIST_DIR)
        if f.endswith(".json") and f[0].isdigit()
    )
    if not files:
        return
    ws = wb["汇总"]
    print(f"  回填历史记录：共 {len(files)} 条...", end=" ", flush=True)
    for fname in files:
        try:
            with open(os.path.join(HIST_DIR, fname), encoding="utf-8") as f:
                d = json.load(f)
            if d.get("run_date"):   # 只要有日期就写入，缺少的字段留空
                _update_summary_sheet(ws, d)
        except Exception:
            pass
    print("完成")


# ─────────────────────────────────────────────────────────
#  Sheet "策略对比图"
# ─────────────────────────────────────────────────────────

def _update_chart_sheet(wb, data: dict) -> None:
    """每次重建策略对比图 Sheet：评分条形图 + 仓位热力表"""
    from collections import defaultdict

    shname = "策略对比图"
    if shname in wb.sheetnames:
        del wb[shname]
    # 插在汇总后面
    ins_idx = (wb.sheetnames.index("汇总") + 1) if "汇总" in wb.sheetnames else 1
    ws = wb.create_sheet(shname, ins_idx)

    composite      = data.get("composite", {})
    all_strategies = data.get("all_strategies", {})
    run_date       = data.get("run_date", "")
    regime         = data.get("regime", "")
    n_strats       = len(STRATEGY_NAMES)

    # ── 1. 评分数据表（A1:B9）─────────────────────────────────
    for ci, h in enumerate(["策略", "综合评分"], 1):
        cell = ws.cell(1, ci)
        cell.value, cell.fill, cell.font = h, HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(horizontal="center")

    for i, sname in enumerate(STRATEGY_NAMES, 2):
        sc     = composite.get(sname)
        sc_val = round(float(sc), 4) if sc is not None else 0.0
        fill   = (SCORE_HIGH if sc_val >= 0.75 else
                  SCORE_MID  if sc_val >= 0.40 else SCORE_LOW)

        ws.cell(i, 1).value = sname
        ws.cell(i, 1).fill  = fill
        ws.cell(i, 1).font  = Font(bold=True)
        ws.cell(i, 1).alignment = Alignment(horizontal="left")

        cell = ws.cell(i, 2)
        cell.value, cell.fill          = sc_val, fill
        cell.number_format             = "0.000"
        cell.alignment                 = Alignment(horizontal="right")

    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 10

    # ── 2. 评分横向条形图（锚定 D1）─────────────────────────────
    from openpyxl.chart.data_source import AxDataSource, StrRef

    chart = BarChart()
    chart.type    = "bar"       # 横向条形
    chart.title   = f"策略综合评分对比   {run_date}   制度={regime}"
    chart.y_axis.title = "策略"
    chart.x_axis.title = "综合评分"
    chart.width   = 16
    chart.height  = 12
    chart.legend  = None

    # 数据从 row=2 开始（不含表头）
    scores_ref = Reference(ws, min_col=2, min_row=2, max_row=n_strats + 1)
    chart.add_data(scores_ref, titles_from_data=False)

    # 显式构造 StrRef 绑定策略名称到 Y 轴
    cat_ref_str = f"'{ws.title}'!$A$2:$A${n_strats + 1}"
    chart.series[0].cat = AxDataSource(strRef=StrRef(f=cat_ref_str))

    ws.add_chart(chart, "D1")

    # ── 3. 仓位热力表（A12 起）──────────────────────────────────
    # 各策略各取前 TOP_EACH 标的，取并集，再按平均权重排序展示
    TOP_EACH = 12
    union_tickers: set = set()
    for sname in STRATEGY_NAMES:
        strat_w = {t: float(w) for t, w in all_strategies.get(sname, {}).items()
                   if t != "CASH"}
        top_k = sorted(strat_w, key=strat_w.get, reverse=True)[:TOP_EACH]
        union_tickers.update(top_k)

    # 并集按平均权重降序排列（方便阅读）
    ticker_avg: dict = defaultdict(float)
    for sname in STRATEGY_NAMES:
        for ticker, w in all_strategies.get(sname, {}).items():
            if ticker in union_tickers:
                ticker_avg[ticker] += float(w) / n_strats
    top_tickers = sorted(union_tickers, key=lambda t: ticker_avg[t], reverse=True)

    hmap_row = n_strats + 3      # 评分表 + 空行
    title_cell = ws.cell(hmap_row, 1)
    title_cell.value = (f"策略仓位对比（各策略前{TOP_EACH}标的并集·共{len(top_tickers)}只·"
                        f"按平均权重排序）")
    title_cell.font  = Font(bold=True, size=11)

    hdr_row = hmap_row + 1
    ws.cell(hdr_row, 1).value = "策略 \\ 标的"
    ws.cell(hdr_row, 1).fill  = HEADER_FILL
    ws.cell(hdr_row, 1).font  = HEADER_FONT
    for j, ticker in enumerate(top_tickers, 2):
        cell = ws.cell(hdr_row, j)
        cell.value, cell.fill, cell.font = ticker, HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(horizontal="center")

    for i, sname in enumerate(STRATEGY_NAMES, hdr_row + 1):
        ws.cell(i, 1).value = sname
        ws.cell(i, 1).font  = Font(bold=True)
        ws.cell(i, 1).alignment = Alignment(horizontal="left")
        for j, ticker in enumerate(top_tickers, 2):
            w    = float(all_strategies.get(sname, {}).get(ticker, 0.0))
            cell = ws.cell(i, j)
            cell.value         = w if w > 0 else None
            cell.number_format = "0.0%"
            cell.alignment     = Alignment(horizontal="center")
            cell.fill = (ORANGE_FILL if w >= 0.10 else
                         PINK_FILL   if w >= 0.05 else
                         POS_LIGHT   if w > 0     else NO_FILL)

    # 列宽（按实际并集列数）
    for j in range(2, len(top_tickers) + 2):
        ws.column_dimensions[get_column_letter(j)].width = 9


# ─────────────────────────────────────────────────────────
#  主流程
# ─────────────────────────────────────────────────────────

def update_excel(data: dict) -> None:
    run_date       = data.get("run_date", datetime.now().strftime("%Y-%m-%d"))
    all_strategies = data.get("all_strategies", {})

    # 打开或新建
    if os.path.exists(EXCEL_PATH):
        wb = load_workbook(EXCEL_PATH)
    else:
        wb = Workbook()
        # 删除默认空 Sheet
        for name in wb.sheetnames:
            if name in ("Sheet", "Sheet1"):
                del wb[name]

    # Sheet "汇总"（排在最前）
    # 首次创建：由 _backfill_summary 按文件时序统一写入（包含今天）
    # 已存在：只更新今天一行
    is_new_summary = "汇总" not in wb.sheetnames
    if is_new_summary:
        wb.create_sheet("汇总", 0)
        _backfill_summary(wb)       # 按时间顺序回填全部历史（含今天）
    else:
        _update_summary_sheet(wb["汇总"], data)
    _auto_col_widths_summary(wb["汇总"])

    # Sheet "策略对比图"（每次重建）
    _update_chart_sheet(wb, data)

    # Sheet "元信息"
    if "元信息" not in wb.sheetnames:
        wb.create_sheet("元信息")
    _update_meta_sheet(wb["元信息"], data)
    _auto_col_widths(wb["元信息"])

    # 7 策略 Sheet
    for sname in STRATEGY_NAMES:
        if sname not in wb.sheetnames:
            wb.create_sheet(sname)
        weights = all_strategies.get(sname, {})
        _update_strategy_sheet(wb[sname], run_date, weights)
        _auto_col_widths(wb[sname])

    wb.save(EXCEL_PATH)
    print(f"✓ daily_positions.xlsx 已更新（{run_date}）")
    print(f"  路径：{EXCEL_PATH}")


def main():
    ap = argparse.ArgumentParser(description="每日仓位 Excel 记录工具")
    ap.add_argument("--no-run", action="store_true",
                    help="跳过优化器，直接读取最新 JSON")
    args = ap.parse_args()

    if not args.no_run:
        print("═" * 60)
        print("  正在运行 Futu Portfolio Optimizer V2...")
        print("═" * 60)
        from optimizer_v2 import run_v2
        run_v2(budget=30000)

    print("\n读取最新 JSON...")
    data = _load_latest_json()

    if not data.get("all_strategies"):
        print("\n⚠  JSON 中缺少 all_strategies 字段。")
        print("   请确认使用的是最新版 optimizer_v2.py，并重新运行一次优化器。")
        sys.exit(1)

    update_excel(data)


if __name__ == "__main__":
    main()
