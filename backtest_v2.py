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
    VIX_THRESH_BULL, VIX_THRESH_BEAR,
    VOL_TARGET, VOL_LOOKBACK, VOL_SCALE_MAX, VOL_SCALE_MIN,
    DD_THRESHOLD, DD_RECOVERY, DD_SCALE,
    WF_TRAIN_YEARS, WF_TEST_YEARS,
    REGIME_BOOST,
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

def get_regime(spy_prices: pd.Series, vix_level: float = None,
               date=None) -> str:
    """
    返回制度字符串。
    无 vix_level → 二制度 'bull' / 'bear'（向后兼容）
    有 vix_level → 四制度 'bull_lv' / 'bull_hv' / 'bear_lv' / 'bear_hv'
    判据：SPY 收盘价 vs SPY 近 200 日均线；VIX 阈值细分高低波。
    """
    if date is None:
        date = spy_prices.index[-1]
    window = spy_prices.loc[:date].tail(REGIME_MA_DAYS)
    if len(window) < REGIME_MA_DAYS // 2:
        return 'bull_lv' if vix_level is not None else 'bull'
    ma200   = window.mean()
    is_bull = float(spy_prices.loc[date]) > float(ma200)

    if vix_level is None or np.isnan(vix_level):
        return 'bull' if is_bull else 'bear'

    if is_bull:
        return 'bull_lv' if vix_level < VIX_THRESH_BULL else 'bull_hv'
    else:
        return 'bear_lv' if vix_level < VIX_THRESH_BEAR else 'bear_hv'


def get_regime_confirmed(spy_prices: pd.Series,
                         confirm_days: int = 3,
                         vix_series: pd.Series = None) -> tuple:
    """
    连续 confirm_days 个交易日均在200MA同侧，才确认制度切换。
    新增 vix_series 参数：有值时返回四制度标签，无值时返回二制度（向后兼容）。
    返回 (regime, spy_latest, ma200_latest, is_confirmed)
    """
    vix_latest = float('nan')
    if vix_series is not None and len(vix_series):
        try:
            vix_latest = float(vix_series.iloc[-1])
        except Exception:
            vix_latest = float('nan')

    if len(spy_prices) < REGIME_MA_DAYS + confirm_days:
        latest = float(spy_prices.iloc[-1]) if len(spy_prices) else float('nan')
        base   = 'bull_lv' if (vix_series is not None) else 'bull'
        return base, latest, float('nan'), False

    signals = []
    n = len(spy_prices)
    for i in range(confirm_days):
        idx   = n - confirm_days + i
        price = float(spy_prices.iloc[idx])
        ma200 = float(spy_prices.iloc[max(0, idx - REGIME_MA_DAYS): idx].mean())
        # 仅用 bull/bear 二分来判断信号一致性，避免 VIX 波动导致误判切换
        signals.append('bull' if price > ma200 else 'bear')

    spy_latest   = float(spy_prices.iloc[-1])
    ma200_latest = float(spy_prices.iloc[-REGIME_MA_DAYS:].mean())
    is_confirmed = len(set(signals)) == 1
    base_regime  = signals[-1]   # 'bull' 或 'bear'

    # 细分四制度
    if vix_series is not None and not np.isnan(vix_latest):
        if base_regime == 'bull':
            regime = 'bull_lv' if vix_latest < VIX_THRESH_BULL else 'bull_hv'
        else:
            regime = 'bear_lv' if vix_latest < VIX_THRESH_BEAR else 'bear_hv'
    else:
        regime = base_regime

    return regime, spy_latest, ma200_latest, is_confirmed


# ═══════════════════════════════════════════════════════════════════
#  制度自适应集成辅助函数（回测版）
# ═══════════════════════════════════════════════════════════════════

_ENS_KEY    = "制度集成"
_ENS_EVAL_W = [63, 126, 252]   # 评估窗口（季/半年/年）


