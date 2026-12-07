"""
Futu Portfolio Optimizer V2 — 每日优化器主入口
================================================
改进：
  1. 流动性过滤 + V2 三因子筛选
  2. 制度判断（SPY 200MA 牛熊切换）
  3. 12种策略优化（主板10% / OTC 5% 上限）
  4. Top3 softmax 集成仓位
  5. 制度权重叠加（可选 bull/bear 切换）
  6. 输出成本估算 + 制度标签 + 集成权重分解

用法：python3 optimizer_v2.py
"""

import os
import json
import numpy as np
import pandas as pd
import yfinance as yf
from datetime import datetime


from scipy.optimize import minimize
def mean_variance_ensemble(strategy_returns: pd.DataFrame, risk_free_rate: float = 0.02):
    if strategy_returns.empty:
        return {col: 1.0/len(strategy_returns.columns) for col in strategy_returns.columns}
    expected_returns = strategy_returns.mean().values * 252
    cov_matrix = strategy_returns.cov().values * 252
    if np.isnan(cov_matrix).any():
        return {col: 1.0/len(strategy_returns.columns) for col in strategy_returns.columns}
    def negative_sharpe(weights):
        p_ret = np.sum(weights * expected_returns)
        p_std = np.sqrt(np.dot(weights.T, np.dot(cov_matrix, weights)))
        if p_std == 0: return 0
        return -(p_ret - risk_free_rate) / p_std
    constraints = ({'type': 'eq', 'fun': lambda x: np.sum(x) - 1.0})
    bounds = tuple((0, 1) for _ in range(len(strategy_returns.columns)))
    initial_guess = np.ones(len(strategy_returns.columns)) / len(strategy_returns.columns)
    try:
        opt_res = minimize(negative_sharpe, initial_guess, method='SLSQP', bounds=bounds, constraints=constraints)
        optimal_weights = opt_res.x
    except:
        optimal_weights = initial_guess
    weight_dict = {strat: optimal_weights[i] for i, strat in enumerate(strategy_returns.columns) if optimal_weights[i] > 0.01}
    total_w = sum(weight_dict.values())
    return {k: v / total_w for k, v in weight_dict.items()} if total_w > 0 else {}

from config_v2 import (
    _BASE, HISTORY_DIR, RISK_FREE_RATE, DATA_YEARS,
    LOOKBACK_DAYS, MAX_HOLDINGS, TOP_N, CASH_COL, CASH_VOL,
    RANK_W_SHARPE, RANK_W_ANNUAL, RANK_W_DRAWDOWN,
    RANK_W_SHARPE_VS_SPY, RANK_W_ANNUAL_VS_SPY,
    FORCE_INCLUDE, UNIVERSE_SIZE,
    COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS, OTC_TICKERS,
    REGIME_BOOST, MIN_DATA_DAYS, REGIME_CONFIRM_DAYS,
    VOL_TARGET, VOL_SCALE_MIN, VOL_SCALE_MAX,
    DD_THRESHOLD,
    SOFTMAX_TEMP_BASE, SOFTMAX_TEMP_DECAY, SOFTMAX_TEMP_MIN, SOFTMAX_TEMP_MAX,
    MAX_STRATEGY_WEIGHT,
    SCORE_DECAY_HALFLIFE,
    MOMENTUM_IC_LOOKBACK, MOMENTUM_IC_FORWARD,
    MOMENTUM_IC_THRESHOLD, MOMENTUM_IC_FLOOR, MOMENTUM_IC_MIN_BOOST,
    REBAL_DRIFT_THRESHOLD,
    RSP_BREADTH_EXIT_Z,
)
from strategies_v2 import (
    STRATEGIES_V2, trim_weights, STRAT_DESC,
    apply_cluster_caps,
)
from data_v2 import (
    get_universe, get_hk_universe, download_universe_prices,
    screen_stocks_v2, validate_data_integrity,
)
from backtest_v2 import (
    calc_metrics, get_regime, get_regime_confirmed,
    apply_vol_target, apply_drawdown_cb,
)

EVAL_WINDOWS = [90, 180, 360, 720, 1260]

# ── 港股常见手数（board lot）────────────────────────────────────────
_HK_LOT: dict = {
    '0016.HK': 500,  '1866.HK': 2000, '2689.HK': 500,  '2338.HK': 2000,
    '3393.HK': 2000, '1138.HK': 2000, '2315.HK': 1000, '1757.HK': 2000,
    '0148.HK': 2000, '1286.HK': 2000, '2722.HK': 1000, '1888.HK': 1000,
    '6869.HK': 500,  '3899.HK': 2000, '1133.HK': 1000, '0631.HK': 1000,
    '3993.HK': 1000,
}
_DEFAULT_HK_LOT = 1000
_USDHKD         = 7.78   # 联系汇率近似值


# ═══════════════════════════════════════════════════════════════════
#  综合评分（IS 数据，与 V1 保持一致）
# ═══════════════════════════════════════════════════════════════════

