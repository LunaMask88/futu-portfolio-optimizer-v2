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
import math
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
SIGNAL_DRIFT  = PatternFill("solid", fgColor="BDD7EE")  # 调仓信号：仓位漂移（浅蓝）
SIGNAL_WATCH  = PatternFill("solid", fgColor="E2EFDA")  # 调仓信号：观察（浅绿）

ALPHA_PICKS_PATH    = os.path.join(_BASE, "alpha_picks_tracker", "alpha_picks_holdings.xlsx")
HDLV_PATH           = os.path.join(_BASE, "high_dividend_low_vol", "高股息低波动模型.xlsx")
INVEST_POOL_PATH    = os.path.join(_BASE, "invest_pool_positions.json")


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
        "drift":         "🔄 建议调仓（仓位漂移）",
        "watch":         "✅ 观察",
    }
    _SIGNAL_FILL = {
        "regime_switch": SIGNAL_SWITCH,
        "monthly":       SIGNAL_MONTH,
        "drift":         SIGNAL_DRIFT,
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

YTD_START        = "2026-01-01"   # YTD 起始日期（固定）
YTD_INITIAL      = 30_000.0       # 初始本金
YTD_REBAL        = 21             # 月度调仓（交易日）
MARCH_START_DATE = "2026-03-05"   # 第二段净值图起始日


# ─────────────────────────────────────────────────────────
#  YTD 快速回测
# ─────────────────────────────────────────────────────────

def _drop_bad_ticks(df: "pd.DataFrame", tag: str = "") -> "pd.DataFrame":
    """剔除单日坏价（如 BHPLF 2026-10-15 = 0.01）：
    当日相对前一日偏离 >2x 或 <0.5x，且次日又回到原水平；或孤立的 0/负价。置为 NaN，由后续 ffill 补齐。"""
    r1 = df / df.shift(1)
    r2 = df.shift(-1) / df
    r12 = r1 * r2
    iso_zero = (df <= 0) & (df.shift(1) > 0) & (df.shift(-1) > 0)   # 仅孤立的 0/负价，长期停牌的 0 不动
    bad = (((r1 < 0.5) | (r1 > 2.0)) & (r12 >= 0.7) & (r12 <= 1.43)) | iso_zero
    n = int(bad.values.sum())
    if n:
        hits = [(str(i.date()), c) for i, c in bad.stack()[lambda x: x].index[:10]]
        print(f"  [坏价过滤{tag}] 剔除 {n} 个: {hits}")
        df = df.mask(bad)
    return df


def _run_ytd_backtest() -> tuple:
    """从 YTD_START 至最新数据日，月度调仓模拟各策略净值（含成本/Vol目标/熔断）。
    返回 (navs, rebal_weights)：
      navs:          {策略名: pd.Series(日期→净值)}，起始值 = YTD_INITIAL
      rebal_weights: {策略名: [(date_str, {ticker: weight}), ...]} 每期调仓权重
    """
    from config_v2 import (
        RISK_FREE_RATE, LOOKBACK_DAYS, CASH_COL, CASH_VOL,
        MAX_HOLDINGS, MIN_WEIGHT, OTC_TICKERS,
        COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS,
    )
    from data_v2 import get_fixed_pool
    from strategies_v2 import STRATEGIES_V2, trim_weights, apply_cluster_caps
    from backtest_v2 import apply_vol_target, apply_drawdown_cb
    from optimizer_v2 import prod_ensemble_for_backtest, load_vix_history, regime_asof

    # 优先 5 年缓存（每日更新），回退 10 年
    cache_5y  = os.path.join(_BASE, "universe_price_cache_v2.csv")
    cache_10y = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    cache_file = cache_5y if os.path.exists(cache_5y) else cache_10y
    if not os.path.exists(cache_file):
        print("  ⚠ 找不到价格缓存，跳过 YTD 回测")
        return {}

    price_df = _drop_bad_ticks(pd.read_csv(cache_file, index_col=0, parse_dates=True))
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

    # 当 n × MIN_WEIGHT > 1 时，SLSQP 可行域为空（所有下界之和超过等式约束 1），
    # 优化器必定失败并回退等权，导致最大分散化/最小波动/反转分散化等4个策略输出完全相同。
    # 限制池上限为 floor(0.9 / MIN_WEIGHT)，确保 n × MIN_WEIGHT ≤ 0.9 < 1，
    # get_fixed_pool 已按流动性排序，取前 N 只即为流动性最好的子集。
    max_pool_size = max(MAX_HOLDINGS, int(0.9 / MIN_WEIGHT))  # 默认 180
    if len(all_pool) > max_pool_size:
        all_pool = all_pool[:max_pool_size]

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
    n_rebal  = max(1, math.ceil((T - start_idx) / YTD_REBAL))

    strat_rets    = {nm: [] for nm in STRATEGIES_V2}
    strat_dates   = {nm: [] for nm in STRATEGIES_V2}
    rebal_weights = {nm: [] for nm in STRATEGIES_V2}   # 每期调仓权重
    spy_rets, spy_dates = [], []
    w_prev   = {nm: np.zeros(n) for nm in STRATEGIES_V2}
    cb_state = {nm: False       for nm in STRATEGIES_V2}
    _vix = load_vix_history(all_rets.index[0])
    _spy_px = price_sel["SPY"].dropna() if "SPY" in price_sel.columns else None
    _prev_reg = None

    for i in range(n_rebal):
        t0 = start_idx + i * YTD_REBAL
        t1 = min(t0 + YTD_REBAL, T)
        train        = all_rets.iloc[t0 - LOOKBACK_DAYS: t0]
        p_tr         = price_sel.iloc[t0 - LOOKBACK_DAYS: t0]
        hold         = all_rets.iloc[t0: t1]
        period_len   = t1 - t0
        hist_rets    = all_rets.iloc[:t0]
        tickers_list = list(train.columns)
        hold_dates   = list(all_rets.index[t0: t1])
        rebal_date   = all_rets.index[t0].strftime("%Y-%m-%d")

        _base_w = {}
        _regime = regime_asof(_spy_px, _vix, all_rets.index[t0 - 1])
        for name, fn in STRATEGIES_V2.items():
            if name == "制度集成":
                # 与生产一致：由其余基础策略经 composite/regime boost/vol target/熔断混合
                w, cb_state[name] = prod_ensemble_for_backtest(
                    _base_w, all_rets, t0, tickers_list, rf_daily,
                    _regime, _prev_reg, cb_state[name])
                _prev_reg = _regime
                rebal_weights[name].append((rebal_date, {
                    tickers_list[j]: round(float(w[j]), 6)
                    for j in range(len(tickers_list)) if w[j] >= 0.001
                }))
                daily_cost = (np.abs(w - w_prev[name]) * cost_vec).sum() / max(period_len, 1)
                strat_rets[name].extend((hold.values @ w - daily_cost).tolist())
                strat_dates[name].extend(hold_dates)
                w_prev[name] = w.copy()
                continue
            try:
                w = fn(returns=train, rf_daily=rf_daily,
                       price_df=p_tr, tickers=tickers_list)
                w = trim_weights(w, MAX_HOLDINGS)
            except Exception:
                w = np.ones(n) / n
            w = apply_cluster_caps(w, tickers_list)
            _base_w[name] = w.copy()
            w, _, _ = apply_vol_target(w, hist_rets, tickers_list)
            if len(strat_rets[name]) >= 20:
                recent = pd.Series(strat_rets[name][-60:])
                w, _, cb_state[name] = apply_drawdown_cb(
                    w, recent, tickers_list, prev_triggered=cb_state[name])
            # 记录本期调仓权重
            rebal_weights[name].append((rebal_date, {
                tickers_list[j]: round(float(w[j]), 6)
                for j in range(len(tickers_list)) if w[j] >= 0.001
            }))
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
    else:
        # SPY 不在 all_pool（可能因截断被排除），先从5年缓存直接读取
        _spy_loaded = False
        if "SPY" in price_df.columns:
            try:
                spy_series_full = price_df["SPY"].dropna()
                start_dt_ts = pd.Timestamp(YTD_START)
                spy_ytd = spy_series_full[spy_series_full.index >= start_dt_ts]
                if len(spy_ytd) >= 2:
                    s_spy = spy_ytd.pct_change().dropna()
                    navs["SPY买入持有"] = (YTD_INITIAL * (1 + s_spy).cumprod()).round(2)
                    print("  [YTD] SPY 从5年缓存直接读取（未在优化池内）")
                    _spy_loaded = True
            except Exception as _e:
                print(f"  [YTD] SPY 5年缓存读取失败: {_e}")
        if not _spy_loaded:
            # 5年缓存中 SPY 全为 NaN 或不存在，fallback 到10年缓存
            try:
                spy_fallback_path = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
                if os.path.exists(spy_fallback_path):
                    spy_df = pd.read_csv(spy_fallback_path, index_col=0, parse_dates=True)
                    if "SPY" in spy_df.columns:
                        spy_series_full = spy_df["SPY"].dropna()
                        start_dt_ts = pd.Timestamp(YTD_START)
                        spy_ytd = spy_series_full[spy_series_full.index >= start_dt_ts]
                        if len(spy_ytd) >= 2:
                            s_spy = spy_ytd.pct_change().dropna()
                            navs["SPY买入持有"] = (YTD_INITIAL * (1 + s_spy).cumprod()).round(2)
                            print("  [YTD] SPY 从 10年缓存补充成功")
            except Exception as _e:
                print(f"  [YTD] SPY fallback 读取失败: {_e}")

    return navs, rebal_weights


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
    "alpha_picks":  dict(color="#FF1493", lw=2.2, ls="-"),   # 亮粉，显眼
    "高股息低波动":  dict(color="#228B22", lw=2.0, ls="-"),   # 深绿
    "聪明钱精选":   dict(color="#FF8C00", lw=2.0, ls="-"),   # 橙色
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
    if "alpha_picks" in navs:
        strat_order.append("alpha_picks")
    if "高股息低波动" in navs:
        strat_order.append("高股息低波动")
    if "聪明钱精选" in navs:
        strat_order.append("聪明钱精选")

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

    # ── matplotlib 折线图（两个子图）→ PNG → 嵌入 ───────────
    fig, (ax, ax2) = plt.subplots(2, 1, figsize=(13, 11),
                                  facecolor="#F8F9FA",
                                  constrained_layout=True,
                                  gridspec_kw={"hspace": 0.45})
    ax.set_facecolor("#FFFFFF")
    ax2.set_facecolor("#FFFFFF")

    march_dt = pd.Timestamp(MARCH_START_DATE)

    def _plot_nav(axes, nav_series, label, st, base):
        axes.plot(nav_series.index, nav_series.values,
                  label=label, color=st["color"], lw=st["lw"], ls=st["ls"])

    # ── 上图：YTD（1月1日起）─────────────────────────────
    for sname in strat_order:
        nav = navs.get(sname)
        if nav is None or len(nav) == 0:
            continue
        st    = _YTD_STYLE.get(sname, dict(color="#AAAAAA", lw=1.2, ls="-"))
        final = float(nav.iloc[-1])
        ret   = final / YTD_INITIAL - 1
        label = f"{sname}  ${final:,.0f}  ({ret:+.1%})"
        ax.plot(nav.index, nav.values, label=label,
                color=st["color"], lw=st["lw"], ls=st["ls"])

    ax.axhline(YTD_INITIAL, color="#CCCCCC", lw=0.8, ls="--")
    ax.set_title(f"① YTD 净值对比  {YTD_START} → 今  初始 ${YTD_INITIAL:,.0f}",
                 fontsize=11, fontweight="bold", pad=8)
    ax.set_ylabel("净值 (USD)", fontsize=10)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax.xaxis.set_major_locator(mdates.MonthLocator())
    ax.yaxis.set_major_formatter(
        matplotlib.ticker.FuncFormatter(lambda x, _: f"${x:,.0f}"))
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper left", fontsize=7.5, framealpha=0.88,
              edgecolor="#DDDDDD", ncol=1)
    for spine in ax.spines.values():
        spine.set_edgecolor("#DDDDDD")

    # ── 下图：从 MARCH_START_DATE 起，重新基准化到 $30,000 ──
    has_march = False
    for sname in strat_order:
        nav = navs.get(sname)
        if nav is None or len(nav) == 0:
            continue
        # 找 >= march_dt 的切片
        nav_march = nav[nav.index >= march_dt]
        if len(nav_march) == 0:
            continue
        # 以第一个可用日的净值重新基准化
        base_val = float(nav_march.iloc[0])
        if base_val == 0:
            continue
        rebased   = nav_march / base_val * YTD_INITIAL
        st        = _YTD_STYLE.get(sname, dict(color="#AAAAAA", lw=1.2, ls="-"))
        final_r   = float(rebased.iloc[-1])
        ret_r     = final_r / YTD_INITIAL - 1
        label_r   = f"{sname}  ${final_r:,.0f}  ({ret_r:+.1%})"
        ax2.plot(rebased.index, rebased.values, label=label_r,
                 color=st["color"], lw=st["lw"], ls=st["ls"])
        has_march = True

    ax2.axhline(YTD_INITIAL, color="#CCCCCC", lw=0.8, ls="--")
    ax2.set_title(f"② {MARCH_START_DATE} 起净值对比  初始 ${YTD_INITIAL:,.0f}",
                  fontsize=11, fontweight="bold", pad=8)
    ax2.set_ylabel("净值 (USD)", fontsize=10)
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax2.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=0))  # 每周一
    ax2.yaxis.set_major_formatter(
        matplotlib.ticker.FuncFormatter(lambda x, _: f"${x:,.0f}"))
    ax2.grid(True, alpha=0.3)
    if has_march:
        ax2.legend(loc="upper left", fontsize=7.5, framealpha=0.88,
                   edgecolor="#DDDDDD", ncol=1)
    else:
        ax2.text(0.5, 0.5, f"{MARCH_START_DATE} 起暂无数据",
                 transform=ax2.transAxes, ha="center", va="center",
                 fontsize=12, color="#888888")
    for spine in ax2.spines.values():
        spine.set_edgecolor("#DDDDDD")

    fig.autofmt_xdate(rotation=30, ha="right")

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
#  策略 Sheet YTD 历史权重回填
# ─────────────────────────────────────────────────────────

