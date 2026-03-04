"""
策略多窗口详细对比表（1 / 2 / 3 / 5 / 10 年）
========================================
复用 backtest_v2 基础设施，固定股票池，月度调仓，含成本。
用法：python3 strategy_perf_table.py
"""

import os, sys
import numpy as np
import pandas as pd

from config_v2 import (
    _BASE, RISK_FREE_RATE, LOOKBACK_DAYS, CASH_COL, CASH_VOL,
    CACHE_FILE, FORCE_INCLUDE, MIN_DATA_DAYS, OTC_TICKERS,
    COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS,
)
from data_v2 import (
    get_universe, get_hk_universe, download_universe_prices,
    screen_stocks_v2, get_fixed_pool, filter_liquidity,
    validate_data_integrity,
)
from backtest_v2 import (
    _run_freq_v2, calc_metrics,
)

REBAL_DAYS = 21

# 窗口定义：名称 → 年数
WINDOWS = {
    "1年":  1,
    "2年":  2,
    "3年":  3,
    "5年":  5,
    "10年": 10,
}

STRATEGY_ORDER = [
    "最大分散化", "收缩最大分散", "HRP层次RP",
    "风险平价", "最小波动", "反转分散化",
    "横截面动量", "制度集成",
]

W = 110


def _load_data():
    """加载价格 + 成交量数据（优先10年扩展缓存）"""
    ten_y_cache = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    vol_cache   = os.path.join(_BASE, "universe_price_cache_v2_volume.csv")

    if os.path.exists(ten_y_cache):
        print(f"  读取10年缓存: {os.path.basename(ten_y_cache)}")
        price_df = pd.read_csv(ten_y_cache, index_col=0, parse_dates=True)
    else:
        print(f"  读取5年缓存: {os.path.basename(CACHE_FILE)}")
        price_df = pd.read_csv(CACHE_FILE, index_col=0, parse_dates=True)

    if os.path.exists(vol_cache):
        volume_df = pd.read_csv(vol_cache, index_col=0, parse_dates=True)
    else:
        volume_df = pd.DataFrame(index=price_df.index, columns=price_df.columns, dtype=float).fillna(0)

    return price_df, volume_df


def _get_pool(price_df: pd.DataFrame, volume_df: pd.DataFrame) -> list:
    """三因子筛选固定股票池（与 backtest_v2 逻辑一致）"""
    anchor    = price_df.index[0]
    non_cash  = [c for c in price_df.columns if c != CASH_COL]
    pool_raw  = get_fixed_pool(price_df[non_cash], volume_df.reindex(columns=non_cash), anchor)
    return pool_raw + ([CASH_COL] if CASH_COL in price_df.columns else [])


def _run_window(all_rets: pd.DataFrame, price_sel: pd.DataFrame,
                years: int, rf_daily: float) -> dict | None:
    needed = int(years * 252) + LOOKBACK_DAYS + 10
    if len(all_rets) < needed:
        return None
    rets_w  = all_rets.iloc[-needed:]
    price_w = price_sel.iloc[-needed:]
    results, t_start, t_end, n_rebal, _ = _run_freq_v2(
        rets_w, price_w, rf_daily, REBAL_DAYS)
    if not results:
        return None
    results["_meta"] = {
        "t_start": t_start, "t_end": t_end, "n_rebal": n_rebal,
        "years": (t_end - t_start).days / 365.25,
    }
    return results


def _fmt(val, fmt="+.1%", nan="  N/A"):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return nan
    return format(val, fmt)


def _print_metric_table(win_results: dict, metric_key: str,
                        title: str, fmt: str, higher_is_better: bool = True):
    """输出单指标多窗口对比表"""
    wins    = [w for w in WINDOWS if w in win_results]
    strats  = [s for s in STRATEGY_ORDER if s in next(iter(win_results.values()), {})]
    strats += ["SPY基准"]

    print(f"\n  ── {title} ─{'─'*60}")
    hdr = f"  {'策略':<14}" + "".join(f"{w:>12}" for w in wins)
    print(hdr)
    print("  " + "─" * (14 + 12 * len(wins)))

    for s in strats:
        row = f"  {s:<14}"
        for w in wins:
            val = win_results[w].get(s, {}).get(metric_key)
            row += f"{_fmt(val, fmt):>12}"
        sep = "  ← 基准" if s == "SPY基准" else ""
        print(row + sep)


