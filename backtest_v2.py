"""
Futu Portfolio Optimizer V2 — 鲁棒回测
=========================================
改进：
  1. 交易成本（主板 0.10%，OTC 1.50%）
  2. OOS 保留集（最近6个月锁定）+ 衰减比报告
  3. 固定股票池跨窗口（3/5/10年）一致性回测
  4. 制度判断（SPY 200MA 牛熊切换）
  5. 综合评级新增：成本后年化 / IS-OOS衰减比 / 参数稳定性

用法：
  python3 backtest_v2.py              # 标准回测
  python3 backtest_v2.py --sensitivity  # 含参数敏感性测试
"""

import os
import sys
import argparse
import numpy as np
import pandas as pd
import yfinance as yf
from collections import defaultdict

from config_v2 import (
    _BASE, RISK_FREE_RATE, LOOKBACK_DAYS, MAX_HOLDINGS, DATA_YEARS,
    TOP_N, CACHE_FILE, CASH_COL, CASH_VOL,
    RANK_W_SHARPE, RANK_W_ANNUAL, RANK_W_DRAWDOWN,
    FORCE_INCLUDE, OOS_DAYS, REGIME_MA_DAYS,
    COST_LISTED_BPS, COST_OTC_BPS, OTC_TICKERS,
    UNIVERSE_SIZE, MIN_DATA_DAYS,
)
from strategies_v2 import (
    STRATEGIES_V2, trim_weights, blend_strategies, STRAT_DESC,
    apply_cluster_caps,
)
from data_v2 import (
    get_universe, download_universe_prices,
    screen_stocks_v2, get_fixed_pool, filter_liquidity,
    validate_data_integrity,
)

REBAL_PERIODS = [21, 42, 63, 126, 252]
PERIOD_NAMES  = {21: "1个月", 42: "2个月", 63: "3个月", 126: "6个月", 252: "12个月"}
MIN_HIST_DAYS = 1000

W_3Y    = 0.15   # 历史3年（原0.20，为OOS+稳定性让出空间）
W_5Y    = 0.20   # 历史5年（原0.25）
W_10Y   = 0.20   # 历史10年（原0.25）
W_CONS  = 0.15   # 跨期稳定性
W_CVAR  = 0.05   # 尾部CVaR
W_MAXDD = 0.05   # 最大回撤
W_2022  = 0.05   # 2022熊市表现
W_OOS   = 0.10   # IS/OOS衰减比（V2新增）
W_STAB  = 0.05   # 参数稳定性（V2新增，需--sensitivity）
# 权重总和 = 0.15+0.20+0.20+0.15+0.05+0.05+0.05+0.10+0.05 = 1.00
PERIOD_W = {"3年": W_3Y, "5年": W_5Y, "10年": W_10Y}
WINDOWS  = {"3年": 3, "5年": 5, "10年": 10}
REBAL_DAYS = 21


# ═══════════════════════════════════════════════════════════════════
#  指标计算（与 V1 相同）
# ═══════════════════════════════════════════════════════════════════

def calc_metrics(port_ret: pd.Series, rf_daily: float) -> dict:
    n = len(port_ret)
    if n == 0:
        return {k: float('nan')
                for k in ['总收益率', '年化收益', '最大回撤', '夏普比率', '卡玛比率']}
    cum    = (1 + port_ret).cumprod()
    total  = cum.iloc[-1] - 1
    ann    = (1 + total) ** (252 / n) - 1
    maxdd  = ((cum - cum.cummax()) / cum.cummax()).min()
    sharpe = (port_ret - rf_daily).mean() / ((port_ret - rf_daily).std() + 1e-10) * np.sqrt(252)
    calmar = ann / abs(maxdd) if maxdd != 0 else float('nan')
    return {'总收益率': total, '年化收益': ann, '最大回撤': maxdd,
            '夏普比率': sharpe, '卡玛比率': calmar}


# ═══════════════════════════════════════════════════════════════════
#  制度判断（V2 新增）
# ═══════════════════════════════════════════════════════════════════

def get_regime(spy_prices: pd.Series, date=None) -> str:
    """
    返回 'bull' 或 'bear'。
    判据：当日 SPY 收盘价 vs SPY 近 200 日均线。
    """
    if date is None:
        date = spy_prices.index[-1]
    window = spy_prices.loc[:date].tail(REGIME_MA_DAYS)
    if len(window) < REGIME_MA_DAYS // 2:
        return 'bull'   # 数据不足时默认牛市
    ma200 = window.mean()
    return 'bull' if spy_prices.loc[date] > ma200 else 'bear'


def get_regime_confirmed(spy_prices: pd.Series,
                         confirm_days: int = 3) -> tuple:
    """
    连续 confirm_days 个交易日均在200MA同侧，才确认制度切换。
    返回 (regime, spy_latest, ma200_latest, is_confirmed)：
      regime       : 'bull' | 'bear'
      spy_latest   : 最新收盘价
      ma200_latest : 最新200日均线
      is_confirmed : True = 所有confirm_days信号一致；False = 信号混合（取最新日）
    """
    if len(spy_prices) < REGIME_MA_DAYS + confirm_days:
        latest = float(spy_prices.iloc[-1]) if len(spy_prices) else float('nan')
        return 'bull', latest, float('nan'), False

    signals = []
    n = len(spy_prices)
    for i in range(confirm_days):
        idx = n - confirm_days + i          # 从 confirm_days天前 到 最新
        price  = float(spy_prices.iloc[idx])
        ma200  = float(spy_prices.iloc[max(0, idx - REGIME_MA_DAYS): idx].mean())
        signals.append('bull' if price > ma200 else 'bear')

    spy_latest  = float(spy_prices.iloc[-1])
    ma200_latest = float(spy_prices.iloc[-REGIME_MA_DAYS:].mean())
    is_confirmed = len(set(signals)) == 1
    regime = signals[-1]                    # 始终以最新日为准
    return regime, spy_latest, ma200_latest, is_confirmed


