"""
budget_backtest.py — 全仓位 vs 预算约束 vs SPY 综合回测对比
============================================================
对比 4 个场景：全仓位(44只) / $100K(22只) / $50K≡$30K(15只) / SPY 买入持有
支持 1/2/3/5/10年 窗口（5年用7年缓存，10年用10年缓存）。
输出汇总表（每场景×每窗口，取综合得分最优策略）。

用法：
  python3 budget_backtest.py            # 完整 5 窗口
  python3 budget_backtest.py --fast     # 仅 1/2/3年（跳过扩展缓存）
"""

import os
import sys
import json
import argparse
import glob as _glob
import numpy as np
import pandas as pd

_BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _BASE)

from config_v2 import (
    RISK_FREE_RATE, LOOKBACK_DAYS, MAX_HOLDINGS,
    CASH_COL, CASH_VOL, OTC_TICKERS, MIN_DATA_DAYS,
    COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS,
    RANK_W_SHARPE, RANK_W_ANNUAL, RANK_W_DRAWDOWN,
    VOL_TARGET, VOL_LOOKBACK, VOL_SCALE_MAX, VOL_SCALE_MIN,
    DD_THRESHOLD, DD_SCALE, CACHE_FILE,
)
from strategies_v2 import STRATEGIES_V2, trim_weights, apply_cluster_caps

# ── 数据源路径 ────────────────────────────────────────────────────
_CACHE_5Y   = CACHE_FILE                                           # ~5年，1086只
_CACHE_7Y   = os.path.join(_BASE, 'compare_extended_cache.csv')   # ~7年，65只
_CACHE_10Y  = os.path.join(_BASE, 'universe_price_cache_v2_10y.csv')  # ~11年，31只

REBAL_DAYS  = 21
W           = 100     # 打印宽度
_USDHKD     = 7.78
_DEFAULT_HK_LOT = 1000
_HK_LOT: dict = {
    '0016.HK': 500,  '1866.HK': 2000, '2689.HK': 500,  '2338.HK': 2000,
    '3393.HK': 2000, '1138.HK': 2000, '2315.HK': 1000, '1757.HK': 2000,
    '0148.HK': 2000, '1286.HK': 2000, '2722.HK': 1000, '1888.HK': 1000,
    '6869.HK': 500,  '3899.HK': 2000, '1133.HK': 1000, '0631.HK': 1000,
    '3993.HK': 1000,
}


# ═══════════════════════════════════════════════════════════════
#  基础指标
# ═══════════════════════════════════════════════════════════════

def _calc_metrics(rets: pd.Series) -> dict:
    rf = RISK_FREE_RATE / 252
    n  = len(rets)
    if n < 20:
        nan = float('nan')
        return {'年化': nan, '夏普': nan, '最大回撤': nan, '卡玛': nan}
    cum    = (1 + rets).cumprod()
    ann    = (cum.iloc[-1]) ** (252 / n) - 1
    maxdd  = ((cum - cum.cummax()) / cum.cummax()).min()
    sharpe = (rets - rf).mean() / (rets.std() + 1e-10) * np.sqrt(252)
    calmar = ann / abs(maxdd) if abs(maxdd) > 1e-9 else float('nan')
    return {'年化': ann, '夏普': sharpe, '最大回撤': maxdd, '卡玛': calmar}


# ═══════════════════════════════════════════════════════════════
#  Vol目标 / 回撤熔断
# ═══════════════════════════════════════════════════════════════

def _vol_target(w, hist, tickers):
    ci = tickers.index(CASH_COL) if CASH_COL in tickers else -1
    nc = [i for i, t in enumerate(tickers) if t != CASH_COL]
    if not nc or len(hist) < VOL_LOOKBACK:
        return w
    cols = [tickers[i] for i in nc if tickers[i] in hist.columns]
    if not cols:
        return w
    idx   = [tickers.index(c) for c in cols]
    rv    = float(np.std(hist[cols].iloc[-VOL_LOOKBACK:].values @ w[idx]) * np.sqrt(252))
    if rv < 1e-6:
        return w
    scale = float(np.clip(VOL_TARGET / rv, VOL_SCALE_MIN, VOL_SCALE_MAX))
    wn    = w.copy().astype(float)
    for i in nc: wn[i] *= scale
    if ci >= 0:
        wn[ci] = max(0.0, 1.0 - sum(wn[i] for i in nc))
    t = wn.sum()
    return wn / t if t > 0 else wn


