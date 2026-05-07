"""
monthly_report.py — 月度回测报告生成工具
=========================================
用法：
  python3 monthly_report.py               # 标准回测（约15分钟）
  python3 monthly_report.py --sensitivity # 含参数敏感性测试（更慢）
输出：monthly_report_YYYYMM.xlsx（当前年月）
"""

import os
import sys
import argparse
import json
import shutil
import subprocess
import tempfile
import numpy as np
import pandas as pd
import yfinance as yf
from datetime import datetime

try:
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill, Font, Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.styles.borders import Border, Side
except ImportError:
    print("请先安装 openpyxl：pip install openpyxl")
    sys.exit(1)

from config_v2 import (
    _BASE, RISK_FREE_RATE, LOOKBACK_DAYS, DATA_YEARS, TOP_N,
    CACHE_FILE, CASH_COL, CASH_VOL, FORCE_INCLUDE,
    UNIVERSE_SIZE, MIN_DATA_DAYS,
)
from data_v2 import (
    get_universe, download_universe_prices,
    screen_stocks_v2, validate_data_integrity,
)
from backtest_v2 import (
    run_oos_validation, run_walkforward_validation,
    run_fixed_pool_backtest, run_stress_test, run_combined_scorecard_v2,
    _comp_scores, _pct_rank,
    WINDOWS, PERIOD_W, MIN_HIST_DAYS,
)
from strategies_v2 import STRATEGIES_V2
from benchmark_comparison import get_benchmark_results_multi

# ─── 颜色常量 ────────────────────────────────────────────────────────
_FILL_ORANGE  = PatternFill("solid", fgColor="F4B942")   # 第1名
_FILL_YELLOW  = PatternFill("solid", fgColor="FFEB9C")   # 第2-3名
_FILL_DKGREEN = PatternFill("solid", fgColor="63BE7B")   # 分>0.80
_FILL_GREEN   = PatternFill("solid", fgColor="C6EFCE")   # 分0.65-0.80
_FILL_RED     = PatternFill("solid", fgColor="FFC7CE")   # 分<0.50
_FILL_HEADER  = PatternFill("solid", fgColor="D9E1F2")   # 表头蓝
_FILL_SEC1    = PatternFill("solid", fgColor="BDD7EE")   # 3年段
_FILL_SEC2    = PatternFill("solid", fgColor="DDEBF7")   # 5年段
_FILL_SEC3    = PatternFill("solid", fgColor="EBF3FA")   # 10年段
_FILL_GGREEN  = PatternFill("solid", fgColor="C6EFCE")   # 正值绿
_FONT_BOLD    = Font(bold=True)
_CENTER       = Alignment(horizontal="center")
_RIGHT        = Alignment(horizontal="right")


# ─────────────────────────────────────────────────────────────────────
#  数据加载（复用 run_backtest_v2 管线）
# ─────────────────────────────────────────────────────────────────────