# ═══════════════════════════════════════════════════════════════════
#  带交易成本的走前向回测（V2 核心改进）
# ═══════════════════════════════════════════════════════════════════

def _run_freq_v2(all_rets: pd.DataFrame, price_sel: pd.DataFrame,
                 rf_daily: float, rebal_days: int,
                 track_strat: str = None) -> tuple:
    """
    走前向回测，每期扣除交易成本。
    成本 = 双边换手率 × 各股票适用费率（OTC 1.50%，主板 0.10%）
    分摊到持有期每个交易日。
    """
    T, n   = all_rets.shape
    n_rebal = (T - LOOKBACK_DAYS) // rebal_days
    if n_rebal < 2:
        return {}, None, None, 0, []

    columns       = list(all_rets.columns)
    t_start       = all_rets.index[LOOKBACK_DAYS]
    t_end         = all_rets.index[LOOKBACK_DAYS + n_rebal * rebal_days - 1]
    cash_idx      = columns.index(CASH_COL)
    holdings_log  = []

    SPY_KEY  = "SPY基准"
    spy_idx  = columns.index("SPY") if "SPY" in columns else None

    # 成本向量（按各股票是否 OTC）
    cost_vec = np.array([
        COST_OTC_BPS / 10000 if col in OTC_TICKERS else COST_LISTED_BPS / 10000
        for col in columns
    ])

    strat_rets:   dict = {nm: [] for nm in STRATEGIES_V2}
    strat_cash_w: dict = {nm: [] for nm in STRATEGIES_V2}
    spy_rets_all: list = []

    w_prev: dict = {nm: np.zeros(n) for nm in STRATEGIES_V2}

    for i in range(n_rebal):
        t0    = LOOKBACK_DAYS + i * rebal_days
        t1    = min(t0 + rebal_days, T)
        train = all_rets.iloc[t0 - LOOKBACK_DAYS: t0]
        p_tr  = price_sel.iloc[t0 - LOOKBACK_DAYS: t0]
        hold  = all_rets.iloc[t0: t1]
        period_len = t1 - t0

        print(f"    期 {i+1:>3}/{n_rebal}  {all_rets.index[t0].date()}", end="\r")

        for name, fn in STRATEGIES_V2.items():
            tickers_list = list(train.columns)
            try:
                w = fn(returns=train, rf_daily=rf_daily,
                       price_df=p_tr, tickers=tickers_list)
                w = trim_weights(w, MAX_HOLDINGS)
            except Exception:
                w = np.ones(n) / n
            w = apply_cluster_caps(w, tickers_list)

            # ── 交易成本 ──────────────────────────────────────────
            turnover   = np.abs(w - w_prev[name])
            daily_cost = (turnover * cost_vec).sum() / max(period_len, 1)

            daily_rets = hold.values @ w - daily_cost
            strat_rets[name].extend(daily_rets.tolist())
            strat_cash_w[name].append(float(w[cash_idx]))
            w_prev[name] = w.copy()

            if track_strat and name == track_strat:
                holdings_log.append((all_rets.index[t0], w.copy()))

        if spy_idx is not None:
            spy_rets_all.extend(hold.iloc[:, spy_idx].tolist())

    results: dict = {}
    for name, rets in strat_rets.items():
        s = pd.Series(rets)
        m = calc_metrics(s, rf_daily)
        m["期胜率"]   = _period_wins(rets, rebal_days)
        m["平均现金"] = float(np.mean(strat_cash_w[name]))
        results[name] = m

    if spy_rets_all:
        sm = calc_metrics(pd.Series(spy_rets_all), rf_daily)
        sm["期胜率"]   = _period_wins(spy_rets_all, rebal_days)
        sm["平均现金"] = 0.0
        results[SPY_KEY] = sm

    return results, t_start, t_end, n_rebal, holdings_log


def _period_wins(rets: list, rebal: int) -> float:
    buckets = [sum(rets[i: i + rebal]) for i in range(0, len(rets), rebal)]
    return sum(1 for r in buckets if r > 0) / len(buckets) if buckets else 0.0


# ═══════════════════════════════════════════════════════════════════
#  OOS 保留集验证（V2 新增）
# ═══════════════════════════════════════════════════════════════════