def _dd_cb(w, recent, tickers):
    if len(recent) < 5:
        return w
    cum  = (1 + recent).cumprod()
    dd   = float((cum.iloc[-1] - cum.cummax().iloc[-1]) / (cum.cummax().iloc[-1] + 1e-10))
    if dd < DD_THRESHOLD:
        ci = tickers.index(CASH_COL) if CASH_COL in tickers else -1
        nc = [i for i, t in enumerate(tickers) if t != CASH_COL]
        wn = w.copy().astype(float)
        for i in nc: wn[i] *= DD_SCALE
        if ci >= 0:
            wn[ci] = max(0.0, 1.0 - sum(wn[i] for i in nc))
        t = wn.sum()
        return wn / t if t > 0 else wn
    return w


# ═══════════════════════════════════════════════════════════════
#  成本向量 & 数据准备
# ═══════════════════════════════════════════════════════════════

def _cost_vec(tickers):
    return np.array([
        COST_OTC_BPS    / 10000 if t in OTC_TICKERS else
        COST_HK_BPS     / 10000 if t.endswith('.HK') else
        COST_LISTED_BPS / 10000
        for t in tickers
    ])


def _prep(tickers: list, price_src: pd.DataFrame):
    avail = [t for t in tickers if t in price_src.columns]
    sel   = price_src[avail].ffill()
    sel   = sel.loc[:, sel.notna().sum() >= MIN_DATA_DAYS]
    cutoff = sel.index[0] + pd.Timedelta(days=90)
    valid  = [c for c in sel.columns
              if sel[c].first_valid_index() is not None
              and pd.Timestamp(sel[c].first_valid_index()) <= cutoff]
    if len(valid) >= 5:
        sel = sel[valid]
    codes = sel.columns.tolist()
    rng   = np.random.default_rng(42)
    sel   = sel.copy()
    sel[CASH_COL] = 100.0 * np.cumprod(
        1.0 + RISK_FREE_RATE / 252 + rng.normal(0, CASH_VOL, len(sel)))
    codes.append(CASH_COL)
    return sel, sel.pct_change().dropna(), codes


# ═══════════════════════════════════════════════════════════════
#  走前向回测
# ═══════════════════════════════════════════════════════════════

def _run_backtest(tickers: list, price_src: pd.DataFrame,
                  years: int, label: str) -> dict:
    needed = int(years * 252) + LOOKBACK_DAYS + 10
    price_sel, all_rets, codes = _prep(tickers, price_src)
    rf = RISK_FREE_RATE / 252

    if len(all_rets) < needed:
        print(f"    ⚠ [{label}] {years}年窗口数据不足（{len(all_rets)}<{needed}），跳过")
        return {}

    rets_w  = all_rets.iloc[-needed:]
    price_w = price_sel.iloc[-needed:]
    T, n    = rets_w.shape
    n_rebal = (T - LOOKBACK_DAYS) // REBAL_DAYS
    tks     = list(rets_w.columns)
    cv      = _cost_vec(tks)

    strat_rets = {nm: [] for nm in STRATEGIES_V2}
    w_prev     = {nm: np.zeros(n) for nm in STRATEGIES_V2}

    for i in range(n_rebal):
        t0  = LOOKBACK_DAYS + i * REBAL_DAYS
        t1  = min(t0 + REBAL_DAYS, T)
        trn = rets_w.iloc[t0 - LOOKBACK_DAYS: t0]
        ptr = price_w.iloc[t0 - LOOKBACK_DAYS: t0]
        hld = rets_w.iloc[t0: t1]
        pl  = t1 - t0
        his = rets_w.iloc[:t0]
        print(f"    [{label} {years}年] {i+1:>3}/{n_rebal}  "
              f"{rets_w.index[t0].date()}", end="\r")

        for nm, fn in STRATEGIES_V2.items():
            try:
                w = fn(returns=trn, rf_daily=rf, price_df=ptr, tickers=tks)
                w = trim_weights(w, MAX_HOLDINGS)
            except Exception:
                w = np.ones(n) / n
            w = apply_cluster_caps(w, tks)
            w = _vol_target(w, his, tks)
            if len(strat_rets[nm]) >= 20:
                w = _dd_cb(w, pd.Series(strat_rets[nm][-60:]), tks)
            tc = (np.abs(w - w_prev[nm]) * cv).sum() / max(pl, 1)
            strat_rets[nm].extend((hld.values @ w - tc).tolist())
            w_prev[nm] = w.copy()

    print()
    return {nm: _calc_metrics(pd.Series(r)) for nm, r in strat_rets.items() if r}