def _backfill_strategy_ytd(wb, rebal_weights: dict) -> None:
    """把 YTD 模拟的每期调仓权重写入各策略 Sheet（一期一行）。
    已存在的行直接覆盖；后续真实 optimizer 数据写入时会再次覆盖同日期行。
    """
    for sname, periods in rebal_weights.items():
        if sname not in wb.sheetnames:
            continue
        ws = wb[sname]
        for date_str, weights in periods:
            _update_strategy_sheet(ws, date_str, weights)


# ─────────────────────────────────────────────────────────
#  Sheet "今日概况"（首页仪表盘）
# ─────────────────────────────────────────────────────────

_REBAL_STATE_PATH = os.path.join(_BASE, "run_history_v2", "rebal_state.json")

_SIGNAL_BIG_FILL = {
    "regime_switch": PatternFill("solid", fgColor="FF4444"),   # 鲜红
    "monthly":       PatternFill("solid", fgColor="FFB800"),   # 金橙
    "drift":         PatternFill("solid", fgColor="5BA3D9"),   # 蓝色
    "watch":         PatternFill("solid", fgColor="70C97E"),   # 草绿
}
_SIGNAL_BIG_TEXT = {
    "regime_switch": "⚠  立即调仓  —  制度切换",
    "monthly":       "📅  月度调仓日",
    "drift":         "🔄  建议调仓  —  仓位漂移超阈值",
    "watch":         "✅  观察中，无需操作",
}