def _print_full_table(win_results: dict):
    """完整横表：每策略展示所有窗口 × 所有指标"""
    wins   = [w for w in WINDOWS if w in win_results]
    strats = [s for s in STRATEGY_ORDER if s in next(iter(win_results.values()), {})]
    strats += ["SPY基准"]

    metrics = [
        ("年化收益",  "+.1%",  "年化收益"),
        ("夏普比率",  ".2f",   "夏普比率"),
        ("最大回撤",  ".1%",   "最大回撤"),
        ("卡玛比率",  ".2f",   "卡玛比率"),
        ("总收益率",  "+.0%",  "总收益率"),
    ]

    W_NAME = 14
    W_WIN  = 7
    W_CELL = W_WIN * len(metrics)
    TOTAL  = W_NAME + W_CELL * len(wins) + 2

    print("\n" + "═" * min(TOTAL, 130))
    print(f"  策略绩效对比表（固定股票池，月度调仓，含交易成本）")
    print("═" * min(TOTAL, 130))

    # 打印各窗口的时间范围
    for w in wins:
        meta = win_results[w].get("_meta", {})
        ts   = meta.get("t_start")
        te   = meta.get("t_end")
        yrs  = meta.get("years", 0)
        if ts and te:
            print(f"  {w}：{ts.date()} → {te.date()}（{yrs:.1f}年，{meta.get('n_rebal',0)}期）")

    # 表头：每个窗口下 5 个子列
    print()
    hdr1 = f"  {'策略':<{W_NAME}}"
    for w in wins:
        hdr1 += f"  {'─── ' + w + ' ───':^{W_CELL}}"
    print(hdr1)

    hdr2 = f"  {'':<{W_NAME}}"
    for _ in wins:
        for _, _, label in metrics:
            hdr2 += f"{label:>{W_WIN}}"
    print(hdr2)
    print("  " + "─" * (W_NAME + W_CELL * len(wins)))

    # 数据行
    for s in strats:
        row = f"  {s:<{W_NAME}}"
        for w in wins:
            res = win_results[w].get(s, {})
            for mkey, mfmt, _ in metrics:
                val = res.get(mkey)
                if val is None or (isinstance(val, float) and np.isnan(val)):
                    row += f"{'—':>{W_WIN}}"
                else:
                    try:
                        row += f"{format(val, mfmt):>{W_WIN}}"
                    except Exception:
                        row += f"{'—':>{W_WIN}}"
        sep = "  ← 基准" if s == "SPY基准" else ""
        print(row + sep)

    print("  " + "─" * (W_NAME + W_CELL * len(wins)))


