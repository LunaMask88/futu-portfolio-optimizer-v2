#!/usr/bin/env python3
"""
benchmark_comparison.py — 对标策略横向比较
============================================
将 SPY、QQQ、60/40、全天候、双动量等常见基准策略
与本系统的制度集成策略进行横向比较。

用法：
  python3 benchmark_comparison.py            # 默认3年
  python3 benchmark_comparison.py --years 5  # 指定5年
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

# 复用 backtest_v2 的指标计算
import sys
sys.path.insert(0, str(Path(__file__).parent))
from backtest_v2 import calc_metrics
from config_v2 import RISK_FREE_RATE, HISTORY_DIR

RF_DAILY = RISK_FREE_RATE / 252
BASE_DIR  = Path(__file__).parent

# ── 基准定义（静态月度再平衡）────────────────────────────────────────────────
STATIC_BENCHMARKS = {
    "SPY（标普500）":         {"SPY":  1.00},
    "QQQ（纳指100）":         {"QQQ":  1.00},
    "MTUM（动量ETF）":        {"MTUM": 1.00},
    "60/40":                  {"SPY":  0.60, "TLT": 0.40},
    "全天候(Ray Dalio)":      {"VTI":  0.30, "TLT": 0.40, "IEI": 0.15,
                               "GLD":  0.075, "DBC": 0.075},
    "Golden Butterfly":       {"VTI":  0.20, "IWN": 0.20, "TLT": 0.20,
                               "SHY":  0.20, "GLD": 0.20},
    "永久组合":               {"SPY":  0.25, "TLT": 0.25,
                               "GLD":  0.25, "SHY": 0.25},
}

# 双动量需要的额外标的
DUAL_MOM_TICKERS = ["VEU", "BIL", "AGG"]

ALL_DOWNLOAD = list({
    t
    for w in STATIC_BENCHMARKS.values()
    for t in w
} | set(DUAL_MOM_TICKERS))


# ── 数据下载 ──────────────────────────────────────────────────────────────────
def download_etfs(tickers: list, years: int) -> pd.DataFrame:
    end   = pd.Timestamp.today()
    start = end - pd.Timedelta(days=int((years + 1) * 365))
    print(f"[下载] {len(tickers)} 只 ETF（{years}年 + 缓冲）...")
    raw = yf.download(tickers, start=start, end=end,
                      auto_adjust=True, progress=False, threads=True)
    close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw
    close.index = pd.to_datetime(close.index).tz_localize(None)
    ok = close.notna().any().sum()
    print(f"  成功获取 {ok}/{len(tickers)} 只，{close.shape[0]} 个交易日")
    return close.ffill()


# ── 静态月度再平衡回测 ────────────────────────────────────────────────────────
def backtest_static(prices: pd.DataFrame, weights: dict,
                    rebal_days: int = 21) -> pd.Series:
    """固定权重，每 rebal_days 个交易日重新平衡至目标权重。"""
    tickers = [t for t in weights if t in prices.columns]
    if not tickers:
        return pd.Series(dtype=float)

    w0   = np.array([weights[t] for t in tickers], dtype=float)
    w0  /= w0.sum()
    rets = prices[tickers].pct_change().dropna()
    T    = len(rets)

    port_rets = np.empty(T)
    w_cur     = w0.copy()

    for i in range(T):
        r             = rets.iloc[i].values
        port_rets[i]  = float(w_cur @ r)
        w_cur         = w_cur * (1 + r)
        w_cur        /= w_cur.sum()
        if (i + 1) % rebal_days == 0:
            w_cur = w0.copy()

    return pd.Series(port_rets, index=rets.index)


# ── Dual Momentum（Gary Antonacci）──────────────────────────────────────────
def backtest_dual_momentum(prices: pd.DataFrame,
                           rebal_days: int = 21) -> pd.Series:
    """
    每月末：
      1. 计算 SPY（美股）、VEU（国际股）过去12个月收益
      2. 若 max(SPY, VEU) > BIL（现金基准）→ 持有涨幅更大的那个
      3. 否则 → 持有 AGG（债券避险）
    """
    needed = ["SPY", "VEU", "BIL", "AGG"]
    if not all(t in prices.columns for t in needed):
        missing = [t for t in needed if t not in prices.columns]
        print(f"  [跳过] 双动量缺少数据: {missing}")
        return pd.Series(dtype=float)

    rets        = prices[needed].pct_change().dropna()
    T           = len(rets)
    LOOKBACK    = 252
    port_rets   = np.empty(T)
    current_hold = "SPY"

    for i in range(T):
        if i < LOOKBACK:
            port_rets[i] = rets.iloc[i]["SPY"]
            continue

        if i % rebal_days == 0:
            window  = prices[needed].iloc[i - LOOKBACK: i]
            r_spy   = window["SPY"].iloc[-1]  / window["SPY"].iloc[0]  - 1
            r_veu   = window["VEU"].iloc[-1]  / window["VEU"].iloc[0]  - 1
            r_bil   = window["BIL"].iloc[-1]  / window["BIL"].iloc[0]  - 1
            if max(r_spy, r_veu) > r_bil:
                current_hold = "SPY" if r_spy >= r_veu else "VEU"
            else:
                current_hold = "AGG"

        port_rets[i] = rets.iloc[i][current_hold]

    return pd.Series(port_rets, index=rets.index)


# ── 读取本系统最新权重并用价格缓存近似回测 ───────────────────────────────────
def get_system_returns(years: int) -> pd.Series | None:
    """
    用最新 JSON 权重 + 本地价格缓存近似计算系统历史收益。
    注意：这是静态权重近似，非月度调仓的真实回测。
    """
    try:
        files = sorted(Path(HISTORY_DIR).glob("????????_??????.json"))
        if not files:
            return None
        data    = json.loads(files[-1].read_text())
        weights = {k: v for k, v in data["positions"].items()
                   if k != "CASH" and v > 0}

        cache = BASE_DIR / "universe_price_cache_v2.csv"
        df    = pd.read_csv(cache, index_col=0, parse_dates=True)
        avail = {t: w for t, w in weights.items() if t in df.columns}
        if not avail:
            return None

        cutoff = pd.Timestamp.today() - pd.Timedelta(days=int((years + 1) * 365))
        df     = df[list(avail.keys())]
        df     = df[df.index >= cutoff].ffill()

        w_arr  = np.array(list(avail.values()), dtype=float)
        w_arr /= w_arr.sum()
        rets   = df.pct_change().fillna(0)

        return pd.Series(rets.values @ w_arr, index=rets.index)
    except Exception as e:
        print(f"  [警告] 无法读取系统收益: {e}")
        return None


# ── 计算汇总指标 ──────────────────────────────────────────────────────────────
def summarize(ret_series: pd.Series, years: int) -> dict:
    cutoff = pd.Timestamp.today() - pd.Timedelta(days=int(years * 365))
    s      = ret_series[ret_series.index >= cutoff].dropna()
    if len(s) < 20:
        return {}

    m            = calc_metrics(s, RF_DAILY)
    m["年化波动"] = float(s.std() * math.sqrt(252))

    by_year = {}
    for yr, grp in s.groupby(s.index.year):
        by_year[int(yr)] = float((1 + grp).prod() - 1)

    return {"metrics": m, "by_year": by_year}


# ── 打印对比表 ────────────────────────────────────────────────────────────────
def display_comparison(results: dict, years: int):
    W = 92
    all_years = sorted({y for r in results.values() for y in r.get("by_year", {})})

    print()
    print("═" * W)
    print(f"  对标策略横向比较  （近 {years} 年 | 月度再平衡 | 无杠杆）")
    print("═" * W)

    yr_header = "  ".join(f"{y}" for y in all_years)
    print(f"  {'策略':<22}  {'年化收益':>8}  {'年化波动':>8}  {'夏普':>6}  "
          f"{'最大回撤':>9}  {yr_header}")
    print("  " + "─" * (W - 2))

    groups = [
        ("本系统",         ["本系统(制度集成·近似)"]),
        ("纯股票",         ["SPY（标普500）", "QQQ（纳指100）", "MTUM（动量ETF）"]),
        ("多资产组合",     ["60/40", "全天候(Ray Dalio)",
                            "Golden Butterfly", "永久组合"]),
        ("动态策略",       ["双动量(Dual Momentum)"]),
    ]

    for label, names in groups:
        visible = [n for n in names if n in results]
        if not visible:
            continue
        print(f"  ── {label} {'─' * max(0, W - len(label) - 7)}")
        for name in visible:
            r   = results[name]
            m   = r["metrics"]
            ann = m.get("年化收益",  float("nan"))
            vol = m.get("年化波动",  float("nan"))
            sh  = m.get("夏普比率", float("nan"))
            mdd = m.get("最大回撤", float("nan"))

            yr_vals = "  ".join(
                f"{r['by_year'].get(y, float('nan')):>+6.1%}"
                if not math.isnan(r["by_year"].get(y, float("nan")))
                else f"{'N/A':>6}"
                for y in all_years
            )
            tag = "  ◀ 本系统" if name == "本系统(制度集成·近似)" else ""
            print(f"  {name:<22}  {ann:>+8.1%}  {vol:>8.1%}  {sh:>6.2f}  "
                  f"{mdd:>9.1%}  {yr_vals}{tag}")
        print()

    print("═" * W)
    print("  说明：")
    print("  · 本系统使用最新权重对历史静态近似，非月度调仓的真实回测（偏乐观）")
    print("  · 双动量：美股/国际股/债券月度切换（Antonacci 原版规则）")
    print("  · 全天候：30%VTI+40%TLT+15%IEI+7.5%GLD+7.5%DBC，季度再平衡近似")
    print("  · 所有策略均未计入税费，仅供参考")
    print("═" * W)


# ── 纯数据接口（供 monthly_report.py 调用）────────────────────────────────────
def get_benchmark_results(years: int = 3) -> dict:
    """计算所有基准策略，返回 results dict，不打印对比表。"""
    prices = download_etfs(ALL_DOWNLOAD, years)
    results = {}

    for name, weights in STATIC_BENCHMARKS.items():
        missing = [t for t in weights if t not in prices.columns]
        if missing:
            print(f"  [跳过] {name}：缺少 {missing}")
            continue
        print(f"  计算基准: {name}...")
        s = backtest_static(prices, weights)
        r = summarize(s, years)
        if r:
            results[name] = r

    print("  计算基准: 双动量(Dual Momentum)...")
    s = backtest_dual_momentum(prices)
    r = summarize(s, years)
    if r:
        results["双动量(Dual Momentum)"] = r

    print("  计算基准: 本系统(制度集成·近似)...")
    s = get_system_returns(years)
    if s is not None:
        r = summarize(s, years)
        if r:
            results["本系统(制度集成·近似)"] = r

    return results


# ── 多周期数据接口（只下载一次，供 monthly_report.py 调用）─────────────────────
def get_benchmark_results_multi(years_list: list) -> dict:
    """
    一次下载，计算多个时间窗口的基准结果。
    返回 {years: results_dict}。
    """
    max_years = max(years_list)
    prices = download_etfs(ALL_DOWNLOAD, max_years)

    # 预计算各策略的完整收益序列
    series: dict = {}
    for name, weights in STATIC_BENCHMARKS.items():
        missing = [t for t in weights if t not in prices.columns]
        if missing:
            print(f"  [跳过] {name}：缺少 {missing}")
            continue
        print(f"  计算基准: {name}...")
        series[name] = backtest_static(prices, weights)

    print("  计算基准: 双动量(Dual Momentum)...")
    dm = backtest_dual_momentum(prices)
    if len(dm) > 0:
        series["双动量(Dual Momentum)"] = dm

    print("  计算基准: 本系统(制度集成·近似)...")
    sys_s = get_system_returns(max_years)
    if sys_s is not None:
        series["本系统(制度集成·近似)"] = sys_s

    # 按年度窗口切分指标
    results_multi: dict = {}
    for years in years_list:
        results: dict = {}
        for name, s in series.items():
            r = summarize(s, years)
            if r:
                results[name] = r
        results_multi[years] = results

    return results_multi


# ── 主函数 ────────────────────────────────────────────────────────────────────
def run_benchmark_comparison(years: int = 3):
    results = get_benchmark_results(years)
    display_comparison(results, years)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="对标策略横向比较")
    p.add_argument("--years", type=int, default=3, help="回测年数（默认3）")
    args = p.parse_args()
    run_benchmark_comparison(args.years)