# ═══════════════════════════════════════════════════════════════
#  SPY 买入持有
# ═══════════════════════════════════════════════════════════════

def _spy_bh(price_src: pd.DataFrame, years: int) -> dict:
    if 'SPY' not in price_src.columns:
        return {}
    needed = int(years * 252) + 10
    spy    = price_src['SPY'].ffill().dropna()
    if len(spy) < needed:
        return {}
    rets = spy.iloc[-needed:].pct_change().dropna()
    return _calc_metrics(rets)


# ═══════════════════════════════════════════════════════════════
#  综合得分（取最优策略）
# ═══════════════════════════════════════════════════════════════

def _best_strategy(results: dict):
    """返回 (best_name, best_metrics) 按综合得分（min-max 归一化，与 backtest_v2._comp_scores 对齐）。"""
    if not results:
        return None, {}
    ns = [n for n in results if not np.isnan(results[n].get('年化', float('nan')))]
    if not ns:
        return None, {}

    def _scale(arr):
        a = np.array(arr, dtype=float)
        lo, hi = np.nanmin(a), np.nanmax(a)
        if hi - lo < 1e-12:
            return np.full_like(a, 0.5)
        return np.nan_to_num((a - lo) / (hi - lo), nan=0.0)

    sh = _scale([results[n]['夏普']      for n in ns])
    an = _scale([results[n]['年化']      for n in ns])
    dd = _scale([-results[n]['最大回撤'] for n in ns])
    total_w  = RANK_W_SHARPE + RANK_W_ANNUAL + RANK_W_DRAWDOWN   # 0.75，归一化至 1.0
    sc = (RANK_W_SHARPE / total_w * sh
          + RANK_W_ANNUAL / total_w * an
          + RANK_W_DRAWDOWN / total_w * dd)
    best_idx  = int(np.argmax(sc))
    best_name = ns[best_idx]
    return best_name, results[best_name]


# ═══════════════════════════════════════════════════════════════
#  预算可行性过滤
# ═══════════════════════════════════════════════════════════════

def _feasible_pool(positions: dict, price_ser: pd.Series, budget: float) -> list:
    result = []
    for t, w in positions.items():
        if t == CASH_COL:
            continue
        try:
            p = float(price_ser.get(t, float('nan')))
        except (TypeError, ValueError):
            continue
        if np.isnan(p) or p <= 0:
            continue
        is_hk   = t.endswith('.HK')
        lot     = _HK_LOT.get(t, _DEFAULT_HK_LOT) if is_hk else 1
        lot_usd = p * lot / _USDHKD if is_hk else p
        if lot_usd <= w * budget:
            result.append(t)
    return sorted(result)


# ═══════════════════════════════════════════════════════════════
#  打印汇总表
# ═══════════════════════════════════════════════════════════════