def _print_ranking_per_window(win_results: dict):
    """每个窗口内按综合评分排名"""
    from config_v2 import RANK_W_SHARPE, RANK_W_ANNUAL, RANK_W_DRAWDOWN
    medals = ["①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨"]

    print("\n" + "═" * W)
    print("  各窗口策略综合排名（夏普30% · 年化30% · 回撤15%）")
    print("═" * W)

    for wname in WINDOWS:
        if wname not in win_results:
            continue
        res   = win_results[wname]
        strats = [s for s in STRATEGY_ORDER if s in res]
        sh = pd.Series([res[s]["夏普比率"] for s in strats]).rank(pct=True).values
        an = pd.Series([res[s]["年化收益"]  for s in strats]).rank(pct=True).values
        dd = pd.Series([-res[s]["最大回撤"] for s in strats]).rank(pct=True).values
        comp = {s: RANK_W_SHARPE*sh[i] + RANK_W_ANNUAL*an[i] + RANK_W_DRAWDOWN*dd[i]
                for i, s in enumerate(strats)}
        # NaN 排到末尾
        ranked = sorted(strats,
                        key=lambda x: comp[x] if not np.isnan(comp[x]) else -1,
                        reverse=True)

        spy = res.get("SPY基准", {})
        spy_ann = spy.get("年化收益", float("nan"))

        meta = res.get("_meta", {})
        print(f"\n  ┌─ {wname}（{meta.get('t_start','').date() if meta.get('t_start') else ''}）")
        print(f"  {'排名':<4} {'策略':<14} {'综合':>6}  {'年化':>8}  {'夏普':>6}  {'最大回撤':>8}  {'卡玛':>6}  {'超SPY':>8}")
        print("  " + "─" * 72)
        for i, s in enumerate(ranked):
            m   = res[s]
            exc = m["年化收益"] - spy_ann if not np.isnan(spy_ann) else float("nan")
            print(f"  {medals[i]:<4} {s:<14} "
                  f"{comp[s]:>6.3f}  "
                  f"{m['年化收益']:>+8.1%}  "
                  f"{m['夏普比率']:>6.2f}  "
                  f"{m['最大回撤']:>8.1%}  "
                  f"{m['卡玛比率']:>6.2f}  "
                  f"{_fmt(exc, '+.1%'):>8}")
        # SPY基准
        if "SPY基准" in res:
            sm = res["SPY基准"]
            print(f"  {'基准':<4} {'SPY':<14} "
                  f"{'':>6}  "
                  f"{sm['年化收益']:>+8.1%}  "
                  f"{sm['夏普比率']:>6.2f}  "
                  f"{sm['最大回撤']:>8.1%}  "
                  f"{sm['卡玛比率']:>6.2f}  "
                  f"{'  +0.0%':>8}")


def main():
    rf_daily = RISK_FREE_RATE / 252

    print("═" * W)
    print("  策略多窗口绩效对比（1 / 2 / 3 / 5 / 10 年）")
    print("  固定股票池 · 月度调仓 · 含交易成本 · 动态风险目标 · 回撤熔断")
    print("═" * W)

    # 1. 加载数据
    print("\n[1/3] 加载价格数据...")
    price_df, volume_df = _load_data()

    # 2. 固定股票池
    print("\n[2/3] 构建固定股票池...")
    pool_with_cash = _get_pool(price_df, volume_df)
    all_pool = [c for c in pool_with_cash if c in price_df.columns]
    print(f"  固定池: {len(all_pool)} 只（含CASH），"
          f"覆盖 {price_df.index[0].date()} → {price_df.index[-1].date()}")

    # 准备收益率数据（CASH 加微小噪音防止零方差，与 backtest_v2 保持一致）
    price_sel = price_df[all_pool].copy()
    rng = np.random.default_rng(42)
    cash_rets = rf_daily + rng.normal(0, CASH_VOL, len(price_sel))
    price_sel[CASH_COL] = 100.0 * np.cumprod(1.0 + cash_rets)
    all_rets  = price_sel.ffill().bfill().pct_change().dropna()

    # 3. 各窗口回测
    print(f"\n[3/3] 运行 {len(WINDOWS)} 个窗口回测...")
    win_results: dict = {}

    for wname, years in WINDOWS.items():
        needed = int(years * 252) + LOOKBACK_DAYS + 10
        if len(all_rets) < needed:
            print(f"  ⚠ {wname}: 数据不足（{len(all_rets)} < {needed} 天），跳过")
            continue
        print(f"  运行 {wname}（需{needed}天，现有{len(all_rets)}天）...")
        res = _run_window(all_rets, price_sel, years, rf_daily)
        if res:
            win_results[wname] = res
            print(f"    完成  {res['_meta']['t_start'].date()} → {res['_meta']['t_end'].date()}"
                  f"  {res['_meta']['n_rebal']} 期")

    if not win_results:
        print("无有效回测结果，请确认缓存数据完整。")
        return

    # 4. 输出结果
    _print_full_table(win_results)
    _print_ranking_per_window(win_results)

    print("\n" + "═" * W)
    print("  注：含交易成本（主板0.10% / OTC1.50% / 港股0.20%，双边）")
    print("      动态风险目标（目标年化波动18%）/ 回撤熔断（-10%触发，-5%解除）")
    print("═" * W)


if __name__ == "__main__":
    main()