def _update_dashboard_sheet(wb, data: dict) -> None:
    """重建首页「今日概况」Sheet：大字信号 + 关键指标 + 调仓历史。"""
    shname = "今日概况"
    if shname in wb.sheetnames:
        del wb[shname]
    ws = wb.create_sheet(shname, 0)   # 始终排在第一位

    run_date     = data.get("run_date", datetime.now().strftime("%Y-%m-%d"))
    regime       = data.get("regime", "N/A")
    vix          = data.get("vix")
    vol_scale    = data.get("vol_scale", 1.0)
    port_dd      = data.get("port_drawdown", 0.0)
    cb           = data.get("cb_triggered", False)
    rebal_signal = data.get("rebal_signal", "watch")
    td_since     = data.get("td_since_rebal", 0)
    regime_label = _REGIME_LABELS.get(regime, regime)

    # ── 读取调仓状态 ───────────────────────────────────────
    rebal_state   = {}
    if os.path.exists(_REBAL_STATE_PATH):
        with open(_REBAL_STATE_PATH, encoding="utf-8") as f:
            rebal_state = json.load(f)
    last_rebal_date = rebal_state.get("last_rebal_date", run_date)

    # 预计下次调仓日（上次调仓日 +21 交易日）
    try:
        next_rebal_dt = np.busday_offset(
            pd.Timestamp(last_rebal_date).date(), 21, roll="forward")
        next_rebal_str = str(next_rebal_dt)
    except Exception:
        next_rebal_str = "N/A"

    # ── 样式常量 ────────────────────────────────────────────
    title_font   = Font(bold=True, size=16)
    label_font   = Font(bold=True, size=10)
    value_font   = Font(size=10)
    signal_font  = Font(bold=True, size=18, color="FFFFFF")
    section_font = Font(bold=True, size=11, color="2B2D42")
    section_fill = PatternFill("solid", fgColor="D9E1F2")
    mid_fill     = PatternFill("solid", fgColor="F5F5F5")

    def _w(col): return get_column_letter(col)

    # ── 标题 ───────────────────────────────────────────────
    ws.merge_cells("A1:F1")
    c = ws["A1"]
    c.value     = f"Futu Portfolio Optimizer V2  —  今日概况  {run_date}"
    c.font      = title_font
    c.fill      = PatternFill("solid", fgColor="2B2D42")
    c.font      = Font(bold=True, size=14, color="FFFFFF")
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 30

    # ── 大字信号框（rows 3-5）──────────────────────────────
    ws.merge_cells("A3:F5")
    sig_cell = ws["A3"]
    sig_cell.value     = _SIGNAL_BIG_TEXT.get(rebal_signal, "✅  观察中，无需操作")
    sig_cell.font      = Font(bold=True, size=20,
                              color="FFFFFF" if rebal_signal != "watch" else "1A5C2A")
    sig_cell.fill      = _SIGNAL_BIG_FILL.get(rebal_signal,
                                               _SIGNAL_BIG_FILL["watch"])
    sig_cell.alignment = Alignment(horizontal="center", vertical="center")
    for r in (3, 4, 5):
        ws.row_dimensions[r].height = 22

    # ── 调仓天数 & 下次预计（row 7）────────────────────────
    ws["A7"].value = f"距上次调仓：{td_since} 个交易日"
    ws["A7"].font  = Font(bold=True, size=11)
    ws["D7"].value = f"下次月度调仓预计：{next_rebal_str}"
    ws["D7"].font  = Font(bold=True, size=11)

    # ── 市场状态表（rows 9-14）────────────────────────────
    ws.merge_cells("A9:F9")
    ws["A9"].value     = "  市场状态"
    ws["A9"].font      = section_font
    ws["A9"].fill      = section_fill
    ws["A9"].alignment = Alignment(horizontal="left", vertical="center")

    metrics = [
        ("制度",    regime_label,
         REGIME_BULL if str(regime).startswith("bull") else REGIME_BEAR),
        ("VIX",    f"{vix:.1f}" if vix is not None else "N/A",   None),
        ("Vol缩放", f"{vol_scale:.2f}×",                          None),
        ("组合回撤", f"{port_dd:.2%}",
         SCORE_LOW if port_dd < -0.05 else mid_fill),
        ("CB熔断",  "是 ⚠" if cb else "否",
         SCORE_LOW if cb else mid_fill),
        ("调仓成本", f"{data.get('cost_bps', 0):.1f} bps",        None),
    ]
    for ri, (lbl, val, fill) in enumerate(metrics, 10):
        lc = ws.cell(ri, 1)
        vc = ws.cell(ri, 2)
        lc.value, lc.font, lc.fill = lbl, label_font, mid_fill
        lc.alignment = Alignment(horizontal="right", vertical="center")
        vc.value, vc.font = val, value_font
        if fill:
            vc.fill = fill
        vc.alignment = Alignment(horizontal="left", vertical="center")
        ws.merge_cells(f"B{ri}:F{ri}")

    # ── 调仓历史（row 16 起）──────────────────────────────
    ws.merge_cells("A16:F16")
    ws["A16"].value     = "  近期调仓历史（rebal_signal = monthly / regime_switch）"
    ws["A16"].font      = section_font
    ws["A16"].fill      = section_fill
    ws["A16"].alignment = Alignment(horizontal="left", vertical="center")

    hist_headers = ["日期", "触发原因", "制度", "距上次(TD)"]
    for ci, h in enumerate(hist_headers, 1):
        c = ws.cell(17, ci)
        c.value, c.fill, c.font = h, HEADER_FILL, HEADER_FONT
        c.alignment = Alignment(horizontal="center")

    # 扫描 JSON 历史找调仓事件
    hist_rows = []
    if os.path.isdir(HIST_DIR):
        for fname in sorted(os.listdir(HIST_DIR)):
            if not (fname.endswith(".json") and fname[0].isdigit()):
                continue
            try:
                with open(os.path.join(HIST_DIR, fname), encoding="utf-8") as f:
                    jd = json.load(f)
                sig = jd.get("rebal_signal", "")
                if sig in ("monthly", "regime_switch", "drift"):
                    hist_rows.append((
                        jd.get("run_date", ""),
                        _SIGNAL_BIG_TEXT.get(sig, sig),
                        _REGIME_LABELS.get(jd.get("regime", ""), jd.get("regime", "")),
                        jd.get("td_since_rebal", ""),
                    ))
            except Exception:
                pass
    # 去重（同日期只保留最后一条）
    seen = {}
    for row in hist_rows:
        seen[row[0]] = row
    hist_rows = list(seen.values())

    # 反向映射：信号文本 → fill 颜色（避免脆弱的中文子串匹配）
    _text_to_fill = {v: _SIGNAL_BIG_FILL[k] for k, v in _SIGNAL_BIG_TEXT.items()}
    for ri, row_data in enumerate(hist_rows, 18):
        _fills = [None,
                  _text_to_fill.get(row_data[1], SIGNAL_MONTH),
                  None, None]
        for ci, (val, fill) in enumerate(zip(row_data, _fills), 1):
            c = ws.cell(ri, ci)
            c.value = val
            c.alignment = Alignment(horizontal="center")
            if fill:
                c.fill = fill

    # ── 列宽 ────────────────────────────────────────────────
    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 28
    ws.column_dimensions["C"].width = 16
    ws.column_dimensions["D"].width = 26
    ws.column_dimensions["E"].width = 12
    ws.column_dimensions["F"].width = 12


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
#  Sheet "策略均值"
# ─────────────────────────────────────────────────────────