def _print_summary(all_results: dict, windows: dict, scenarios: list, spy_results: dict):
    """
    all_results[window][scenario] = {strategy: metrics}
    scenarios = [('全仓位(44只)', pool44), ('$100K(22只)', pool22), ...]
    """
    nan = float('nan')
    def _fa(v): return f"{v:>+8.1%}" if not np.isnan(v) else f"{'N/A':>8}"
    def _fs(v): return f"{v:>5.2f}"  if not np.isnan(v) else f"{'N/A':>5}"
    def _fd(v): return f"{v:>+8.1%}" if not np.isnan(v) else f"{'N/A':>8}"

    # ── 表1：年化收益对比 ──────────────────────────────────────
    print("\n" + "═" * W)
    print("  【年化收益率】— 最优策略（综合得分取最优）")
    print("═" * W)
    hdr = f"  {'窗口':<6}"
    for label, _ in scenarios:
        hdr += f"  {label:^14}"
    hdr += f"  {'SPY买入持有':^14}"
    print(hdr)
    print("  " + "─" * (W - 2))

    for wname in windows:
        row = f"  {wname:<6}"
        spy_m = spy_results.get(wname, {})
        spy_ann = spy_m.get('年化', nan)
        for label, _ in scenarios:
            res  = all_results.get(wname, {}).get(label, {})
            _, m = _best_strategy(res)
            ann  = m.get('年化', nan)
            row += f"  {_fa(ann):^14}"
        row += f"  {_fa(spy_ann):^14}"
        print(row)

    # ── 表2：夏普比率对比 ─────────────────────────────────────
    print("\n" + "═" * W)
    print("  【夏普比率】— 最优策略（综合得分取最优）")
    print("═" * W)
    print(hdr)
    print("  " + "─" * (W - 2))

    for wname in windows:
        row  = f"  {wname:<6}"
        spy_m = spy_results.get(wname, {})
        spy_sh = spy_m.get('夏普', nan)
        for label, _ in scenarios:
            res  = all_results.get(wname, {}).get(label, {})
            _, m = _best_strategy(res)
            sh   = m.get('夏普', nan)
            row += f"  {_fs(sh):^14}"
        row += f"  {_fs(spy_sh):^14}"
        print(row)

    # ── 表3：最大回撤对比 ─────────────────────────────────────
    print("\n" + "═" * W)
    print("  【最大回撤】— 最优策略")
    print("═" * W)
    print(hdr)
    print("  " + "─" * (W - 2))

    for wname in windows:
        row  = f"  {wname:<6}"
        spy_m = spy_results.get(wname, {})
        spy_dd = spy_m.get('最大回撤', nan)
        for label, _ in scenarios:
            res  = all_results.get(wname, {}).get(label, {})
            _, m = _best_strategy(res)
            dd   = m.get('最大回撤', nan)
            row += f"  {_fd(dd):^14}"
        row += f"  {_fd(spy_dd):^14}"
        print(row)

    # ── 表4：卡玛比率对比 ─────────────────────────────────────
    print("\n" + "═" * W)
    print("  【卡玛比率（年化/最大回撤）】— 最优策略")
    print("═" * W)
    print(hdr)
    print("  " + "─" * (W - 2))

    for wname in windows:
        row  = f"  {wname:<6}"
        spy_m = spy_results.get(wname, {})
        spy_ca = spy_m.get('卡玛', nan)
        for label, _ in scenarios:
            res  = all_results.get(wname, {}).get(label, {})
            _, m = _best_strategy(res)
            ca   = m.get('卡玛', nan)
            row += f"  {_fs(ca):^14}"
        row += f"  {_fs(spy_ca):^14}"
        print(row)

    # ── 表5：vs SPY 超额年化 ───────────────────────────────────
    print("\n" + "═" * W)
    print("  【超额年化（vs SPY 买入持有）】— 最优策略")
    print("═" * W)
    print(hdr)
    print("  " + "─" * (W - 2))

    for wname in windows:
        row  = f"  {wname:<6}"
        spy_m = spy_results.get(wname, {})
        spy_ann = spy_m.get('年化', nan)
        for label, _ in scenarios:
            res  = all_results.get(wname, {}).get(label, {})
            _, m = _best_strategy(res)
            ann  = m.get('年化', nan)
            delta = ann - spy_ann if not (np.isnan(ann) or np.isnan(spy_ann)) else nan
            row += f"  {_fa(delta):^14}"
        row += f"  {'── 基准 ──':^14}"
        print(row)