def _prepare_data():
    """加载股票池和价格数据，返回 (all_rets, price_sel, volume_df, top_codes, rf_daily)"""
    rf_daily = RISK_FREE_RATE / 252

    print("[1/5] 获取股票列表...")
    tickers = get_universe()
    if UNIVERSE_SIZE > 0 and len(tickers) > UNIVERSE_SIZE:
        tickers = tickers[:UNIVERSE_SIZE]
    for t in FORCE_INCLUDE:
        if t not in tickers:
            tickers.append(t)

    print(f"[2/5] 下载价格+成交量数据（{DATA_YEARS}年）...")
    price_df, volume_df = download_universe_prices(tickers)
    if price_df.empty:
        raise RuntimeError("价格数据为空，请检查网络连接")

    # 补全 FORCE_INCLUDE
    missing = [t for t in FORCE_INCLUDE if t not in price_df.columns]
    if missing:
        end_   = pd.Timestamp.today()
        start_ = end_ - pd.Timedelta(days=int(DATA_YEARS * 365 * 1.1))
        try:
            raw = yf.download(missing, start=start_, end=end_,
                              auto_adjust=True, progress=False, threads=True)
            cl = (raw["Close"] if isinstance(raw.columns, pd.MultiIndex)
                  else raw[["Close"]].rename(columns={"Close": missing[0]}))
            vo = (raw["Volume"] if isinstance(raw.columns, pd.MultiIndex)
                  else raw[["Volume"]].rename(columns={"Volume": missing[0]}))
            cl.index = pd.to_datetime(cl.index).tz_localize(None)
            vo.index = pd.to_datetime(vo.index).tz_localize(None)
            price_df  = pd.concat([price_df,  cl], axis=1)
            volume_df = pd.concat([volume_df, vo], axis=1)
        except Exception as e:
            print(f"  ⚠ 强制标的补全失败: {e}")

    validate_data_integrity(price_df, volume_df, "月报数据")

    # 10年扩展缓存
    _EXT_CACHE = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    if os.path.exists(_EXT_CACHE):
        _age = (pd.Timestamp.today()
                - pd.Timestamp(os.path.getmtime(_EXT_CACHE), unit="s"))
        if _age.days < 30:
            print(f"  读取10年缓存（{_age.days}天前）")
            _ext = pd.read_csv(_EXT_CACHE, index_col=0, parse_dates=True)
            _ext.index = pd.to_datetime(_ext.index).tz_localize(None)
            price_df  = _ext
            volume_df = volume_df.reindex(index=price_df.index, fill_value=0)

    print(f"[3/5] V2 三因子筛选 TOP {TOP_N}...")
    top_codes, _ = screen_stocks_v2(price_df, volume_df, TOP_N, rf_daily)
    for t in FORCE_INCLUDE:
        if t in price_df.columns and t not in top_codes:
            top_codes.append(t)

    price_sel = price_df[top_codes].ffill().dropna(axis=1, thresh=MIN_HIST_DAYS)
    top_codes = price_sel.columns.tolist()

    # 早期上市过滤（数据超5年时启用）
    if len(price_sel) > int(5 * 252):
        _cutoff = price_sel.index[0] + pd.Timedelta(days=90)
        _early  = [c for c in price_sel.columns
                   if price_sel[c].first_valid_index() is not None
                   and price_sel[c].first_valid_index() <= _cutoff]
        if len(_early) >= 5:
            price_sel = price_sel[_early].dropna()
            top_codes = price_sel.columns.tolist()

    # 若数据不足10年且无缓存，尝试下载10年数据
    need_10y   = int(10 * 252) + LOOKBACK_DAYS + 10
    _EXT_CACHE = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    if len(price_sel) < need_10y and not os.path.exists(_EXT_CACHE):
        non_cash = [c for c in top_codes if c != CASH_COL]
        print(f"  下载 {len(non_cash)} 只股票的10年数据...")
        try:
            _ext_start = pd.Timestamp.today() - pd.Timedelta(days=int(11 * 365 * 1.05))
            _raw10 = yf.download(non_cash, start=_ext_start, end=pd.Timestamp.today(),
                                 auto_adjust=True, progress=False, threads=True)
            _cl10  = (_raw10["Close"] if isinstance(_raw10.columns, pd.MultiIndex)
                      else _raw10[["Close"]].rename(columns={"Close": non_cash[0]}))
            _cl10.index = pd.to_datetime(_cl10.index).tz_localize(None)
            _cl10 = _cl10.loc[~_cl10.index.duplicated()].sort_index()
            _cl10.to_csv(_EXT_CACHE)
            _min_d = int(5.5 * 252)
            _valid = _cl10.columns[_cl10.notna().sum() >= _min_d].tolist()
            price_sel = _cl10[[c for c in top_codes if c in _valid]].ffill().dropna()
            top_codes = price_sel.columns.tolist()
        except Exception as e:
            print(f"  ⚠ 10年数据下载失败: {e}")

    # 注入现金
    rng = np.random.default_rng(42)
    cash_rets   = rf_daily + rng.normal(0, CASH_VOL, len(price_sel))
    price_sel   = price_sel.copy()
    price_sel[CASH_COL] = 100.0 * np.cumprod(1.0 + cash_rets)
    top_codes   = top_codes + [CASH_COL]

    all_rets = price_sel.pct_change().dropna()
    data_start = price_sel.index[0].strftime("%Y-%m-%d")
    data_end   = price_sel.index[-1].strftime("%Y-%m-%d")
    print(f"  入选 {len(top_codes)} 个标的  数据：{data_start} → {data_end}")

    return all_rets, price_sel, volume_df, top_codes, rf_daily, data_start, data_end


# ─────────────────────────────────────────────────────────────────────
#  Excel 辅助
# ─────────────────────────────────────────────────────────────────────

def _hdr(ws, row: int, cols: list, fill=_FILL_HEADER):
    for ci, txt in enumerate(cols, 1):
        cell = ws.cell(row, ci)
        cell.value = txt
        cell.fill  = fill
        cell.font  = _FONT_BOLD
        cell.alignment = _CENTER