AVG_START_DATE = "2026-03-05"   # 均值统计起始日期

# ─────────────────────────────────────────────────────────
#  标的元数据（公司名 / 中文名 / 行业 / 市场 / 市值），30天缓存
# ─────────────────────────────────────────────────────────

_TICKER_META_CACHE = os.path.join(_BASE, "ticker_meta_cache.json")
_META_TTL_DAYS     = 30

# 已知标的中文名映射（ETF / 主要美股 / OTC ADR）
_ZH_NAMES: dict = {
    # ETF
    "QQQ":   "纳斯达克100 ETF",
    "SPY":   "标普500 ETF",
    "GLD":   "黄金 ETF",
    "IAU":   "黄金 ETF",
    "GDX":   "黄金矿商 ETF",
    "GDXJ":  "小型金矿 ETF",
    # 美股主板
    "TSM":   "台积电",
    "BHP":   "必和必拓",
    "SCCO":  "南方铜业",
    "NEM":   "纽蒙特矿业",
    "AEM":   "加拿大鹰黄金",
    "AU":    "盎格鲁黄金",
    "GOLD":  "巴里克黄金",
    "KGC":   "金罗斯黄金",
    "AGI":   "阿卡卡黄金",
    "WPM":   "惠顿贵金属",
    "FNV":   "佛兰科内华达",
    "RGLD":  "皇家黄金",
    "PAAS":  "泛美银行",
    # OTC 日股 ADR
    "MTSUY": "三菱商事",
    "MITSY": "三菱UFJ金融",
    "MARUY": "丸红",
    "ITOCY": "伊藤忠商事",
    "SMERY": "西门子能源",
    "MIELY": "三菱电机",
    "ATEYY": "爱德万测试",
    "SMEGF": "住友电气",
    "MSBHF": "三菱商事(场外)",
    "GMBXF": "GMB Crushes",
    # OTC 欧股 ADR
    "EONGY": "意昂集团",       # E.ON SE（德国）
    "ENGIY": "昂吉集团",       # Engie SA（法国）
    "NEMCL": "纽蒙特矿业(场外)",
    "CMCLF": "康明斯",
    "NABZY": "澳洲国民银行",
    # 紫金矿业
    "ZIJMF": "紫金矿业(场外)",
    "ZIJMY": "紫金矿业 ADR",
    # 港股
    "0016.HK": "新鸿基地产",
    "0148.HK": "建滔集团",
    "0290.HK": "高飞科技",
    "0317.HK": "中船海洋与防务",
    "0340.HK": "铜冠金源",
    "0358.HK": "江西铜业",
    "0467.HK": "联合能源集团",
    "0517.HK": "中远海运国际",
    "0631.HK": "三一国际",
    "0751.HK": "创维集团",
    "0883.HK": "中国海洋石油",
    "0990.HK": "深源科技",
    "1133.HK": "哈尔滨电气",
    "1138.HK": "中远海运能源",
    "1171.HK": "兖矿能源",
    "1208.HK": "五矿资源",
    "1277.HK": "力量发展",
    "1286.HK": "英博精密",
    "1378.HK": "中国宏桥",
    "1651.HK": "辻善精密中国",
    "1729.HK": "时创科技",
    "1797.HK": "东方甄选",
    "1866.HK": "中化化肥",
    "1888.HK": "建滔积层板",
    "2038.HK": "富士胶片投资",
    "2039.HK": "中集集团",
    "2099.HK": "中国黄金国际",
    "2245.HK": "力勤资源",
    "2285.HK": "泉峰控股",
    "2314.HK": "理文造纸",
    "2315.HK": "百奥赛图-B",
    "2338.HK": "潍柴动力",
    "2400.HK": "心动公司",
    "2600.HK": "中国铝业",
    "2610.HK": "南山铝业国际",
    "2689.HK": "玖龙纸业",
    "2722.HK": "重庆机电",
    "2899.HK": "紫金矿业",
    "3330.HK": "灵宝黄金",
    "3393.HK": "威胜控股",
    "3808.HK": "中国重汽",
    "3877.HK": "中船租赁",
    "3899.HK": "中集安瑞科",
    "3939.HK": "万国黄金集团",
    "3993.HK": "洛阳钼业",
    "6869.HK": "长飞光纤",
    "9900.HK": "众云控股",
}

# ETF 静态行业映射（yfinance 对 ETF 返回 N/A，需手工维护）
_ETF_SECTOR: dict = {
    # 美股宽基
    "SPY":  "Equity ETF",
    "QQQ":  "Technology ETF",
    "IWM":  "Equity ETF",
    "VTI":  "Equity ETF",
    # 债券
    "TLT":  "Fixed Income ETF",
    "AGG":  "Fixed Income ETF",
    "HYG":  "Fixed Income ETF",
    "LQD":  "Fixed Income ETF",
    # 黄金 / 商品
    "GLD":  "Commodities ETF",
    "IAU":  "Commodities ETF",
    "GDX":  "Commodities ETF",
    "GDXJ": "Commodities ETF",
    "USO":  "Commodities ETF",
    # 能源行业 ETF
    "XLE":  "Energy ETF",
    # 国际股票
    "VGK":  "International Equity ETF",
    "EWJ":  "International Equity ETF",
    "MCHI": "International Equity ETF",
    "FXI":  "International Equity ETF",
    "INDA": "International Equity ETF",
    "EWZ":  "International Equity ETF",
    "EWT":  "International Equity ETF",
    "EWY":  "International Equity ETF",
    "VEA":  "International Equity ETF",
    "EEM":  "International Equity ETF",
    # 货币
    "UUP":  "Currency ETF",
    # 加密货币
    "IBIT": "Cryptocurrency ETF",
    "GBTC": "Cryptocurrency ETF",
}