def run_oos_validation(all_rets: pd.DataFrame, price_sel: pd.DataFrame,
                       rf_daily: float) -> tuple:
    """
    将数据集分为 IS（样本内）和 OOS（最近6个月）。
    分别回测，计算 IS/OOS 夏普衰减比。
    衰减比 > 0.5 视为合格（OOS表现超过 IS的一半）。
    """
    W = 84
    print(f"\n{'═' * W}")
    print("  OOS 验证（样本内 vs 样本外）")
    print(f"  OOS期间：最近 {OOS_DAYS} 个交易日  目标：衰减比 > 0.5")
    print(f"{'═' * W}")

    if len(all_rets) < LOOKBACK_DAYS + OOS_DAYS + 42:
        print("  ⚠ 数据量不足，跳过 OOS 验证")
        return {}, {}, {}

    is_rets   = all_rets.iloc[:-OOS_DAYS]
    oos_rets  = all_rets.iloc[-OOS_DAYS:]
    is_price  = price_sel.iloc[:-OOS_DAYS]
    oos_price = price_sel.iloc[-OOS_DAYS:]

    print(f"  IS 期间：{is_rets.index[0].date()} → {is_rets.index[-1].date()}"
          f"（{len(is_rets)}天）")
    print(f"  OOS期间：{oos_rets.index[0].date()} → {oos_rets.index[-1].date()}"
          f"（{len(oos_rets)}天）\n")

    # IS：走前向回测，得到全程夏普
    is_res, *_ = _run_freq_v2(is_rets, is_price, rf_daily, REBAL_DAYS)

    # OOS：用 IS 末尾 LOOKBACK_DAYS 训练权重，整段 OOS 持有（hold-out）
    # OOS 窗口通常 < LOOKBACK_DAYS，不适合走前向，直接 hold-and-evaluate
    train_window = is_rets.iloc[-LOOKBACK_DAYS:]
    train_price  = is_price.iloc[-LOOKBACK_DAYS:]
    tickers_list = list(train_window.columns)
    n            = len(tickers_list)

    cost_vec = np.array([
        COST_OTC_BPS / 10000 if col in OTC_TICKERS else COST_LISTED_BPS / 10000
        for col in tickers_list
    ])

    oos_res = {}
    for name, fn in STRATEGIES_V2.items():
        try:
            w = fn(returns=train_window, rf_daily=rf_daily,
                   price_df=train_price, tickers=tickers_list)
            w = trim_weights(w, MAX_HOLDINGS)
        except Exception:
            w = np.ones(n) / n
        w = apply_cluster_caps(w, tickers_list)
        # 单次调仓成本分摊到 OOS 全程
        turnover   = np.abs(w - np.zeros(n))   # 首次建仓
        daily_cost = (turnover * cost_vec).sum() / max(len(oos_rets), 1)
        oos_daily  = pd.Series(oos_rets.values @ w - daily_cost,
                               index=oos_rets.index)
        m = calc_metrics(oos_daily, rf_daily)
        oos_res[name] = m

    decay = {}
    for s in STRATEGIES_V2:
        is_sh  = is_res.get(s,  {}).get("夏普比率", float("nan"))
        oos_sh = oos_res.get(s, {}).get("夏普比率", float("nan"))
        if not np.isnan(is_sh) and is_sh > 0 and not np.isnan(oos_sh):
            decay[s] = oos_sh / is_sh
        else:
            decay[s] = float("nan")

    medals   = ["★★★", "★★☆", "★☆☆"] + ["☆☆☆"] * 20
    sorted_s = sorted(STRATEGIES_V2,
                      key=lambda x: decay.get(x, float('-inf')), reverse=True)

    print(f"  {'策略':<12} {'IS夏普':>8}  {'OOS夏普':>9}  {'衰减比':>8}  {'评级'}")
    print("  " + "─" * 56)
    for i, s in enumerate(sorted_s):
        is_sh  = is_res.get(s,  {}).get("夏普比率", float("nan"))
        oos_sh = oos_res.get(s, {}).get("夏普比率", float("nan"))
        d      = decay.get(s, float("nan"))
        rating = ("合格 ✓" if not np.isnan(d) and d > 0.5 else
                  "偏低 !" if not np.isnan(d) else "N/A")
        is_s   = f"{is_sh:>8.2f}"  if not np.isnan(is_sh)  else f"{'N/A':>8}"
        oos_s  = f"{oos_sh:>9.2f}" if not np.isnan(oos_sh) else f"{'N/A':>9}"
        d_s    = f"{d:>8.2f}"      if not np.isnan(d)      else f"{'N/A':>8}"
        print(f"  {medals[i]} {s:<12} {is_s}  {oos_s}  {d_s}  {rating}")

    n_ok = sum(1 for v in decay.values() if not np.isnan(v) and v > 0.5)
    print(f"\n  合格策略（衰减比>0.5）：{n_ok}/{len(STRATEGIES_V2)} 个")
    print(f"  说明：OOS 采用「IS末期权重 hold-out」方式，"
          f"OOS={len(oos_rets)}天（{oos_rets.index[0].date()}→{oos_rets.index[-1].date()}）")
    print(f"{'═' * W}")
    return is_res, oos_res, decay


# ═══════════════════════════════════════════════════════════════════
#  固定股票池多窗口回测（V2 新增）
# ═══════════════════════════════════════════════════════════════════

def run_fixed_pool_backtest(all_rets: pd.DataFrame, price_sel: pd.DataFrame,
                            volume_df: pd.DataFrame, rf_daily: float) -> dict:
    """
    3/5/10年窗口共用同一股票池（以全量数据起点为 anchor）。
    比 V1 的每窗口独立筛选更公平，避免前视偏差。
    返回 {wname: results_dict}
    """
    W = 84
    print(f"\n{'═' * W}")
    print("  固定股票池多窗口回测（3/5/10年，共用同一股票池）")
    print("═" * W)

    anchor = all_rets.index[0]
    # 从 price_sel 中取出原始价格列（排除 CASH）
    non_cash = [c for c in price_sel.columns if c != CASH_COL]
    price_non_cash  = price_sel[non_cash]
    volume_non_cash = volume_df.reindex(columns=non_cash)
    pool = get_fixed_pool(price_non_cash, volume_non_cash, anchor)

    # 确保 CASH 列存在
    pool_with_cash = pool + [CASH_COL] if CASH_COL in all_rets.columns else pool
    all_pool = [c for c in pool_with_cash if c in all_rets.columns]

    print(f"  固定股票池（anchor={anchor.date()}）: {len(all_pool)} 个标的"
          f"（含CASH）")
    print(f"  股票: {', '.join(c for c in all_pool[:8] if c != CASH_COL)}...")

    win_results = {}
    medals = ["★★★", "★★☆", "★☆☆"] + ["☆☆☆"] * 20

    for wname, years in WINDOWS.items():
        needed = int(years * 252) + LOOKBACK_DAYS + 10
        if len(all_rets) < needed:
            print(f"  ⚠ 数据不足（{len(all_rets)}天 < {needed}天），跳过{wname}")
            continue

        rets_w  = all_rets[all_pool].iloc[-needed:]
        price_w = price_sel.reindex(columns=all_pool).iloc[-needed:]

        results, t_start, t_end, n_rebal, _ = _run_freq_v2(
            rets_w, price_w, rf_daily, REBAL_DAYS)
        if not results:
            continue

        win_results[wname] = results
        back_yrs = (t_end - t_start).days / 365.25

        comp = _comp_scores(results)
        ranked = sorted(
            [(k, v) for k, v in results.items() if k != "SPY基准"],
            key=lambda x: comp.get(x[0], 0), reverse=True,
        )
        spy_ann = results.get("SPY基准", {}).get("年化收益", float("nan"))

        print(f"\n  ── {wname}（{t_start.date()} → {t_end.date()}"
              f"  有效{back_yrs:.1f}年，{n_rebal}期）")
        print(f"  {'排名':<4} {'策略':<12} {'综合':>6}  {'年化(含成本)':>12}  "
              f"{'最大回撤':>8}  {'夏普':>6}")
        print("  " + "─" * 58)

        for i, (name, m) in enumerate(ranked):
            exc = (m["年化收益"] - spy_ann if not np.isnan(spy_ann)
                   else float("nan"))
            print(f"  {medals[min(i, len(medals)-1)]} {name:<12} "
                  f"{comp.get(name, 0):>6.3f}  {m['年化收益']:>+12.1%}  "
                  f"{m['最大回撤']:>8.1%}  {m['夏普比率']:>6.2f}")

    print(f"\n{'═' * W}")
    return win_results