def _auto_widths(ws):
    for col in ws.columns:
        max_len = max((len(str(c.value)) for c in col if c.value is not None), default=6)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max_len + 2, 24)


def _stars(sc: float) -> str:
    if sc >= 0.80: return "★★★★★"
    if sc >= 0.65: return "★★★★☆"
    if sc >= 0.50: return "★★★☆☆"
    if sc >= 0.35: return "★★☆☆☆"
    return                "★☆☆☆☆"


def _score_fill(sc: float) -> PatternFill:
    if sc > 0.80: return _FILL_DKGREEN
    if sc >= 0.65: return _FILL_GREEN
    if sc < 0.50:  return _FILL_RED
    return PatternFill(fill_type=None)


def _pct_str(v, decimals=1):
    try:
        return f"{float(v):+.{decimals}%}" if not np.isnan(float(v)) else "N/A"
    except Exception:
        return "N/A"


def _float_str(v, decimals=3):
    try:
        return f"{float(v):.{decimals}f}" if not np.isnan(float(v)) else "N/A"
    except Exception:
        return "N/A"


# ─────────────────────────────────────────────────────────────────────
#  Sheet 写入
# ─────────────────────────────────────────────────────────────────────

def _write_scorecard(wb, final_score, period_comp, avail_wins,
                     consistency, decay_ratio, stability, stress_data):
    ws = wb.create_sheet("综合评级")
    medal = ["①","②","③","④","⑤","⑥","⑦","⑧","⑨","⑩"]

    win_hdrs = [f"{w}综合" for w in avail_wins]
    headers  = (["排名","策略","最终分","评级"]
                + win_hdrs
                + ["稳定性","OOS衰减","参数稳定","CVaR-5%","2022年化"])
    _hdr(ws, 1, headers)
    ws.freeze_panes = "A2"

    ranked = sorted(final_score.items(),
                    key=lambda x: x[1] if not np.isnan(x[1]) else -999,
                    reverse=True)
    for idx, (sname, sc) in enumerate(ranked):
        row  = idx + 2
        fill = _FILL_ORANGE if idx == 0 else (_FILL_YELLOW if idx < 3 else PatternFill(fill_type=None))

        def _cell(ci, val, num_fmt=None):
            c = ws.cell(row, ci)
            c.value     = val
            c.fill      = fill
            c.alignment = _CENTER
            if num_fmt:
                c.number_format = num_fmt

        _cell(1, medal[idx] if idx < len(medal) else str(idx+1))
        _cell(2, sname)
        sc_cell = ws.cell(row, 3)
        sc_cell.value      = round(sc, 4)
        sc_cell.fill       = fill if idx < 3 else _score_fill(sc)
        sc_cell.alignment  = _CENTER
        _cell(4, _stars(sc))

        ci = 5
        for w in avail_wins:
            v = period_comp.get(w, {}).get(sname, float("nan"))
            _cell(ci, _float_str(v)); ci += 1

        _cell(ci,   _float_str(consistency.get(sname, float("nan")))); ci += 1
        _cell(ci,   _float_str(decay_ratio.get(sname, float("nan")), 2)); ci += 1
        _cell(ci,   _float_str(stability.get(sname, float("nan")))); ci += 1

        cvar_v = stress_data.get(sname, {}).get("CVaR5", float("nan"))
        _cell(ci,   _pct_str(cvar_v)); ci += 1

        ann22  = stress_data.get(sname, {}).get("2022年化", float("nan"))
        c22    = ws.cell(row, ci)
        c22.value     = _pct_str(ann22)
        c22.fill      = fill if idx < 3 else (_FILL_GGREEN if not np.isnan(float(ann22) if ann22 else float("nan")) and float(ann22 if ann22 else float("nan")) > 0 else (_FILL_RED if not np.isnan(float(ann22) if ann22 else float("nan")) and float(ann22 if ann22 else float("nan")) < -0.10 else PatternFill(fill_type=None)))
        c22.alignment = _CENTER

    _auto_widths(ws)