def _bt_composite(weights_dict: dict, train_rets: pd.DataFrame,
                  rf_daily: float) -> dict:
    """
    在训练窗口内评估各策略历史表现，返回综合评分（夏普40%+年化40%+回撤20%）。
    用于驱动每期的制度集成权重。
    """
    T     = len(train_rets)
    names = list(weights_dict.keys())
    sharpes, annuals, draws = [], [], []
    for name in names:
        w = weights_dict[name]
        sh_list, an_list, dd_list = [], [], []
        for win in _ENS_EVAL_W:
            if T < win:
                continue
            pr = pd.Series(train_rets.iloc[-win:].values @ w)
            m  = calc_metrics(pr, rf_daily)
            if not np.isnan(m["夏普比率"]): sh_list.append(m["夏普比率"])
            if not np.isnan(m["年化收益"]):  an_list.append(m["年化收益"])
            if not np.isnan(m["最大回撤"]):  dd_list.append(m["最大回撤"])
        sharpes.append(np.mean(sh_list) if sh_list else 0.0)
        annuals.append(np.mean(an_list) if an_list else 0.0)
        draws.append(np.mean(dd_list)   if dd_list else -0.5)

    sp = pd.Series(sharpes).rank(pct=True).values
    ap = pd.Series(annuals).rank(pct=True).values
    dp = pd.Series([-d for d in draws]).rank(pct=True).values
    return {n: (RANK_W_SHARPE * sp[i]
                + RANK_W_ANNUAL * ap[i]
                + RANK_W_DRAWDOWN * dp[i])
            for i, n in enumerate(names)}


def _bt_ensemble_w(weights_dict: dict, composite: dict,
                   regime: str, n_assets: int) -> np.ndarray:
    """
    制度自适应集成：composite × REGIME_BOOST → softmax → 加权混合仓位。
    与 optimizer_v2.apply_regime_boost 逻辑相同，用于回测中每期计算。
    """
    boost = REGIME_BOOST.get(regime, {nm: 1.0 for nm in composite})
    names = list(composite.keys())
    adj   = np.array([composite[nm] * boost.get(nm, 1.0) for nm in names],
                     dtype=float)
    adj  -= adj.max()
    bw    = np.exp(adj) / np.exp(adj).sum()
    w = np.zeros(n_assets)
    for i, nm in enumerate(names):
        w += bw[i] * weights_dict[nm]
    total = w.sum()
    return w / total if total > 0 else w


# ═══════════════════════════════════════════════════════════════════
#  动态风险目标（改进2）
# ═══════════════════════════════════════════════════════════════════

def apply_vol_target(w: np.ndarray, all_returns: pd.DataFrame,
                     tickers: list,
                     target: float = VOL_TARGET,
                     lookback: int = VOL_LOOKBACK,
                     scale_max: float = VOL_SCALE_MAX,
                     scale_min: float = VOL_SCALE_MIN) -> tuple:
    """
    计算近 lookback 天组合实现波动率，缩放非现金仓位至目标年化波动率，
    差额由现金吸收。
    返回 (adjusted_w, realized_vol, scale_factor)
    """
    cash_idx     = tickers.index(CASH_COL) if CASH_COL in tickers else -1
    non_cash_idx = [i for i, t in enumerate(tickers) if t != CASH_COL]

    if len(non_cash_idx) == 0 or len(all_returns) < lookback:
        return w, float('nan'), 1.0

    w_nc    = w[non_cash_idx]
    cols_nc = [tickers[i] for i in non_cash_idx]
    # 只保留 all_returns 中存在的列
    cols_nc = [c for c in cols_nc if c in all_returns.columns]
    if not cols_nc:
        return w, float('nan'), 1.0

    nc_idx_valid = [tickers.index(c) for c in cols_nc]
    w_nc_valid   = w[nc_idx_valid]
    recent       = all_returns[cols_nc].iloc[-lookback:].values
    port_rets    = recent @ w_nc_valid
    realized_vol = float(np.std(port_rets) * np.sqrt(252))

    if realized_vol < 1e-6:
        return w, realized_vol, 1.0

    scale = float(np.clip(target / realized_vol, scale_min, scale_max))
    w_new = w.copy().astype(float)
    for i in non_cash_idx:
        w_new[i] *= scale

    if cash_idx >= 0:
        non_cash_sum = sum(w_new[i] for i in non_cash_idx)
        w_new[cash_idx] = max(0.0, 1.0 - non_cash_sum)

    total = w_new.sum()
    return (w_new / total if total > 0 else w_new), realized_vol, scale


# ═══════════════════════════════════════════════════════════════════
#  回撤熔断机制（改进3）
# ═══════════════════════════════════════════════════════════════════