def _composite_score(all_weights: dict, all_returns: pd.DataFrame,
                     rf_daily: float) -> dict:
    """
    对每种策略在优化窗口【之前】的多个历史段上计算加权夏普/年化/回撤。

    IS修复原理：
      · 权重由 all_returns.iloc[-LOOKBACK_DAYS:] 计算（优化窗口）
      · 评分在优化窗口之前的历史段上进行，两段完全不重叠

    Fix 1 — Min-Max 归一化（替代 rank pct）：
      · 原 rank(pct=True) 在 7 个策略上只有 7 个离散值（步长 1/7），微小差异被过度放大
      · 改为 (x - min) / (max - min)，保留真实差距，NaN 填 0（最低分）

    Fix 2 — 非重叠段（替代嵌套累积窗口）：
      · 原 EVAL_WINDOWS=[90,180,360,720,1260] 全部嵌套，90天数据在1260天里重复计算
      · √T 权重假设各窗口独立，但实际重叠度高达 93%，长窗口权重被严重高估
      · 改为相邻端点构成的非重叠段：[0-90], [90-180], [180-360], [360-720], [720-1260]
      · 每段 √T 权重基于该段实际独立天数，统计意义正确
    """
    score_end = len(all_returns) - LOOKBACK_DAYS   # 优化窗口开始位置（不含）

    # 非重叠段端点（从 score_end 往前），由 EVAL_WINDOWS 定义边界
    _BOUNDS = [0] + list(EVAL_WINDOWS)  # [0, 90, 180, 360, 720, 1260]

    # ── SPY基准：按段预计算夏普/年化 ──────────────────────────────
    spy_col = "SPY" if "SPY" in all_returns.columns else None
    spy_by_seg: dict = {}   # seg_idx -> {"sharpe": float, "annual": float}
    if spy_col:
        for i in range(len(_BOUNDS) - 1):
            end_idx   = score_end - _BOUNDS[i]
            start_idx = max(0, score_end - _BOUNDS[i + 1])
            n_days    = end_idx - start_idx
            if n_days < 20 or end_idx <= 0:
                continue
            spy_r = all_returns.iloc[start_idx:end_idx][spy_col]
            m     = calc_metrics(spy_r, rf_daily)
            if not np.isnan(m["夏普比率"]) and not np.isnan(m["年化收益"]):
                spy_by_seg[i] = {"sharpe": m["夏普比率"], "annual": m["年化收益"]}

    # ── √T × 时间衰减加权（基于各段独立天数 + 段中点距今天数）────────
    def _sqrt_wavg(vals: list, wins: list, ages: list = None) -> float:
        if not vals:
            return float("nan")
        w_arr = np.sqrt(np.array(wins, dtype=float))
        if ages is not None and SCORE_DECAY_HALFLIFE > 0:
            # 段中点距今越久 → 权重指数衰减，近期数据贡献更大
            decay = np.exp(-np.array(ages, dtype=float) / SCORE_DECAY_HALFLIFE)
            w_arr = w_arr * decay
        return float(np.dot(w_arr, vals) / w_arr.sum())

    # ── 各策略指标（非重叠段）─────────────────────────────────────
    scores_raw: dict = {}
    for name, w in all_weights.items():
        sharpes, annuals, draws = [], [], []
        sh_vs_spy, an_vs_spy   = [], []
        sh_wins, an_wins, dd_wins       = [], [], []
        sh_spy_wins, an_spy_wins        = [], []
        sh_ages, an_ages, dd_ages       = [], [], []   # 段中点距今天数（时间衰减用）
        sh_spy_ages, an_spy_ages        = [], []
        for i in range(len(_BOUNDS) - 1):
            end_idx   = score_end - _BOUNDS[i]
            start_idx = max(0, score_end - _BOUNDS[i + 1])
            n_days    = end_idx - start_idx
            if n_days < 20 or end_idx <= 0:
                continue
            seg_age = (_BOUNDS[i] + _BOUNDS[i + 1]) / 2  # 段中点距今天数
            period  = all_returns.iloc[start_idx:end_idx]
            pr      = period.values @ w
            m       = calc_metrics(pd.Series(pr), rf_daily)
            if not np.isnan(m["夏普比率"]):
                sharpes.append(m["夏普比率"]); sh_wins.append(n_days); sh_ages.append(seg_age)
                if i in spy_by_seg:
                    sh_vs_spy.append(m["夏普比率"] - spy_by_seg[i]["sharpe"])
                    sh_spy_wins.append(n_days); sh_spy_ages.append(seg_age)
            if not np.isnan(m["年化收益"]):
                annuals.append(m["年化收益"]); an_wins.append(n_days); an_ages.append(seg_age)
                if i in spy_by_seg:
                    an_vs_spy.append(m["年化收益"] - spy_by_seg[i]["annual"])
                    an_spy_wins.append(n_days); an_spy_ages.append(seg_age)
            if not np.isnan(m["最大回撤"]):
                draws.append(m["最大回撤"]); dd_wins.append(n_days); dd_ages.append(seg_age)
        scores_raw[name] = {
            "平均夏普":     _sqrt_wavg(sharpes,   sh_wins,      sh_ages),
            "平均年化":     _sqrt_wavg(annuals,   an_wins,      an_ages),
            "平均回撤":     _sqrt_wavg(draws,     dd_wins,      dd_ages),
            "夏普超额SPY":  _sqrt_wavg(sh_vs_spy, sh_spy_wins,  sh_spy_ages),
            "年化超额SPY":  _sqrt_wavg(an_vs_spy, an_spy_wins,  an_spy_ages),
        }

    names   = list(scores_raw.keys())
    sharpes = np.array([scores_raw[n]["平均夏普"]    for n in names])
    annuals = np.array([scores_raw[n]["平均年化"]    for n in names])
    draws   = np.array([scores_raw[n]["平均回撤"]    for n in names])
    sh_spy  = np.array([scores_raw[n]["夏普超额SPY"] for n in names])
    an_spy  = np.array([scores_raw[n]["年化超额SPY"] for n in names])

    def _scale(arr: np.ndarray) -> np.ndarray:
        """Min-Max 归一化到 [0,1]，NaN 填 0.0（最低分）。"""
        out  = arr.astype(float).copy()
        mask = np.isnan(out)
        valid = out[~mask]
        if len(valid) == 0:
            return np.zeros_like(out)
        lo, hi = valid.min(), valid.max()
        if hi - lo < 1e-12:          # 所有有效值相等
            out[~mask] = 0.5
        else:
            out[~mask] = (valid - lo) / (hi - lo)
        out[mask] = 0.0
        return out

    sp  = _scale(sharpes)
    ap  = _scale(annuals)
    dp  = _scale(-draws)     # 回撤取负：值越大（回撤越小）得分越高
    ssp = _scale(sh_spy)
    asp = _scale(an_spy)

    composite = {
        n: (RANK_W_SHARPE        * sp[i]
            + RANK_W_ANNUAL        * ap[i]
            + RANK_W_DRAWDOWN      * dp[i]
            + RANK_W_SHARPE_VS_SPY * ssp[i]
            + RANK_W_ANNUAL_VS_SPY * asp[i])
        for i, n in enumerate(names)
    }
    return composite, scores_raw