def _write_history(wb, win_results, period_comp, avail_wins):
    ws = wb.create_sheet("历史表现")
    fills = {"3年": _FILL_SEC1, "5年": _FILL_SEC2, "10年": _FILL_SEC3}
    row   = 1
    medal = ["①","②","③","④","⑤","⑥","⑦","⑧","⑨","⑩"]

    for w in avail_wins:
        # 节标题行（合并单元格）
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=7)
        c = ws.cell(row, 1)
        c.value     = f"── {w} 窗口回测 ──"
        c.fill      = fills.get(w, _FILL_HEADER)
        c.font      = _FONT_BOLD
        c.alignment = _CENTER
        row += 1

        # 表头
        _hdr(ws, row, ["排名","策略","综合分","年化收益","最大回撤","夏普比率","卡玛比率"],
             fill=fills.get(w, _FILL_HEADER))
        row += 1

        results     = win_results.get(w, {})
        comp_scores = period_comp.get(w, {})
        ranked      = sorted(comp_scores.items(),
                             key=lambda x: x[1] if not np.isnan(x[1]) else -999,
                             reverse=True)
        for idx, (sname, sc) in enumerate(ranked):
            m    = results.get(sname, {})
            ws.cell(row, 1).value = medal[idx] if idx < len(medal) else str(idx+1)
            ws.cell(row, 2).value = sname
            ws.cell(row, 3).value = _float_str(sc)
            ws.cell(row, 4).value = _pct_str(m.get("年化收益",  float("nan")))
            ws.cell(row, 5).value = _pct_str(m.get("最大回撤",  float("nan")))
            ws.cell(row, 6).value = _float_str(m.get("夏普比率", float("nan")), 3)
            ws.cell(row, 7).value = _float_str(m.get("卡玛比率", float("nan")), 3)
            for ci in range(1, 8):
                ws.cell(row, ci).alignment = _CENTER
            row += 1
        row += 1   # 空行分隔

    _auto_widths(ws)


def _write_oos(wb, is_res, oos_res, decay_ratio):
    ws = wb.create_sheet("OOS验证")
    _hdr(ws, 1, ["策略","IS夏普","OOS夏普","衰减比","评级"])
    ws.freeze_panes = "A2"

    strategies = list(STRATEGIES_V2.keys())
    for idx, sname in enumerate(strategies):
        row   = idx + 2
        is_sh = is_res.get(sname,  {}).get("夏普比率", float("nan"))
        oo_sh = oos_res.get(sname, {}).get("夏普比率", float("nan"))
        dc    = decay_ratio.get(sname, float("nan"))

        ws.cell(row, 1).value = sname
        ws.cell(row, 2).value = _float_str(is_sh, 3)
        ws.cell(row, 3).value = _float_str(oo_sh, 3)

        dc_cell = ws.cell(row, 4)
        dc_cell.value     = _float_str(dc, 3)
        dc_cell.alignment = _CENTER
        if not np.isnan(dc):
            dc_cell.fill = _FILL_GREEN if dc > 1.0 else (_FILL_RED if dc < 0.5 else PatternFill(fill_type=None))

        rating = "优秀" if (not np.isnan(dc) and dc > 1.0) else \
                 "良好" if (not np.isnan(dc) and dc > 0.7) else \
                 "合格" if (not np.isnan(dc) and dc > 0.5) else \
                 "偏低" if not np.isnan(dc) else "N/A"
        ws.cell(row, 5).value = rating

        for ci in range(1, 6):
            ws.cell(row, ci).alignment = _CENTER

    _auto_widths(ws)


def _write_walkforward(wb, wf_summary):
    ws = wb.create_sheet("Walk-Forward")
    _hdr(ws, 1, ["策略","平均IS夏普","平均OOS夏普","平均衰减比","窗口数"])
    ws.freeze_panes = "A2"

    strategies = list(STRATEGIES_V2.keys())
    for idx, sname in enumerate(strategies):
        row  = idx + 2
        info = wf_summary.get(sname, {})
        ws.cell(row, 1).value = sname
        ws.cell(row, 2).value = _float_str(info.get("avg_is",    float("nan")), 3)
        ws.cell(row, 3).value = _float_str(info.get("avg_oos",   float("nan")), 3)
        ws.cell(row, 4).value = _float_str(info.get("avg_decay", float("nan")), 3)
        ws.cell(row, 5).value = len(info.get("windows", []))
        for ci in range(1, 6):
            ws.cell(row, ci).alignment = _CENTER

    _auto_widths(ws)


