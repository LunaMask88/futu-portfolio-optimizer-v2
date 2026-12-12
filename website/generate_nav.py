#!/usr/bin/env python3
"""
generate_nav.py — 从10年回测提取净值数据 + 月报提取对标比较数据，写入 JS
每次更新数据时运行一次即可。

用法：
    cd "Futu Portfolio Optimizer V2"
    python3 website/generate_nav.py

输出：
    website/chart_data.js      — 净值曲线数据（window.CHART_DATA）
    website/benchmark_data.js  — 5年对标比较数据（window.BENCHMARK_DATA）
"""
import os, sys, json, glob
import pandas as pd
import numpy as np
from datetime import datetime

_BASE    = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_WEBSITE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _BASE)

from plot_strategy_equity import _load, _run_10y

# 从该月起，用 daily_positions.xlsx 实盘净值替换回测数据
LIVE_START = pd.Timestamp("2026-03-01")


def _load_ytd_monthly(
    xlsx_path: str,
    strategy: str = "制度集成",
) -> "pd.Series | None":
    """
    读取 daily_positions.xlsx「YTD净值」sheet，
    返回每月最后一个交易日净值，以月末时间戳为索引的 Series。
    同时在 Series.attrs["last_trading_date"] 中存储最近一个实际交易日。
    """
    try:
        import openpyxl
        wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    except Exception as e:
        print(f"     daily_positions.xlsx 读取失败: {e}")
        return None

    if "YTD净值" not in wb.sheetnames:
        print("     未找到 YTD净值 sheet")
        return None

    ws = wb["YTD净值"]
    rows = [list(r) for r in ws.iter_rows(values_only=True)
            if any(v is not None for v in r)]

    header = next((r for r in rows if r[0] == "日期"), None)
    if header is None:
        print("     YTD净值：未找到 '日期' 表头行")
        return None

    col = next((i for i, h in enumerate(header) if h == strategy), None)
    if col is None:
        print(f"     YTD净值：未找到策略列 '{strategy}'")
        return None

    monthly: dict[str, tuple] = {}   # ym -> (last_dt, val)
    last_trading_date = None
    for r in rows:
        d = r[0]
        if not isinstance(d, str) or len(d) < 10:
            continue
        try:
            dt = pd.Timestamp(d)
        except Exception:
            continue
        v = r[col]
        if v is None or not isinstance(v, (int, float)):
            continue
        ym = dt.strftime("%Y-%m")
        monthly[ym] = (dt, float(v))
        last_trading_date = dt

    if not monthly:
        return None

    data = {
        pd.Period(ym, "M").to_timestamp("M"): val
        for ym, (_, val) in monthly.items()
    }
    s = pd.Series(data).sort_index()
    s.attrs["last_trading_date"] = last_trading_date
    return s


_BT_CACHE = os.path.join(_BASE, "nav_backtest_cache.pkl")
_BT_DEPS = ["universe_price_cache_v2_10y.csv",
            "plot_strategy_equity.py", "optimizer_v2.py", "strategies_v2.py",
            "backtest_v2.py", "config_v2.py", "data_v2.py"]