# ═══════════════════════════════════════════════════════════════════
#  综合得分辅助（复用 backtest_multi 逻辑）
# ═══════════════════════════════════════════════════════════════════

def _comp_scores(results: dict) -> dict:
    """百分位加权综合得分（夏普40%+年化40%+回撤控制20%）"""
    ns  = list(results.keys())
    sh  = pd.Series([results[n]["夏普比率"] for n in ns]).rank(pct=True).values
    an  = pd.Series([results[n]["年化收益"]  for n in ns]).rank(pct=True).values
    dd  = pd.Series([-results[n]["最大回撤"] for n in ns]).rank(pct=True).values
    return {n: RANK_W_SHARPE*sh[i] + RANK_W_ANNUAL*an[i] + RANK_W_DRAWDOWN*dd[i]
            for i, n in enumerate(ns)}


def _pct_rank(d: dict, higher: bool = True) -> dict:
    names = list(d.keys())
    s     = pd.Series([d[n] for n in names])
    ranks = s.rank(pct=True) if higher else (-s).rank(pct=True)
    return {n: float(ranks.iloc[i]) for i, n in enumerate(names)}


# ═══════════════════════════════════════════════════════════════════
#  压力测试（复用 V1 逻辑，在此重写以避免跨包循环导入）
# ═══════════════════════════════════════════════════════════════════