def _compute_momentum_ic(all_returns: pd.DataFrame,
                         lookback: int = 90,
                         forward: int = 21) -> float:
    """计算动量因子近期截面 IC（信息系数）。

    在最近 lookback 天内，每隔 forward//2 天取一截面点 t：
      signal_t  = 12-1月动量（r12 - r1）
      fwd_ret_t = all_returns[t : t+forward].sum()
      IC_t      = Pearson(signal_t, fwd_ret_t)，至少需 10 只有效标的

    返回所有截面点的平均 IC。数据不足时返回 NaN。
    """
    T = len(all_returns)
    if T < 252 + forward:
        return float("nan")

    step  = max(1, forward // 2)
    start = max(252, T - lookback - forward)
    ics   = []

    for t in range(start, T - forward, step):
        ret_slice = all_returns.iloc[t - 252: t]
        r12       = (1 + ret_slice).prod() - 1
        r1        = (1 + ret_slice.iloc[-21:]).prod() - 1
        signal    = r12 - r1
        fwd_ret   = all_returns.iloc[t: t + forward].sum()

        valid_mask = signal.notna() & fwd_ret.notna()
        if valid_mask.sum() < 10:
            continue
        s_v, f_v = signal[valid_mask].values, fwd_ret[valid_mask].values
        ic = float(np.corrcoef(s_v, f_v)[0, 1])
        if not np.isnan(ic):
            ics.append(ic)

    return float(np.mean(ics)) if ics else float("nan")


# ═══════════════════════════════════════════════════════════════════
#  制度自适应 Ensemble（替代原 Top3 + regime_overlay 两步方案）
# ═══════════════════════════════════════════════════════════════════

def apply_regime_boost(all_weights: dict, composite: dict,
                       regime: str,
                       momentum_ic: float = None,
                       regime_switched: bool = False) -> tuple:
    """全7策略制度自适应集成。

    流程：
      1. 从 REGIME_BOOST 取当前制度的加成系数（副本，不修改原常量）
      1.5 [可选] 动量 Cooldown：regime 切换时 boost=0，避免买入旧 regime 动量赢家
      2. [可选] 动量 IC 熔断：IC 偏低时线性压低横截面动量的加成
      3. adjusted_score[s] = composite[s] × boost[s]
      4. softmax(adjusted_scores) → blend_weights（所有策略均参与）
      5. 加权混合 → 最终仓位向量
    """
    boost = dict(REGIME_BOOST.get(regime, {s: 1.0 for s in composite}))

    # 动量 Cooldown：regime 切换时强制 boost=0，避免旧 regime 动量赢家污染集成
    if regime_switched:
        boost["横截面动量"] = 0.0
        print("  🧊 动量Cooldown：regime切换，横截面动量本次不参与集成")

    # 动量 IC 熔断：当近期 IC < MOMENTUM_IC_THRESHOLD 时线性降低加成
    if momentum_ic is not None and not np.isnan(momentum_ic):
        orig = boost.get("横截面动量", 1.0)
        if momentum_ic < MOMENTUM_IC_THRESHOLD:
            scale = max(0.0, (momentum_ic - MOMENTUM_IC_FLOOR)
                        / (MOMENTUM_IC_THRESHOLD - MOMENTUM_IC_FLOOR))
            new_b = MOMENTUM_IC_MIN_BOOST + scale * (orig - MOMENTUM_IC_MIN_BOOST)
            boost["横截面动量"] = new_b
            print(f"  ⚡ 动量IC熔断：IC={momentum_ic:.3f} < {MOMENTUM_IC_THRESHOLD}，"
                  f"横截面动量加成 {orig:.1f} → {new_b:.2f}")

    # 只混合 7 个基础策略；"制度集成"(w_ensemble) 本身已是 7 策略的混合，
    # 若参与此处的 softmax 会造成双重计数，故明确排除。
    _BASE_STRATS = {"最大分散化", "收缩最大分散", "HRP层次RP", "风险平价",
                    "最小波动", "反转分散化", "横截面动量"}
    names      = [n for n in composite.keys() if n in _BASE_STRATS]
    adj_scores = np.array(
        [composite[n] * boost.get(n, 1.0) for n in names], dtype=float
    )

    # NaN 守卫：若某策略评分异常（所有评估窗口均失败），填入 0 而非传播 NaN
    adj_scores = np.nan_to_num(adj_scores, nan=0.0)

    # 动态 softmax 温度：评分 CV 高（有明显最优策略）→ 降温集中；CV 低（各策略接近）→ 升温分散
    cv   = float(np.std(adj_scores) / (np.mean(np.abs(adj_scores)) + 1e-10))
    temp = float(np.clip(
        SOFTMAX_TEMP_BASE * np.exp(-SOFTMAX_TEMP_DECAY * cv),
        SOFTMAX_TEMP_MIN, SOFTMAX_TEMP_MAX
    ))
    print(f"  softmax 动态温度：评分CV={cv:.2f} → T={temp:.2f}"
          f"（{SOFTMAX_TEMP_MIN}~{SOFTMAX_TEMP_MAX}）")

    # 数值稳定 softmax
    adj_scores -= adj_scores.max()
    adj_scores /= temp
    blend_w     = np.exp(adj_scores) / np.exp(adj_scores).sum()

    # 动量 Cooldown 后处理：softmax 无法输出真零，显式归零并重归一
    if regime_switched:
        mom_idx = next((i for i, n in enumerate(names) if n == "横截面动量"), None)
        if mom_idx is not None:
            blend_w[mom_idx] = 0.0
            if blend_w.sum() > 0:
                blend_w = blend_w / blend_w.sum()

    # 单策略权重上限：防止单一策略过度主导集成
    if blend_w.max() > MAX_STRATEGY_WEIGHT:
        blend_w = np.minimum(blend_w, MAX_STRATEGY_WEIGHT)
        blend_w = blend_w / blend_w.sum()

    # 加权混合
    n_assets = len(next(iter(all_weights.values())))
    combined = np.zeros(n_assets)
    for i, name in enumerate(names):
        combined += blend_w[i] * all_weights[name]
    total    = combined.sum()
    combined = combined / total if total > 0 else combined

    # breakdown 供输出（按 blend_weight 降序）
    breakdown = sorted([
        {
            "name":         n,
            "score":        composite[n],
            "boost":        boost.get(n, 1.0),
            "adj_score":    float(composite[n] * boost.get(n, 1.0)),
            "blend_weight": float(blend_w[i]),
            "softmax_temp": round(temp, 3),
        }
        for i, n in enumerate(names)
    ], key=lambda x: x["blend_weight"], reverse=True)

    return combined, breakdown


# ═══════════════════════════════════════════════════════════════════
#  成本估算
# ═══════════════════════════════════════════════════════════════════

def estimate_cost_bps(new_w: np.ndarray, old_w: np.ndarray,
                      tickers: list) -> float:
    """估算本次调仓的双边成本（bps）。
    成本分层：OTC 150bps > 港股(.HK) 20bps > 美股主板 10bps
    """
    total_bps = 0.0
    for i, t in enumerate(tickers):
        turnover = abs(new_w[i] - old_w[i])
        if t in OTC_TICKERS:
            cost_bps = COST_OTC_BPS
        elif t.endswith('.HK'):
            cost_bps = COST_HK_BPS
        else:
            cost_bps = COST_LISTED_BPS
        total_bps += turnover * cost_bps
    return total_bps


# ═══════════════════════════════════════════════════════════════════
#  历史记录 & 保存
# ═══════════════════════════════════════════════════════════════════

def _load_last_v2() -> dict | None:
    if not os.path.exists(HISTORY_DIR):
        return None
    files = sorted(f for f in os.listdir(HISTORY_DIR)
                   if f.endswith(".json") and f[0].isdigit())
    if not files:
        return None
    with open(os.path.join(HISTORY_DIR, files[-1]), encoding="utf-8") as f:
        return json.load(f)


def _save_v2(positions: dict, scores_raw: dict, composite: dict,
             top3_data: list, regime: str, cost_bps: float,
             ensemble_breakdown: list,
             vix: float = float('nan'),
             vol_scale: float = 1.0,
             port_drawdown: float = 0.0,
             cb_triggered: bool = False,
             all_strategies: dict = None,
             rebal_signal: str = "watch",
             td_since_rebal: int = 0,
             momentum_ic: float = None,
             rsp_breadth_z: float = float('nan'),
             momentum_cooldown: bool = False) -> str:
    os.makedirs(HISTORY_DIR, exist_ok=True)
    record = {
        "run_time":     datetime.now().isoformat(timespec="seconds"),
        "run_date":     datetime.now().strftime("%Y-%m-%d"),
        "version":      "v2",
        "regime":       regime,
        "vix":          round(vix, 2) if not np.isnan(vix) else None,
        "vol_scale":    round(vol_scale, 4),
        "momentum_ic":  round(momentum_ic, 4) if (momentum_ic is not None and not np.isnan(momentum_ic)) else None,
        "rsp_breadth_z": round(rsp_breadth_z, 4) if not np.isnan(rsp_breadth_z) else None,
        "port_drawdown": round(port_drawdown, 4),
        "cb_triggered": cb_triggered,
        "cost_bps":     round(cost_bps, 2),
        "positions": {k: round(v, 6) for k, v in positions.items()},
        "composite": {k: round(float(v), 4) for k, v in composite.items()},
        "scores_raw": {
            n: {k: round(float(v), 4) for k, v in s.items()}
            for n, s in scores_raw.items()
        },
        "top3": [
            {
                "rank":      i + 1,
                "name":      e["name"],
                "sharpe":    round(float(e["sharpe"]),   4),
                "drawdown":  round(float(e["drawdown"]), 4),
                "annual":    round(float(e["annual"]),   4),
                "score":     round(float(e["score"]),    4),
                "positions": {k: round(v, 6)
                              for k, v in e["positions"].items()},
            }
            for i, e in enumerate(top3_data)
        ],
        "ensemble_breakdown": ensemble_breakdown,
        "all_strategies": {
            name: {t: round(float(w_val), 6) for t, w_val in wdict.items()}
            for name, wdict in (all_strategies or {}).items()
        },
        "rebal_signal":   rebal_signal,
        "td_since_rebal": td_since_rebal,
        "momentum_cooldown": momentum_cooldown,
    }
    fname = datetime.now().strftime("%Y%m%d_%H%M%S") + ".json"
    fpath = os.path.join(HISTORY_DIR, fname)
    with open(fpath, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    return fpath


# ═══════════════════════════════════════════════════════════════════
#  预算过滤
# ═══════════════════════════════════════════════════════════════════

def _budget_filter(positions: dict, price_ser: pd.Series,
                   budget: float) -> dict:
    """
    对 {ticker: weight} 做预算可行性过滤。
      · 美股：1 股价格 ≤ 配额（weight × budget）
      · 港股：1 手价值（手数 × 股价 / USDHKD）≤ 配额
    返回 dict，含 feasible_raw / infeasible / lots / total_invested / actual_cash。
    """
    cash_w = positions.get(CASH_COL, 0.0)
    stocks = {t: w for t, w in positions.items() if t != CASH_COL}

    feasible_raw: list = []
    infeasible:   list = []

    for ticker, w in stocks.items():
        price = price_ser.get(ticker, np.nan)
        try:
            price = float(price)
        except (TypeError, ValueError):
            price = np.nan
        if np.isnan(price):
            infeasible.append((ticker, w, None, '无价格数据'))
            continue

        is_hk   = ticker.endswith('.HK')
        lot     = _HK_LOT.get(ticker, _DEFAULT_HK_LOT) if is_hk else 1
        lot_usd = price * lot / _USDHKD if is_hk else price
        alloc   = w * budget

        if lot_usd <= alloc:
            feasible_raw.append({'ticker': ticker, 'orig_w': w, 'price': price,
                                  'lot': lot, 'lot_usd': lot_usd, 'is_hk': is_hk})
        else:
            unit  = '手' if is_hk else '股'
            reason = f'1{unit} USD {lot_usd:,.0f} > 配额 USD {alloc:,.0f}'
            infeasible.append((ticker, w, lot_usd, reason))

    # 归一化：保留现金比，股票权重等比缩放填满 (1 - cash_w)
    total_stock_w = sum(r['orig_w'] for r in feasible_raw)
    scale = (1.0 - cash_w) / total_stock_w if total_stock_w > 0 else 1.0
    for r in feasible_raw:
        r['new_w'] = r['orig_w'] * scale

    # 离散手/股数（向下取整，至少 1 手/股）
    lots: dict = {}
    for r in feasible_raw:
        n          = max(1, int(r['new_w'] * budget / r['lot_usd']))
        lots[r['ticker']] = (n, n * r['lot_usd'])

    total_invested = sum(v[1] for v in lots.values())
    actual_cash    = max(0.0, budget - total_invested)

    return {
        'feasible_raw':   feasible_raw,
        'infeasible':     infeasible,
        'lots':           lots,
        'total_invested': total_invested,
        'actual_cash':    actual_cash,
    }


def _print_budget_section(positions: dict, price_ser: pd.Series,
                           budget: float) -> None:
    """打印预算过滤后的可执行仓位表。"""
    W   = 80
    res = _budget_filter(positions, price_ser, budget)
    feasible_raw = res['feasible_raw']
    infeasible   = res['infeasible']
    lots         = res['lots']
    total_inv    = res['total_invested']
    actual_cash  = res['actual_cash']
    n_orig       = len(positions) - (1 if CASH_COL in positions else 0)

    print(f"\n{'═' * W}")
    print(f"  预算模式：USD {budget:,.0f}  可执行仓位")
    print(f"  原始持仓 {n_orig} 只  →  可行 {len(feasible_raw)} 只"
          f"  排除 {len(infeasible)} 只")
    print(f"{'═' * W}")

    if infeasible:
        print(f"\n  排除（1手/股成本超过当前配额）：")
        for t, w, lv, reason in sorted(infeasible, key=lambda x: -x[1]):
            tag = ' [HK]' if t.endswith('.HK') else (' [OTC]' if t in OTC_TICKERS else '')
            lv_s = f'USD {lv:,.0f}' if lv else '无价格'
            print(f"    {t+tag:<14}  权重{w:.1%}  {reason}")

    print(f"\n  {'代码':<14} {'目标权重':>8}  {'手/股数':>8}  {'实际金额':>12}  {'实际权重':>8}")
    print("  " + "─" * 58)
    for r in sorted(feasible_raw, key=lambda x: -x['new_w']):
        ticker = r['ticker']
        tag    = ' [HK]' if r['is_hk'] else (' [OTC]' if ticker in OTC_TICKERS else '')
        n, actual_usd = lots[ticker]
        lot_s  = f'{n:,}手' if r['is_hk'] else f'{n:,}股'
        print(f"  {ticker+tag:<14} {r['new_w']:>8.2%}  {lot_s:>8}  "
              f"USD {actual_usd:>7,.0f}  {actual_usd/budget:>8.2%}")

    print(f"  {'CASH':<14} {actual_cash/budget:>8.2%}  {'':>8}  "
          f"USD {actual_cash:>7,.0f}  {actual_cash/budget:>8.2%}")
    print("  " + "─" * 58)
    print(f"  {'合计':<14}  {'':>8}  {'':>8}  USD {budget:>7,.0f}  {'100.00%':>8}")

    hk_usd = sum(lots[r['ticker']][1] for r in feasible_raw if r['is_hk'])
    us_usd = sum(lots[r['ticker']][1] for r in feasible_raw if not r['is_hk'])
    print(f"\n  已投资 USD {total_inv:,.0f}  现金 USD {actual_cash:,.0f}  持股 {len(feasible_raw)} 只")
    print(f"  资产分布: 美股 USD {us_usd:,.0f} ({us_usd/budget:.1%})"
          f"  港股 USD {hk_usd:,.0f} ({hk_usd/budget:.1%})"
          f"  现金 USD {actual_cash:,.0f} ({actual_cash/budget:.1%})")
    print("═" * W)


# ═══════════════════════════════════════════════════════════════════
#  输出函数
# ═══════════════════════════════════════════════════════════════════

_REGIME_LABELS = {
    'bull_lv': "牛市低波（SPY>200MA, VIX<20）",
    'bull_hv': "牛市高波（SPY>200MA, VIX≥20）",
    'bear_lv': "熊市低波（SPY<200MA, VIX<30）",
    'bear_hv': "熊市高波（SPY<200MA, VIX≥30）",
    'bull':    "牛市（SPY > 200MA）",
    'bear':    "熊市（SPY < 200MA）",
}


def print_v2_output(final_w: np.ndarray, top_codes: list,
                    composite: dict, scores_raw: dict,
                    regime: str, cost_bps: float,
                    top3_data: list, ensemble_breakdown: list,
                    prev_result: dict | None,
                    vix_latest: float = float('nan'),
                    vol_scale: float = 1.0,
                    realized_vol: float = float('nan'),
                    port_dd: float = 0.0,
                    cb_triggered: bool = False,
                    rebal_signal: str = "watch",
                    td_since_rebal: int = 0) -> None:
    W     = 80
    today = datetime.now().strftime("%Y-%m-%d")
    regime_label = _REGIME_LABELS.get(regime, regime)

    vix_s   = f"  VIX={vix_latest:.1f}" if not np.isnan(vix_latest) else ""
    vol_s   = (f"  实现波动率={realized_vol:.1%}→目标{VOL_TARGET:.0%}"
               f"→缩放{vol_scale:.2f}×"
               if not np.isnan(realized_vol) else "")
    cb_s    = (f"  ⚠ 回撤熔断已触发（回撤={port_dd:.1%}）" if cb_triggered
               else f"  回撤={port_dd:.1%}（阈值{DD_THRESHOLD:.0%}）")

    # 调仓信号文本
    _SIGNAL_TEXT = {
        "regime_switch": f"⚠  调仓信号：制度切换，请立即调仓（距上次 {td_since_rebal} 交易日）",
        "monthly":       f"📅  调仓信号：月度调仓日（距上次 {td_since_rebal} 交易日）",
        "drift":         f"🔄  调仓信号：仓位漂移超阈值，建议调仓（距上次 {td_since_rebal} 交易日）",
        "watch":         f"✅  观察中，无需操作（距上次调仓 {td_since_rebal} 交易日）",
    }
    signal_line = _SIGNAL_TEXT.get(rebal_signal, "")

    print("\n" + "═" * W)
    print(f"  Futu Portfolio Optimizer V2  {today}")
    print(f"  当前市场制度：{regime_label}{vix_s}")
    print(f"  交易成本：美股主板{COST_LISTED_BPS}bps"
          f" / 港股{COST_HK_BPS}bps / OTC{COST_OTC_BPS}bps")
    print(f"  本次预计调仓成本：≈ {cost_bps:.1f} bps")
    print(f"  动态风险目标（目标{VOL_TARGET:.0%}）：{vol_s}")
    print(f"  回撤熔断：{cb_s}")
    print(f"  {signal_line}")
    print("═" * W)

    # ── 综合排名 ──────────────────────────────────────────────────
    ranked = sorted(composite.items(), key=lambda x: x[1], reverse=True)
    medals = ["★★★", "★★☆", "★☆☆"] + ["☆☆☆"] * 20
    print(f"\n  综合排名（夏普{RANK_W_SHARPE:.0%}·年化{RANK_W_ANNUAL:.0%}"
          f"·回撤{RANK_W_DRAWDOWN:.0%}"
          f"·夏普超SPY{RANK_W_SHARPE_VS_SPY:.1%}·年化超SPY{RANK_W_ANNUAL_VS_SPY:.1%}）")
    print(f"  {'排名':<5} {'策略':<12} {'综合':>6}  {'均值夏普':>8}  "
          f"{'均值年化':>8}  {'均值回撤':>8}  {'夏普超SPY':>9}  {'年化超SPY':>9}")
    print("  " + "─" * 76)
    for i, (name, sc) in enumerate(ranked):
        r = scores_raw[name]
        sh_spy = r.get("夏普超额SPY", float("nan"))
        an_spy = r.get("年化超额SPY", float("nan"))
        sh_spy_s = f"{sh_spy:>+9.2f}" if not np.isnan(sh_spy) else f"{'N/A':>9}"
        an_spy_s = f"{an_spy:>+9.1%}" if not np.isnan(an_spy) else f"{'N/A':>9}"
        print(f"  {medals[i]}  {name:<12} {sc:>6.3f}  "
              f"{r['平均夏普']:>8.2f}  "
              f"{r['平均年化']:>+8.1%}  "
              f"{r['平均回撤']:>8.1%}  "
              f"{sh_spy_s}  {an_spy_s}")

    # ── 制度自适应集成分解 ────────────────────────────────────────
    print(f"\n  ── 制度自适应集成分解（制度={regime}）──")
    print(f"  {'策略':<12}  {'评分':>6}  {'制度加成':>8}  {'调整分':>8}  {'混合权重':>8}")
    print("  " + "─" * 52)
    for item in ensemble_breakdown:
        print(f"  {item['name']:<12}  {item['score']:>6.3f}  "
              f"  ×{item['boost']:.1f}    "
              f"{item['adj_score']:>8.3f}  "
              f"{item['blend_weight']:>8.1%}")

    # ── 最终仓位 ──────────────────────────────────────────────────
    print(f"\n  ── 最终集成仓位 ──")
    prev_pos = {}
    if prev_result:
        prev_pos = prev_result.get("positions", {})

    n_holdings = 0
    rows = []
    for i in np.argsort(final_w)[::-1]:
        w = final_w[i]
        if w < 0.001:
            continue
        code  = top_codes[i]
        pw    = prev_pos.get(code, 0.0)
        delta = w - pw
        tag   = ("新进" if pw < 0.001 else
                 f"▲+{delta:.1%}" if delta >= 0.005 else
                 f"▼{delta:.1%}"  if delta <= -0.005 else "持平")
        if code in OTC_TICKERS:
            market_tag = " [OTC]"
        elif code.endswith('.HK'):
            market_tag = " [HK]"
        else:
            market_tag = ""
        rows.append((code, w, pw, delta, tag, market_tag))
        if code != CASH_COL:
            n_holdings += 1

    print(f"  {'代码':<10} {'权重':>6}  {'上次':>6}  {'变化':>8}  状态")
    print("  " + "─" * 46)
    for code, w, pw, delta, tag, market_tag in rows:
        pw_s = f"{pw:.1%}" if pw >= 0.001 else "—"
        print(f"  {code+market_tag:<14} {w:>5.1%}  {pw_s:>6}  {delta:>+7.1%}  {tag}")

    cash_w = next((w for i, w in enumerate(final_w)
                   if top_codes[i] == CASH_COL and w >= 0.001), 0.0)
    print(f"  " + "─" * 46)
    print(f"  持股 {n_holdings} 只  现金 {cash_w:.1%}  "
          f"合计 {sum(w for _, w, *_ in rows):.1%}")

    # ── Top3 策略详情 ─────────────────────────────────────────────
    print(f"\n  ── Top3 策略详情 ──")
    for i, entry in enumerate(top3_data):
        name = entry["name"]
        desc = STRAT_DESC.get(name, "")
        print(f"\n  [{i+1}] 「{name}」  夏普={entry['sharpe']:.2f}  "
              f"年化≈{entry['annual']:+.0%}  综合={entry['score']:.3f}")
        print(f"       {desc}")
        top_pos = sorted(entry["positions"].items(),
                         key=lambda x: x[1], reverse=True)[:8]
        print("       仓位: " + "  ".join(
            f"{c} {w:.1%}" for c, w in top_pos if w >= 0.005))

    print(f"\n  ⚠  以上为量化模型输出，不构成投资意见。请结合基本面独立决策。")
    print("═" * W)


# ═══════════════════════════════════════════════════════════════════
#  制度切换辅助
# ═══════════════════════════════════════════════════════════════════

_REGIME_LOG        = os.path.join(HISTORY_DIR, "regime_log.csv")
_REBAL_STATE_FILE  = os.path.join(HISTORY_DIR, "rebal_state.json")
REBAL_THRESHOLD_DAYS = 21   # 触发月度调仓的交易日阈值


# ── 调仓状态：读/写/计数/信号 ───────────────────────────────────────

def _load_rebal_state() -> dict | None:
    """读取上次调仓状态，不存在返回 None（首次运行）。"""
    if not os.path.exists(_REBAL_STATE_FILE):
        return None
    with open(_REBAL_STATE_FILE, encoding="utf-8") as f:
        return json.load(f)


def _save_rebal_state(date_str: str, reason: str,
                      regime: str, td_count: int,
                      positions: dict = None) -> None:
    """持久化本次调仓状态到 rebal_state.json。
    positions：本次调仓后的最终仓位权重，用于下次漂移检测。
    """
    os.makedirs(HISTORY_DIR, exist_ok=True)
    state = {
        "last_rebal_date":          date_str,
        "last_rebal_reason":        reason,
        "last_rebal_regime":        regime,
        "trading_days_since_rebal": td_count,
        "last_positions":           positions or {},
    }
    with open(_REBAL_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def _count_trading_days(date_from: str, date_to: str,
                        price_df=None) -> int:
    """计算 date_from 到 date_to 之间的交易日数（含两端）。
    优先用 price_df.index 作为真实交易日历；否则用 busday_count 近似。
    """
    try:
        d0 = pd.Timestamp(date_from).normalize()
        d1 = pd.Timestamp(date_to).normalize()
        if d1 < d0:
            return 0
        if price_df is not None and not price_df.empty:
            idx = price_df.index.normalize()
            return int(((idx >= d0) & (idx <= d1)).sum())
        return int(np.busday_count(d0.date(),
                                   (d1 + pd.Timedelta(days=1)).date()))
    except Exception:
        return 0


def _compute_rebal_signal(regime: str, regime_switched: bool,
                          rebal_state: dict | None,
                          price_df=None,
                          today_str: str = "",
                          threshold: int = REBAL_THRESHOLD_DAYS):
    """返回 (signal, td_count)。
    signal: 'regime_switch' | 'monthly' | 'watch'
    td_count: 距上次调仓的交易日数
    """
    if regime_switched:
        td = (_count_trading_days(rebal_state["last_rebal_date"],
                                  today_str, price_df)
              if rebal_state else 0)
        return "regime_switch", td
    if rebal_state is None:
        return "monthly", 0       # 首次运行：视为首次建仓
    td = _count_trading_days(rebal_state["last_rebal_date"],
                             today_str, price_df)
    if td >= threshold:
        return "monthly", td
    return "watch", td


def _handle_regime_switch(from_r: str, to_r: str,
                          spy_px: float, ma200_px: float,
                          confirmed: bool, confirm_days: int) -> None:
    """打印切换警报 + 追加写入 regime_log.csv"""
    import unicodedata

    def _wlen(s: str) -> int:
        """计算终端显示宽度（中文/emoji 占2列）"""
        w = 0
        for c in s:
            eaw = unicodedata.east_asian_width(c)
            w += 2 if eaw in ('W', 'F') else 1
        return w

    arrow   = "bull → bear  📉" if to_r.startswith('bear') else "bear → bull  📈"
    conf_s  = f"连续{confirm_days}日确认" if confirmed else "单日信号（混合）"
    dev_pct = (spy_px / ma200_px - 1) * 100 if ma200_px else float('nan')
    W = 72
    border = "╔" + "═" * (W - 2) + "╗"
    foot   = "╚" + "═" * (W - 2) + "╝"

    def row(text):
        pad = W - 4 - _wlen(text)
        return "║  " + text + " " * max(pad, 0) + "  ║"

    print("\n" + border)
    print(row(f"⚡  制度切换  {arrow}"))
    print(row(f"   SPY={spy_px:.2f}  MA200={ma200_px:.2f}"
              f"  偏离={dev_pct:+.2f}%  {conf_s}"))
    print(row(f"   当前制度已变更，仓位将按{'防御' if to_r.startswith('bear') else '进攻'}模式重新计算"))
    print(foot)

    # 追加 CSV 日志
    os.makedirs(HISTORY_DIR, exist_ok=True)
    write_header = not os.path.exists(_REGIME_LOG)
    with open(_REGIME_LOG, "a", encoding="utf-8") as f:
        if write_header:
            f.write("date,from_regime,to_regime,"
                    "spy_price,ma200,deviation_pct,confirmed\n")
        f.write(f"{datetime.now().strftime('%Y-%m-%d')},"
                f"{from_r},{to_r},"
                f"{spy_px:.2f},{ma200_px:.2f},"
                f"{dev_pct:.2f},{confirmed}\n")
    print(f"   切换记录已写入 {os.path.basename(_REGIME_LOG)}\n")


# ═══════════════════════════════════════════════════════════════════
#  主流程
# ═══════════════════════════════════════════════════════════════════

def build_final_weights(all_weights: dict, all_returns: pd.DataFrame,
                        top_codes: list, regime: str, rf_daily: float,
                        regime_switched: bool = False,
                        prev_cb: bool = False) -> tuple:
    """生产「最终建议仓位」的唯一实现：7 策略权重 → composite 评分 → regime boost
    → 集群压仓 → 动态风险目标 → 回撤熔断。生产 run_v2 与回测共用此函数。

    all_weights: {策略名: 权重向量}，已含 apply_cluster_caps 与 trim_weights
    all_returns: 含 CASH 列的日收益，最后 LOOKBACK_DAYS 为优化窗口，其前为评分窗口
    返回 (final_w, ensemble_breakdown, composite, scores_raw, momentum_ic,
          realized_vol, vol_scale, port_dd, cb_triggered)
    """
    composite, scores_raw = _composite_score(all_weights, all_returns, rf_daily)

    equity_codes = [c for c in top_codes if c != CASH_COL]
    momentum_ic  = _compute_momentum_ic(
        all_returns[equity_codes], MOMENTUM_IC_LOOKBACK, MOMENTUM_IC_FORWARD)

    final_w, ensemble_breakdown = apply_regime_boost(
        all_weights, composite, regime, momentum_ic=momentum_ic,
        regime_switched=regime_switched)

    final_w = apply_cluster_caps(final_w, top_codes)
    final_w, realized_vol, vol_scale = apply_vol_target(
        final_w, all_returns, top_codes)

    recent_pr = pd.Series(all_returns[top_codes].iloc[-60:].values @ final_w)
    final_w, port_dd, cb_triggered = apply_drawdown_cb(
        final_w, recent_pr, top_codes, prev_triggered=prev_cb)
    return (final_w, ensemble_breakdown, composite, scores_raw, momentum_ic,
            realized_vol, vol_scale, port_dd, cb_triggered)


def load_vix_history(start) -> "pd.Series | None":
    """回测用：下载 ^VIX 历史收盘；失败返回 None（制度退化为 bull/bear 二分）。"""
    try:
        v = yf.download("^VIX", start=str(pd.Timestamp(start).date()), progress=False,
                        auto_adjust=False, multi_level_index=False)["Close"].dropna()
        v.index = pd.to_datetime(v.index).tz_localize(None)
        return v if len(v) else None
    except Exception as e:
        print(f"  ⚠ VIX 下载失败（{e}），制度退化为 bull/bear 二分")
        return None


def regime_asof(spy_px: "pd.Series | None", vix: "pd.Series | None", asof) -> str:
    """回测用：只使用 asof 及之前的数据，按生产同一函数 get_regime_confirmed 判定制度。"""
    if spy_px is None:
        return "bull_lv"
    vs = vix.loc[:asof] if vix is not None else None
    return get_regime_confirmed(
        spy_px.loc[:asof], REGIME_CONFIRM_DAYS,
        vix_series=vs if (vs is not None and len(vs)) else None)[0]


def prod_ensemble_for_backtest(base_w: dict, all_rets: pd.DataFrame, t0: int,
                               columns: list, rf_daily: float,
                               regime: str, prev_regime: str | None,
                               prev_cb: bool) -> tuple:
    """回测用：在第 t0 个交易日调仓，复现生产「最终建议仓位」。

    base_w:   {策略名: 权重向量}，7 个基础策略，已 trim_weights + apply_cluster_caps
    all_rets: 含 CASH 列的全样本日收益；仅使用 all_rets.iloc[:t0]（无前视）
    regime / prev_regime: 调仓日及上一次调仓日的制度，用于 regime_switched 判定
    返回 (final_w, cb_triggered)
    """
    import io, contextlib
    hist = all_rets.iloc[:t0]
    switched = (prev_regime is not None
                and ("bull" if str(prev_regime).startswith("bull") else "bear")
                != ("bull" if str(regime).startswith("bull") else "bear"))
    with contextlib.redirect_stdout(io.StringIO()):
        out = build_final_weights(base_w, hist, columns, regime, rf_daily,
                                  regime_switched=switched, prev_cb=prev_cb)
    return out[0], out[8]


def run_v2(force_regime: str | None = None, budget: float | None = None):
    rf_daily = RISK_FREE_RATE / 252
    today    = pd.Timestamp.today()

    print("═" * 80)
    print("  Futu Portfolio Optimizer V2 — 每日优化器")
    print(f"  TOP_N={TOP_N}  MAX_HOLDINGS={MAX_HOLDINGS}  "
          f"数据年限={DATA_YEARS}年  优化窗口={LOOKBACK_DAYS}天")
    print(f"  单票上限：主板{10}%  港股{10}%  OTC{5}%  最小仓位{0.5}%")
    print(f"  交易成本：美股主板{COST_LISTED_BPS}bps"
          f" / 港股{COST_HK_BPS}bps / OTC{COST_OTC_BPS}bps")
    print("═" * 80)

    # 0. 加载上次结果 + 调仓状态
    prev_result  = _load_last_v2()
    rebal_state  = _load_rebal_state()

    # 1. 获取成分股（美股 + 港股合并）
    print("\n[1/5] 获取指数成分股（美股 + 港股）...")

    # 1a. 美股
    us_tickers = get_universe()
    if UNIVERSE_SIZE > 0 and len(us_tickers) > UNIVERSE_SIZE:
        us_tickers = us_tickers[:UNIVERSE_SIZE]
    print(f"  美股候选: {len(us_tickers)} 只")

    # 1b. 港股（不受 UNIVERSE_SIZE 美股限制，直接追加）
    hk_tickers = get_hk_universe()
    print(f"  港股候选: {len(hk_tickers)} 只")

    # 1c. 合并去重（美股在前，港股追加）
    tickers = list(dict.fromkeys(us_tickers + hk_tickers))

    # 1d. 强制纳入
    for t in FORCE_INCLUDE:
        if t not in tickers:
            tickers.append(t)

    print(f"  合并候选池: {len(tickers)} 只（含 {len(hk_tickers)} 只港股）")

    # 2. 下载价格 + 成交量
    print(f"\n[2/5] 下载历史价格+成交量（{DATA_YEARS}年）...")
    price_df, volume_df = download_universe_prices(tickers)
    if price_df.empty:
        print("价格数据为空，请检查网络。")
        return

    # 补全 FORCE_INCLUDE（列不存在，或列全为 NaN 均需重新下载）
    missing = [t for t in FORCE_INCLUDE
               if t not in price_df.columns or price_df[t].isna().all()]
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
            # 先删掉旧的全NaN列（若已存在），避免重名列
            for t in missing:
                if t in price_df.columns:
                    price_df  = price_df.drop(columns=[t])
                if t in volume_df.columns:
                    volume_df = volume_df.drop(columns=[t])
            price_df  = pd.concat([price_df, cl], axis=1)
            volume_df = pd.concat([volume_df, vo], axis=1)
        except Exception as e:
            print(f"  ⚠ 强制标的补全失败: {e}")

    print(f"  获取到 {price_df.shape[1]} 只股票 × {price_df.shape[0]} 天数据")
    validate_data_integrity(price_df, volume_df, "优化器数据")

    # ── 下载 VIX（用于四制度判断）────────────────────────────────
    vix_latest = float('nan')
    vix_series: pd.Series = pd.Series(dtype=float)
    try:
        end_   = pd.Timestamp.today()
        start_ = end_ - pd.Timedelta(days=int(DATA_YEARS * 365 * 1.1))
        vix_raw = yf.download("^VIX", start=start_, end=end_,
                               auto_adjust=False, progress=False)
        if not vix_raw.empty:
            _cl = (vix_raw["Close"] if "Close" in vix_raw.columns
                   else vix_raw.iloc[:, 0])
            if isinstance(_cl, pd.DataFrame):
                _cl = _cl.iloc[:, 0]
            _cl.index = pd.to_datetime(_cl.index).tz_localize(None)
            vix_series  = _cl.dropna()
            vix_latest  = float(vix_series.iloc[-1]) if len(vix_series) else float('nan')
            print(f"  VIX 最新值: {vix_latest:.1f}")
    except Exception as e:
        print(f"  ⚠ VIX 下载失败: {e}")

    # ── RSP 广度 Z-score（预热缓存，后续 w_ensemble 直接复用；此处打印供日志）─
    _rsp_bz = float("nan")
    try:
        from strategies_v2 import _get_rsp_breadth_z as _rsp_fn
        _rsp_bz = _rsp_fn()
        if not np.isnan(_rsp_bz):
            _desc = "正常" if _rsp_bz >= RSP_BREADTH_EXIT_Z else "过窄 ⚠ 触发防御调节"
            print(f"  RSP 广度 Z: {_rsp_bz:+.2f}  市场广度：{_desc}")
    except Exception:
        pass

    # VIX 下载失败时，从最近一次历史快照中取上一个已知值
    if np.isnan(vix_latest):
        try:
            snap_files = sorted(
                f for f in os.listdir(HISTORY_DIR)
                if f.endswith(".json") and f[0].isdigit()
            )
            for snap in reversed(snap_files):
                with open(os.path.join(HISTORY_DIR, snap), encoding="utf-8") as _f:
                    _prev = json.load(_f)
                if _prev.get("vix") is not None:
                    vix_latest = float(_prev["vix"])
                    print(f"  VIX 回退至上次已知值: {vix_latest:.1f}（来自 {snap}）")
                    break
        except Exception as _e:
            print(f"  ⚠ VIX 回退读取失败: {_e}")

    # 3. 流动性过滤 + 三因子筛选
    print(f"\n[3/5] 流动性过滤 + 三因子筛选 TOP {TOP_N}...")
    top_codes, scores_df = screen_stocks_v2(price_df, volume_df, TOP_N, rf_daily)
    for t in FORCE_INCLUDE:
        if t in price_df.columns and t not in top_codes:
            top_codes.append(t)
    price_sel = price_df[top_codes].ffill().dropna(axis=1, thresh=MIN_DATA_DAYS)
    top_codes = price_sel.columns.tolist()
    print(f"  入选 {len(top_codes)} 只: "
          f"{', '.join(top_codes[:10])}{'...' if len(top_codes) > 10 else ''}")

    # 注入现金
    rng = np.random.default_rng(42)
    cash_rets = rf_daily + rng.normal(0, CASH_VOL, len(price_sel))
    price_sel = price_sel.copy()
    price_sel[CASH_COL] = 100.0 * np.cumprod(1.0 + cash_rets)
    top_codes = top_codes + [CASH_COL]

    # ffill：中间/尾部缺口向前填充（停牌等），无前视偏差
    # 不使用 bfill：新上市股票上市前 NaN 经 pct_change 后以 0.0 填充，
    # 避免用首日价格反向插值（bfill）造成虚假低波动估计
    all_returns = price_sel.ffill().pct_change().iloc[1:].fillna(0.0)
    opt_returns = all_returns.iloc[-LOOKBACK_DAYS:]

    # 4. 制度判断（四制度：bull_lv/bull_hv/bear_lv/bear_hv）
    spy_px    = float('nan')
    ma200_px  = float('nan')
    confirmed = True
    _valid_regimes = set(_REGIME_LABELS.keys())
    if force_regime in _valid_regimes:
        regime = force_regime
        if "SPY" in price_df.columns:
            spy_close = price_df["SPY"].dropna()
            spy_px    = float(spy_close.iloc[-1])
            ma200_px  = float(spy_close.tail(200).mean())
        vix_s = f"  VIX={vix_latest:.1f}" if not np.isnan(vix_latest) else ""
        print(f"\n[4/5] 制度判断: {_REGIME_LABELS.get(regime, regime)}{vix_s}"
              f"  ⚠ 强制覆盖（--{regime}）")
    elif "SPY" in price_df.columns:
        spy_close = price_df["SPY"].dropna()
        regime, spy_px, ma200_px, confirmed = get_regime_confirmed(
            spy_close, REGIME_CONFIRM_DAYS,
            vix_series=vix_series if len(vix_series) else None)
        conf_tag = "" if confirmed else "  （信号混合，取最新日）"
        vix_s = f"  VIX={vix_latest:.1f}" if not np.isnan(vix_latest) else ""
        print(f"\n[4/5] 制度判断: {_REGIME_LABELS.get(regime, regime)}"
              f"  SPY={spy_px:.2f}  MA200={ma200_px:.2f}{vix_s}"
              f"  偏离={spy_px/ma200_px-1:+.2%}{conf_tag}")
    else:
        regime = 'bull_lv' if not np.isnan(vix_latest) else 'bull'
        print(f"\n[4/5] 制度判断: {_REGIME_LABELS.get(regime, regime)}"
              f"  （无SPY数据，默认）")

    # ── 制度切换检测 ──────────────────────────────────────────────────
    # 使用 bull/bear 基础制度比较（忽略 lv/hv 后缀），避免 VIX 波动触发误报
    def _base_regime(r: str) -> str:
        return 'bull' if str(r).startswith('bull') else 'bear'

    prev_regime = prev_result.get("regime") if prev_result else None
    regime_switched = (prev_regime is not None
                       and _base_regime(prev_regime) != _base_regime(regime)
                       and force_regime is None)
    if regime_switched:
        _handle_regime_switch(prev_regime, regime, spy_px, ma200_px,
                              confirmed, REGIME_CONFIRM_DAYS)

    # ── 调仓信号 ─────────────────────────────────────────────────────
    today_str = today.strftime("%Y-%m-%d")
    rebal_signal, td_since_rebal = _compute_rebal_signal(
        regime          = regime,
        regime_switched = regime_switched,
        rebal_state     = rebal_state,
        price_df        = price_df,
        today_str       = today_str,
    )

    # 5. 12种策略优化
    print(f"\n[5/5] 运行 {len(STRATEGIES_V2)} 个策略...")
    all_weights: dict = {}
    tickers_list = list(opt_returns.columns)
    current_date = opt_returns.index[-1]
    current_historical_slice = opt_returns.loc[:current_date]
    for name, fn in STRATEGIES_V2.items():
        try:
            w = fn(returns=opt_returns, rf_daily=rf_daily, historical_data=current_historical_slice,
                   price_df=price_sel, tickers=tickers_list)
        except Exception as e:
            print(f"  ⚠ {name} 失败: {e}")
            n = opt_returns.shape[1]
            w = np.ones(n) / n
        # Fix 6：先集群压仓（保证比例正确），再 trim（按压仓后权重大小决定取舍）
        w = apply_cluster_caps(w, tickers_list)
        all_weights[name] = trim_weights(w, MAX_HOLDINGS)

    prev_cb = prev_result.get("cb_triggered", False) if prev_result else False
    (final_w, ensemble_breakdown, composite, scores_raw, momentum_ic,
     realized_vol, vol_scale, port_dd, cb_triggered) = build_final_weights(
        all_weights, all_returns, top_codes, regime, rf_daily,
        regime_switched=regime_switched, prev_cb=prev_cb)
    if cb_triggered:
        print(f"  ⚠ 回撤熔断触发！当前回撤={port_dd:.1%}（阈值{DD_THRESHOLD:.0%}）"
              f"  股票仓位已减半")

    # 成本估算
    prev_pos = prev_result.get("positions", {}) if prev_result else {}
    old_w    = np.array([prev_pos.get(t, 0.0) for t in top_codes])
    cost_bps = estimate_cost_bps(final_w, old_w, top_codes)

    # Top3 数据（取 ensemble_breakdown 中 blend_weight 最高的前3个策略）
    top3_names = [b["name"] for b in ensemble_breakdown[:3]]
    top3_data  = []
    for b in ensemble_breakdown[:3]:
        name = b["name"]
        w    = all_weights[name]
        top3_data.append({
            "name":         name,
            "weights":      w,
            "positions":    {top_codes[j]: round(float(w[j]), 6)
                             for j in range(len(top_codes)) if w[j] >= 0.001},
            "sharpe":       scores_raw[name]["平均夏普"],
            "drawdown":     scores_raw[name]["平均回撤"],
            "annual":       scores_raw[name]["平均年化"],
            "score":        composite[name],
            "boost":        b["boost"],
            "blend_weight": b["blend_weight"],
        })

    # 最终仓位字典
    final_positions = {
        top_codes[i]: round(float(final_w[i]), 6)
        for i in range(len(top_codes)) if final_w[i] >= 0.001
    }

    # ── 仓位漂移检测（仅在 watch 时补判）────────────────────────────
    drift_turnover = 0.0
    if rebal_signal == "watch" and rebal_state and rebal_state.get("last_positions"):
        last_pos   = rebal_state["last_positions"]
        all_tkrs   = set(final_positions) | set(last_pos)
        drift_turnover = sum(
            abs(final_positions.get(t, 0.0) - last_pos.get(t, 0.0))
            for t in all_tkrs
        ) / 2
        if drift_turnover >= REBAL_DRIFT_THRESHOLD:
            rebal_signal = "drift"
            print(f"  🔄 仓位漂移触发：单边换手率 {drift_turnover:.1%}"
                  f" ≥ 阈值 {REBAL_DRIFT_THRESHOLD:.0%}，建议调仓")

    # 输出
    print_v2_output(
        final_w           = final_w,
        top_codes         = top_codes,
        composite         = composite,
        scores_raw        = scores_raw,
        regime            = regime,
        cost_bps          = cost_bps,
        top3_data         = top3_data,
        ensemble_breakdown= ensemble_breakdown,
        prev_result       = prev_result,
        vix_latest        = vix_latest,
        vol_scale         = vol_scale,
        realized_vol      = realized_vol,
        port_dd           = port_dd,
        cb_triggered      = cb_triggered,
        rebal_signal      = rebal_signal,
        td_since_rebal    = td_since_rebal,
    )

    # 预算过滤（budget > 0 时输出；传 0 可跳过）
    if budget:
        latest_prices = price_sel.ffill().iloc[-1]
        _print_budget_section(final_positions, latest_prices, budget)

    # 构建全策略仓位字典（供 daily_record.py 使用）
    all_strat_positions = {
        name: dict(zip(top_codes, w.tolist()))
        for name, w in all_weights.items()
    }

    # 保存
    saved = _save_v2(
        positions          = final_positions,
        scores_raw         = scores_raw,
        composite          = composite,
        top3_data          = top3_data,
        regime             = regime,
        cost_bps           = cost_bps,
        ensemble_breakdown = ensemble_breakdown,
        vix                = vix_latest,
        vol_scale          = vol_scale,
        port_drawdown      = port_dd,
        cb_triggered       = cb_triggered,
        all_strategies     = all_strat_positions,
        rebal_signal       = rebal_signal,
        td_since_rebal     = td_since_rebal,
        momentum_ic        = momentum_ic,
        rsp_breadth_z      = _rsp_bz if not np.isnan(_rsp_bz) else float('nan'),
        momentum_cooldown  = regime_switched,
    )
    print(f"\n  结果已保存至 run_history_v2/{os.path.basename(saved)}")

    # ── 调仓信号触发时更新状态 ──────────────────────────────────────
    if rebal_signal in ("regime_switch", "monthly", "drift"):
        if rebal_signal == "drift" and rebal_state:
            # drift 不重置基准日期：让 monthly 计数器继续从上次主动调仓日起累积
            # last_positions 更新为本次执行后的仓位，供明天漂移检测用
            save_date      = rebal_state.get("last_rebal_date", today_str)
            save_positions = final_positions
        else:
            save_date      = today_str
            save_positions = final_positions
        _save_rebal_state(save_date, rebal_signal, regime, td_since_rebal,
                          positions=save_positions)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Futu Portfolio Optimizer V2")
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--bear",    action="store_true", help="强制熊市（自动选低/高波子制度）")
    grp.add_argument("--bull",    action="store_true", help="强制牛市（自动选低/高波子制度）")
    grp.add_argument("--bear_lv", action="store_true", help="强制熊市低波")
    grp.add_argument("--bear_hv", action="store_true", help="强制熊市高波（极度防御）")
    grp.add_argument("--bull_lv", action="store_true", help="强制牛市低波（进攻）")
    grp.add_argument("--bull_hv", action="store_true", help="强制牛市高波（防守进攻）")
    ap.add_argument("--budget",   type=float, default=30000,
                    help="预算（USD），显示该预算下可执行的手/股数及仓位。默认 30000，传 0 则不显示")
    args  = ap.parse_args()
    force = (
        "bear_lv" if args.bear_lv else
        "bear_hv" if args.bear_hv else
        "bull_lv" if args.bull_lv else
        "bull_hv" if args.bull_hv else
        "bear"    if args.bear    else
        "bull"    if args.bull    else None
    )
    run_v2(force_regime=force, budget=args.budget)