def _write_stress(wb, stress_data):
    ws = wb.create_sheet("压力测试")
    _hdr(ws, 1, ["策略","年化波动","最大单日跌","CVaR-5%","最大回撤","最长回撤期","2022年化","最差季度"])
    ws.freeze_panes = "A2"

    strategies = list(STRATEGIES_V2.keys())
    for idx, sname in enumerate(strategies):
        row = idx + 2
        d   = stress_data.get(sname, {})
        ws.cell(row, 1).value = sname
        ws.cell(row, 2).value = _pct_str(d.get("年化波动",       float("nan")), 1)
        ws.cell(row, 3).value = _pct_str(d.get("最大单日跌",     float("nan")), 1)
        ws.cell(row, 4).value = _pct_str(d.get("CVaR5",          float("nan")), 1)
        ws.cell(row, 5).value = _pct_str(d.get("最大回撤_压力",  float("nan")), 1)
        ws.cell(row, 6).value = str(int(d.get("最长回撤期", 0)))
        ann22 = d.get("2022年化", float("nan"))
        c22   = ws.cell(row, 7)
        c22.value     = _pct_str(ann22, 1)
        c22.alignment = _CENTER
        try:
            if not np.isnan(float(ann22)):
                c22.fill = _FILL_GGREEN if float(ann22) > 0 else (_FILL_RED if float(ann22) < -0.10 else PatternFill(fill_type=None))
        except Exception:
            pass
        ws.cell(row, 8).value = _pct_str(d.get("最差季度", float("nan")), 1)
        for ci in range(1, 9):
            ws.cell(row, ci).alignment = _CENTER

    _auto_widths(ws)


def _write_benchmark(wb, results_multi: dict, years_list: list):
    """
    写入『对标比较』sheet。
    results_multi: {years: results_dict}，由 get_benchmark_results_multi() 返回。
    years_list:    要展示的时间窗口列表，如 [1, 2, 3, 5, 10]。
    每个时间窗口单独一个区块，含列头 + 分组行。
    """
    ws = wb.create_sheet("对标比较")
    ws.freeze_panes = "A2"

    GROUPS = [
        ("本系统",     ["本系统(制度集成·近似)"]),
        ("纯股票",     ["SPY（标普500）", "QQQ（纳指100）", "MTUM（动量ETF）"]),
        ("多资产组合", ["60/40", "全天候(Ray Dalio)", "Golden Butterfly", "永久组合"]),
        ("动态策略",   ["双动量(Dual Momentum)"]),
    ]

    NOTES = {
        "本系统(制度集成·近似)": "最新权重静态近似，偏乐观",
        "SPY（标普500）":        "标普500 ETF，纯被动",
        "QQQ（纳指100）":        "纳指100 ETF，科技偏重",
        "MTUM（动量ETF）":       "iShares动量因子ETF",
        "60/40":                 "60%SPY + 40%TLT，月度再平衡",
        "全天候(Ray Dalio)":     "30%VTI+40%TLT+15%IEI+7.5%GLD+7.5%DBC",
        "Golden Butterfly":      "20%VTI+20%IWN+20%TLT+20%SHY+20%GLD",
        "永久组合":              "25%SPY+25%TLT+25%GLD+25%SHY",
        "双动量(Dual Momentum)": "Antonacci双动量，美股/国际股/债月切换",
    }

    _FILL_SYS    = PatternFill("solid", fgColor="F4B942")   # 本系统：橙
    _FILL_BEAT   = PatternFill("solid", fgColor="C6EFCE")   # 夏普优于SPY：绿
    _FILL_GROUP  = PatternFill("solid", fgColor="EBF3FA")   # 组标题：浅蓝
    _FILL_PERIOD = PatternFill("solid", fgColor="D9E1F2")   # 周期标题：蓝灰
    _FILL_YR_POS = PatternFill("solid", fgColor="C6EFCE")   # 年度>20%：绿
    _FILL_YR_NEG = PatternFill("solid", fgColor="FFC7CE")   # 年度<-10%：红

    row = 1

    for years in years_list:
        results = results_multi.get(years, {})
        if not results:
            continue

        all_cal_years = sorted({y for r in results.values() for y in r.get("by_year", {})})
        headers = ["策略", "年化收益", "年化波动", "夏普比率", "最大回撤"] + \
                  [str(y) for y in all_cal_years] + ["说明"]
        n_cols = len(headers)

        spy_sharpe = results.get("SPY（标普500）", {}).get("metrics", {}).get("夏普比率", 0.0)

        # ── 周期大标题行
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=n_cols)
        tc = ws.cell(row, 1)
        tc.value     = f"近 {years} 年对比"
        tc.fill      = _FILL_PERIOD
        tc.font      = Font(bold=True, size=12)
        tc.alignment = _CENTER
        row += 1

        # 列头行
        _hdr(ws, row, headers)
        row += 1

        for group_label, names in GROUPS:
            visible = [n for n in names if n in results]
            if not visible:
                continue

            # 组标题行
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=n_cols)
            gc = ws.cell(row, 1)
            gc.value     = f"── {group_label}"
            gc.fill      = _FILL_GROUP
            gc.font      = _FONT_BOLD
            gc.alignment = _CENTER
            row += 1

            for name in visible:
                r      = results[name]
                m      = r["metrics"]
                is_sys = name == "本系统(制度集成·近似)"
                sh     = m.get("夏普比率", 0.0)
                fill   = _FILL_SYS if is_sys else (
                         _FILL_BEAT if (not np.isnan(sh) and sh > spy_sharpe) else
                         PatternFill(fill_type=None))

                def _c(ci, val, _fill=fill):
                    cell = ws.cell(row, ci)
                    cell.value     = val
                    cell.fill      = _fill
                    cell.alignment = _CENTER

                _c(1, name)
                _c(2, _pct_str(m.get("年化收益",  float("nan"))))
                _c(3, _pct_str(m.get("年化波动",  float("nan"))))
                _c(4, _float_str(m.get("夏普比率", float("nan")), 2))
                _c(5, _pct_str(m.get("最大回撤",  float("nan"))))

                for ci, yr in enumerate(all_cal_years, 6):
                    val     = r["by_year"].get(yr, float("nan"))
                    yr_cell = ws.cell(row, ci)
                    yr_cell.value     = _pct_str(val) if not np.isnan(val) else "N/A"
                    yr_cell.alignment = _CENTER
                    if is_sys:
                        yr_cell.fill = _FILL_SYS
                    elif not np.isnan(val):
                        if val > 0.20:
                            yr_cell.fill = _FILL_YR_POS
                        elif val < -0.10:
                            yr_cell.fill = _FILL_YR_NEG
                        else:
                            yr_cell.fill = fill

                _c(n_cols, NOTES.get(name, ""))
                row += 1

            row += 1  # 组间空行

        row += 1  # 周期间额外空行

    # 底部说明
    ws.cell(row, 1).value = (
        f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}  |  "
        "橙色=本系统  绿色=夏普高于SPY  年度列：绿>+20%  红<-10%"
    )
    ws.cell(row, 1).font = Font(italic=True, color="808080")
    max_cols = max(
        (len(["策略","年化收益","年化波动","夏普比率","最大回撤"] +
              [str(y) for r in results_multi.get(yrs, {}).values()
               for y in r.get("by_year", {})] + ["说明"])
         for yrs in years_list if results_multi.get(yrs)),
        default=10,
    )
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=max_cols)

    _auto_widths(ws)