def run_stress_test(all_rets: pd.DataFrame, price_sel: pd.DataFrame,
                    rf_daily: float, rebal_days: int = 21) -> dict:
    """压力测试：采集月度调仓下各策略每日收益，评估尾部、回撤、压力场景。"""
    T, n    = all_rets.shape
    n_rebal = (T - LOOKBACK_DAYS) // rebal_days
    if n_rebal < 4:
        return {}

    W       = 90
    spy_idx = (list(all_rets.columns).index("SPY")
               if "SPY" in all_rets.columns else None)
    columns = list(all_rets.columns)

    strat_daily: dict = {nm: [] for nm in STRATEGIES_V2}
    spy_daily:   list = []
    date_list:   list = []

    cost_vec = np.array([
        COST_OTC_BPS / 10000 if col in OTC_TICKERS else COST_LISTED_BPS / 10000
        for col in columns
    ])

    print(f"\n\n{'═' * W}")
    print("  压力测试 — 采集每日收益（含成本，月度调仓）...")
    w_prev: dict = {nm: np.zeros(n) for nm in STRATEGIES_V2}

    for i in range(n_rebal):
        t0    = LOOKBACK_DAYS + i * rebal_days
        t1    = min(t0 + rebal_days, T)
        train = all_rets.iloc[t0 - LOOKBACK_DAYS: t0]
        p_tr  = price_sel.iloc[t0 - LOOKBACK_DAYS: t0]
        hold  = all_rets.iloc[t0: t1]
        period_len = t1 - t0
        print(f"    期 {i+1:>3}/{n_rebal}", end="\r")

        for name, fn in STRATEGIES_V2.items():
            tickers_list = list(train.columns)
            try:
                w = fn(returns=train, rf_daily=rf_daily,
                       price_df=p_tr, tickers=tickers_list)
                w = trim_weights(w, MAX_HOLDINGS)
            except Exception:
                w = np.ones(n) / n
            w = apply_cluster_caps(w, tickers_list)
            turnover   = np.abs(w - w_prev[name])
            daily_cost = (turnover * cost_vec).sum() / max(period_len, 1)
            strat_daily[name].extend((hold.values @ w - daily_cost).tolist())
            w_prev[name] = w.copy()

        if spy_idx is not None:
            spy_daily.extend(hold.iloc[:, spy_idx].tolist())
        date_list.extend(all_rets.index[t0:t1].tolist())

    date_idx = pd.DatetimeIndex(date_list)
    ser: dict = {nm: pd.Series(strat_daily[nm], index=date_idx)
                 for nm in STRATEGIES_V2}
    SPY_KEY = "SPY基准"
    if spy_daily:
        ser[SPY_KEY] = pd.Series(spy_daily, index=date_idx)

    all_names = list(STRATEGIES_V2.keys()) + ([SPY_KEY] if SPY_KEY in ser else [])
    years     = {d.year for d in date_idx}

    stress_data: dict = {}
    for name in all_names:
        s = ser[name]
        vol  = float(s.std() * np.sqrt(252))
        wday = float(s.min())
        cvar = float(s[s <= s.quantile(0.05)].mean())
        skew = float(s.skew())
        kurt = float(s.kurtosis())

        cum   = (1 + s).cumprod()
        pk    = cum.cummax()
        dd    = (cum - pk) / (pk + 1e-10)
        maxdd = float(dd.min())

        max_dur = cur_dur = 0
        for v in (dd < -0.001):
            cur_dur = cur_dur + 1 if v else 0
            max_dur = max(max_dur, cur_dur)

        avg_dd = float(dd[dd < -0.001].mean()) if (dd < -0.001).any() else 0.0

        episodes = in_ep = 0
        for v in dd:
            if v < -0.05 and not in_ep:
                episodes += 1; in_ep = 1
            elif v >= -0.001:
                in_ep = 0

        ann22_val = float("nan")
        dd22_val  = float("nan")
        if 2022 in years:
            s22 = s.loc["2022-01-01":"2022-12-31"]
            if len(s22) >= 20:
                ann22_val = float((1 + s22).prod() ** (252 / len(s22)) - 1)
                cum22 = (1 + s22).cumprod()
                dd22_val = float(((cum22 - cum22.cummax()) / cum22.cummax()).min())

        rq = (1 + s).rolling(63).apply(lambda x: x.prod() - 1, raw=True).dropna()
        worst_q = w2_val = float("nan")
        d1_s = d2_s = "N/A"
        if len(rq) >= 2:
            sorted_q = rq.nsmallest(2)
            worst_q = float(sorted_q.iloc[0])
            w2_val  = float(sorted_q.iloc[1])
            d1_s = sorted_q.index[0].strftime("%Y-%m")
            d2_s = sorted_q.index[1].strftime("%Y-%m")

        stress_data[name] = {
            "年化波动": vol, "最大单日跌": wday, "CVaR5": cvar,
            "偏度": skew, "峰度": kurt,
            "最大回撤_压力": maxdd, "最长回撤期": max_dur,
            "平均回撤深度": avg_dd, "回撤次数>5%": episodes,
            "2022年化": ann22_val, "2022最大回撤": dd22_val,
            "最差季度": worst_q, "次差季度": w2_val,
            "最差季度时间": d1_s, "次差季度时间": d2_s,
        }

    # ── 打印压力测试报告 ──────────────────────────────────────────
    print(f"\n{'═' * W}")
    print("  压力测试报告（含交易成本）")
    print(f"{'═' * W}")

    print(f"\n  【A】尾部风险")
    print(f"  {'策略':<12} {'年化波动':>8}  {'最大单日跌':>10}  "
          f"{'CVaR-5%':>8}  {'偏度':>6}  {'峰度':>6}")
    print("  " + "─" * 62)
    for name in all_names:
        d   = stress_data[name]
        tag = "  ← 基准" if name == SPY_KEY else ""
        print(f"  {name:<12} {d['年化波动']:>8.1%}  {d['最大单日跌']:>10.2%}  "
              f"{d['CVaR5']:>8.2%}  {d['偏度']:>6.2f}  {d['峰度']:>6.2f}{tag}")

    print(f"\n  【B】回撤特征")
    print(f"  {'策略':<12} {'最大回撤':>8}  {'最长回撤期(天)':>13}  "
          f"{'平均回撤深度':>12}  {'回撤次数>5%':>11}")
    print("  " + "─" * 62)
    for name in all_names:
        d   = stress_data[name]
        tag = "  ← 基准" if name == SPY_KEY else ""
        print(f"  {name:<12} {d['最大回撤_压力']:>8.1%}  {d['最长回撤期']:>13d}  "
              f"{d['平均回撤深度']:>12.2%}  {d['回撤次数>5%']:>11d}{tag}")

    if 2022 in years:
        print(f"\n  【C】2022年加息熊市")
        print(f"  {'策略':<12} {'2022年化':>9}  {'2022最大回撤':>12}")
        print("  " + "─" * 38)
        spy_ann22 = stress_data.get(SPY_KEY, {}).get("2022年化", float("nan"))
        for name in all_names:
            d = stress_data[name]
            if np.isnan(d["2022年化"]):
                continue
            exc_s = (f"  超额={d['2022年化'] - spy_ann22:+.1%}"
                     if not np.isnan(spy_ann22) else "")
            tag = "  ← 基准" if name == SPY_KEY else ""
            print(f"  {name:<12} {d['2022年化']:>9.1%}  "
                  f"{d['2022最大回撤']:>12.1%}{exc_s}{tag}")

    print(f"\n  【D】最差季度")
    print(f"  {'策略':<12} {'最差季度':>9}  {'出现时间':>10}  "
          f"{'次差季度':>9}  {'次差时间':>10}")
    print("  " + "─" * 58)
    for name in all_names:
        d = stress_data[name]
        if np.isnan(d["最差季度"]):
            continue
        tag = "  ← 基准" if name == SPY_KEY else ""
        print(f"  {name:<12} {d['最差季度']:>9.1%}  {d['最差季度时间']:>10}  "
              f"{d['次差季度']:>9.1%}  {d['次差季度时间']:>10}{tag}")

    print(f"\n{'═' * W}")
    return stress_data


# ═══════════════════════════════════════════════════════════════════
#  综合评级（V2：新增成本后年化/IS-OOS衰减比/参数稳定性列）
# ═══════════════════════════════════════════════════════════════════

