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

import numpy as np
import pandas as pd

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
SIGNAL_SWITCH = PatternFill("solid", fgColor="FF7070")  # 调仓信号：制度切换（红）
SIGNAL_MONTH  = PatternFill("solid", fgColor="FFD966")  # 调仓信号：月度调仓日（橙黄）
SIGNAL_WATCH  = PatternFill("solid", fgColor="E2EFDA")  # 调仓信号：观察（浅绿）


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
    rebal_signal   = data.get("rebal_signal",   "watch")
    td_since_rebal = data.get("td_since_rebal", 0)

    # ── 表头定义 ───────────────────────────────────────────────────
    base_hdrs = ["日期", "调仓建议", "距上次(TD)", "制度", "VIX", "Vol缩放", "回撤", "CB", "成本(bps)"]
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

    _SIGNAL_TEXT = {
        "regime_switch": "⚠ 立即调仓（制度切换）",
        "monthly":       "📅 月度调仓日",
        "watch":         "✅ 观察",
    }
    _SIGNAL_FILL = {
        "regime_switch": SIGNAL_SWITCH,
        "monthly":       SIGNAL_MONTH,
        "watch":         SIGNAL_WATCH,
    }

    _set("日期",        run_date)
    _set("调仓建议",    _SIGNAL_TEXT.get(rebal_signal, "✅ 观察"),
                        fill=_SIGNAL_FILL.get(rebal_signal, SIGNAL_WATCH))
    _set("距上次(TD)",  td_since_rebal)
    _set("制度",        regime_label, fill=r_fill)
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
#  YTD 回测常量
# ─────────────────────────────────────────────────────────

YTD_START   = "2026-01-01"   # YTD 起始日期（固定）
YTD_INITIAL = 30_000.0       # 初始本金
YTD_REBAL   = 21             # 月度调仓（交易日）


# ─────────────────────────────────────────────────────────
#  YTD 快速回测
# ─────────────────────────────────────────────────────────

