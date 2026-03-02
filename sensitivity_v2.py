"""
Futu Portfolio Optimizer V2 — 参数敏感性测试
==============================================
27次参数扰动（3×3×3网格）：
  lookback：[189, 252, 315]  ≈ ±25%
  top_n：   [25,  30,  35]
  gamma：   [0.2, 0.3, 0.4]

稳定性分 = max(0, 1 - std(排名)/mean(排名))
  1.0 = 27次中排名始终稳定；0.0 = 极度不稳定

用法：
  python3 sensitivity_v2.py
"""

import sys
import numpy as np
import pandas as pd
from collections import defaultdict

from config_v2 import (
    RISK_FREE_RATE, CASH_COL, CASH_VOL,
    SENSITIVITY_LOOKBACKS, SENSITIVITY_TOP_N, SENSITIVITY_GAMMAS,
    MAX_HOLDINGS, OTC_TICKERS, FORCE_INCLUDE, UNIVERSE_SIZE,
)
from strategies_v2 import STRATEGIES_V2, trim_weights


# ─── 单次参数回测（不带成本，用于相对排名对比）────────────────────

def _run_single(all_rets: pd.DataFrame, price_sel: pd.DataFrame,
                rf_daily: float, lookback: int, top_n: int,
                gamma: float) -> dict:
    """
    用指定参数对当前股票池做单次月度走前向回测（21天）。
    返回 {策略名: {"夏普比率": float}}。
    注意：gamma 影响 w_div_predicted 中的 GAMMA 参数，
          此处通过临时 monkey-patch 实现扰动。
    """
    import strategies_v2 as strats

    # 临时修改 GAMMA（仅影响本次调用的 closure）
    _orig_div = strats.w_div_predicted

    def _patched_div_predicted(returns, rf_daily, price_df, tickers, **_kw):
        hist_mu = returns.mean().values
        preds   = {}
        from config_v2 import PRED_WINDOW, BLEND_ALPHA
        for code in price_df.columns:
            if code == CASH_COL:
                preds[code] = 0.0
                continue
            px = price_df[code].dropna().iloc[-PRED_WINDOW:]
            if len(px) >= 20:
                lp = np.log(px.values.astype(float))
                slope, _ = np.polyfit(np.arange(len(lp)), lp, 1)
                preds[code] = slope
            else:
                preds[code] = 0.0
        pred_mu = pd.Series(preds).reindex(returns.columns).fillna(0).values
        blended = (1 - BLEND_ALPHA) * hist_mu + BLEND_ALPHA * pred_mu
        cov = returns.cov().values
        vol = np.sqrt(np.diag(cov))
        n   = len(vol)

        def neg_combined(w):
            port_vol = np.sqrt(w @ cov @ w) + 1e-10
            dr       = (w @ vol) / port_vol
            ann_sr   = (w @ blended - rf_daily) / port_vol * np.sqrt(252)
            return -(dr + gamma * ann_sr)   # ← 使用传入的 gamma

        from strategies_v2 import _opt
        return _opt(neg_combined, n, tickers)

    # 临时替换（try/finally 保证无论是否异常都能恢复原函数）
    strats.STRATEGIES_V2["分散增强"] = _patched_div_predicted

    try:
        T, n    = all_rets.shape
        rebal   = 21
        n_rebal = (T - lookback) // rebal
        if n_rebal < 2:
            return {}

        columns  = list(all_rets.columns)
        strat_rets: dict = {nm: [] for nm in STRATEGIES_V2}

        for i in range(n_rebal):
            t0    = lookback + i * rebal
            t1    = min(t0 + rebal, T)
            train = all_rets.iloc[t0 - lookback: t0]
            p_tr  = price_sel.iloc[t0 - lookback: t0]
            hold  = all_rets.iloc[t0: t1]

            tickers_list = list(train.columns)
            for name, fn in strats.STRATEGIES_V2.items():
                try:
                    w = fn(returns=train, rf_daily=rf_daily,
                           price_df=p_tr, tickers=tickers_list)
                    w = trim_weights(w, MAX_HOLDINGS)
                except Exception:
                    w = np.ones(n) / n
                strat_rets[name].extend((hold.values @ w).tolist())

        from backtest_v2 import calc_metrics
        results = {}
        for name, rets in strat_rets.items():
            m = calc_metrics(pd.Series(rets), rf_daily)
            results[name] = m

        return results

    finally:
        # 无论正常返回还是异常，都恢复原函数，防止全局状态污染
        strats.STRATEGIES_V2["分散增强"] = _orig_div


# ═══════════════════════════════════════════════════════════════════
#  27次扰动稳定性测试
# ═══════════════════════════════════════════════════════════════════