def run_combined_scorecard_v2(
        period_comp:  dict,
        avail_wins:   list,
        consistency:  dict,
        cons_pct:     dict,
        stress_data:  dict,
        decay_ratio:  dict,
        stability:    dict,
        W:            int = 92,
) -> None:
    """整合3/5/10年 + OOS衰减比 + 参数稳定性 + 压力测试，输出 V2 最终评级。"""
    strategies = list(STRATEGIES_V2.keys())

    period_pct = {w: _pct_rank(period_comp[w]) for w in avail_wins}

    total_hist_w = sum(PERIOD_W.get(w, 0.0) for w in avail_wins)
    hist_sum     = W_3Y + W_5Y + W_10Y

    valid_s  = [s for s in strategies if s in stress_data]
    cvar5    = {n: stress_data[n]["CVaR5"]          for n in valid_s}
    maxdd_st = {n: stress_data[n]["最大回撤_压力"]    for n in valid_s}
    ann22    = {n: stress_data[n]["2022年化"]         for n in valid_s}

    r_cvar  = _pct_rank(cvar5,    higher=True)
    r_maxdd = _pct_rank(maxdd_st, higher=True)
    valid22 = {n: v for n, v in ann22.items() if not np.isnan(v)}
    r_ann22 = _pct_rank(valid22) if valid22 else {}

    # OOS 衰减比百分位（衰减比越高越好）
    valid_d = {n: v for n, v in decay_ratio.items()
               if not np.isnan(v) and n in strategies}
    r_decay = _pct_rank(valid_d) if valid_d else {}

    # 参数稳定性百分位（过滤 NaN，无--sensitivity时 valid_st 为空，r_stab 为空字典）
    valid_st = {n: v for n, v in stability.items()
                if n in strategies and not np.isnan(v)}
    r_stab  = _pct_rank(valid_st) if valid_st else {}

    final_score: dict = {}
    for sname in strategies:
        sc = 0.0
        for w in avail_wins:
            pw = PERIOD_W.get(w, 0.0) / total_hist_w * hist_sum
            sc += pw * period_pct[w].get(sname, 0.5)
        sc += W_CONS  * cons_pct.get(sname, 0.5)
        sc += W_CVAR  * r_cvar.get(sname, 0.5)
        sc += W_MAXDD * r_maxdd.get(sname, 0.5)
        sc += W_2022  * r_ann22.get(sname, 0.5)
        # V2 新增：OOS衰减比 + 参数稳定性（无数据时取中间值0.5）
        sc += W_OOS   * r_decay.get(sname, 0.5)
        sc += W_STAB  * r_stab.get(sname, 0.5)
        final_score[sname] = sc

    def _stars(sc: float) -> str:
        if sc >= 0.80: return "★★★★★"
        if sc >= 0.65: return "★★★★☆"
        if sc >= 0.50: return "★★★☆☆"
        if sc >= 0.35: return "★★☆☆☆"
        return                "★☆☆☆☆"

    ranked = sorted(final_score.items(),
                    key=lambda x: x[1] if not np.isnan(x[1]) else float("-inf"),
                    reverse=True)
    medals = ["①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩", "⑪", "⑫"]

    print("\n\n" + "═" * W)
    print("  V2 最终综合评级（含成本/OOS衰减比/参数稳定性）")
    pw_str = "  ".join(f"{w}×{PERIOD_W.get(w,0):.0%}" for w in avail_wins)
    print(f"  历史表现：{pw_str}  稳定性×{W_CONS:.0%}  "
          f"CVaR×{W_CVAR:.0%}  回撤×{W_MAXDD:.0%}  2022×{W_2022:.0%}"
          f"  OOS衰减×{W_OOS:.0%}  参数稳定×{W_STAB:.0%}")
    print("═" * W)

    win_hdr = "".join(f"  {w+'综合':>8}" for w in avail_wins)
    print(f"\n  {'排名':<4} {'策略':<12} {'最终':>6}  {'评级':>7}"
          f"{win_hdr}  {'稳定性':>6}  {'OOS衰减':>8}  "
          f"{'参数稳定':>8}  {'CVaR':>7}  {'2022':>8}")
    print("  " + "─" * (W - 2))

    for idx, (sname, sc) in enumerate(ranked):
        win_sc = "".join(
            f"  {period_comp[w].get(sname, float('nan')):>8.3f}"
            if not np.isnan(period_comp[w].get(sname, float("nan")))
            else f"  {'N/A':>8}" for w in avail_wins)
        a22_s  = (f"{ann22.get(sname, float('nan')):>+8.1%}"
                  if sname in ann22 and not np.isnan(ann22.get(sname, float("nan")))
                  else "     N/A")
        cv_s   = f"{cvar5.get(sname, 0):>7.2%}" if sname in cvar5 else "    N/A"
        dec_s  = (f"{decay_ratio.get(sname, float('nan')):>8.2f}"
                  if sname in decay_ratio and not np.isnan(decay_ratio.get(sname, float("nan")))
                  else "     N/A")
        stb_s  = (f"{stability.get(sname, float('nan')):>8.3f}"
                  if sname in stability and not np.isnan(stability.get(sname, float("nan")))
                  else "     N/A")
        print(f"  {medals[idx]} {sname:<12} {sc:>6.3f}  {_stars(sc):>7}"
              f"{win_sc}  {consistency.get(sname, 0):>6.3f}  {dec_s}  "
              f"{stb_s}  {cv_s}  {a22_s}")

    # ── 综合总结 ──────────────────────────────────────────────────
    top1, top1_sc = ranked[0]
    most_cons     = max(consistency, key=lambda x: consistency.get(x, 0))
    best_cvar_s   = max(cvar5, key=cvar5.get) if cvar5 else "N/A"
    best_dd_s     = max(maxdd_st, key=maxdd_st.get) if maxdd_st else "N/A"
    best22        = max(valid22, key=valid22.get) if valid22 else "N/A"
    best_decay    = max(valid_d, key=valid_d.get) if valid_d else "N/A"
    best_stab     = max(valid_st, key=valid_st.get) if valid_st else "N/A"

    print(f"\n  {'═' * (W - 2)}")
    print("  V2 综合结论")
    print(f"  {'─' * (W - 2)}")
    print(f"  ▸ 综合首选：「{top1}」（{_stars(top1_sc)} 最终={top1_sc:.3f}）")
    print(f"  ▸ 最稳定策略：「{most_cons}」（跨期稳定性={consistency.get(most_cons, 0):.3f}）")
    print(f"  ▸ OOS 衰减比最好：「{best_decay}」（衰减比={valid_d.get(best_decay, float('nan')):.2f}）")
    print(f"  ▸ 参数稳定性最好：「{best_stab}」（稳定分={valid_st.get(best_stab, 0):.3f}）")
    if valid22:
        print(f"  ▸ 熊市抗跌：「{best22}」（2022年化={valid22[best22]:+.1%}）")
    print(f"\n  ▸ V2 改进说明：")
    print(f"    · 交易成本：主板0.10% / OTC 1.50%（双边），年化收益已扣除")
    print(f"    · OTC 单票上限5%，主板10%，避免流动性风险集中")
    print(f"    · 流动性过滤：日均成交额 > $100万（OTC豁免）")
    print(f"    · OOS衰减比 > 0.5 视为合格，说明策略不依赖样本内数据过拟合")
    print(f"    · 参数稳定性分 = 1 - 27次扰动排名变异系数，越高越稳健")
    print(f"    · OOS衰减比×{W_OOS:.0%} + 参数稳定性×{W_STAB:.0%} 已纳入最终评分"
          f"（无--sensitivity时稳定性取中间值0.5）")
    print(f"\n{'═' * W}")