def _bt_key() -> str:
    import hashlib
    h = hashlib.sha256()
    for f in _BT_DEPS:
        fp = os.path.join(_BASE, f)
        h.update(f.encode())
        if os.path.exists(fp):
            with open(fp, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


def _run_10y_cached(price_df, volume_df):
    """10年回测耗时 >10 分钟；输入（价格缓存 + 策略代码）未变时直接复用上次结果。"""
    import pickle
    key = _bt_key()
    try:
        with open(_BT_CACHE, "rb") as f:
            blob = pickle.load(f)
        if blob.get("key") == key:
            print("     回测缓存命中，跳过10年回测")
            return blob["equity"], blob["returns"]
    except Exception:
        pass
    equity, returns = _run_10y(price_df, volume_df)
    try:
        with open(_BT_CACHE, "wb") as f:
            pickle.dump({"key": key, "equity": equity, "returns": returns}, f)
    except Exception as e:
        print(f"     回测缓存写入失败: {e}")
    return equity, returns


def _load_live_replay_monthly() -> "pd.Series | None":
    """实盘段：回放每日发布的建议持仓（live_nav.py），与模拟盘同口径。
    返回月末净值 Series；2026-02 月末放入起始资金作为拼接锚点。"""
    try:
        sys.path.insert(0, _BASE)
        import live_nav
        from daily_record import _drop_bad_ticks
        px = _drop_bad_ticks(pd.read_csv(
            os.path.join(_BASE, "universe_price_cache_v2.csv"),
            index_col=0, parse_dates=True))
        nav, trades, gaps = live_nav.replay_live_nav(px)
    except Exception as e:
        print(f"     建议持仓回放失败: {e}")
        return None
    if nav.empty:
        return None
    m = nav.groupby(nav.index.strftime("%Y-%m")).last()
    data = {pd.Period(ym, "M").to_timestamp("M"): float(v) for ym, v in m.items()}
    data[pd.Timestamp("2026-02-28")] = float(live_nav.INITIAL)
    out = pd.Series(data).sort_index()
    out.attrs["last_trading_date"] = nav.index[-1]
    print(f"     回放: {nav.index[0].date()}~{nav.index[-1].date()} 调仓{len(trades)}次 "
          f"无信号日{len(gaps)}天 末值{nav.iloc[-1]:.0f}")
    return out


def _to_monthly(series: pd.Series, start_ref: pd.Timestamp) -> pd.Series:
    """月末重采样，在 start_ref 处归一化到 100。"""
    m = series.resample("ME").last().dropna()
    first_idx = m.index[m.index >= start_ref][0] if any(m.index >= start_ref) else m.index[0]
    return m / m.loc[first_idx] * 100


# ══════════════════════════════════════════════════════════════════
#  对标比较提取
# ══════════════════════════════════════════════════════════════════

_GROUP_MAP = {
    "本系统":  "cmp_g_sys",
    "纯股票":  "cmp_g_eq",
    "多资产":  "cmp_g_multi",
    "动态":    "cmp_g_dyn",
}


def _extract_benchmark(excel_path: str) -> dict | None:
    """
    从月度报告 Excel 的「对标比较」Sheet 提取近5年数据。
    返回 BENCHMARK_DATA 结构（dict），失败返回 None。
    """
    try:
        import openpyxl
        wb = openpyxl.load_workbook(excel_path, data_only=True)
    except Exception as e:
        print(f"     Excel 读取失败（{e}）")
        return None

    if "对标比较" not in wb.sheetnames:
        print("     未找到「对标比较」Sheet")
        return None

    ws = wb["对标比较"]

    # 读取所有有值的行（只取前13列）
    rows = []
    for row in ws.iter_rows(values_only=True):
        r = list(row[:13])
        if any(v is not None for v in r):
            rows.append(r)

    # ── 找「近 5 年对比」起始行 ────────────────────────────────
    start_idx = None
    for i, r in enumerate(rows):
        if r[0] and "5 年" in str(r[0]):
            start_idx = i
            break
    if start_idx is None:
        print("     未找到「近 5 年对比」section")
        return None

    # ── 找列头行（A列 = "策略"）────────────────────────────────
    header_idx = None
    for i in range(start_idx, min(start_idx + 4, len(rows))):
        if str(rows[i][0]).strip() == "策略":
            header_idx = i
            break
    if header_idx is None:
        return None

    headers = rows[header_idx]

    # 定位年份列：4位数字，2000-2099
    year_cols = [
        (j, str(h))
        for j, h in enumerate(headers)
        if h and str(h).isdigit() and 2000 <= int(str(h)) <= 2099
    ]
    years = [y for _, y in year_cols]

    # ── 读取分组 + 数据行 ────────────────────────────────────
    groups          = []
    cur_key         = None
    cur_rows        = []
    is_first_in_grp = False

    def _flush():
        if cur_key and cur_rows:
            groups.append({"key": cur_key, "rows": list(cur_rows)})

    for r in rows[header_idx + 1:]:
        val0 = str(r[0]).strip() if r[0] else ""

        # 检测下一个 section（如「近 10 年对比」）— 终止
        if "年对比" in val0 and "5" not in val0:
            break

        # 分组标题行（"── xxx"）
        if val0.startswith("──"):
            _flush()
            cur_key = None
            for keyword, key in _GROUP_MAP.items():
                if keyword in val0:
                    cur_key = key
                    break
            if cur_key is None:
                cur_key = val0.lstrip("─ ").strip()
            cur_rows = []
            is_first_in_grp = True
            continue

        # 数据行：第2列（年化收益）以 + 或 - 开头
        if r[1] and str(r[1]).startswith(("+", "-")):
            row_data = {
                "n":   str(r[0]).strip(),
                "ann": str(r[1]),
                "vol": str(r[2]) if r[2] is not None else "",
                "sh":  str(r[3]) if r[3] is not None else "",
                "dd":  str(r[4]) if r[4] is not None else "",
                "y":   [str(r[j]) if r[j] is not None else "N/A" for j, _ in year_cols],
                "sys": (cur_key == "cmp_g_sys" and is_first_in_grp),
            }
            cur_rows.append(row_data)
            is_first_in_grp = False

    _flush()

    if not groups:
        print("     未解析到有效数据行")
        return None

    return {
        "period":    "5Y",
        "years":     years,
        "generated": datetime.now().strftime("%Y-%m"),
        "source":    os.path.basename(excel_path),
        "groups":    groups,
    }


def _write_benchmark_js(bm: dict) -> str:
    """将 benchmark dict 写入 website/benchmark_data.js，返回路径。"""
    js_path = os.path.join(_WEBSITE, "benchmark_data.js")
    with open(js_path, "w", encoding="utf-8") as f:
        f.write("// Auto-generated by generate_nav.py — do not edit manually\n")
        f.write(f"window.BENCHMARK_DATA = {json.dumps(bm, ensure_ascii=False, separators=(',', ':'))};\n")
    return js_path


def _patch_sys_stats(bm: dict, model_m: pd.Series, spy_m: pd.Series | None) -> dict:
    """
    用实际月度净值曲线覆盖「本系统」行的 ann/vol/sh/dd，
    使对标比较表与上方统计卡来自同一数据源（5Y 窗口与 _getSlice('5Y') 对齐）。
    """
    last = model_m.index[-1]
    # 与 JS _getSlice('5Y') 保持一致：起点 = 最后日期往前5年同月
    start_5y = pd.Timestamp(last.year - 5, last.month, 1)
    sl = model_m[model_m.index >= start_5y].dropna()
    if len(sl) < 24:
        return bm

    vals = sl.values.astype(float)
    rets = vals[1:] / vals[:-1] - 1
    n    = len(vals)
    yrs  = (n - 1) / 12
    ann  = float((vals[-1] / vals[0]) ** (1 / yrs) - 1)
    vol  = float(np.std(rets, ddof=1) * np.sqrt(12))
    sh   = float(np.mean(rets) / np.std(rets, ddof=1) * np.sqrt(12))
    pk, dd = -np.inf, 0.0
    for v in vals:
        if v > pk: pk = v
        d = (v - pk) / pk
        if d < dd: dd = d

    # 同时计算本系统各年历年收益（与年度收益表对齐）
    year_rets = {}
    for yr in range(last.year - 5, last.year + 1):
        dec_prev = model_m[model_m.index.year == yr - 1]
        dec_cur  = model_m[model_m.index.year == yr]
        if dec_prev.empty or dec_cur.empty:
            continue
        v0 = dec_prev.iloc[-1]
        v1 = dec_cur.iloc[-1]
        year_rets[str(yr)] = (v1 / v0 - 1)

    def _fp(v): return ('+' if v >= 0 else '') + f'{v * 100:.1f}%'

    def _calc_series_stats(series: pd.Series):
        sl_s = series[series.index >= start_5y].dropna()
        if len(sl_s) < 24:
            return None
        v_s = sl_s.values.astype(float)
        r_s = v_s[1:] / v_s[:-1] - 1
        y_s = (len(v_s) - 1) / 12
        a_s = float((v_s[-1] / v_s[0]) ** (1 / y_s) - 1)
        vol_s = float(np.std(r_s, ddof=1) * np.sqrt(12))
        sh_s = float(np.mean(r_s) / np.std(r_s, ddof=1) * np.sqrt(12))
        pk_s, dd_s = -np.inf, 0.0
        for vv in v_s:
            if vv > pk_s: pk_s = vv
            d_s = (vv - pk_s) / pk_s
            if d_s < dd_s: dd_s = d_s
        yr_rets = {}
        for yr in range(last.year - 5, last.year + 1):
            dp = series[series.index.year == yr - 1]
            dc = series[series.index.year == yr]
            if not dp.empty and not dc.empty:
                yr_rets[str(yr)] = (dc.iloc[-1] / dp.iloc[-1] - 1)
        return a_s, vol_s, sh_s, dd_s, yr_rets

    spy_stats = _calc_series_stats(spy_m) if spy_m is not None and not spy_m.empty else None

    for g in bm['groups']:
        if g['key'] == 'cmp_g_sys':
            for r in g['rows']:
                if r.get('sys'):
                    r['ann'] = _fp(ann)
                    r['vol'] = f'+{vol * 100:.1f}%'
                    r['sh']  = f'{sh:.2f}'
                    r['dd']  = f'{dd * 100:.1f}%'
                    # 覆盖年度收益（保持列数与 bm['years'] 一致）
                    r['y'] = [_fp(year_rets[yr]) if yr in year_rets else 'N/A'
                              for yr in bm['years']]
                    print(f"     本系统 5Y覆盖：年化{r['ann']}  夏普{r['sh']}  波动{r['vol']}  回撤{r['dd']}")
        elif g['key'] == 'cmp_g_eq' and spy_stats is not None:
            s_ann, s_vol, s_sh, s_dd, s_yr_rets = spy_stats
            for r in g['rows']:
                if str(r.get('n', '')).startswith('SPY'):
                    r['ann'] = _fp(s_ann)
                    r['vol'] = f'+{s_vol * 100:.1f}%'
                    r['sh']  = f'{s_sh:.2f}'
                    r['dd']  = f'{s_dd * 100:.1f}%'
                    r['y'] = [_fp(s_yr_rets[yr]) if yr in s_yr_rets else 'N/A'
                              for yr in bm['years']]
                    print(f"     SPY 5Y覆盖：年化{r['ann']}  夏普{r['sh']}  波动{r['vol']}  回撤{r['dd']}")
    return bm


# ══════════════════════════════════════════════════════════════════
#  主流程
# ══════════════════════════════════════════════════════════════════

def main():
    print("=" * 55)
    print("  生成网站数据  chart_data.js + benchmark_data.js")
    print("=" * 55)

    # ── 1. 回测 ──────────────────────────────────────────────
    print("\n[1/4] 加载价格数据 + 运行10年回测...")
    price_df, volume_df = _load()
    equity, returns = _run_10y_cached(price_df, volume_df)

    # ── 2. 提取主策略净值 ─────────────────────────────────────
    model_key   = "制度集成" if "制度集成" in equity else "等权集成（月度）"
    spy_key     = "SPY买入持有"
    model_daily = equity[model_key]
    spy_daily   = equity.get(spy_key)

    start = model_daily.dropna().index[0]
    if spy_daily is not None:
        start = max(start, spy_daily.dropna().index[0])

    model_m = _to_monthly(model_daily.loc[start:], start)
    spy_m   = _to_monthly(spy_daily.loc[start:], start) if spy_daily is not None else None

    # ── SPY 当月补全：回测只到 spy_daily 末日，用 yfinance 补全到今天 ──
    if spy_m is not None and spy_daily is not None:
        try:
            import yfinance as _yf
        except Exception:
            _yf = None
        if _yf is not None:
            try:
                spy_daily_clean = spy_daily.dropna()
                last_bt_date    = spy_daily_clean.index[-1]
                spy_ext = _yf.download(
                    "SPY",
                    start=last_bt_date.strftime("%Y-%m-%d"),
                    progress=False, auto_adjust=True, multi_level_index=False
                )["Close"].dropna()
                spy_ext.index = pd.to_datetime(spy_ext.index).tz_localize(None)
                if len(spy_ext) >= 2:
                    # 回测 SPY 可能早于今天数月：逐月补全（月末口径，与 spy_m 索引一致）
                    base_val   = float(spy_m.iloc[-1])
                    base_px    = float(spy_ext.iloc[0])
                    last_m_end = spy_m.index[-1]
                    ext_m = spy_ext.resample("ME").last().dropna()
                    for ts, px in ext_m.items():
                        if ts >= last_m_end:
                            spy_m[ts] = base_val * float(px) / base_px
                    spy_m = spy_m.sort_index()
                    print(f"     SPY 补全：{last_bt_date.date()} → "
                          f"{spy_ext.index[-1].date()}  "
                          f"{float(spy_ext.iloc[-1]) / base_px - 1:+.2%}  "
                          f"({int((ext_m.index >= last_m_end).sum())} 个月)")
            except Exception as e:
                print(f"     SPY 当月补全失败（{e}），保留前向填充")

    print(f"     策略: {model_key}")
    print(f"     时段: {start.date()} ~ {model_m.index[-1].date()}  ({len(model_m)} 个月)")

    # ── 2b. 实盘拼接（从 LIVE_START 起替换回测）─────────────────
    print(f"\n[1b/4] 尝试接入实盘数据（{LIVE_START.strftime('%Y-%m')} 起）...")
    live_start_ym = None   # 如成功拼接，下面会赋值
    live_series = _load_live_replay_monthly()

    if live_series is not None:
        # 锚点 = LIVE_START 前一个月末（即 2026-02-28）
        anchor_ts  = (pd.Period(LIVE_START, "M") - 1).to_timestamp("M")
        ym_anchor  = anchor_ts.strftime("%Y-%m")

        # backtest 锚点值
        if anchor_ts in model_m.index:
            back_anchor = float(model_m.loc[anchor_ts])
        else:
            prev = model_m[model_m.index <= anchor_ts]
            back_anchor = float(prev.iloc[-1]) if not prev.empty else None

        # YTD 锚点值（同月）
        ytd_map    = {d.strftime("%Y-%m"): v for d, v in live_series.items()}
        ytd_anchor = ytd_map.get(ym_anchor)

        if back_anchor is not None and ytd_anchor is not None:
            live_months = live_series[
                live_series.index >= pd.Period(LIVE_START, "M").to_timestamp("M")
            ]
            if not live_months.empty:
                # 移除 backtest 中 >= LIVE_START 的月份
                model_m = model_m[model_m.index < LIVE_START]
                # 以 YTD 环比拼接到 backtest 锚点上
                live_nav = pd.Series(
                    {dt: back_anchor * (ytd_val / ytd_anchor)
                     for dt, ytd_val in live_months.items()}
                )
                model_m = pd.concat([model_m, live_nav]).sort_index()
                # 记录实盘开始月份（供前端图表标注用）
                live_start_ym = LIVE_START.strftime("%Y-%m")
                # 更新 last_date 为实盘最新交易日
                ltd = live_series.attrs.get("last_trading_date")
                if ltd is not None:
                    last_date = pd.Timestamp(ltd).strftime("%Y-%m-%d")
                else:
                    last_date = None   # 稍后由 model_daily 补充
                print(f"     实盘接入: {live_months.index[0].strftime('%Y-%m')} ~ "
                      f"{live_months.index[-1].strftime('%Y-%m')}  ({len(live_months)} 个月)")
                print(f"     锚点 {ym_anchor}: backtest={back_anchor:.2f}, "
                      f"YTD锚点={ytd_anchor:.2f}")
            else:
                print("     实盘数据无 LIVE_START 之后的月份，跳过")
                last_date = None
        else:
            print(f"     锚点缺失（back={back_anchor}, ytd={ytd_anchor}），跳过")
            last_date = None
    else:
        print("     daily_positions.xlsx 不可用，全部使用 backtest")
        last_date = None

    # ── 3. 恒生指数 ───────────────────────────────────────────
    print("\n[2/4] 获取恒生指数（yfinance）...")
    try:
        import yfinance as yf
        hsi_raw = yf.download(
            "^HSI",
            start=start.strftime("%Y-%m-%d"),
            end=(model_m.index[-1] + pd.offsets.MonthEnd(1)).strftime("%Y-%m-%d"),
            progress=False, auto_adjust=True
        )["Close"].squeeze()
        hsi_m = _to_monthly(hsi_raw, start).reindex(model_m.index, method="ffill")
        print(f"     HSI 数据: {len(hsi_m)} 个月")
    except Exception as e:
        print(f"     HSI 获取失败（{e}），填 None")
        hsi_m = None

    # ── 4. 写 chart_data.js ───────────────────────────────────
    print("\n[3/4] 写入 chart_data.js...")

    def to_list(s):
        if s is None:
            return []
        return [round(float(v), 2) if np.isfinite(v) else None for v in s.values]

    dates = [d.strftime("%Y-%m") for d in model_m.index]
    # last_date 优先用实盘最新交易日；否则回退到 backtest 最后价格日
    if last_date is None:
        last_date = model_daily.dropna().index[-1].strftime("%Y-%m-%d")
    data  = {
        "dates":      dates,
        "last_date":  last_date,
        "live_start": live_start_ym,
        "model": to_list(model_m),
        "spy":   to_list(spy_m.reindex(model_m.index, method="ffill")) if spy_m is not None else [],
        "hsi":   to_list(hsi_m) if hsi_m is not None else [],
    }

    # 护栏：月环比超过 ±50% 视为数据异常，保留旧 chart_data.js
    _mom = model_m.pct_change().dropna()
    if (_mom.abs() > 0.5).any():
        _bad = _mom[_mom.abs() > 0.5]
        print(f"  [ERROR] 净值月环比异常，拒绝写入 chart_data.js: {_bad.round(3).to_dict()}")
        sys.exit(1)

    chart_js = os.path.join(_WEBSITE, "chart_data.js")
    with open(chart_js, "w", encoding="utf-8") as f:
        f.write("// Auto-generated by generate_nav.py — do not edit manually\n")
        f.write(f"window.CHART_DATA = {json.dumps(data, separators=(',', ':'))};\n")

    # ── 5. 提取月报对标数据，写 benchmark_data.js ─────────────
    print("\n[4/4] 提取月报对标比较 → benchmark_data.js...")

    monthly_files = sorted(glob.glob(os.path.join(_BASE, "monthly_report_*.xlsx")))
    bm_js = None
    if not monthly_files:
        print("     未找到 monthly_report_*.xlsx，跳过")
    else:
        latest = monthly_files[-1]
        print(f"     读取: {os.path.basename(latest)}")
        bm = _extract_benchmark(latest)
        if bm:
            bm = _patch_sys_stats(bm, model_m, spy_m)
            bm_js = _write_benchmark_js(bm)
            print(f"     分组数: {len(bm['groups'])}，年份: {bm['years']}")
        else:
            print("     提取失败，benchmark_data.js 不更新")

    # ── 5b. 更新 index.html 缓存破坏版本号 ───────────────────────
    import re as _re
    _ver = datetime.now().strftime("%Y%m%d%H%M")
    _idx = os.path.join(_WEBSITE, "index.html")
    if os.path.exists(_idx):
        with open(_idx, encoding="utf-8") as f:
            _html = f.read()
        _html = _re.sub(
            r'(<script src="chart_data\.js)(?:\?v=[^"]*)?(")',
            rf'\1?v={_ver}\2', _html
        )
        _html = _re.sub(
            r'(<script src="benchmark_data\.js)(?:\?v=[^"]*)?(")',
            rf'\1?v={_ver}\2', _html
        )
        with open(_idx, "w", encoding="utf-8") as f:
            f.write(_html)
        print(f"\n[cache] index.html 版本号已更新 → ?v={_ver}")

    # ── 摘要 ─────────────────────────────────────────────────
    total_ret = round((data["model"][-1] / data["model"][0] - 1) * 100, 1)
    yrs       = len(dates) / 12
    ann_ret   = round(((data["model"][-1] / 100) ** (1 / yrs) - 1) * 100, 1)

    print(f"\n✅ 完成！")
    print(f"   chart_data.js  : {dates[0]} → {dates[-1]}  ({len(dates)} 个月)")
    print(f"   累计收益       : {'+' if total_ret > 0 else ''}{total_ret}%  年化 {'+' if ann_ret > 0 else ''}{ann_ret}%")
    if bm_js:
        print(f"   benchmark_data.js : {bm['generated']}  ({sum(len(g['rows']) for g in bm['groups'])} 条策略)")


if __name__ == "__main__":
    main()