def apply_drawdown_cb(w: np.ndarray, port_rets_recent: pd.Series,
                      tickers: list) -> tuple:
    """
    基于近期组合日收益序列计算当前回撤。
    若 current_dd < DD_THRESHOLD，则将股票仓位缩小至 DD_SCALE，现金补足。
    返回 (adjusted_w, current_dd, triggered)
    """
    if len(port_rets_recent) < 5:
        return w, 0.0, False

    cum      = (1 + port_rets_recent).cumprod()
    peak     = cum.cummax()
    cur_dd   = float((cum.iloc[-1] - peak.iloc[-1]) / (peak.iloc[-1] + 1e-10))

    if cur_dd < DD_THRESHOLD:
        cash_idx  = tickers.index(CASH_COL) if CASH_COL in tickers else -1
        non_cash  = [i for i, t in enumerate(tickers) if t != CASH_COL]
        w_new     = w.copy().astype(float)
        for i in non_cash:
            w_new[i] *= DD_SCALE
        if cash_idx >= 0:
            non_cash_sum = sum(w_new[i] for i in non_cash)
            w_new[cash_idx] = max(0.0, 1.0 - non_cash_sum)
        total = w_new.sum()
        return (w_new / total if total > 0 else w_new), cur_dd, True

    return w, cur_dd, False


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

    _run_names   = list(STRATEGIES_V2.keys()) + [_ENS_KEY]
    strat_rets:   dict = {nm: [] for nm in _run_names}
    strat_cash_w: dict = {nm: [] for nm in _run_names}
    spy_rets_all: list = []

    w_prev: dict = {nm: np.zeros(n) for nm in _run_names}

    for i in range(n_rebal):
        t0    = LOOKBACK_DAYS + i * rebal_days
        t1    = min(t0 + rebal_days, T)
        train = all_rets.iloc[t0 - LOOKBACK_DAYS: t0]
        p_tr  = price_sel.iloc[t0 - LOOKBACK_DAYS: t0]
        hold  = all_rets.iloc[t0: t1]
        period_len = t1 - t0

        print(f"    期 {i+1:>3}/{n_rebal}  {all_rets.index[t0].date()}", end="\r")

        hist_rets    = all_rets.iloc[:t0]   # 优化点前的全部历史（供 vol_target 使用）
        tickers_list = list(train.columns)
        current_w: dict = {}   # 本期各策略最终权重，供制度集成使用

        for name, fn in STRATEGIES_V2.items():
            try:
                w = fn(returns=train, rf_daily=rf_daily,
                       price_df=p_tr, tickers=tickers_list)
                w = trim_weights(w, MAX_HOLDINGS)
            except Exception:
                w = np.ones(n) / n
            w = apply_cluster_caps(w, tickers_list)

            # ── 改进2：动态风险目标 ───────────────────────────────
            w, _, _ = apply_vol_target(w, hist_rets, tickers_list)

            # ── 改进3：回撤熔断 ───────────────────────────────────
            if len(strat_rets[name]) >= 20:
                recent_pr = pd.Series(strat_rets[name][-60:])
                w, _, _   = apply_drawdown_cb(w, recent_pr, tickers_list)

            current_w[name] = w.copy()   # 记录本期最终权重

            # ── 交易成本 ──────────────────────────────────────────
            turnover   = np.abs(w - w_prev[name])
            daily_cost = (turnover * cost_vec).sum() / max(period_len, 1)

            daily_rets = hold.values @ w - daily_cost
            strat_rets[name].extend(daily_rets.tolist())
            strat_cash_w[name].append(float(w[cash_idx]))
            w_prev[name] = w.copy()

            if track_strat and name == track_strat:
                holdings_log.append((all_rets.index[t0], w.copy()))

        # ── 制度自适应集成（元策略）──────────────────────────────
        composite = _bt_composite(current_w, train, rf_daily)
        if "SPY" in price_sel.columns:
            spy_hist = price_sel["SPY"].iloc[:t0]
            regime, _, _, _ = get_regime_confirmed(spy_hist)
        else:
            regime = "bull"
        w_ens = _bt_ensemble_w(current_w, composite, regime, n)
        w_ens = apply_cluster_caps(w_ens, tickers_list)
        w_ens, _, _ = apply_vol_target(w_ens, hist_rets, tickers_list)
        if len(strat_rets[_ENS_KEY]) >= 20:
            recent_pr = pd.Series(strat_rets[_ENS_KEY][-60:])
            w_ens, _, _ = apply_drawdown_cb(w_ens, recent_pr, tickers_list)
        turnover_ens   = np.abs(w_ens - w_prev[_ENS_KEY])
        daily_cost_ens = (turnover_ens * cost_vec).sum() / max(period_len, 1)
        strat_rets[_ENS_KEY].extend((hold.values @ w_ens - daily_cost_ens).tolist())
        strat_cash_w[_ENS_KEY].append(float(w_ens[cash_idx]))
        w_prev[_ENS_KEY] = w_ens.copy()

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

    oos_res  = {}
    all_w_oos: dict = {}   # 收集各策略权重，供集成使用
    for name, fn in STRATEGIES_V2.items():
        try:
            w = fn(returns=train_window, rf_daily=rf_daily,
                   price_df=train_price, tickers=tickers_list)
            w = trim_weights(w, MAX_HOLDINGS)
        except Exception:
            w = np.ones(n) / n
        w = apply_cluster_caps(w, tickers_list)
        all_w_oos[name] = w.copy()
        # 单次调仓成本分摊到 OOS 全程
        turnover   = np.abs(w - np.zeros(n))   # 首次建仓
        daily_cost = (turnover * cost_vec).sum() / max(len(oos_rets), 1)
        oos_daily  = pd.Series(oos_rets.values @ w - daily_cost,
                               index=oos_rets.index)
        oos_res[name] = calc_metrics(oos_daily, rf_daily)

    # 制度集成 OOS hold-out
    composite_oos = _bt_composite(all_w_oos, train_window, rf_daily)
    if "SPY" in price_sel.columns:
        regime_oos, _, _, _ = get_regime_confirmed(is_price["SPY"])
    else:
        regime_oos = "bull"
    w_ens_oos = _bt_ensemble_w(all_w_oos, composite_oos, regime_oos, n)
    w_ens_oos = apply_cluster_caps(w_ens_oos, tickers_list)
    turnover_ens   = np.abs(w_ens_oos - np.zeros(n))
    daily_cost_ens = (turnover_ens * cost_vec).sum() / max(len(oos_rets), 1)
    oos_daily_ens  = pd.Series(oos_rets.values @ w_ens_oos - daily_cost_ens,
                               index=oos_rets.index)
    oos_res[_ENS_KEY] = calc_metrics(oos_daily_ens, rf_daily)

    all_strats_oos = list(STRATEGIES_V2.keys()) + [_ENS_KEY]
    decay = {}
    for s in all_strats_oos:
        is_sh  = is_res.get(s,  {}).get("夏普比率", float("nan"))
        oos_sh = oos_res.get(s, {}).get("夏普比率", float("nan"))
        if not np.isnan(is_sh) and is_sh > 0 and not np.isnan(oos_sh):
            decay[s] = oos_sh / is_sh
        else:
            decay[s] = float("nan")

    medals   = ["★★★", "★★☆", "★☆☆"] + ["☆☆☆"] * 20
    sorted_s = sorted(all_strats_oos,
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
    print(f"\n  合格策略（衰减比>0.5）：{n_ok}/{len(all_strats_oos)} 个")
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

    _st_names    = list(STRATEGIES_V2.keys()) + [_ENS_KEY]
    strat_daily: dict = {nm: [] for nm in _st_names}
    spy_daily:   list = []
    date_list:   list = []

    cost_vec = np.array([
        COST_OTC_BPS / 10000 if col in OTC_TICKERS else COST_LISTED_BPS / 10000
        for col in columns
    ])

    print(f"\n\n{'═' * W}")
    print("  压力测试 — 采集每日收益（含成本，月度调仓）...")
    w_prev: dict = {nm: np.zeros(n) for nm in _st_names}

    for i in range(n_rebal):
        t0    = LOOKBACK_DAYS + i * rebal_days
        t1    = min(t0 + rebal_days, T)
        train = all_rets.iloc[t0 - LOOKBACK_DAYS: t0]
        p_tr  = price_sel.iloc[t0 - LOOKBACK_DAYS: t0]
        hold  = all_rets.iloc[t0: t1]
        period_len  = t1 - t0
        tickers_list = list(train.columns)
        print(f"    期 {i+1:>3}/{n_rebal}", end="\r")

        current_w: dict = {}
        for name, fn in STRATEGIES_V2.items():
            try:
                w = fn(returns=train, rf_daily=rf_daily,
                       price_df=p_tr, tickers=tickers_list)
                w = trim_weights(w, MAX_HOLDINGS)
            except Exception:
                w = np.ones(n) / n
            w = apply_cluster_caps(w, tickers_list)
            current_w[name] = w.copy()
            turnover   = np.abs(w - w_prev[name])
            daily_cost = (turnover * cost_vec).sum() / max(period_len, 1)
            strat_daily[name].extend((hold.values @ w - daily_cost).tolist())
            w_prev[name] = w.copy()

        # ── 制度自适应集成 ────────────────────────────────────────
        composite = _bt_composite(current_w, train, rf_daily)
        if "SPY" in price_sel.columns:
            spy_hist = price_sel["SPY"].iloc[:t0]
            regime, _, _, _ = get_regime_confirmed(spy_hist)
        else:
            regime = "bull"
        w_ens = _bt_ensemble_w(current_w, composite, regime, n)
        w_ens = apply_cluster_caps(w_ens, tickers_list)
        turnover_ens   = np.abs(w_ens - w_prev[_ENS_KEY])
        daily_cost_ens = (turnover_ens * cost_vec).sum() / max(period_len, 1)
        strat_daily[_ENS_KEY].extend((hold.values @ w_ens - daily_cost_ens).tolist())
        w_prev[_ENS_KEY] = w_ens.copy()

        if spy_idx is not None:
            spy_daily.extend(hold.iloc[:, spy_idx].tolist())
        date_list.extend(all_rets.index[t0:t1].tolist())

    date_idx = pd.DatetimeIndex(date_list)
    ser: dict = {nm: pd.Series(strat_daily[nm], index=date_idx)
                 for nm in _st_names}
    SPY_KEY = "SPY基准"
    if spy_daily:
        ser[SPY_KEY] = pd.Series(spy_daily, index=date_idx)

    all_names = _st_names + ([SPY_KEY] if SPY_KEY in ser else [])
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
#  Walk-Forward 验证（改进5）
# ═══════════════════════════════════════════════════════════════════

def run_walkforward_validation(all_rets: pd.DataFrame,
                                price_sel: pd.DataFrame,
                                rf_daily: float,
                                train_years: int = WF_TRAIN_YEARS,
                                test_years:  int = WF_TEST_YEARS) -> dict:
    """
    滚动 Walk-Forward 验证。
    每步：用前 train_years 年末尾 LOOKBACK_DAYS 天训练权重
         → 后 test_years 年整段 hold-and-evaluate（无再调仓）
    步长 = test_years 年，滑动直至数据耗尽。
    返回 {策略名: {avg_is, avg_oos, avg_decay, windows}}
    """
    W          = 88
    train_days = int(train_years * 252)
    test_days  = int(test_years  * 252)
    needed     = train_days + LOOKBACK_DAYS + test_days

    print(f"\n{'═' * W}")
    print(f"  Walk-Forward 验证（{train_years}年训练 / {test_years}年测试）")
    print(f"  步长={test_years}年  所需数据={needed}天  现有数据={len(all_rets)}天")
    print(f"{'═' * W}")

    if len(all_rets) < needed:
        print(f"  ⚠ 数据不足（{len(all_rets)} < {needed}），跳过 Walk-Forward 验证")
        return {}

    tickers_list = list(all_rets.columns)
    n            = len(tickers_list)
    cost_vec     = np.array([
        COST_OTC_BPS / 10000 if col in OTC_TICKERS else COST_LISTED_BPS / 10000
        for col in tickers_list
    ])

    # ── 生成窗口列表 ──────────────────────────────────────────────
    windows = []
    start   = 0
    while start + needed <= len(all_rets):
        is_start = start
        is_end   = start + train_days       # IS 区间终止（不含）
        oos_end  = is_end + test_days       # OOS 区间终止（不含）
        windows.append((is_start, is_end, oos_end))
        start   += test_days
    if not windows:
        print("  ⚠ 无法生成任何窗口")
        return {}

    # ── 储存每策略每窗口的 is_sharpe / oos_sharpe ─────────────────
    _wf_names = list(STRATEGIES_V2.keys()) + [_ENS_KEY]
    strat_windows: dict = {nm: [] for nm in _wf_names}

    for w_idx, (is_s, is_e, oos_e) in enumerate(windows):
        is_rets   = all_rets.iloc[is_s: is_e]
        oos_rets  = all_rets.iloc[is_e: oos_e]
        train_win = is_rets.iloc[-LOOKBACK_DAYS:]
        p_tr      = price_sel.iloc[is_s + train_days - LOOKBACK_DAYS:
                                   is_s + train_days]

        is_start_d  = all_rets.index[is_s].date()
        is_end_d    = all_rets.index[is_e - 1].date()
        oos_start_d = all_rets.index[is_e].date()
        oos_end_d   = all_rets.index[oos_e - 1].date()

        print(f"  W{w_idx+1:02d}  IS={is_start_d}→{is_end_d}"
              f"  OOS={oos_start_d}→{oos_end_d}", end="  ")

        # IS 全段走前向回测
        is_res, *_ = _run_freq_v2(is_rets, price_sel.iloc[is_s:is_e],
                                   rf_daily, REBAL_DAYS)

        # OOS hold-and-evaluate（IS末期权重 hold out）
        all_w_wf: dict = {}
        for name, fn in STRATEGIES_V2.items():
            try:
                w_opt = fn(returns=train_win, rf_daily=rf_daily,
                           price_df=p_tr, tickers=tickers_list)
                w_opt = trim_weights(w_opt, MAX_HOLDINGS)
            except Exception:
                w_opt = np.ones(n) / n
            w_opt = apply_cluster_caps(w_opt, tickers_list)
            w_opt, _, _ = apply_vol_target(w_opt, is_rets, tickers_list)
            all_w_wf[name] = w_opt.copy()

            # OOS 单次建仓成本分摊
            daily_cost = (np.abs(w_opt) * cost_vec).sum() / max(len(oos_rets), 1)
            oos_pr     = pd.Series(oos_rets.values @ w_opt - daily_cost)
            oos_m      = calc_metrics(oos_pr, rf_daily)

            is_sh  = is_res.get(name, {}).get("夏普比率", float('nan'))
            oos_sh = oos_m.get("夏普比率", float('nan'))
            strat_windows[name].append({
                "window":  w_idx + 1,
                "is_sh":   is_sh,
                "oos_sh":  oos_sh,
                "is_ann":  is_res.get(name, {}).get("年化收益", float('nan')),
                "oos_ann": oos_m.get("年化收益", float('nan')),
            })

        # 制度集成 WF OOS
        comp_wf = _bt_composite(all_w_wf, train_win, rf_daily)
        if "SPY" in price_sel.columns:
            r_wf, _, _, _ = get_regime_confirmed(price_sel["SPY"].iloc[:is_e])
        else:
            r_wf = "bull"
        w_ens_wf = _bt_ensemble_w(all_w_wf, comp_wf, r_wf, n)
        w_ens_wf = apply_cluster_caps(w_ens_wf, tickers_list)
        dc_wf    = (np.abs(w_ens_wf) * cost_vec).sum() / max(len(oos_rets), 1)
        oos_m_e  = calc_metrics(pd.Series(oos_rets.values @ w_ens_wf - dc_wf), rf_daily)
        strat_windows[_ENS_KEY].append({
            "window":  w_idx + 1,
            "is_sh":   is_res.get(_ENS_KEY, {}).get("夏普比率", float('nan')),
            "oos_sh":  oos_m_e.get("夏普比率", float('nan')),
            "is_ann":  is_res.get(_ENS_KEY, {}).get("年化收益", float('nan')),
            "oos_ann": oos_m_e.get("年化收益", float('nan')),
        })
        print("完成")

    # ── 汇总并打印 ────────────────────────────────────────────────
    summary: dict = {}
    for name in _wf_names:
        wl = strat_windows[name]
        valid_d = [(e["is_sh"], e["oos_sh"])
                   for e in wl
                   if not np.isnan(e["is_sh"]) and e["is_sh"] > 0
                      and not np.isnan(e["oos_sh"])]
        avg_is  = np.mean([d[0] for d in valid_d]) if valid_d else float('nan')
        avg_oos = np.mean([d[1] for d in valid_d]) if valid_d else float('nan')
        avg_dec = (avg_oos / avg_is) if (not np.isnan(avg_is) and avg_is > 0
                                          and not np.isnan(avg_oos)) else float('nan')
        summary[name] = {"avg_is": avg_is, "avg_oos": avg_oos,
                         "avg_decay": avg_dec, "windows": wl}

    ranked = sorted(summary.items(),
                    key=lambda x: x[1]["avg_decay"]
                    if not np.isnan(x[1]["avg_decay"]) else float('-inf'),
                    reverse=True)

    print(f"\n  {'策略':<12} {'平均IS夏普':>10}  {'平均OOS夏普':>11}  "
          f"{'平均衰减比':>10}  {'窗口数':>6}")
    print("  " + "─" * 56)
    medals = ["★★★", "★★☆", "★☆☆"] + ["☆☆☆"] * 20
    for i, (nm, d) in enumerate(ranked):
        is_s  = f"{d['avg_is']:>10.2f}"  if not np.isnan(d['avg_is'])  else f"{'N/A':>10}"
        oos_s = f"{d['avg_oos']:>11.2f}" if not np.isnan(d['avg_oos']) else f"{'N/A':>11}"
        dec_s = f"{d['avg_decay']:>9.2f}×" if not np.isnan(d['avg_decay']) else f"{'N/A':>10}"
        print(f"  {medals[i]} {nm:<12} {is_s}  {oos_s}  {dec_s}  {len(d['windows']):>6}")

    # 与单一末尾 OOS 对比提示
    best  = ranked[0][0] if ranked else "N/A"
    worst = ranked[-1][0] if ranked else "N/A"
    print(f"\n  Walk-Forward 汇总（{len(windows)} 个窗口）")
    print(f"  · 最稳健策略：「{best}」（平均衰减比最高）")
    print(f"  · 最不稳健：「{worst}」")
    print(f"  · Walk-Forward 衰减比 vs 单一末尾OOS 衰减比对比建议参考使用")
    print(f"{'═' * W}")
    return summary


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
    strategies = list(STRATEGIES_V2.keys()) + [_ENS_KEY]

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
    medals = ["①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩", "⑪", "⑫", "⑬", "⑭", "⑮"]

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
#  特别对比：TQQQ 200MA ±4% 策略
# ═══════════════════════════════════════════════════════════════════

def _run_tqqq_band_comparison(win_results: dict, rf_daily: float, W: int = 88):
    """TQQQ SPY 200MA ±4% 择时策略 vs 组合策略横向对比。

    信号逻辑：
      SPY > 200MA × 1.04 → 全仓 TQQQ
      SPY < 200MA × 0.96 → 清仓现金
      两轨之间           → 维持上一状态
    交易成本：0.1% 单边（换仓时扣除）
    """
    import warnings; warnings.filterwarnings("ignore")

    MA_WINDOW  = 200
    UPPER_MULT = 1.04
    LOWER_MULT = 0.96
    TRANS_COST = 0.001   # 0.1% 单边

    print(f"\n{'═' * W}")
    print("  ★ 特别对比：TQQQ 200MA ±4% 择时策略 vs 投资组合策略")
    print(f"  信号：SPY 200日均线上轨×1.04 上车 / 下轨×0.96 下车，中间区间维持持仓")
    print(f"  ⚠  TQQQ = QQQ 三倍杠杆 ETF，与组合策略属不同风险类别，仅供横向参考")
    print(f"{'═' * W}")

    # ── 1. 下载数据 ─────────────────────────────────────────────────
    try:
        end_dt   = pd.Timestamp.today()
        start_dt = end_dt - pd.Timedelta(days=int(10 * 365 * 1.3) + 300)
        raw = yf.download(
            ["SPY", "TQQQ"],
            start=start_dt.strftime("%Y-%m-%d"),
            end=end_dt.strftime("%Y-%m-%d"),
            auto_adjust=True, progress=False, threads=True,
        )
        if isinstance(raw.columns, pd.MultiIndex):
            spy_close  = raw["Close"]["SPY"].dropna()
            tqqq_close = raw["Close"]["TQQQ"].dropna()
        else:
            print("  ⚠ 数据格式异常，跳过 TQQQ 对比")
            return
    except Exception as e:
        print(f"  ⚠ TQQQ/SPY 数据下载失败（{e}），跳过对比")
        return

    df = pd.DataFrame({"SPY": spy_close, "TQQQ": tqqq_close}).dropna()
    df["MA200"] = df["SPY"].rolling(MA_WINDOW).mean()
    df["Upper"] = df["MA200"] * UPPER_MULT
    df["Lower"] = df["MA200"] * LOWER_MULT
    df = df.dropna().copy()
    if len(df) < 300:
        print("  ⚠ TQQQ 历史数据不足 300 天，跳过对比")
        return

    # ── 2. 生成仓位 ─────────────────────────────────────────────────
    spy_a   = df["SPY"].values
    upper_a = df["Upper"].values
    lower_a = df["Lower"].values
    pos     = np.zeros(len(df), dtype=int)
    pos[0]  = 1 if spy_a[0] >= upper_a[0] else 0
    for i in range(1, len(df)):
        if   spy_a[i] > upper_a[i]: pos[i] = 1
        elif spy_a[i] < lower_a[i]: pos[i] = 0
        else:                        pos[i] = pos[i - 1]
    df["Position"] = pos

    # ── 3. 策略日收益（含交易成本）─────────────────────────────────
    tqqq_r = df["TQQQ"].pct_change().fillna(0).values
    trades = np.diff(pos, prepend=pos[0])
    strat_r = np.array([
        pos[i] * tqqq_r[i] - (TRANS_COST if trades[i] != 0 else 0.0)
        for i in range(len(df))
    ])

    strat_s = pd.Series(strat_r, index=df.index)
    tqqq_s  = pd.Series(tqqq_r,  index=df.index)
    spy_s   = df["SPY"].pct_change().fillna(0)

    # ── 4. 各窗口指标计算 ─────────────────────────────────────────
    win_days = {"3年": 3 * 252, "5年": 5 * 252, "10年": 10 * 252}

    def _slice(s: pd.Series, n: int):
        return s.iloc[-n:] if n < len(s) else s

    def _m(s): return calc_metrics(s, rf_daily)

    print(f"\n  {'窗口':<5}  {'策略':>14}  {'年化收益':>9}  {'最大回撤':>9}  "
          f"{'夏普':>6}  {'卡玛':>6}")
    print("  " + "─" * 66)

    for wname, n_days in win_days.items():
        # TQQQ 策略
        ts = _slice(strat_s, n_days)
        tm = _m(ts)
        # B&H TQQQ
        bs = _slice(tqqq_s, n_days)
        bm = _m(bs)
        # SPY
        ss = _slice(spy_s, n_days)
        sm = _m(ss)

        def fa(v): return f"{v:+.1%}" if not np.isnan(v) else "   N/A"
        def fs(v): return f"{v:.2f}"  if not np.isnan(v) else "  N/A"

        print(f"  {wname:<5}  {'TQQQ择时(本策略)':>14}  "
              f"{fa(tm['年化收益']):>9}  {fa(tm['最大回撤']):>9}  "
              f"{fs(tm['夏普比率']):>6}  {fs(tm['卡玛比率']):>6}")
        print(f"  {'':5}  {'B&H TQQQ':>14}  "
              f"{fa(bm['年化收益']):>9}  {fa(bm['最大回撤']):>9}  "
              f"{fs(bm['夏普比率']):>6}  {fs(bm['卡玛比率']):>6}")
        print(f"  {'':5}  {'SPY (基准)':>14}  "
              f"{fa(sm['年化收益']):>9}  {fa(sm['最大回撤']):>9}  "
              f"{fs(sm['夏普比率']):>6}  {fs(sm['卡玛比率']):>6}")

        # 组合策略该窗口最优（按年化收益）
        if wname in win_results:
            pr = win_results[wname]
            cands = {k: v for k, v in pr.items() if k != "SPY基准"
                     and not np.isnan(v.get("年化收益", float("nan")))}
            if cands:
                best_k = max(cands, key=lambda k: cands[k]["年化收益"])
                pm     = cands[best_k]
                print(f"  {'':5}  {('组合最优:'+best_k):>14}  "
                      f"{fa(pm['年化收益']):>9}  {fa(pm['最大回撤']):>9}  "
                      f"{fs(pm['夏普比率']):>6}  {fs(pm['卡玛比率']):>6}")
        print("  " + "·" * 66)

    # ── 5. 2022 熊市专项 ──────────────────────────────────────────
    print(f"\n  2022年（加息熊市）专项对比")
    print("  " + "─" * 50)
    mask22 = (df.index >= "2022-01-01") & (df.index <= "2022-12-31")
    for label, sr in [("TQQQ择时", strat_s), ("B&H TQQQ", tqqq_s), ("SPY", spy_s)]:
        r22 = sr[mask22]
        if len(r22) > 10:
            m22 = _m(r22)
            print(f"  {label:<12}: 年化={m22['年化收益']:+.1%}  "
                  f"最大回撤={m22['最大回撤']:.1%}  "
                  f"夏普={m22['夏普比率']:.2f}")

    # ── 6. 交易统计 ──────────────────────────────────────────────
    entries        = int(np.sum(trades == 1)) + (1 if pos[0] == 1 else 0)
    exits          = int(np.sum(trades == -1))
    in_mkt_days    = int(np.sum(pos == 1))
    in_mkt_pct     = in_mkt_days / len(df) * 100
    full_m         = _m(strat_s)
    bh_full_m      = _m(tqqq_s)

    print(f"\n  全段综合（{df.index[0].date()} → {df.index[-1].date()}）")
    print("  " + "─" * 50)
    print(f"  TQQQ择时  : 年化={full_m['年化收益']:+.1%}  "
          f"最大回撤={full_m['最大回撤']:.1%}  夏普={full_m['夏普比率']:.2f}")
    print(f"  B&H TQQQ  : 年化={bh_full_m['年化收益']:+.1%}  "
          f"最大回撤={bh_full_m['最大回撤']:.1%}  夏普={bh_full_m['夏普比率']:.2f}")
    print(f"  上车次数={entries}  下车次数={exits}  "
          f"持仓天数={in_mkt_days}/{len(df)}（{in_mkt_pct:.0f}%）")
    print(f"{'═' * W}")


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
    print(f"\n[4/5] OOS 验证 + Walk-Forward + 固定股票池多窗口回测...")
    _, _, decay_ratio = run_oos_validation(all_rets, price_sel, rf_daily)

    # Walk-Forward 验证（改进5）
    run_walkforward_validation(all_rets, price_sel, rf_daily)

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
        stability = {n: float("nan") for n in list(STRATEGIES_V2.keys()) + [_ENS_KEY]}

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
    for sname in list(STRATEGIES_V2.keys()) + [_ENS_KEY]:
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

    # TQQQ 择时策略横向对比
    _run_tqqq_band_comparison(win_results, rf_daily, W=W)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Futu Portfolio Optimizer V2 回测")
    parser.add_argument("--sensitivity", action="store_true",
                        help="同时运行27次参数敏感性测试")
    args = parser.parse_args()
    run_backtest_v2(run_sensitivity=args.sensitivity)