def _load_tenx_from_kv() -> dict | None:
    """从 Cloudflare KV 读取最新十倍股扫描结果"""
    _LOCAL  = os.path.join(_BASE, "node_modules", ".bin", "wrangler")
    wrangler = ["wrangler"] if shutil.which("wrangler") else [_LOCAL]
    NS = "a19249b2148042b38f7830b98b6f58aa"
    env = {
        **os.environ,
        "npm_config_cache": "/tmp/npm-cache",
        "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:" + os.environ.get("PATH", ""),
    }
    try:
        result = subprocess.run(
            [*wrangler, "kv", "key", "get", "--remote", f"--namespace-id={NS}", "tracker:tenx:latest"],
            capture_output=True, text=True, timeout=30, cwd=_BASE, env=env,
        )
        if result.returncode == 0 and result.stdout.strip():
            return json.loads(result.stdout.strip())
    except Exception as e:
        print(f"  ⚠ 读取十倍股 KV 失败: {e}")
    return None


def _write_tenx_sheet(wb, tenx: dict | None):
    """写入十倍股雷达 Sheet"""
    ws = wb.create_sheet("十倍股雷达")

    if not tenx or not tenx.get("candidates"):
        ws.cell(1, 1).value = "暂无十倍股扫描数据（KV key: tracker:tenx:latest）"
        ws.cell(1, 1).font = Font(italic=True, color="808080")
        return

    candidates = tenx["candidates"]
    scan_date  = tenx.get("scan_date", tenx.get("generated_at", "")[:10])
    total_scan = tenx.get("total_scanned", "?")
    passed     = tenx.get("passed", len(candidates))

    # ── 摘要行
    ws.cell(1, 1).value = f"十倍股雷达 · 扫描日期: {scan_date}  |  扫描总数: {total_scan}  |  通过筛选: {passed}  |  候选数: {len(candidates)}"
    ws.cell(1, 1).font  = Font(bold=True, size=11)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=12)
    ws.cell(1, 1).alignment = _CENTER

    # ── 表头
    headers = ["Ticker", "公司名", "行业", "综合得分", "评级",
               "周期位置", "机构持股%", "聪明钱机构",
               "成长分", "技术分", "宏观分", "风险分",
               "买入理由", "主要风险"]
    _hdr(ws, 2, headers)
    ws.freeze_panes = "A3"

    SCORE_FILL = {
        "极强买入": PatternFill("solid", fgColor="63BE7B"),
        "买入":     PatternFill("solid", fgColor="C6EFCE"),
        "观察":     PatternFill("solid", fgColor="FFEB9C"),
    }
    CYCLE_CN = {
        "bottom_recovery": "底部反转",
        "acceleration":    "加速成长",
        "mature":          "稳定成熟",
        "deceleration":    "营收下滑",
        "unknown":         "未知",
    }

    for ri, c in enumerate(candidates, 3):
        score = c.get("overall_score", 0) or 0
        rating = "极强买入" if score >= 8.5 else "买入" if score >= 7.0 else "观察" if score >= 5.5 else "跳过"
        fill   = SCORE_FILL.get(rating, PatternFill(fill_type=None))
        smart  = ", ".join(c.get("smart_money", [])[:3]) if c.get("smart_money") else "—"
        cycle  = CYCLE_CN.get(c.get("cycle_stage", ""), c.get("cycle_stage", "—"))

        vals = [
            c.get("ticker", ""),
            (c.get("name", "") or "")[:30],
            c.get("industry_cn", c.get("industry_profile", "")),
            round(float(score), 2),
            rating,
            cycle,
            c.get("inst_pct", "—"),
            smart,
            c.get("growth_score", ""),
            c.get("tech_score", ""),
            c.get("macro_score", ""),
            c.get("risk_score", ""),
            (c.get("buy_reason", "") or "")[:80],
            (c.get("key_risks", "") or "")[:80],
        ]
        for ci, val in enumerate(vals, 1):
            cell = ws.cell(ri, ci)
            cell.value     = val
            cell.alignment = _CENTER if ci <= 12 else Alignment(horizontal="left", wrap_text=True)
            if ci in (1, 4, 5):   # Ticker / Score / Rating
                cell.fill = fill

    # 宽度
    col_widths = [8, 22, 14, 10, 10, 12, 10, 28, 8, 8, 8, 8, 45, 45]
    for i, w in enumerate(col_widths, 1):
        from openpyxl.utils import get_column_letter
        ws.column_dimensions[get_column_letter(i)].width = w

    ws.row_dimensions[1].height = 18
    for ri in range(3, 3 + len(candidates)):
        ws.row_dimensions[ri].height = 30