def _print_detail(all_results: dict, windows: dict, scenarios: list, spy_results: dict):
    """每个窗口×场景详细展示所有策略。"""
    nan = float('nan')
    def _fa(v): return f"{v:>+8.1%}" if not np.isnan(v) else f"{'N/A':>8}"
    def _fs(v): return f"{v:>5.2f}"  if not np.isnan(v) else f"{'N/A':>5}"

    for wname in windows:
        print("\n" + "═" * W)
        print(f"  【{wname}窗口详细】所有策略  ×  所有场景")
        print("═" * W)
        spy_m = spy_results.get(wname, {})
        spy_ann = spy_m.get('年化', nan)
        spy_sh  = spy_m.get('夏普', nan)
        spy_dd  = spy_m.get('最大回撤', nan)

        # 表头
        print(f"  {'策略':<12}", end="")
        for label, _ in scenarios:
            print(f"  {label[:12]:^25}", end="")
        print(f"  {'SPY买入持有':^18}")

        sub_hdr = f"  {'':12}"
        for _ in scenarios:
            sub_hdr += f"  {'年化':>8} {'夏普':>5} {'回撤':>8}"
        sub_hdr += f"  {'年化':>8} {'夏普':>5} {'回撤':>8}"
        print(sub_hdr)
        print("  " + "─" * (W - 2))

        # SPY基准行
        print(f"  {'【SPY】':<12}", end="")
        for _ in scenarios:
            print(f"  {'':8} {'':5} {'':8}", end="")
        print(f"  {_fa(spy_ann)} {_fs(spy_sh)} {_fa(spy_dd)}")
        print("  " + "─" * (W - 2))

        for sname in STRATEGIES_V2:
            row = f"  {sname:<12}"
            for label, _ in scenarios:
                res = all_results.get(wname, {}).get(label, {})
                m   = res.get(sname, {})
                row += (f"  {_fa(m.get('年化', nan))}"
                        f" {_fs(m.get('夏普', nan))}"
                        f" {_fa(m.get('最大回撤', nan))}")
            row += f"  {'':8} {'':5} {'':8}"
            print(row)