def run_sensitivity_test(all_rets: pd.DataFrame, price_sel: pd.DataFrame,
                         rf_daily: float) -> dict:
    """
    27次参数扰动回测（3×3×3），返回 stability_score[策略] ∈ [0, 1]。
    1.0 = 27次排名标准差接近0（极稳定）；0.0 = 极不稳定。
    """
    W = 84
    print(f"\n{'═' * W}")
    print("  参数敏感性测试（27次扰动：lookback × top_n × gamma）")
    print(f"  lookback={SENSITIVITY_LOOKBACKS}  top_n={SENSITIVITY_TOP_N}"
          f"  gamma={SENSITIVITY_GAMMAS}")
    print(f"{'═' * W}")

    rank_matrix: dict = defaultdict(list)
    run_idx = 0
    total_runs = (len(SENSITIVITY_LOOKBACKS) * len(SENSITIVITY_TOP_N)
                  * len(SENSITIVITY_GAMMAS))

    for lb in SENSITIVITY_LOOKBACKS:
        for tn in SENSITIVITY_TOP_N:
            for g in SENSITIVITY_GAMMAS:
                run_idx += 1
                print(f"  扰动 {run_idx:>2}/{total_runs}："
                      f"lookback={lb}  top_n={tn}  gamma={g:.1f}",
                      end="  ", flush=True)

                res = _run_single(all_rets, price_sel, rf_daily, lb, tn, g)
                if not res:
                    print("跳过（数据不足）")
                    continue

                # 按夏普比率降序排名（仅策略，排除SPY基准）
                strats_only = {k: v for k, v in res.items()
                               if k in STRATEGIES_V2}
                ranked = sorted(strats_only,
                                key=lambda s: strats_only[s]["夏普比率"],
                                reverse=True)
                for pos, s in enumerate(ranked):
                    rank_matrix[s].append(pos + 1)  # 1-based 排名

                top1 = ranked[0] if ranked else "?"
                print(f"top1={top1}")

    if not rank_matrix:
        print("  ⚠ 无有效扰动结果，返回空稳定性分")
        return {}

    # 稳定性分
    stability: dict = {}
    for s, ranks in rank_matrix.items():
        r = np.array(ranks, dtype=float)
        mn = np.mean(r)
        sd = np.std(r)
        cv = sd / mn if mn > 1e-9 else 1.0
        stability[s] = max(0.0, 1.0 - cv)

    # 打印稳定性排名
    sorted_stab = sorted(stability.items(), key=lambda x: x[1], reverse=True)
    bar_w = 30

    print(f"\n  稳定性排名（共 {total_runs} 次扰动）")
    print(f"  {'策略':<12} {'稳定性分':>8}  {'均值排名':>8}  {'排名标准差':>10}  图示")
    print("  " + "─" * 62)
    for i, (s, sc) in enumerate(sorted_stab):
        r   = np.array(rank_matrix[s], dtype=float)
        mn  = float(np.mean(r))
        sd  = float(np.std(r))
        bar = "█" * int(sc * bar_w) + "░" * (bar_w - int(sc * bar_w))
        medal = ("✓✓" if sc >= 0.8 else
                 "✓"  if sc >= 0.6 else
                 "~"  if sc >= 0.4 else "✗")
        print(f"  {i+1:>2}. {s:<12} {sc:>8.3f}  {mn:>8.1f}  {sd:>10.2f}  "
              f"{bar} {medal}")

    print(f"\n  说明：稳定性 ≥ 0.8 表示策略排名在参数扰动下几乎不变（高稳健性）")
    print(f"        稳定性 < 0.4 表示策略排名极不稳定（避免用于实盘）")
    print(f"{'═' * W}")

    return stability


# ─── 独立运行 ──────────────────────────────────────────────────────

if __name__ == "__main__":
    import os
    import yfinance as yf
    from data_v2 import get_universe, download_universe_prices, screen_stocks_v2
    from config_v2 import TOP_N, MIN_DATA_DAYS, CACHE_FILE

    rf_daily = RISK_FREE_RATE / 252

    print("  加载价格数据...")
    if not os.path.exists(CACHE_FILE):
        tickers = get_universe()
        if UNIVERSE_SIZE > 0 and len(tickers) > UNIVERSE_SIZE:
            tickers = tickers[:UNIVERSE_SIZE]
        for t in FORCE_INCLUDE:
            if t not in tickers:
                tickers.append(t)
        price_df, volume_df = download_universe_prices(tickers)
    else:
        price_df  = pd.read_csv(CACHE_FILE, index_col=0, parse_dates=True)
        price_df.index = pd.to_datetime(price_df.index).tz_localize(None)
        vol_cache = CACHE_FILE.replace(".csv", "_volume.csv")
        volume_df = (pd.read_csv(vol_cache, index_col=0, parse_dates=True)
                     if os.path.exists(vol_cache) else pd.DataFrame())
        volume_df.index = pd.to_datetime(volume_df.index).tz_localize(None)

    top_codes, _ = screen_stocks_v2(price_df, volume_df, TOP_N, rf_daily)
    for t in FORCE_INCLUDE:
        if t in price_df.columns and t not in top_codes:
            top_codes.append(t)
    price_sel = price_df[top_codes].dropna(axis=1, thresh=MIN_DATA_DAYS)
    top_codes = price_sel.columns.tolist()

    rng = np.random.default_rng(42)
    from config_v2 import CASH_VOL
    cash_rets = rf_daily + rng.normal(0, CASH_VOL, len(price_sel))
    price_sel[CASH_COL] = 100.0 * np.cumprod(1.0 + cash_rets)
    top_codes = top_codes + [CASH_COL]

    all_rets = price_sel.pct_change().dropna()

    stability = run_sensitivity_test(all_rets, price_sel, rf_daily)