def _write_meta(wb, data_start, data_end, run_sensitivity):
    ws = wb.create_sheet("元信息")
    from config_v2 import (
        LOOKBACK_DAYS, TOP_N, MAX_HOLDINGS, DATA_YEARS,
        RISK_FREE_RATE, OOS_DAYS, WF_TRAIN_YEARS, WF_TEST_YEARS,
    )
    _hdr(ws, 1, ["参数", "值"])
    rows = [
        ("生成时间",       datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("数据范围",       f"{data_start} → {data_end}"),
        ("TOP_N",         TOP_N),
        ("LOOKBACK_DAYS", LOOKBACK_DAYS),
        ("MAX_HOLDINGS",  MAX_HOLDINGS),
        ("DATA_YEARS",    DATA_YEARS),
        ("RISK_FREE_RATE", f"{RISK_FREE_RATE:.1%}"),
        ("OOS_DAYS",      OOS_DAYS),
        ("WF_TRAIN_YEARS", WF_TRAIN_YEARS),
        ("WF_TEST_YEARS",  WF_TEST_YEARS),
        ("含敏感性测试",   "是" if run_sensitivity else "否"),
        ("策略数",         len(STRATEGIES_V2)),
    ]
    for ri, (k, v) in enumerate(rows, 2):
        ws.cell(ri, 1).value = k
        ws.cell(ri, 2).value = str(v)
        ws.cell(ri, 1).font = Font(bold=True)

    _auto_widths(ws)


# ─────────────────────────────────────────────────────────────────────
#  主流程
# ─────────────────────────────────────────────────────────────────────

def run_monthly_report(run_sensitivity: bool = False):
    print("═" * 70)
    print("  Futu Portfolio Optimizer V2 — 月度回测报告")
    print("═" * 70)

    # 1. 数据加载
    all_rets, price_sel, volume_df, top_codes, rf_daily, data_start, data_end = _prepare_data()

    # 2. 回测管线
    print("\n[4/5] OOS验证 + Walk-Forward + 固定股票池多窗口回测...")
    is_res, oos_res, decay_ratio = run_oos_validation(all_rets, price_sel, rf_daily)
    wf_summary = run_walkforward_validation(all_rets, price_sel, rf_daily)

    non_cash_vol = volume_df.reindex(columns=[c for c in top_codes if c != CASH_COL])
    win_results  = run_fixed_pool_backtest(all_rets, price_sel, non_cash_vol, rf_daily)
    avail_wins   = [w for w in WINDOWS if w in win_results]

    # 参数敏感性
    stability: dict = {}
    if run_sensitivity:
        print("\n[5/5] 参数敏感性测试（27次扰动）...")
        from sensitivity_v2 import run_sensitivity_test
        stability = run_sensitivity_test(all_rets, price_sel, rf_daily)
    else:
        print("\n[5/5] 跳过参数敏感性（传入 --sensitivity 开启）")
        stability = {n: float("nan") for n in STRATEGIES_V2}

    # 压力测试
    needed   = min(int(10 * 252) + LOOKBACK_DAYS + 10, len(all_rets))
    rets_10y = all_rets.iloc[-needed:]
    price_10y = price_sel.iloc[-needed:]
    stress_data = run_stress_test(rets_10y, price_10y, rf_daily)

    # 跨期稳定性
    period_comp: dict = {}
    for w in avail_wins:
        period_comp[w] = _comp_scores(win_results[w])

    consistency: dict = {}
    for sname in STRATEGIES_V2:
        scores = [period_comp[w].get(sname, float("nan")) for w in avail_wins]
        valid  = [s for s in scores if not np.isnan(s)]
        if len(valid) >= 2:
            mn = np.mean(valid); sd = np.std(valid)
            cv = sd / mn if mn > 1e-9 else 1.0
            consistency[sname] = max(0.0, 1.0 - cv)
        else:
            consistency[sname] = 0.5
    cons_pct = _pct_rank(consistency)

    # 综合评级（同时打印控制台输出）
    final_score = run_combined_scorecard_v2(
        period_comp = period_comp,
        avail_wins  = avail_wins,
        consistency = consistency,
        cons_pct    = cons_pct,
        stress_data = stress_data,
        decay_ratio = decay_ratio,
        stability   = stability,
    )

    # 3. 写 Excel
    ym       = datetime.now().strftime("%Y%m")
    out_path = os.path.join(_BASE, f"monthly_report_{ym}.xlsx")
    print(f"\n正在生成 Excel 报告...")

    wb = Workbook()
    # 删除默认空 Sheet
    for name in list(wb.sheetnames):
        if name in ("Sheet", "Sheet1"):
            del wb[name]

    _write_scorecard(wb, final_score, period_comp, avail_wins,
                     consistency, decay_ratio, stability, stress_data)
    _write_history(wb, win_results, period_comp, avail_wins)
    _write_oos(wb, is_res, oos_res, decay_ratio)
    _write_walkforward(wb, wf_summary)
    _write_stress(wb, stress_data)

    # 对标比较（1/2/3/5/10年，只下载一次数据）
    print("\n[对标] 计算基准策略多周期对比（1/2/3/5/10年）...")
    _BENCH_YEARS = [1, 2, 3, 5, 10]
    benchmark_results_multi = get_benchmark_results_multi(_BENCH_YEARS)
    _write_benchmark(wb, benchmark_results_multi, _BENCH_YEARS)

    # 十倍股雷达（读 KV）
    print("\n[十倍股] 读取最新扫描结果...")
    tenx_data = _load_tenx_from_kv()
    if tenx_data:
        print(f"  ✓ 找到 {len(tenx_data.get('candidates', []))} 只候选，扫描日期 {tenx_data.get('scan_date', '?')}")
    else:
        print("  ⚠ 未找到扫描数据，写入空白 Sheet")
    _write_tenx_sheet(wb, tenx_data)

    _write_meta(wb, data_start, data_end, run_sensitivity)

    wb.save(out_path)
    print(f"✓ 月度报告已生成：{os.path.basename(out_path)}")
    print(f"  路径：{out_path}")

    try:
        from tier_delivery import deliver_monthly
        deliver_monthly(ym)
    except Exception as _e:
        print(f"[tier_delivery] 分发失败（{_e}）")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Futu Portfolio Optimizer V2 月度回测报告")
    ap.add_argument("--sensitivity", action="store_true",
                    help="含参数敏感性测试（27次扰动，耗时较长）")
    args = ap.parse_args()
    run_monthly_report(run_sensitivity=args.sensitivity)