def _fetch_zh_from_futu(tickers: list) -> dict:
    """通过 Futu OpenD 批量获取中文股票名称（subprocess 隔离，30秒超时）。
    OpenD 不可用或超时时静默返回空字典。
    """
    import subprocess, sys, json, textwrap
    if not tickers:
        return {}

    script = textwrap.dedent(r"""
import sys, json, re, logging
logging.disable(logging.CRITICAL)
tickers = json.loads(sys.argv[1])
def _has_zh(s):
    return bool(re.search(r'[\u4e00-\u9fff]', s or ''))
try:
    import futu as ft
    hk = [t for t in tickers if t.endswith('.HK')]
    us = [t for t in tickers if not t.endswith('.HK')]
    hk_map = {'HK.' + t[:-3].zfill(5): t for t in hk}
    us_map = {'US.' + t: t for t in us}
    ctx = ft.OpenQuoteContext(host='127.0.0.1', port=11111)
    result = {}
    if hk_map:
        ret, data = ctx.get_stock_basicinfo(
            ft.Market.HK, stock_type=ft.SecurityType.STOCK,
            code_list=list(hk_map.keys()))
        if ret == 0 and data is not None:
            for _, row in data.iterrows():
                orig = hk_map.get(row.get('code', ''))
                if orig and _has_zh(row.get('name', '')):
                    result[orig] = row['name']
    if us_map:
        for stype in (ft.SecurityType.STOCK, ft.SecurityType.ETF):
            ret, data = ctx.get_stock_basicinfo(
                ft.Market.US, stock_type=stype,
                code_list=list(us_map.keys()))
            if ret == 0 and data is not None:
                for _, row in data.iterrows():
                    orig = us_map.get(row.get('code', ''))
                    if orig and _has_zh(row.get('name', '')):
                        result.setdefault(orig, row['name'])
    ctx.close()
    print(json.dumps(result, ensure_ascii=False))
except Exception:
    print('{}')
""")
    try:
        proc = subprocess.run(
            [sys.executable, '-c', script, json.dumps(tickers)],
            capture_output=True, text=True, timeout=30
        )
        txt = proc.stdout.strip()
        if txt.startswith('{'):
            return json.loads(txt)
    except Exception:
        pass
    return {}