# ═══════════════════════════════════════════════════════════════════
#  主入口
# ═══════════════════════════════════════════════════════════════════

def run_backtest_v2(run_sensitivity: bool = False):
    rf_daily = RISK_FREE_RATE / 252
    W        = 88

    print("═" * W)
    print("  Futu Portfolio Optimizer V2 — 鲁棒回测")
    print(f"  改进：交易成本 / OOS验证 / 固定股票池 / 制度判断 / 参数敏感性")
    print("═" * W)

    # ── 1. 下载数据 ───────────────────────────────────────────────
    print("\n[1/5] 获取股票列表...")
    tickers = get_universe()
    if UNIVERSE_SIZE > 0 and len(tickers) > UNIVERSE_SIZE:
        tickers = tickers[:UNIVERSE_SIZE]
    for t in FORCE_INCLUDE:
        if t not in tickers:
            tickers.append(t)

    print(f"\n[2/5] 下载价格+成交量数据（{DATA_YEARS}年）...")
    price_df, volume_df = download_universe_prices(tickers)
    if price_df.empty:
        print("价格数据为空，请检查网络。")
        return

    # 补全 FORCE_INCLUDE
    missing = [t for t in FORCE_INCLUDE if t not in price_df.columns]
    if missing:
        end_   = pd.Timestamp.today()
        start_ = end_ - pd.Timedelta(days=int(DATA_YEARS * 365 * 1.1))
        try:
            raw = yf.download(missing, start=start_, end=end_,
                              auto_adjust=True, progress=False, threads=True)
            cl = (raw['Close'] if isinstance(raw.columns, pd.MultiIndex)
                  else raw[['Close']].rename(columns={'Close': missing[0]}))
            vo = (raw['Volume'] if isinstance(raw.columns, pd.MultiIndex)
                  else raw[['Volume']].rename(columns={'Volume': missing[0]}))
            cl.index = pd.to_datetime(cl.index).tz_localize(None)
            vo.index = pd.to_datetime(vo.index).tz_localize(None)
            price_df  = pd.concat([price_df, cl], axis=1)
            volume_df = pd.concat([volume_df, vo], axis=1)
            print(f"  已补全: {', '.join(cl.columns.tolist())}")
        except Exception as e:
            print(f"  ⚠ 强制标的下载失败: {e}")

    print(f"  共 {price_df.shape[1]} 只股票 × {price_df.shape[0]} 天")
    validate_data_integrity(price_df, volume_df, "回测数据")

    # ── 2b. 扩展数据：为支持5/10年回测窗口，补充下载10年历史 ─────
    # 5年窗口需要 ~1522 交易日，10年窗口需要 ~2782 交易日
    # 先用5年缓存筛选股票池，再对入选股票单独下载10年数据
    _EXT_YEARS   = 11
    _EXT_CACHE   = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    _ext_start   = pd.Timestamp.today() - pd.Timedelta(days=int(_EXT_YEARS * 365 * 1.05))
    _ext_end     = pd.Timestamp.today()

    if os.path.exists(_EXT_CACHE):
        _age = (pd.Timestamp.today()
                - pd.Timestamp(os.path.getmtime(_EXT_CACHE), unit="s"))
        if _age.days < 30:
            print(f"\n  读取10年扩展缓存: {os.path.basename(_EXT_CACHE)}"
                  f"（{_age.days}天前更新）")
            _ext_df = pd.read_csv(_EXT_CACHE, index_col=0, parse_dates=True)
            _ext_df.index = pd.to_datetime(_ext_df.index).tz_localize(None)
            price_df = _ext_df
        else:
            os.remove(_EXT_CACHE)
            print(f"\n  10年缓存过期，将在筛选后重新下载...")

    # ── 3. V2 三因子筛选（含流动性过滤）────────────────────────
    print(f"\n[3/5] V2 三因子筛选（含流动性过滤）TOP {TOP_N}...")
    top_codes, scores_df = screen_stocks_v2(price_df, volume_df, TOP_N, rf_daily)
    for t in FORCE_INCLUDE:
        if t in price_df.columns and t not in top_codes:
            top_codes.append(t)

    price_sel = price_df[top_codes].ffill().dropna(axis=1, thresh=MIN_HIST_DAYS)
    top_codes = price_sel.columns.tolist()

    # ── 3b. 若还没有10年数据，对入选股票单独下载10年历史 ───────────
    need_10y = int(10 * 252) + LOOKBACK_DAYS + 10   # ~2782 天

    # ── 3b-pre. 过滤起始日期过晚的股票（防止近期上市/重新上市的股票
    #            截短 pct_change().dropna() 时间轴）
    # 仅在 price_sel 行数超过5年（1260天）时启用，避免误裁短期数据集
    if len(price_sel) > int(5 * 252):
        _cutoff = price_sel.index[0] + pd.Timedelta(days=90)
        _early = [c for c in price_sel.columns
                  if price_sel[c].first_valid_index() is not None
                  and price_sel[c].first_valid_index() <= _cutoff]
        if len(_early) >= 5:
            dropped = set(price_sel.columns) - set(_early)
            if dropped:
                print(f"  过滤起始日期过晚的股票（>{_cutoff.date()}）: "
                      f"{', '.join(sorted(dropped))}")
            price_sel = price_sel[_early].dropna()
            top_codes = price_sel.columns.tolist()
    if len(price_sel) < need_10y and not os.path.exists(_EXT_CACHE):
        non_cash_codes = [c for c in top_codes if c != CASH_COL]
        print(f"\n  当前数据 {len(price_sel)} 天 < {need_10y} 天（10年窗口所需）")
        print(f"  下载 {len(non_cash_codes)} 只入选股票的10年历史数据...")
        try:
            _raw10 = yf.download(non_cash_codes, start=_ext_start, end=_ext_end,
                                 auto_adjust=True, progress=False, threads=True)
            _cl10  = (_raw10["Close"] if isinstance(_raw10.columns, pd.MultiIndex)
                      else _raw10[["Close"]].rename(
                          columns={"Close": non_cash_codes[0]}))
            _cl10.index = pd.to_datetime(_cl10.index).tz_localize(None)
            _cl10 = _cl10.loc[~_cl10.index.duplicated()].sort_index()
            _cl10.to_csv(_EXT_CACHE)
            print(f"  10年数据：{_cl10.shape[1]} 只 × {_cl10.shape[0]} 天"
                  f"  已缓存 → {os.path.basename(_EXT_CACHE)}")
            # 只保留数据量 ≥ 5年（~1260天）的股票，避免IPO股截断整段时间轴
            _min_days = int(5.5 * 252)
            _valid    = _cl10.columns[_cl10.notna().sum() >= _min_days].tolist()
            price_sel = _cl10[
                [c for c in top_codes if c in _valid]
            ].ffill().dropna()
            top_codes = price_sel.columns.tolist()
            print(f"  10年数据过滤后：{len(top_codes)} 只 × {len(price_sel)} 天")
        except Exception as e:
            print(f"  ⚠ 10年数据下载失败（{e}），仅使用现有数据")
    elif os.path.exists(_EXT_CACHE) and len(price_sel) < need_10y:
        # 用已有的10年缓存替换 price_sel
        try:
            _ext_df2 = pd.read_csv(_EXT_CACHE, index_col=0, parse_dates=True)
            _ext_df2.index = pd.to_datetime(_ext_df2.index).tz_localize(None)
            _min_days = int(5.5 * 252)
            _valid    = _ext_df2.columns[_ext_df2.notna().sum() >= _min_days].tolist()
            price_sel = _ext_df2[
                [c for c in top_codes if c in _valid]
            ].ffill().dropna()
            top_codes = price_sel.columns.tolist()
            print(f"  使用10年缓存：{len(top_codes)} 只 × {len(price_sel)} 天")
        except Exception as e:
            print(f"  ⚠ 读取10年缓存失败: {e}")

    # 注入现金
    rng = np.random.default_rng(42)
    cash_rets  = rf_daily + rng.normal(0, CASH_VOL, len(price_sel))
    price_sel  = price_sel.copy()
    price_sel[CASH_COL] = 100.0 * np.cumprod(1.0 + cash_rets)
    top_codes  = top_codes + [CASH_COL]

    all_rets = price_sel.pct_change().dropna()
    print(f"  入选 {len(top_codes)} 个标的（含CASH）: "
          f"{', '.join(top_codes[:10])}...")

    # ── 4. OOS 验证 ───────────────────────────────────────────────
    print(f"\n[4/5] OOS 验证 + 固定股票池多窗口回测...")
    _, _, decay_ratio = run_oos_validation(all_rets, price_sel, rf_daily)

    # 固定股票池回测
    non_cash_price  = price_sel[[c for c in top_codes if c != CASH_COL]]
    non_cash_volume = volume_df.reindex(columns=[c for c in top_codes if c != CASH_COL])
    win_results = run_fixed_pool_backtest(all_rets, price_sel,
                                          non_cash_volume, rf_daily)
    avail_wins  = [w for w in WINDOWS if w in win_results]

    # ── 5. 参数敏感性（可选）─────────────────────────────────────
    stability: dict = {}
    if run_sensitivity:
        print(f"\n[5/5] 参数敏感性测试（27次扰动）...")
        from sensitivity_v2 import run_sensitivity_test
        stability = run_sensitivity_test(all_rets, price_sel, rf_daily)
    else:
        print(f"\n[5/5] 跳过参数敏感性（传入 --sensitivity 开启）")
        stability = {n: float("nan") for n in STRATEGIES_V2}

    # ── 压力测试 ──────────────────────────────────────────────────
    if len(win_results) < 1:
        print("  可用窗口不足，跳过综合评级")
        return

    needed_all = min(int(10 * 252) + LOOKBACK_DAYS + 10, len(all_rets))
    rets_10y   = all_rets.iloc[-needed_all:]
    price_10y  = price_sel.iloc[-needed_all:]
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
            mn  = np.mean(valid)
            sd  = np.std(valid)
            cv  = sd / mn if mn > 1e-9 else 1.0
            consistency[sname] = max(0.0, 1.0 - cv)
        else:
            consistency[sname] = 0.5
    cons_pct = _pct_rank(consistency)

    # 综合评级
    run_combined_scorecard_v2(
        period_comp  = period_comp,
        avail_wins   = avail_wins,
        consistency  = consistency,
        cons_pct     = cons_pct,
        stress_data  = stress_data,
        decay_ratio  = decay_ratio,
        stability    = stability,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Futu Portfolio Optimizer V2 回测")
    parser.add_argument("--sensitivity", action="store_true",
                        help="同时运行27次参数敏感性测试")
    args = parser.parse_args()
    run_backtest_v2(run_sensitivity=args.sensitivity)