def _run_ytd_backtest() -> dict:
    """从 YTD_START 至最新数据日，月度调仓模拟各策略净值（含成本/Vol目标/熔断）。
    返回 {策略名: pd.Series(日期→净值)}，起始值 = YTD_INITIAL。
    """
    from config_v2 import (
        RISK_FREE_RATE, LOOKBACK_DAYS, CASH_COL, CASH_VOL,
        MAX_HOLDINGS, OTC_TICKERS,
        COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS,
    )
    from data_v2 import get_fixed_pool
    from strategies_v2 import STRATEGIES_V2, trim_weights, apply_cluster_caps
    from backtest_v2 import apply_vol_target, apply_drawdown_cb

    # 优先 5 年缓存（每日更新），回退 10 年
    cache_5y  = os.path.join(_BASE, "universe_price_cache_v2.csv")
    cache_10y = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    cache_file = cache_5y if os.path.exists(cache_5y) else cache_10y
    if not os.path.exists(cache_file):
        print("  ⚠ 找不到价格缓存，跳过 YTD 回测")
        return {}

    price_df = pd.read_csv(cache_file, index_col=0, parse_dates=True)
    vol_c    = os.path.join(_BASE, "universe_price_cache_v2_volume.csv")
    volume_df = (pd.read_csv(vol_c, index_col=0, parse_dates=True)
                 if os.path.exists(vol_c)
                 else pd.DataFrame(index=price_df.index,
                                   columns=price_df.columns, dtype=float).fillna(0))

    non_cash = [c for c in price_df.columns if c != CASH_COL]
    pool_raw = get_fixed_pool(price_df[non_cash],
                              volume_df.reindex(columns=non_cash),
                              price_df.index[0])
    all_pool = [c for c in pool_raw if c in price_df.columns and c != CASH_COL]

    price_sel = price_df[all_pool].copy()
    rf_daily  = RISK_FREE_RATE / 252
    rng       = np.random.default_rng(42)
    price_sel[CASH_COL] = 100.0 * np.cumprod(
        1.0 + rf_daily + rng.normal(0, CASH_VOL, len(price_sel)))

    all_rets = price_sel.ffill().bfill().pct_change().dropna()

    start_dt  = pd.Timestamp(YTD_START)
    start_idx = all_rets.index.searchsorted(start_dt)
    if start_idx >= len(all_rets) or start_idx < LOOKBACK_DAYS:
        print("  ⚠ 价格缓存数据不足以覆盖 YTD 起始日，跳过")
        return {}

    T        = len(all_rets)
    n        = all_rets.shape[1]
    columns  = list(all_rets.columns)
    cost_vec = np.array([
        COST_HK_BPS     / 10000 if col.endswith('.HK') else
        COST_OTC_BPS    / 10000 if col in OTC_TICKERS  else
        COST_LISTED_BPS / 10000
        for col in columns
    ])
    spy_idx  = columns.index("SPY") if "SPY" in columns else None
    n_rebal  = max(1, (T - start_idx) // YTD_REBAL)

    strat_rets  = {nm: [] for nm in STRATEGIES_V2}
    strat_dates = {nm: [] for nm in STRATEGIES_V2}
    spy_rets, spy_dates = [], []
    w_prev   = {nm: np.zeros(n) for nm in STRATEGIES_V2}
    cb_state = {nm: False       for nm in STRATEGIES_V2}

    for i in range(n_rebal):
        t0 = start_idx + i * YTD_REBAL
        t1 = min(t0 + YTD_REBAL, T)
        train       = all_rets.iloc[t0 - LOOKBACK_DAYS: t0]
        p_tr        = price_sel.iloc[t0 - LOOKBACK_DAYS: t0]
        hold        = all_rets.iloc[t0: t1]
        period_len  = t1 - t0
        hist_rets   = all_rets.iloc[:t0]
        tickers_list = list(train.columns)
        hold_dates  = list(all_rets.index[t0: t1])

        for name, fn in STRATEGIES_V2.items():
            try:
                w = fn(returns=train, rf_daily=rf_daily,
                       price_df=p_tr, tickers=tickers_list)
                w = trim_weights(w, MAX_HOLDINGS)
            except Exception:
                w = np.ones(n) / n
            w = apply_cluster_caps(w, tickers_list)
            w, _, _ = apply_vol_target(w, hist_rets, tickers_list)
            if len(strat_rets[name]) >= 20:
                recent = pd.Series(strat_rets[name][-60:])
                w, _, cb_state[name] = apply_drawdown_cb(
                    w, recent, tickers_list, prev_triggered=cb_state[name])
            daily_cost = (np.abs(w - w_prev[name]) * cost_vec).sum() / max(period_len, 1)
            strat_rets[name].extend((hold.values @ w - daily_cost).tolist())
            strat_dates[name].extend(hold_dates)
            w_prev[name] = w.copy()

        if spy_idx is not None:
            spy_rets.extend(hold.iloc[:, spy_idx].tolist())
            spy_dates.extend(hold_dates)

    navs: dict = {}
    for name in STRATEGIES_V2:
        s = pd.Series(strat_rets[name], index=strat_dates[name])
        navs[name] = (YTD_INITIAL * (1 + s).cumprod()).round(2)
    if spy_rets:
        s_spy = pd.Series(spy_rets, index=spy_dates)
        navs["SPY买入持有"] = (YTD_INITIAL * (1 + s_spy).cumprod()).round(2)

    return navs


# ─────────────────────────────────────────────────────────
#  Sheet "YTD净值"
# ─────────────────────────────────────────────────────────

_YTD_STYLE = {
    "收缩最大分散": dict(color="#E63946", lw=2.0, ls="-"),
    "最大分散化":   dict(color="#F4A261", lw=1.6, ls="-"),
    "制度集成":     dict(color="#2A9D8F", lw=1.6, ls="-"),
    "HRP层次RP":   dict(color="#457B9D", lw=1.4, ls="--"),
    "风险平价":     dict(color="#6A0572", lw=1.4, ls="--"),
    "最小波动":     dict(color="#A8DADC", lw=1.4, ls="--"),
    "反转分散化":   dict(color="#FF6B35", lw=1.4, ls="-."),
    "横截面动量":   dict(color="#1D3557", lw=1.4, ls=":"),
    "SPY买入持有":  dict(color="#888888", lw=1.8, ls="-"),
}


def _update_ytd_sheet(wb, navs: dict) -> None:
    """写入 YTD 日度净值表（数据） + matplotlib 折线图（嵌入PNG）。"""
    import io
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    import matplotlib.font_manager as _fm
    from matplotlib import rcParams
    from openpyxl.drawing.image import Image as XLImage

    # CJK 字体
    _cjk = ["Arial Unicode MS", "Heiti TC", "Hiragino Sans GB", "PingFang SC", "SimHei"]
    _avail = {f.name for f in _fm.fontManager.ttflist}
    for _font in _cjk:
        if _font in _avail:
            rcParams["font.sans-serif"] = [_font] + rcParams.get("font.sans-serif", [])
            rcParams["font.family"] = "sans-serif"
            break
    rcParams["axes.unicode_minus"] = False

    shname = "YTD净值"
    if shname in wb.sheetnames:
        del wb[shname]
    ins_idx = (wb.sheetnames.index("策略对比图") + 1
               if "策略对比图" in wb.sheetnames else 2)
    ws = wb.create_sheet(shname, ins_idx)

    if not navs:
        ws.cell(1, 1).value = f"暂无 {YTD_START} 后数据"
        return

    strat_order = [n for n in STRATEGY_NAMES if n in navs]
    if "SPY买入持有" in navs:
        strat_order.append("SPY买入持有")

    # ── 标题行 ──────────────────────────────────────────────
    title = f"YTD 策略净值  起始 {YTD_START}  初始 ${YTD_INITIAL:,.0f}"
    ws.cell(1, 1).value = title
    ws.cell(1, 1).font  = Font(bold=True, size=11)

    # ── 表头 ────────────────────────────────────────────────
    ws.cell(2, 1).value = "日期"
    ws.cell(2, 1).fill  = HEADER_FILL
    ws.cell(2, 1).font  = HEADER_FONT
    ws.cell(2, 1).alignment = Alignment(horizontal="center")
    for j, sname in enumerate(strat_order, 2):
        cell = ws.cell(2, j)
        cell.value, cell.fill, cell.font = sname, HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(horizontal="center")
    ws.freeze_panes = "B3"

    # ── 日度 NAV ────────────────────────────────────────────
    all_dates = sorted(set().union(*[set(nav.index) for nav in navs.values()]))
    for i, dt in enumerate(all_dates, 3):
        ws.cell(i, 1).value     = dt.strftime("%Y-%m-%d")
        ws.cell(i, 1).alignment = Alignment(horizontal="center")
        for j, sname in enumerate(strat_order, 2):
            nav = navs.get(sname)
            if nav is not None and dt in nav.index:
                cell = ws.cell(i, j)
                cell.value         = float(nav[dt])
                cell.number_format = '"$"#,##0.00'
                cell.alignment     = Alignment(horizontal="right")

    # ── 最新收益汇总行 ──────────────────────────────────────
    sum_row = len(all_dates) + 3
    ws.cell(sum_row, 1).value = "当前净值"
    ws.cell(sum_row, 1).font  = HEADER_FONT
    ws.cell(sum_row, 1).fill  = HEADER_FILL
    for j, sname in enumerate(strat_order, 2):
        nav = navs.get(sname)
        if nav is not None and len(nav):
            final = float(nav.iloc[-1])
            ret   = final / YTD_INITIAL - 1
            cell  = ws.cell(sum_row, j)
            cell.value         = f"${final:,.0f}  ({ret:+.1%})"
            cell.font          = Font(bold=True)
            cell.fill          = (SCORE_HIGH if ret > 0.03 else
                                  SCORE_MID  if ret > 0    else SCORE_LOW)
            cell.alignment     = Alignment(horizontal="center")

    # ── matplotlib 折线图 → PNG → 嵌入 ──────────────────────
    fig, ax = plt.subplots(figsize=(13, 6), facecolor="#F8F9FA")
    ax.set_facecolor("#FFFFFF")

    for sname in strat_order:
        nav = navs.get(sname)
        if nav is None or len(nav) == 0:
            continue
        st = _YTD_STYLE.get(sname, dict(color="#AAAAAA", lw=1.2, ls="-"))
        final = float(nav.iloc[-1])
        ret   = final / YTD_INITIAL - 1
        label = f"{sname}  ${final:,.0f}  ({ret:+.1%})"
        ax.plot(nav.index, nav.values, label=label,
                color=st["color"], lw=st["lw"], ls=st["ls"])

    ax.axhline(YTD_INITIAL, color="#CCCCCC", lw=0.8, ls="--")
    ax.set_title(f"YTD 策略净值对比  {YTD_START} → 今  初始 ${YTD_INITIAL:,.0f}",
                 fontsize=12, fontweight="bold", pad=10)
    ax.set_ylabel("净值 (USD)", fontsize=10)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax.xaxis.set_major_locator(mdates.MonthLocator())
    fig.autofmt_xdate(rotation=30, ha="right")
    ax.yaxis.set_major_formatter(
        matplotlib.ticker.FuncFormatter(lambda x, _: f"${x:,.0f}"))
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper left", fontsize=8, framealpha=0.88,
              edgecolor="#DDDDDD", ncol=1)
    for spine in ax.spines.values():
        spine.set_edgecolor("#DDDDDD")

    plt.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130, bbox_inches="tight",
                facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)

    img = XLImage(buf)
    img.anchor = f"A{sum_row + 2}"
    ws.add_image(img)

    # ── 列宽 ────────────────────────────────────────────────
    ws.column_dimensions["A"].width = 12
    for j in range(2, len(strat_order) + 2):
        ws.column_dimensions[get_column_letter(j)].width = 16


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

    # Sheet "YTD净值"（每次重建：重跑 YTD 快速回测）
    print("  运行 YTD 回测...", end=" ", flush=True)
    ytd_navs = _run_ytd_backtest()
    _update_ytd_sheet(wb, ytd_navs)
    print("完成" if ytd_navs else "跳过（数据不足）")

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