def _load_ticker_meta(tickers: list) -> dict:
    """返回 {ticker: {name, name_zh, sector, market, market_cap}}，yfinance 获取并缓存。"""
    import datetime, re
    from config_v2 import OTC_TICKERS

    def _market(t):
        if t == "CASH":       return "-"
        if t.endswith(".HK"): return "港股"
        if t in OTC_TICKERS:  return "美股OTC"
        return "美股"

    def _fmt_cap(mc, t):
        if not mc: return "-"
        cur = "HKD" if t.endswith(".HK") else "USD"
        b = mc / 1e9
        if b >= 1000: return f"{cur} {b/1000:.1f}T"
        if b >= 1:    return f"{cur} {b:.0f}B"
        return f"{cur} {mc/1e6:.0f}M"

    def _extract_zh(ticker, info):
        """从映射表或 yfinance longName 提取中文名。"""
        if ticker in _ZH_NAMES:
            return _ZH_NAMES[ticker]
        # 港股：longName 常含中文字符
        long_name = info.get("longName", "")
        if re.search(r'[\u4e00-\u9fff]', long_name):
            return long_name[:20]
        return "-"

    cache = {}
    if os.path.exists(_TICKER_META_CACHE):
        try:
            with open(_TICKER_META_CACHE, encoding="utf-8") as fh:
                cache = json.load(fh)
        except Exception:
            cache = {}

    today  = datetime.date.today().isoformat()
    cutoff = (datetime.date.today() - datetime.timedelta(days=_META_TTL_DAYS)).isoformat()
    # 缺 name_zh 或 sector="-"（非ETF）的也需重新获取
    need   = [t for t in tickers
              if t != "CASH"
              and t not in _ETF_SECTOR          # ETF 用静态映射，不需重新拉取
              and (t not in cache
                   or cache.get(t, {}).get("updated", "0") < cutoff
                   or "name_zh" not in cache.get(t, {})
                   or cache.get(t, {}).get("sector", "-") == "-")]

    if need:
        import yfinance as yf
        print(f"  获取 {len(need)} 只标的元数据...")
        for ticker in need:
            try:
                info    = yf.Ticker(ticker).info
                name    = (info.get("shortName") or info.get("longName") or ticker)[:28]
                sector  = info.get("sector") or info.get("industry") or "-"
                mc_str  = _fmt_cap(info.get("marketCap"), ticker)
                name_zh = _extract_zh(ticker, info)
            except Exception:
                name, sector, mc_str = ticker, "-", "-"
                name_zh = _ZH_NAMES.get(ticker, "-")
            cache[ticker] = {"name": name, "name_zh": name_zh,
                             "sector": sector, "market": _market(ticker),
                             "market_cap": mc_str, "updated": today}

        # 尝试用 Futu OpenD 补充/覆盖中文名（更权威）；同时补全现有缓存中 name_zh="-" 的条目
        futu_targets = list({t for t in need} | {
            t for t in tickers
            if t != "CASH"
            and cache.get(t, {}).get("name_zh", "-") == "-"
            and cache.get(t, {}).get("name_zh_src") != "futu"
        })
        print(f"  尝试从 Futu OpenD 获取中文名（{len(futu_targets)} 只，30秒超时）...")
        futu_names = _fetch_zh_from_futu(futu_targets)
        if futu_names:
            print(f"  Futu 返回 {len(futu_names)} 只标的中文名")
            for t, zh in futu_names.items():
                if t in cache:
                    cache[t]["name_zh"] = zh
                    cache[t]["name_zh_src"] = "futu"
        else:
            print("  Futu OpenD 不可用，使用备选中文名")

        try:
            with open(_TICKER_META_CACHE, "w", encoding="utf-8") as fh:
                json.dump(cache, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # 缓存中仍有 name_zh=="-" 的标的：每日最多尝试一次 Futu（每次运行都做一次快速检查）
    futu_last_try = cache.get("_futu_daily_try", "")
    missing_zh = [t for t in tickers
                  if t != "CASH"
                  and cache.get(t, {}).get("name_zh", "-") == "-"
                  and cache.get(t, {}).get("name_zh_src") != "futu"]
    if missing_zh and futu_last_try != today:
        print(f"  尝试从 Futu OpenD 补充 {len(missing_zh)} 只缺失中文名（30秒超时）...")
        futu_names = _fetch_zh_from_futu(missing_zh)
        cache["_futu_daily_try"] = today  # 无论成功失败都记录，避免重复阻塞
        if futu_names:
            print(f"  Futu 返回 {len(futu_names)} 只标的中文名")
            for t, zh in futu_names.items():
                if t in cache:
                    cache[t]["name_zh"] = zh
                    cache[t]["name_zh_src"] = "futu"
            try:
                with open(_TICKER_META_CACHE, "w", encoding="utf-8") as fh:
                    json.dump(cache, fh, ensure_ascii=False, indent=2)
            except Exception:
                pass

    # ETF 静态 sector 写回缓存（确保 tier_delivery 等直接读缓存的地方也能拿到正确数据）
    _etf_cache_dirty = False
    for t, static_sec in _ETF_SECTOR.items():
        if t in cache and cache[t].get("sector", "-") != static_sec:
            cache[t]["sector"] = static_sec
            _etf_cache_dirty = True
    if _etf_cache_dirty:
        try:
            with open(_TICKER_META_CACHE, "w", encoding="utf-8") as fh:
                json.dump(cache, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass

    result = {}
    for t in tickers:
        if t == "CASH":
            result[t] = {"name": "现金", "name_zh": "现金",
                         "sector": "-", "market": "-", "market_cap": "-"}
        else:
            e = cache.get(t, {})
            cached_zh = e.get("name_zh", "-")
            is_futu   = e.get("name_zh_src") == "futu"
            # 优先级：Futu（最权威）> _ZH_NAMES 手工映射 > yfinance 中文字符
            if is_futu and cached_zh != "-":
                name_zh = cached_zh
            else:
                name_zh = _ZH_NAMES.get(t) or (cached_zh if cached_zh != "-" else "-")
            # ETF 优先使用静态行业映射（yfinance 对 ETF 不提供 sector）
            sector = _ETF_SECTOR.get(t) or e.get("sector", "-")
            result[t] = {"name":       e.get("name", t),
                         "name_zh":    name_zh,
                         "sector":     sector,
                         "market":     e.get("market") or _market(t),
                         "market_cap": e.get("market_cap", "-")}
    return result


def _update_avg_sheet(wb) -> None:
    """重建「策略均值」Sheet：统计 AVG_START_DATE 起各策略每个标的的平均权重。
    行 = 标的，列 = 各策略 + 最终集成，值 = 均值权重（多次运行平均）。
    """
    shname = "策略均值"
    if shname in wb.sheetnames:
        del wb[shname]
    # 插在策略对比图后面
    ref_sheet = "策略对比图"
    ins_idx = (wb.sheetnames.index(ref_sheet) + 1
               if ref_sheet in wb.sheetnames else 2)
    ws = wb.create_sheet(shname, ins_idx)

    # ── 收集所有满足条件的 JSON ─────────────────────────────
    from collections import defaultdict
    # {strategy_name: {ticker: [w1, w2, ...]}}
    accum: dict = defaultdict(lambda: defaultdict(list))
    run_dates_seen = []

    if os.path.isdir(HIST_DIR):
        for fname in sorted(f for f in os.listdir(HIST_DIR)
                            if f.endswith(".json") and f[0].isdigit()):
            try:
                with open(os.path.join(HIST_DIR, fname), encoding="utf-8") as f:
                    jd = json.load(f)
            except Exception:
                continue
            rdate = jd.get("run_date", "")
            if rdate < AVG_START_DATE:
                continue
            run_dates_seen.append(rdate)
            # 各策略权重
            for sname, wdict in jd.get("all_strategies", {}).items():
                for ticker, w in wdict.items():
                    accum[sname][ticker].append(float(w))
            # 最终集成
            for ticker, w in jd.get("positions", {}).items():
                accum["最终集成"][ticker].append(float(w))

    if not accum:
        ws.cell(1, 1).value = f"暂无 {AVG_START_DATE} 起数据"
        return

    n_json     = len(run_dates_seen)           # 总 JSON 文件数（含同日多次）
    n_runs     = len(set(run_dates_seen))      # 唯一交易日数
    date_range = f"{min(run_dates_seen)} → {max(run_dates_seen)}"
    col_order  = STRATEGY_NAMES + ["最终集成", "高股息低波动"]

    # ── 计算均值，收集所有标的 ──────────────────────────────
    # 分母用 n_json（总运行次数），未出现的标的隐式计为 0%
    # 这样每列合计 ≈ 100%（每次运行权重和为 100%，故平均也为 100%）
    avg: dict = {}   # {strategy: {ticker: mean_w}}
    all_tickers: set = set()
    for sname in col_order:
        avg[sname] = {}
        for ticker, ws_list in accum.get(sname, {}).items():
            avg[sname][ticker] = round(sum(ws_list) / n_json, 6)
            if ticker != "CASH":
                all_tickers.add(ticker)

    # 按"最终集成"均值降序排列，CASH 最后
    ensemble_avg = avg.get("最终集成", {})
    sorted_tickers = sorted(all_tickers,
                            key=lambda t: ensemble_avg.get(t, 0), reverse=True)
    if "CASH" in ensemble_avg:
        sorted_tickers.append("CASH")

    # ── 获取标的元数据 ────────────────────────────────────
    meta = _load_ticker_meta(sorted_tickers)
    INFO_COLS   = ["公司名", "中文名", "行业", "市场", "市值"]
    INFO_WIDTHS = [22,       16,      14,     8,      10]
    n_info      = len(INFO_COLS)                 # 4
    strat_start = 2 + n_info                     # F = 列6，但枚举从1开始故为列6

    # ── 标题行 ──────────────────────────────────────────────
    total_cols = 1 + n_info + len(col_order)
    ws.merge_cells(f"A1:{get_column_letter(total_cols)}1")
    title_cell = ws.cell(1, 1)
    title_cell.value = (f"各策略均值持仓  {date_range}"
                        f"  共 {n_runs} 个交易日  {len(run_dates_seen)} 次运行")
    title_cell.fill      = PatternFill("solid", fgColor="2B2D42")
    title_cell.font      = Font(bold=True, size=11, color="FFFFFF")
    title_cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 22

    # ── 表头行（标的 + 信息列 + 策略名）────────────────────
    def _hdr(ci, label):
        cell = ws.cell(2, ci)
        cell.value     = label
        cell.fill      = HEADER_FILL
        cell.font      = HEADER_FONT
        cell.alignment = Alignment(horizontal="center")

    _hdr(1, "标的")
    for ci_off, label in enumerate(INFO_COLS):
        _hdr(2 + ci_off, label)
    for ci_off, sname in enumerate(col_order):
        _hdr(strat_start + ci_off, sname)
    ws.freeze_panes = f"{get_column_letter(strat_start)}3"

    # ── 数据行 ──────────────────────────────────────────────
    for ri, ticker in enumerate(sorted_tickers, 3):
        # 标的列
        tc = ws.cell(ri, 1)
        tc.value     = ticker
        tc.font      = Font(bold=(ticker == "CASH"))
        tc.alignment = Alignment(horizontal="left", vertical="center")

        # 信息列
        m = meta[ticker]
        for ci_off, key in enumerate(["name", "name_zh", "sector", "market", "market_cap"]):
            cell = ws.cell(ri, 2 + ci_off)
            cell.value     = m[key]
            cell.alignment = Alignment(horizontal="left", vertical="center")

        # 策略权重列
        for ci_off, sname in enumerate(col_order):
            w    = avg.get(sname, {}).get(ticker, 0.0)
            cell = ws.cell(ri, strat_start + ci_off)
            if w > 0:
                cell.value         = w
                cell.number_format = "0.0%"
                cell.fill = (ORANGE_FILL if w >= 0.10 else
                             PINK_FILL   if w >= 0.05 else
                             POS_LIGHT   if w >= 0.01 else NO_FILL)
            else:
                cell.value = None
            cell.alignment = Alignment(horizontal="center")

    # ── 列宽 ────────────────────────────────────────────────
    ws.column_dimensions["A"].width = 12
    for ci_off, w in enumerate(INFO_WIDTHS):
        ws.column_dimensions[get_column_letter(2 + ci_off)].width = w
    for ci_off in range(len(col_order)):
        ws.column_dimensions[get_column_letter(strat_start + ci_off)].width = 11


# ─────────────────────────────────────────────────────────
#  Alpha Picks 外部持仓
# ─────────────────────────────────────────────────────────

def _load_alpha_picks_weights() -> dict:
    """读取 alpha_picks_holdings.xlsx，返回 {date_str: {ticker: weight}}。"""
    if not os.path.exists(ALPHA_PICKS_PATH):
        return {}
    try:
        wb = load_workbook(ALPHA_PICKS_PATH, read_only=True, data_only=True)
        result = {}
        for shname in wb.sheetnames:
            ws = wb[shname]
            weights = {}
            for row in ws.iter_rows(min_row=2, values_only=True):
                ticker = row[1]
                weight = row[7]
                if ticker and weight is not None:
                    weights[str(ticker)] = float(weight)
            if weights:
                result[str(shname)] = weights
        return result
    except Exception as e:
        print(f"  ⚠ 读取 alpha_picks_holdings.xlsx 失败：{e}")
        return {}


def _compute_alpha_picks_nav() -> "pd.Series":
    """用 alpha_picks 持仓权重 + 价格缓存计算日度净值序列。"""
    weights_by_date = _load_alpha_picks_weights()
    if not weights_by_date:
        return pd.Series(dtype=float)

    cache_5y  = os.path.join(_BASE, "universe_price_cache_v2.csv")
    cache_10y = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    cache_file = cache_5y if os.path.exists(cache_5y) else cache_10y
    if not os.path.exists(cache_file):
        return pd.Series(dtype=float)

    price_df  = _drop_bad_ticks(pd.read_csv(cache_file, index_col=0, parse_dates=True))
    sorted_dates = sorted(weights_by_date.keys())
    first_dt  = pd.Timestamp(sorted_dates[0])
    price_sub = price_df[price_df.index >= first_dt].ffill()
    rets      = price_sub.pct_change().fillna(0)

    nav = YTD_INITIAL
    nav_vals, nav_idx = [], []

    for i, date_str in enumerate(sorted_dates):
        w_dict = weights_by_date[date_str]
        d0 = pd.Timestamp(date_str)
        d1 = pd.Timestamp(sorted_dates[i + 1]) if i + 1 < len(sorted_dates) else None
        period = (rets[(rets.index >= d0) & (rets.index < d1)]
                  if d1 is not None else rets[rets.index >= d0])

        avail = [t for t in w_dict if t in rets.columns]
        if not avail:
            continue
        w_arr = np.array([w_dict[t] for t in avail])

        for dt, row in period.iterrows():
            port_ret = float(row[avail].values @ w_arr)
            nav *= (1 + port_ret)
            nav_vals.append(round(nav, 2))
            nav_idx.append(dt)

    return pd.Series(nav_vals, index=nav_idx) if nav_vals else pd.Series(dtype=float)


def _update_alpha_picks_sheet(wb) -> None:
    """创建/更新 'alpha_picks' Sheet，每行=一天，列=各持仓权重。"""
    shname = "alpha_picks"
    if shname not in wb.sheetnames:
        wb.create_sheet(shname)
    ws = wb[shname]

    weights_by_date = _load_alpha_picks_weights()
    if not weights_by_date:
        ws.cell(1, 1).value = "暂无 alpha_picks 数据"
        return

    for date_str in sorted(weights_by_date.keys()):
        _update_strategy_sheet(ws, date_str, weights_by_date[date_str])
    _auto_col_widths(ws)


# ─────────────────────────────────────────────────────────
#  高股息低波动模型（HDLV）
# ─────────────────────────────────────────────────────────

def _load_hdlv_weights() -> dict:
    """读取高股息低波动模型「最新持仓」sheet，返回 {ticker: weight}（原固定目标%）。"""
    if not os.path.exists(HDLV_PATH):
        return {}
    try:
        wb = load_workbook(HDLV_PATH, read_only=True, data_only=True)
        ws = wb["最新持仓"]
        weights = {}
        for row in ws.iter_rows(min_row=3, values_only=True):
            ticker = row[2]   # Col C：代码
            weight = row[7]   # Col H：原固定目标%
            if not ticker or str(ticker).strip() in ("─", "合计", ""):
                continue
            try:
                w = float(weight) / 100.0
                if w > 0:
                    weights[str(ticker).strip()] = w
            except (TypeError, ValueError):
                pass
        return weights
    except Exception as e:
        print(f"  ⚠ 读取高股息低波动模型失败：{e}")
        return {}


def _compute_hdlv_nav() -> "pd.Series":
    """用 HDLV 固定权重 + 价格数据（含 A 股实时下载）计算日度净值序列。"""
    import yfinance as yf

    weights = _load_hdlv_weights()
    if not weights:
        return pd.Series(dtype=float)

    cache_5y  = os.path.join(_BASE, "universe_price_cache_v2.csv")
    cache_10y = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    cache_file = cache_5y if os.path.exists(cache_5y) else cache_10y
    if not os.path.exists(cache_file):
        return pd.Series(dtype=float)

    price_df = _drop_bad_ticks(pd.read_csv(cache_file, index_col=0, parse_dates=True))

    # A 股（.SS / .SZ）不在 V2 缓存里，按需下载（批量 concat 避免 DataFrame 碎片化）
    a_shares = [t for t in weights if t.endswith(".SS") or t.endswith(".SZ")]
    new_cols = {}
    for ticker in a_shares:
        if ticker not in price_df.columns:
            try:
                hist = yf.download(ticker, start=YTD_START, progress=False,
                                   auto_adjust=True)
                if not hist.empty:
                    close = hist["Close"].squeeze()   # 兼容 yfinance 新版返回 (N,1) DataFrame
                    new_cols[ticker] = close.reindex(price_df.index)
                    print(f"    A 股价格已下载：{ticker}")
            except Exception:
                pass
    if new_cols:
        price_df = pd.concat(
            [price_df, pd.DataFrame(new_cols, index=price_df.index)], axis=1
        )

    start_dt  = pd.Timestamp(YTD_START)
    price_sub = price_df[price_df.index >= start_dt].ffill()
    rets      = price_sub.pct_change().fillna(0)

    avail = [t for t in weights if t in rets.columns]
    if not avail:
        print("  ⚠ HDLV：所有标的均无价格数据，跳过 NAV 计算")
        return pd.Series(dtype=float)

    missing = [t for t in weights if t not in rets.columns]
    if missing:
        print(f"  ⚠ HDLV：{len(missing)} 只标的无数据（{', '.join(missing)}），按有效标的重新归一化")

    w_raw = np.array([weights[t] for t in avail])
    w_arr = w_raw / w_raw.sum()   # 归一化至 1

    nav_vals, nav_idx = [], []
    nav = YTD_INITIAL
    for dt, row in rets.iterrows():
        port_ret = float(row[avail].values @ w_arr)
        nav *= (1 + port_ret)
        nav_vals.append(round(nav, 2))
        nav_idx.append(dt)

    return pd.Series(nav_vals, index=nav_idx) if nav_vals else pd.Series(dtype=float)


def _update_hdlv_sheet(wb) -> None:
    """创建/更新 'HDLV' Sheet，记录当前固定持仓权重快照。"""
    shname = "HDLV"
    if shname not in wb.sheetnames:
        wb.create_sheet(shname)
    ws = wb[shname]

    weights = _load_hdlv_weights()
    if not weights:
        ws.cell(1, 1).value = "暂无 HDLV 数据"
        return

    today_str = datetime.now().strftime("%Y-%m-%d")
    _update_strategy_sheet(ws, today_str, weights)
    _auto_col_widths(ws)


# ─────────────────────────────────────────────────────────
#  聪明钱投资池（Invest Pool）
# ─────────────────────────────────────────────────────────

def _load_invest_pool_weights() -> dict:
    """读取 invest_pool_positions.json，返回 {ticker: weight}。"""
    if not os.path.exists(INVEST_POOL_PATH):
        return {}
    try:
        with open(INVEST_POOL_PATH, encoding="utf-8") as f:
            data = json.load(f)
        positions = data.get("positions", {})
        return {k: float(v) for k, v in positions.items() if k != "CASH" and float(v) > 0}
    except Exception as e:
        print(f"  ⚠ 读取投资池缓存失败：{e}")
        return {}


def _compute_invest_pool_nav() -> "pd.Series":
    """用投资池固定等权 + 价格缓存计算日度净值序列（从首次记录日起算）。"""
    weights = _load_invest_pool_weights()
    if not weights:
        return pd.Series(dtype=float)

    cache_5y  = os.path.join(_BASE, "universe_price_cache_v2.csv")
    cache_10y = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    cache_file = cache_5y if os.path.exists(cache_5y) else cache_10y
    if not os.path.exists(cache_file):
        return pd.Series(dtype=float)

    price_df  = _drop_bad_ticks(pd.read_csv(cache_file, index_col=0, parse_dates=True))
    start_dt  = pd.Timestamp(YTD_START)
    price_sub = price_df[price_df.index >= start_dt].ffill()
    rets      = price_sub.pct_change().fillna(0)

    avail = [t for t in weights if t in rets.columns]
    if not avail:
        print("  ⚠ 投资池：所有标的均无价格数据，跳过 NAV 计算")
        return pd.Series(dtype=float)

    missing = [t for t in weights if t not in rets.columns]
    if missing:
        print(f"  ⚠ 投资池：{len(missing)} 只标的无数据（{', '.join(missing[:5])}），按有效标的重新归一化")

    w_raw = np.array([weights[t] for t in avail])
    w_arr = w_raw / w_raw.sum()

    nav_vals, nav_idx = [], []
    nav = YTD_INITIAL
    for dt, row in rets.iterrows():
        port_ret = float(row[avail].values @ w_arr)
        nav *= (1 + port_ret)
        nav_vals.append(round(nav, 2))
        nav_idx.append(dt)

    return pd.Series(nav_vals, index=nav_idx) if nav_vals else pd.Series(dtype=float)


def _update_invest_pool_sheet(wb) -> None:
    """创建/更新 '投资池' Sheet，记录当前等权持仓权重快照。"""
    shname = "投资池"
    if shname not in wb.sheetnames:
        wb.create_sheet(shname)
    ws = wb[shname]

    weights = _load_invest_pool_weights()
    if not weights:
        ws.cell(1, 1).value = "暂无投资池数据（每周六更新）"
        return

    today_str = datetime.now().strftime("%Y-%m-%d")
    _update_strategy_sheet(ws, today_str, weights)
    _auto_col_widths(ws)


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

    # Sheet "汇总"
    is_new_summary = "汇总" not in wb.sheetnames
    if is_new_summary:
        wb.create_sheet("汇总", 0)
        _backfill_summary(wb)
    else:
        _update_summary_sheet(wb["汇总"], data)
    _auto_col_widths_summary(wb["汇总"])

    # YTD 回测（同时拿到每期调仓权重）
    print("  运行 YTD 回测...", end=" ", flush=True)
    ytd_result = _run_ytd_backtest()
    if isinstance(ytd_result, tuple):
        ytd_navs, ytd_rebal_weights = ytd_result
    else:                               # 兼容旧版返回值
        ytd_navs, ytd_rebal_weights = ytd_result, {}
    print("完成" if ytd_navs else "跳过（数据不足）")

    # Alpha picks NAV（注入到 ytd_navs，与其他策略同图显示）
    ap_nav = _compute_alpha_picks_nav()
    if not ap_nav.empty:
        ytd_navs["alpha_picks"] = ap_nav

    # 高股息低波动 NAV（注入到 ytd_navs）
    print("  计算高股息低波动模型净值...", end=" ", flush=True)
    hdlv_nav = _compute_hdlv_nav()
    if not hdlv_nav.empty:
        ytd_navs["高股息低波动"] = hdlv_nav
        print("完成")
    else:
        print("跳过（数据不足）")

    # 投资池 NAV（注入到 ytd_navs）
    print("  计算投资池净值...", end=" ", flush=True)
    ip_nav = _compute_invest_pool_nav()
    if not ip_nav.empty:
        ytd_navs["聪明钱精选"] = ip_nav
        print("完成")
    else:
        print("跳过（数据不足或缓存不存在）")

    # Sheet "YTD净值"（每次重建）
    _update_ytd_sheet(wb, ytd_navs)

    # Sheet "策略对比图"（每次重建）
    _update_chart_sheet(wb, data)

    # Sheet "策略均值"（每次重建）
    _update_avg_sheet(wb)

    # Sheet "元信息"
    if "元信息" not in wb.sheetnames:
        wb.create_sheet("元信息")
    _update_meta_sheet(wb["元信息"], data)
    _auto_col_widths(wb["元信息"])

    # 7 策略 Sheet：YTD模拟 → JSON历史真实数据 → 今日真实数据（优先级依次升高）
    for sname in STRATEGY_NAMES:
        if sname not in wb.sheetnames:
            wb.create_sheet(sname)
    _backfill_strategy_ytd(wb, ytd_rebal_weights)   # 1. YTD 模拟（从 2026-01-01）
    # 2. 所有历史 JSON 真实运行数据（覆盖对应日期的模拟数据）
    if os.path.isdir(HIST_DIR):
        for fname in sorted(f for f in os.listdir(HIST_DIR)
                            if f.endswith(".json") and f[0].isdigit()):
            try:
                with open(os.path.join(HIST_DIR, fname), encoding="utf-8") as f:
                    hd = json.load(f)
                hdate = hd.get("run_date")
                hstrats = hd.get("all_strategies", {})
                if hdate and hstrats:
                    for sname in STRATEGY_NAMES:
                        w = hstrats.get(sname, {})
                        if w:
                            _update_strategy_sheet(wb[sname], hdate, w)
            except Exception:
                pass
    for sname in STRATEGY_NAMES:
        _auto_col_widths(wb[sname])

    # Sheet "alpha_picks"（外部持仓，每次重建）
    _update_alpha_picks_sheet(wb)

    # Sheet "HDLV"（高股息低波动外部持仓，每次重建）
    _update_hdlv_sheet(wb)

    # Sheet "投资池"（每周六由 invest_pool_strategy.py 更新，每日读取快照）
    _update_invest_pool_sheet(wb)

    # Sheet "今日概况"（首页，每次重建）
    _update_dashboard_sheet(wb, data)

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

    # ── 注入最新收盘价（供 download-orders 调仓文件使用）────────────────
    try:
        import pandas as _pd
        _cache = os.path.join(_BASE, "universe_price_cache_v2.csv")
        _pdf   = _pd.read_csv(_cache, index_col=0, parse_dates=True)
        _last  = _pdf.ffill().iloc[-1]   # forward-fill，保证美股用前一交易日收盘价
        _pos   = set(data.get("positions", {}).keys())
        data["prices"] = {t: round(float(_last[t]), 4) for t in _pos
                          if t in _last.index and not pd.isna(_last[t])}
        print(f"  [价格] 注入 {len(data['prices'])} 只股票最新收盘价")
    except Exception as _pe:
        print(f"  [价格] 读取失败（{_pe}），download-orders 将使用 paper 持仓价格")

    try:
        from tier_delivery import deliver_daily
        deliver_daily(data)
    except Exception as _e:
        print(f"[tier_delivery] 分发失败（{_e}）")

    # ── IB Paper Trading 模拟组合更新 ──────────────────────────────────────
    try:
        import subprocess
        print("\n" + "─" * 60)
        print("  更新 IB Paper Trading 模拟组合...")
        subprocess.run(
            [sys.executable, "ib_paper_portfolios.py"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            check=False,
        )
        subprocess.run(
            [sys.executable, "ib_dashboard.py"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            check=False,
        )
    except Exception as _e:
        print(f"[ib_paper] 更新失败（{_e}）")


if __name__ == "__main__":
    main()