# ═══════════════════════════════════════════════════════════════
#  主流程
# ═══════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fast', action='store_true',
                        help='仅 1/2/3年（跳过5年/10年扩展缓存）')
    parser.add_argument('--detail', action='store_true',
                        help='额外打印所有策略明细表')
    args = parser.parse_args()

    windows = ({'1年': 1, '2年': 2, '3年': 3}
               if args.fast else
               {'1年': 1, '2年': 2, '3年': 3, '5年': 5, '10年': 10})

    print("═" * W)
    print("  全仓位 vs 预算约束 vs SPY — 多时窗综合回测")
    print(f"  窗口：{' / '.join(windows.keys())}  |  月度调仓  |  含成本+Vol目标+回撤熔断")
    print("═" * W)

    # ── 1. 加载各缓存 ─────────────────────────────────────────
    print("\n[1/4] 加载价格缓存...")
    df5 = pd.read_csv(_CACHE_5Y, index_col=0, parse_dates=True)
    df5.index = pd.to_datetime(df5.index).tz_localize(None)
    print(f"  5年缓存: {df5.shape[1]}只 × {df5.shape[0]}天  "
          f"({df5.index[0].date()} → {df5.index[-1].date()})")

    df7 = pd.DataFrame()
    if not args.fast and os.path.exists(_CACHE_7Y):
        df7 = pd.read_csv(_CACHE_7Y, index_col=0, parse_dates=True)
        df7.index = pd.to_datetime(df7.index).tz_localize(None)
        print(f"  7年缓存: {df7.shape[1]}只 × {df7.shape[0]}天  "
              f"({df7.index[0].date()} → {df7.index[-1].date()})")

    df10 = pd.DataFrame()
    if not args.fast and os.path.exists(_CACHE_10Y):
        df10 = pd.read_csv(_CACHE_10Y, index_col=0, parse_dates=True)
        df10.index = pd.to_datetime(df10.index).tz_localize(None)
        print(f"  10年缓存: {df10.shape[1]}只 × {df10.shape[0]}天  "
              f"({df10.index[0].date()} → {df10.index[-1].date()})")

    # ── 2. 构建各场景 ticker 池 ───────────────────────────────
    print("\n[2/4] 构建场景 ticker 池...")
    hist_files = sorted(_glob.glob(os.path.join(_BASE, 'run_history_v2', '*.json')))
    if not hist_files:
        print("  ⚠ 未找到运行历史，请先运行 optimizer_v2.py")
        return
    with open(hist_files[-1]) as f:
        hist = json.load(f)

    ensemble_pos   = hist.get('positions', {})
    all_strat_pos  = hist.get('all_strategies', {})
    latest_prices  = df5.ffill().iloc[-1]

    # 全仓位池（所有策略使用的 ticker 并集，去 CASH）
    full_pool = set()
    for pd_ in all_strat_pos.values():
        if isinstance(pd_, dict):
            full_pool.update(pd_.keys())
    full_pool.discard(CASH_COL)
    full_pool_list = sorted(full_pool)

    pool_100k = _feasible_pool(ensemble_pos, latest_prices, 100_000)
    pool_50k  = _feasible_pool(ensemble_pos, latest_prices,  50_000)
    pool_30k  = _feasible_pool(ensemble_pos, latest_prices,  30_000)

    print(f"  全仓位:      {len(full_pool_list):>2} 只")
    print(f"  $100K 池:    {len(pool_100k):>2} 只  {pool_100k}")
    print(f"  $50K  池:    {len(pool_50k):>2} 只  {pool_50k}")
    print(f"  $30K  池:    {len(pool_30k):>2} 只  "
          f"{'与 $50K 完全相同' if pool_30k == pool_50k else str(pool_30k)}")

    if pool_30k == pool_50k:
        print(f"\n  ⚠  $30K 与 $50K 的可执行池相同（{len(pool_50k)}只）。")
        print(f"     被排除股票的最低1手/股成本均超过其在 $30K 下的配额上限，")
        print(f"     因此 $30K 与 $50K 的回测百分比表现完全一致（只是持仓金额不同）。")
        print(f"     改为对比：全仓位 / $100K / $50K≡$30K / SPY")

    # 场景定义（label, pool）
    scenarios = [
        ('全仓位(44只)',        full_pool_list),
        ('$100K池(22只)',       pool_100k),
        (f'$50K≡$30K({len(pool_50k)}只)', pool_50k),
    ]

    # ── 3. 确定各窗口数据源 ──────────────────────────────────
    def _src(years: int) -> pd.DataFrame:
        if years >= 10 and not df10.empty:
            return df10
        if years >= 5  and not df7.empty:
            return df7
        return df5

    # ── 4. 逐窗口×场景回测 ───────────────────────────────────
    print("\n[3/4] 走前向回测（月度调仓）...")
    all_results: dict = {}   # {wname: {scenario_label: {strategy: metrics}}}
    spy_results: dict = {}   # {wname: metrics}

    for wname, yrs in windows.items():
        src = _src(yrs)
        needed_days = int(yrs * 252) + LOOKBACK_DAYS + 10
        src_label   = ("10年缓存" if yrs >= 10 and not df10.empty else
                       "7年缓存"  if yrs >= 5  and not df7.empty  else "5年缓存")
        print(f"\n  ══ {wname} 窗口  [{src_label} {len(src)}天]  需要 {needed_days}天 ══")

        spy_results[wname] = _spy_bh(src, yrs)

        all_results[wname] = {}
        for label, pool in scenarios:
            # 10年 / 5年 缓存中可用的 tickers
            avail = [t for t in pool if t in src.columns]
            hk_n  = sum(1 for t in avail if t.endswith('.HK'))
            print(f"  [{label}] 可用: {len(avail)}只（港股{hk_n}只）"
                  + (f"  ← 原{len(pool)}只中有{len(pool)-len(avail)}只无{yrs}年数据"
                     if len(avail) < len(pool) else ""))
            all_results[wname][label] = _run_backtest(avail, src, yrs, label[:6])

    # ── 5. 汇总输出 ────────────────────────────────────────
    print("\n\n" + "═" * W)
    print(f"  回测汇总（含成本：主板10bps / 港股20bps / OTC 150bps）")
    print("═" * W)

    _print_summary(all_results, windows, scenarios, spy_results)

    # 可选：每窗口策略明细
    if args.detail:
        print("\n\n")
        _print_detail(all_results, windows, scenarios, spy_results)

    # ── 6. 场景说明 ────────────────────────────────────────
    print(f"\n\n{'═' * W}")
    print("  场景说明")
    print(f"{'═' * W}")
    for label, pool in scenarios:
        hk_n = sum(1 for t in pool if t.endswith('.HK'))
        print(f"  {label:<20}: {pool}")
    print(f"\n  SPY买入持有        : 买入后不调仓，不含成本")
    print(f"\n  注意事项：")
    print(f"  · 回测采用固定约束池（基于今日价格和当前权重），历史调仓时约束集可能略有不同")
    print(f"  · 5年/10年窗口受数据可用性限制，部分股票（尤其港股）可能被自动剔除")
    print(f"  · 以上为量化回测，不构成投资建议")
    print("═" * W)


if __name__ == "__main__":
    main()
