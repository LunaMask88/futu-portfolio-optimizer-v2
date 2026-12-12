"""
Futu Portfolio Optimizer V2 — 7种策略
========================================
6 个基础策略 + 1 个制度自适应集成元策略。
改动：
  1. _make_bounds() 按 OTC 状态动态设置上限（主板10%，OTC 5%）
  2. _opt() 新增 tickers 参数，调用 _make_bounds
  3. 新增 blend_strategies() Top-K softmax 混合
  4. 新增 w_ensemble() 制度自适应集成（第7种策略）
"""

import time as _time
import numpy as np
import pandas as pd
from scipy.optimize import minimize, linprog
from scipy.cluster.hierarchy import linkage, to_tree, fcluster
from scipy.spatial.distance import squareform

from config_v2 import (
    MIN_WEIGHT, MAX_WEIGHT_V2, MAX_WEIGHT_OTC,
    PRED_WINDOW, BLEND_ALPHA, LOOKBACK_DAYS,
    CASH_COL, OTC_TICKERS, GOLD_TICKERS,
    GOLD_CLUSTER_MAX, OTC_CLUSTER_MAX, HK_CLUSTER_MAX,
    CYCLIC_PERIODS,
    CYCLIC_RIDGE_ALPHA,
    CYCLIC_EXP_HALFLIFE,
    RANK_W_SHARPE, RANK_W_ANNUAL, RANK_W_DRAWDOWN,
    REGIME_BOOST, REGIME_MA_DAYS,
    VIX_THRESH_BULL, VIX_THRESH_BEAR,
    MAX_HOLDINGS, VOL_TARGET, VOL_SCALE_MIN,
    HK_MARKET_CAP_WEIGHT, OTC_MARKET_CAP_WEIGHT, HOLDING_BUFFER_RANK,
    EWMA_HALFLIFE,
    RPW_ROLL_WIN, RPW_STATIC_BLEND, RPW_BOOST_MIN, RPW_BOOST_MAX,
    MOM_BLEND_SHORT,
    WF_MIN_REGIME_DAYS, WF_BOOST_MIN, WF_BOOST_MAX, WF_BOOST_STATIC_BLEND,
    RSP_ROLL_WIN, RSP_ZSCORE_WIN, RSP_BREADTH_EXIT_Z,
    RSP_OFFENSIV_MULT, RSP_DEFENSIV_MULT,
)

# ── VIX 实时缓存（生产环境：w_ensemble 无外部传入时自动下载）──────────────
_vix_cache: dict = {}   # {"val": float, "ts": float}

# ── RSP 广度 Z-score 缓存（第4层 boost 调节，60分钟一次）────────────────────
_rsp_cache: dict = {}   # {"z": float, "ts": float}


def _get_rsp_breadth_z() -> float:
    """
    RSP（等权 S&P 500）vs SPY 滚动63日相对收益 Z-score，模块级缓存60分钟。
    返回 nan 时层4自动退化为无调节（breadth_mult 全为1.0）。
    """
    now = _time.time()
    if _rsp_cache.get("ts", 0) > now - 3600 and "z" in _rsp_cache:
        return float(_rsp_cache["z"])
    try:
        import yfinance as yf
        need = RSP_ZSCORE_WIN + RSP_ROLL_WIN + 30
        df = yf.download(["RSP", "SPY"], period=f"{need}d",
                         auto_adjust=True, progress=False)
        cl = df["Close"] if isinstance(df.columns, pd.MultiIndex) else df
        rsp_r = cl["RSP"].dropna().pct_change()
        spy_r = cl["SPY"].dropna().pct_change()
        common = rsp_r.index.intersection(spy_r.index)
        rsp_r, spy_r = rsp_r.loc[common].dropna(), spy_r.loc[common].dropna()

        def _roll(s, w):
            return (1 + s).rolling(w).apply(np.prod, raw=True) - 1

        spread = (_roll(rsp_r, RSP_ROLL_WIN) - _roll(spy_r, RSP_ROLL_WIN)).dropna()
        if len(spread) < RSP_ZSCORE_WIN // 2:
            return float("nan")
        mu = spread.rolling(RSP_ZSCORE_WIN, min_periods=RSP_ZSCORE_WIN // 2).mean()
        sd = spread.rolling(RSP_ZSCORE_WIN, min_periods=RSP_ZSCORE_WIN // 2).std()
        z = float(((spread - mu) / (sd + 1e-8)).iloc[-1])
        _rsp_cache.update({"z": z, "ts": now})
        return z
    except Exception:
        return float("nan")


def _get_vix_now() -> float:
    """
    获取最新 VIX 收盘价，模块级缓存 60 分钟。
    用于生产环境（daily_record.py 未传 vix_series 时的兜底）。
    """
    now = _time.time()
    if _vix_cache.get("ts", 0) > now - 3600 and "val" in _vix_cache:
        return float(_vix_cache["val"])
    try:
        import yfinance as yf
        v = yf.download("^VIX", period="5d", auto_adjust=False, progress=False)
        if isinstance(v.columns, pd.MultiIndex):
            v.columns = v.columns.get_level_values(0)
        val = float(v["Close"].squeeze().dropna().iloc[-1])
        _vix_cache.update({"val": val, "ts": now})
        return val
    except Exception:
        return float("nan")


# ═══════════════════════════════════════════════════════════════════
#  辅助：Fourier 周期预测斜率
# ═══════════════════════════════════════════════════════════════════

def _fit_cyclic_slope(px: np.ndarray,
                      periods:  tuple = CYCLIC_PERIODS,
                      alpha:    float = CYCLIC_RIDGE_ALPHA,
                      halflife: int   = CYCLIC_EXP_HALFLIFE) -> float:
    """
    Ridge 正则化 Fourier 拟合 + 指数时间加权。

    目标函数：min ||W(y - Xβ)||² + α||β||²
      W = diag(exp(-(n-1-t) / halflife))   近期样本权重更高
      α = ridge 惩罚系数                   压制拟合不足的周期分量

    只拟合 T_k < n/2 的周期（至少 2 个完整周期）。
    n < 20 时返回 0.0。
    """
    n = len(px)
    if n < 20:
        return 0.0
    t  = np.arange(n, dtype=float)
    lp = np.log(px.astype(float))

    valid = [T for T in periods if T < n / 2]
    cols  = [np.ones(n), t]
    for T in valid:
        cols.append(np.sin(2.0 * np.pi * t / T))
        cols.append(np.cos(2.0 * np.pi * t / T))
    X = np.column_stack(cols)          # shape (n, 2 + 2*len(valid))

    # 指数时间权重：最近一天权重=1，往前每 halflife 天衰减至 1/e
    w = np.exp(-(n - 1 - t) / halflife)

    # Weighted Ridge：(X'WX + αI)β = X'Wy，其中 W = diag(w)
    # 等价于在加权最小二乘基础上加 L2 惩罚
    XW  = X * w[:, None]              # shape (n, p)，广播乘权重
    A   = XW.T @ X                    # X'WX
    np.fill_diagonal(A, A.diagonal() + alpha)   # 加 αI（Ridge）
    b   = XW.T @ lp                   # X'Wy

    try:
        coeffs = np.linalg.solve(A, b)
    except np.linalg.LinAlgError:
        return 0.0

    # 瞬时导数在最后一点 t = n-1
    t_last = float(n - 1)
    slope  = coeffs[1]
    for i, T in enumerate(valid):
        c_k = coeffs[2 + 2 * i]
        d_k = coeffs[2 + 2 * i + 1]
        slope += (2.0 * np.pi / T) * c_k * np.cos(2.0 * np.pi * t_last / T)
        slope -= (2.0 * np.pi / T) * d_k * np.sin(2.0 * np.pi * t_last / T)

    return float(slope)


# ═══════════════════════════════════════════════════════════════════
#  辅助：动态 bounds（OTC 上限 5%，主板 10%）
# ═══════════════════════════════════════════════════════════════════

def _make_bounds(tickers: list) -> list:
    """按 OTC 状态生成每只股票的 (min, max) bounds。"""
    return [
        (MIN_WEIGHT,
         MAX_WEIGHT_OTC if t in OTC_TICKERS else MAX_WEIGHT_V2)
        for t in tickers
    ]


def _opt(obj_fn, n: int, tickers: list) -> np.ndarray:
    """带动态 bounds 的 SLSQP 优化器。"""
    bounds = _make_bounds(tickers)
    res = minimize(
        obj_fn, np.ones(n) / n, method='SLSQP',
        bounds=bounds,
        constraints=[{'type': 'eq', 'fun': lambda w: w.sum() - 1}],
        options={'maxiter': 1000, 'ftol': 1e-10},
    )
    if res.success:
        return res.x
    # 回退：等权后按 bounds 裁剪
    w = np.ones(n) / n
    hi = np.array([b[1] for b in bounds])
    w = np.clip(w, MIN_WEIGHT, hi)
    return w / w.sum()


# ═══════════════════════════════════════════════════════════════════
#  辅助：EWMA 协方差矩阵
# ═══════════════════════════════════════════════════════════════════

def _cov_ewma(returns: pd.DataFrame, halflife: int = EWMA_HALFLIFE) -> np.ndarray:
    """指数加权协方差矩阵（halflife 默认 63 交易日 ≈ 3 个月）。

    近期数据权重按指数衰减：w_t ∝ λ^(T-1-t)，λ = exp(-1/halflife)。
    相比等权样本协方差，对相关性结构变化的感知速度约 3× 更快，
    同时保留足够历史避免单日事件过拟合。
    """
    T = len(returns)
    lam = np.exp(-1.0 / halflife)
    # 下标 0=最旧，T-1=最新；最新权重最大
    raw_w = lam ** np.arange(T - 1, -1, -1)   # shape (T,)
    w = raw_w / raw_w.sum()
    X = returns.values                          # shape (T, n)
    mu = (X * w[:, None]).sum(axis=0)          # 加权均值
    X_c = X - mu                                # 去均值
    return (X_c * w[:, None]).T @ X_c          # 加权外积，shape (n, n)


# ═══════════════════════════════════════════════════════════════════
#  12 种策略函数（接口：returns, rf_daily, price_df, tickers, **_）
# ═══════════════════════════════════════════════════════════════════

def w_equal(returns, tickers, **_) -> np.ndarray:
    n = returns.shape[1]
    return np.ones(n) / n


def w_max_sharpe(returns, rf_daily, tickers, **_) -> np.ndarray:
    mu, cov, n = returns.mean().values, _cov_ewma(returns), returns.shape[1]
    return _opt(
        lambda w: -(w @ mu - rf_daily) / (np.sqrt(w @ cov @ w) + 1e-10),
        n, tickers,
    )


def w_min_vol(returns, tickers, **_) -> np.ndarray:
    cov, n = _cov_ewma(returns), returns.shape[1]
    return _opt(lambda w: np.sqrt(w @ cov @ w), n, tickers)


def w_risk_parity(returns, tickers, **_) -> np.ndarray:
    cov, n = _cov_ewma(returns), returns.shape[1]
    bounds = _make_bounds(tickers)

    def obj(w):
        pv = w @ cov @ w
        rc = w * (cov @ w) / (pv + 1e-12)   # 正则化防极端权重时 pv → 0
        return np.sum((rc - 1 / n) ** 2)

    res = minimize(
        obj, np.ones(n) / n, method='SLSQP',
        bounds=[(1e-4, b[1]) for b in bounds],
        constraints=[{'type': 'eq', 'fun': lambda w: w.sum() - 1}],
        options={'maxiter': 2000, 'ftol': 1e-12},
    )
    w = res.x if res.success else np.ones(n) / n
    hi = np.array([b[1] for b in bounds])
    w = np.clip(w, MIN_WEIGHT, hi)
    return w / w.sum()


def w_predicted(returns, rf_daily, price_df, tickers, **_) -> np.ndarray:
    hist_mu = returns.mean().values
    preds   = {}
    for code in price_df.columns:
        px = price_df[code].dropna().iloc[-PRED_WINDOW:]
        if len(px) >= 20:
            lp = np.log(px.values.astype(float))
            slope, _ = np.polyfit(np.arange(len(lp)), lp, 1)
            preds[code] = slope
        else:
            preds[code] = 0.0
    pred_mu = pd.Series(preds).reindex(returns.columns).fillna(0).values
    blended = (1 - BLEND_ALPHA) * hist_mu + BLEND_ALPHA * pred_mu
    cov, n  = _cov_ewma(returns), len(blended)
    return _opt(
        lambda w: -(w @ blended - rf_daily) / (np.sqrt(w @ cov @ w) + 1e-10),
        n, tickers,
    )


def w_hrp(returns, tickers, **_) -> np.ndarray:
    """层次风险平价（HRP，López de Prado 2016）"""
    cov  = _cov_ewma(returns)
    vol  = np.sqrt(np.diag(cov))
    corr = cov / (np.outer(vol, vol) + 1e-10)
    corr = (corr + corr.T) / 2          # 浮点除法可能引入微小不对称，强制对称化
    np.fill_diagonal(corr, 1.0)
    corr = np.clip(corr, -1.0, 1.0)
    n    = cov.shape[0]

    dist = np.sqrt(np.clip((1 - corr) / 2, 0, 1))
    dist = (dist + dist.T) / 2          # 保证 squareform 要求的对称性
    np.fill_diagonal(dist, 0)
    link = linkage(squareform(dist), method='single')

    def _get_leaves(node):
        return [node.id] if node.is_leaf() else (
            _get_leaves(node.left) + _get_leaves(node.right))
    sort_ix = _get_leaves(to_tree(link))

    def _cluster_var(items):
        sub = cov[np.ix_(items, items)]
        iv  = 1.0 / (np.diag(sub) + 1e-8)   # 正则化防止极低波动资产权重爆炸
        iv /= iv.sum()
        return float(iv @ sub @ iv)

    weights  = np.ones(n)
    clusters = [sort_ix]
    while clusters:
        bisected = []
        for c in clusters:
            if len(c) > 1:
                mid = len(c) // 2
                bisected.append(c[:mid])
                bisected.append(c[mid:])
        for i in range(0, len(bisected) - 1, 2):
            left, right = bisected[i], bisected[i + 1]
            v0, v1 = _cluster_var(left), _cluster_var(right)
            alpha  = 1 - v0 / (v0 + v1)
            weights[left]  *= alpha
            weights[right] *= (1 - alpha)
        clusters = [c for c in bisected if len(c) > 1]

    w = weights / weights.sum()
    hi = np.array([MAX_WEIGHT_OTC if t in OTC_TICKERS else MAX_WEIGHT_V2
                   for t in tickers])
    w = np.clip(w, MIN_WEIGHT, hi)
    return w / w.sum()


def w_cvar(returns, tickers, alpha: float = 0.95, **_) -> np.ndarray:
    """CVaR 最小化（Rockafellar & Uryasev 2000）"""
    bounds_wt = _make_bounds(tickers)
    R      = returns.values
    T, n   = R.shape
    coef_z = 1.0 / (T * (1 - alpha))

    c = np.concatenate([np.zeros(n), [1.0], np.full(T, coef_z)])

    A_ub = np.zeros((T, n + 1 + T))
    A_ub[:, :n]  = -R
    A_ub[:, n]   = -1.0
    A_ub[np.arange(T), n + 1 + np.arange(T)] = -1.0
    b_ub = np.zeros(T)

    A_eq        = np.zeros((1, n + 1 + T))
    A_eq[0, :n] = 1.0
    b_eq        = [1.0]

    bounds = bounds_wt + [(None, None)] + [(0, None)] * T

    res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq,
                  bounds=bounds, method='highs')
    if res.success:
        hi = np.array([b[1] for b in bounds_wt])
        w  = np.clip(res.x[:n], MIN_WEIGHT, hi)
        return w / w.sum()
    print("  ⚠ CVaR 优化未收敛，回退等权重")
    return np.ones(n) / n


def w_max_div(returns, tickers, **_) -> np.ndarray:
    """最大分散化（Choueifnat & Maillard 2008）"""
    cov = _cov_ewma(returns)
    vol = np.sqrt(np.diag(cov))
    n   = len(vol)

    def neg_dr(w):
        port_vol = np.sqrt(w @ cov @ w)
        return -(w @ vol) / (port_vol + 1e-10)

    return _opt(neg_dr, n, tickers)


def w_div_predicted(returns, rf_daily, price_df, tickers, **_) -> np.ndarray:
    """分散增强 — 最大分散化 × Fourier 周期预测联合目标"""
    hist_mu = returns.mean().values
    preds   = {}
    for code in price_df.columns:
        if code == CASH_COL:
            preds[code] = 0.0
            continue
        px = price_df[code].dropna()   # 使用全部可用历史（长周期需要更多数据）
        preds[code] = _fit_cyclic_slope(px.values)
    pred_mu = pd.Series(preds).reindex(returns.columns).fillna(0).values
    blended = (1 - BLEND_ALPHA) * hist_mu + BLEND_ALPHA * pred_mu
    cov = _cov_ewma(returns)
    vol = np.sqrt(np.diag(cov))
    n   = len(vol)
    GAMMA = 0.3

    def neg_combined(w):
        port_vol = np.sqrt(w @ cov @ w) + 1e-10
        dr       = (w @ vol) / port_vol
        ann_sr   = (w @ blended - rf_daily) / port_vol * np.sqrt(252)
        return -(dr + GAMMA * ann_sr)

    return _opt(neg_combined, n, tickers)


# ─── 新策略 1：收缩最大分散化 ────────────────────────────────────────

def w_max_div_shrink(returns, tickers, **_) -> np.ndarray:
    """收缩最大分散化 — Ledoit-Wolf 常相关系数压缩协方差

    用常相关系数矩阵作为压缩目标，把离群相关系数向均值拉近，
    减少样本协方差估计噪音，提升 OOS 稳定性。

    压缩系数：α = (n+2)/(T+n+2)，约 11%（T=252，n≈30）
    """
    S = _cov_ewma(returns)
    n, T = S.shape[0], len(returns)

    vol     = np.sqrt(np.diag(S))
    corr    = S / (np.outer(vol, vol) + 1e-10)
    avg_rho = float(np.clip(
        (corr.sum() - n) / max(n * (n - 1), 1), -1.0, 1.0
    ))

    T_mat = avg_rho * np.outer(vol, vol)
    np.fill_diagonal(T_mat, np.diag(S))

    alpha_lw = min(1.0, max(0.0, (n + 2) / (T + n + 2)))
    S_sh     = (1 - alpha_lw) * S + alpha_lw * T_mat
    vol_sh   = np.sqrt(np.diag(S_sh))

    def neg_dr(w):
        return -(w @ vol_sh) / (np.sqrt(w @ S_sh @ w) + 1e-10)

    return _opt(neg_dr, n, tickers)


# ─── 新策略 2：层次分散化 ────────────────────────────────────────────

def w_hier_div(returns, tickers, **_) -> np.ndarray:
    """层次分散化 — Ward 聚类内 max-div + 集群间逆波动率加权

    结合 HRP 的聚类鲁棒性与最大分散化的分散目标：
      1. Ward 层次聚类 → N_CL 个集群（N_CL = min(4, n//5)）
      2. 集群内：SLSQP 求解 max-div 子问题
      3. 集群间：逆波动率归一化权重
    """
    cov  = _cov_ewma(returns)
    vol  = np.sqrt(np.diag(cov))
    corr = cov / (np.outer(vol, vol) + 1e-10)
    corr = (corr + corr.T) / 2          # 强制对称化防 squareform 异常
    np.fill_diagonal(corr, 1.0)
    corr = np.clip(corr, -1.0, 1.0)
    n    = cov.shape[0]

    dist = np.sqrt(np.clip((1 - corr) / 2, 0, 1))
    dist = (dist + dist.T) / 2
    np.fill_diagonal(dist, 0)
    n_cl   = min(4, max(2, n // 5))
    link   = linkage(squareform(dist), method='ward')
    labels = fcluster(link, t=n_cl, criterion='maxclust')

    w_final = np.zeros(n)
    c_vols, c_info = [], []

    for k in range(1, n_cl + 1):
        idx = np.where(labels == k)[0]
        if len(idx) == 0:
            continue
        sc = cov[np.ix_(idx, idx)]
        sv = np.sqrt(np.diag(sc))
        sn = len(idx)
        st = [tickers[i] for i in idx]

        if sn == 1:
            wi = np.ones(1)
        else:
            sb = [(MIN_WEIGHT,
                   MAX_WEIGHT_OTC if t in OTC_TICKERS else MAX_WEIGHT_V2)
                  for t in st]
            res = minimize(
                lambda w, s=sc, v=sv: -(w @ v) / (np.sqrt(w @ s @ w) + 1e-10),
                np.ones(sn) / sn, method='SLSQP', bounds=sb,
                constraints=[{'type': 'eq', 'fun': lambda w: w.sum() - 1}],
                options={'maxiter': 500, 'ftol': 1e-8})
            wi = res.x if res.success else np.ones(sn) / sn
            wi /= wi.sum()

        cv = float(np.sqrt(wi @ sc @ wi)) if sn > 1 else float(np.sqrt(sc[0, 0]))
        c_vols.append(cv)
        c_info.append((idx, wi))

    inv_v = 1.0 / (np.array(c_vols) + 1e-10)
    cw    = inv_v / inv_v.sum()
    for i, (idx, wi) in enumerate(c_info):
        w_final[idx] = cw[i] * wi

    hi = np.array([MAX_WEIGHT_OTC if t in OTC_TICKERS else MAX_WEIGHT_V2
                   for t in tickers])
    w_final = np.clip(w_final, MIN_WEIGHT, hi)
    return w_final / w_final.sum()


# ─── 新策略 3：反转分散化 ────────────────────────────────────────────

def w_contrarian_div(returns, rf_daily, tickers, **_) -> np.ndarray:
    """反转分散化 — 最大分散化 + 12 个月中期反转信号 (γ=0.10)

    矿业/工业/大宗商品股具有 1 年均值回归属性（过去跌的倾向涨）。
    在最大分散化目标基础上，叠加保守的反转倾向（GAMMA_C=0.10），
    在熊市/震荡市提升超额，趋势市拖累有限。
    """
    cov = _cov_ewma(returns)
    vol = np.sqrt(np.diag(cov))
    n   = len(vol)

    lookback   = min(252, len(returns))
    r_12m      = returns.iloc[-lookback:].sum().values
    contrarian = -r_12m
    cs = float(np.std(contrarian))
    if cs > 1e-10:
        contrarian = contrarian / cs

    GAMMA_C = 0.10

    def neg_combined(w):
        pv   = np.sqrt(w @ cov @ w) + 1e-10
        dr   = (w @ vol) / pv
        tilt = (w @ contrarian) / pv
        return -(dr + GAMMA_C * tilt)

    return _opt(neg_combined, n, tickers)


def _rolling_performance_boost(returns: pd.DataFrame,
                               names: list,
                               base_w: dict,
                               rf_daily: float,
                               roll_win: int = RPW_ROLL_WIN) -> dict:
    """RPW：基于最近 roll_win 天已实现夏普，动态计算各策略的 boost 系数。

    近期表现好的策略自动获得更高权重（最高 RPW_BOOST_MAX），
    表现差的策略被压制（最低 RPW_BOOST_MIN）。
    数据不足时返回全 1.0（不改变原逻辑）。
    """
    if len(returns) < roll_win:
        return {nm: 1.0 for nm in names}

    roll_rets = returns.iloc[-roll_win:]
    sharpes   = {}
    for nm in names:
        bw = base_w[nm]
        pr = pd.Series(roll_rets.values @ bw)
        sh = float((pr - rf_daily).mean()
                   / ((pr - rf_daily).std() + 1e-10) * np.sqrt(252))
        sharpes[nm] = sh

    vals = np.array([sharpes[nm] for nm in names], dtype=float)
    lo, hi = vals.min(), vals.max()
    if hi - lo < 0.1:
        # 各策略近期表现差距极小 → boost 无差异，返回全 1.0
        return {nm: 1.0 for nm in names}

    norm    = (vals - lo) / (hi - lo)   # [0, 1]
    boosted = RPW_BOOST_MIN + norm * (RPW_BOOST_MAX - RPW_BOOST_MIN)
    return dict(zip(names, boosted))


def _label_regimes_in_window(dates, price_df, vix_series=None) -> dict:
    """为窗口内每个交易日打因果制度标签（SPY 200MA × VIX），消除未定义函数报错。"""
    labels: dict = {}
    if price_df is None or 'SPY' not in price_df.columns:
        return {d: 'bull_lv' for d in dates}
    spy = price_df['SPY'].dropna()
    ma200 = spy.rolling(200, min_periods=50).mean()
    vix_med = None
    if vix_series is not None and len(vix_series) >= 3:
        vix_med = pd.Series(vix_series).rolling(3, min_periods=1).median()
    for d in dates:
        if d not in spy.index or pd.isna(ma200.get(d)):
            labels[d] = 'bull_lv'
            continue
        is_bull = float(spy.loc[d]) >= float(ma200.loc[d])
        vix_val = np.nan
        if vix_med is not None and d in vix_med.index:
            vix_val = float(vix_med.loc[d])
        if np.isnan(vix_val):
            labels[d] = 'bull' if is_bull else 'bear'
        elif is_bull:
            labels[d] = 'bull_lv' if vix_val < VIX_THRESH_BULL else 'bull_hv'
        else:
            labels[d] = 'bear_lv' if vix_val < VIX_THRESH_BEAR else 'bear_hv'
    return labels


def _momentum_ic_ir(returns: pd.DataFrame, tickers: list,
                    lookback: int = 63, horizon: int = 21) -> tuple:
    """计算训练窗内横截面动量的滚动 Rank-IC 均值与 IC-IR（严格因果，无前视偏差）。"""
    if returns is None or len(returns) < lookback + horizon + 20 or len(tickers) < 4:
        return np.nan, np.nan
    cols = [t for t in tickers if t in returns.columns]
    if len(cols) < 4:
        return np.nan, np.nan
    r = returns[cols]
    ics = []
    # 每隔 horizon 天采样一次非重叠截面，避免自相关高估 IC-IR
    for t in range(lookback, len(r) - horizon, horizon):
        past_ret = (1.0 + r.iloc[t - lookback:t]).prod() - 1.0
        fwd_ret  = (1.0 + r.iloc[t:t + horizon]).prod() - 1.0
        valid = past_ret.notna() & fwd_ret.notna()
        if valid.sum() >= 4:
            ic = past_ret[valid].corr(fwd_ret[valid], method="spearman")
            if pd.notna(ic):
                ics.append(float(ic))
    if len(ics) < 3:
        return np.nan, np.nan
    ic_arr = np.array(ics, dtype=float)
    ic_mean = float(np.mean(ic_arr))
    ic_std  = float(np.std(ic_arr, ddof=1))
    ic_ir   = ic_mean / (ic_std + 1e-8)
    return ic_mean, float(ic_ir)


def w_ensemble(returns, rf_daily, price_df, tickers, **kwargs) -> np.ndarray:
    """制度自适应集成 — 内部运行7个基础策略，按制度×综合评分 softmax 混合

    流程：
      1. 在当前训练窗口依次运行 7 个基础策略，得到各自权重
      2. 在 3 个评估窗口（63/126/252 天）计算夏普/年化/回撤百分位综合评分
      2b.[OPT-3] IS 窗口内按制度分组，计算各策略条件夏普 → 数据驱动 dynamic_boost
      3. 四制度检测：SPY 200MA（牛/熊）× VIX（高/低波）
         - vix_series 由调用方传入（回测）或模块级缓存自动获取（生产）
         - 无 VIX 时退回二制度 'bull'/'bear'（向后兼容）
      3.5.[OPT-2] 滚动 IC-IR 计算动量信号有效性 → ic_multiplier ∈ [0.3, 2.0]
      4. 三层融合 boost：
         层1 静态 REGIME_BOOST（先验基线）
         层2 IC-IR 乘数（仅动量策略，OPT-2）
         层3 条件夏普驱动 dynamic_boost（30%静态 + 70%数据，OPT-3）
         → 综合评分 × 融合boost → softmax → 加权混合
    """
    _base_fns = {
        "最大分散化":  w_max_div,
        "收缩最大分散": w_max_div_shrink,
        "HRP层次RP":   w_hrp,
        "风险平价":    w_risk_parity,
        "最小波动":    w_min_vol,
        "反转分散化":  w_contrarian_div,
        "横截面动量":  w_momentum_cs,
    }
    n = len(tickers)

    # ── 1. 计算各基础策略权重 ───────────────────────────────────────
    base_w: dict = {}
    for nm, fn in _base_fns.items():
        try:
            base_w[nm] = fn(returns=returns, rf_daily=rf_daily,
                            price_df=price_df, tickers=tickers)
        except Exception:
            base_w[nm] = np.ones(n) / n

    # ── 2. 训练期综合评分（严格样本外切分，消除前视偏差） ─────────
    T         = len(returns)
    eval_wins = [w for w in [63, 126, 252] if T >= w]
    names     = list(base_w.keys())
    # 对每个评估窗口 win，仅用评估窗之前的历史数据拟合权重，再在 [-win:] 上做样本外评估
    oos_w_by_win: dict = {}
    for win in eval_wins:
        if T - win >= 63:
            r_pre = returns.iloc[:-win]
            p_pre = price_df.loc[:r_pre.index[-1]] if price_df is not None else None
            oos_w_by_win[win] = {}
            for nm, fn in _base_fns.items():
                try:
                    oos_w_by_win[win][nm] = fn(
                        returns=r_pre, rf_daily=rf_daily,
                        price_df=p_pre, tickers=tickers
                    )
                except Exception:
                    oos_w_by_win[win][nm] = base_w[nm]
        else:
            oos_w_by_win[win] = base_w

    sharpes, annuals, draws = [], [], []
    for nm in names:
        sh_l, an_l, dd_l = [], [], []
        for win in eval_wins:
            bw_eval = oos_w_by_win[win][nm]
            pr  = pd.Series(returns.iloc[-win:].values @ bw_eval)
            cum = (1 + pr).cumprod()
            tot = float(cum.iloc[-1] - 1)
            ann = float((1 + tot) ** (252 / win) - 1)
            mdd = float(((cum - cum.cummax()) / cum.cummax()).min())
            sh  = float((pr - rf_daily).mean()
                        / ((pr - rf_daily).std() + 1e-10) * np.sqrt(252))
            sh_l.append(sh); an_l.append(ann); dd_l.append(mdd)
        sharpes.append(np.mean(sh_l) if sh_l else 0.0)
        annuals.append(np.mean(an_l) if an_l else 0.0)
        draws.append(np.mean(dd_l)   if dd_l else -0.5)

    def _scale(arr):
        """Min-Max 归一化到 [0,1]，与外层 _composite_score 保持一致。"""
        a = np.array(arr, dtype=float)
        lo, hi = np.nanmin(a), np.nanmax(a)
        if hi - lo < 1e-12:
            return np.full_like(a, 0.5)
        return np.nan_to_num((a - lo) / (hi - lo), nan=0.0)

    sp = _scale(sharpes)
    ap = _scale(annuals)
    dp = _scale([-d for d in draws])   # 回撤取负：值越大（回撤越小）得分越高
    composite = {
        nm: (RANK_W_SHARPE * sp[i]
             + RANK_W_ANNUAL * ap[i]
             + RANK_W_DRAWDOWN * dp[i])
        for i, nm in enumerate(names)
    }

    # ── 2b. OPT-3：IS 窗口内分制度计算各策略条件夏普 ────────────────
    # 对 IS 窗口内每天打制度标签，按制度分组计算各策略已实现日收益的夏普，
    # 归一化后得到数据驱动的 dynamic_boost，与静态 REGIME_BOOST 加权混合。
    _vix_kwarg = kwargs.get('vix_series')
    _regime_labels = _label_regimes_in_window(returns.index, price_df, _vix_kwarg)

    _conditional_sharpes: dict = {}   # {regime: {strategy: sharpe}}
    _ALL_REGIMES = ['bull_lv', 'bull_hv', 'bear_lv', 'bear_hv', 'bull', 'bear']
    for _r in _ALL_REGIMES:
        _r_dates = [d for d, lab in _regime_labels.items() if lab == _r]
        if len(_r_dates) < WF_MIN_REGIME_DAYS:
            continue
        _mask    = returns.index.isin(_r_dates)
        _cond_r  = returns[_mask]
        _r_sh: dict = {}
        for _nm in names:
            _bw = base_w[_nm]
            _pr = pd.Series(_cond_r.values @ _bw)
            if len(_pr) < 10:
                continue
            _sh = float((_pr - rf_daily).mean()
                        / ((_pr - rf_daily).std() + 1e-10) * np.sqrt(252))
            _r_sh[_nm] = _sh
        if _r_sh:
            _conditional_sharpes[_r] = _r_sh

    # ── 3. 四制度检测：SPY 200MA × VIX ──────────────────────────────
    # 默认 bull_lv（VIX 数据缺失时兜底）
    regime = 'bull_lv'
    if price_df is not None and 'SPY' in price_df.columns:
        spy = price_df['SPY'].dropna()
        if len(spy) >= REGIME_MA_DAYS:
            is_bull = float(spy.iloc[-1]) > float(spy.iloc[-REGIME_MA_DAYS:].mean())

            # VIX 获取优先级：① 调用方传入的历史序列（回测精确）
            #                  ② 模块缓存实时下载（生产兜底）
            vix_series = kwargs.get('vix_series')
            if vix_series is not None and len(vix_series) >= 3:
                vix_val = float(np.nanmedian(vix_series.iloc[-3:].values.ravel()))
            else:
                vix_val = _get_vix_now()

            if np.isnan(vix_val):
                # VIX 不可用 → 退回二制度（向后兼容）
                regime = 'bull' if is_bull else 'bear'
            elif is_bull:
                regime = 'bull_lv' if vix_val < VIX_THRESH_BULL else 'bull_hv'
            else:
                regime = 'bear_lv' if vix_val < VIX_THRESH_BEAR else 'bear_hv'

    # ── 3.5 OPT-2：IC-IR 动态调节动量 Boost ─────────────────────────
    # IC-IR 衡量动量信号当前是否有效，乘以静态 REGIME_BOOST 得到最终权重。
    # ic_multiplier ∈ [0.3, 2.0]，中性时为 1.0（不改变原逻辑）。
    ic_mean, ic_ir = _momentum_ic_ir(returns, tickers)
    if not np.isnan(ic_mean):
        ic_multiplier = float(np.clip(1.0 + 0.5 * ic_ir, 0.0, 2.0))
    else:
        ic_multiplier = 1.0   # 数据不足，保持原始 boost 不变

    # ── 4. 三层融合 boost → softmax → 加权混合 ───────────────────────
    # 层1：静态 REGIME_BOOST（手调先验，提供稳定基线）
    static_boost = REGIME_BOOST.get(regime, {nm: 1.0 for nm in composite})

    # 层2（OPT-2）：IC-IR 乘数仅作用于动量策略
    static_boost_ic = {
        nm: (b * ic_multiplier if nm == "横截面动量" else b)
        for nm, b in static_boost.items()
    }

    # 层3（OPT-3）：条件夏普驱动的动态 boost
    _cond_sh = _conditional_sharpes.get(regime, {})
    if len(_cond_sh) >= 2:
        _sh_vals = np.array([_cond_sh.get(nm, 0.0) for nm in names], dtype=float)
        _sh_lo, _sh_hi = _sh_vals.min(), _sh_vals.max()
        if _sh_hi - _sh_lo > 1e-10:
            _norm = (_sh_vals - _sh_lo) / (_sh_hi - _sh_lo)         # [0, 1]
            _dyn  = WF_BOOST_MIN + _norm * (WF_BOOST_MAX - WF_BOOST_MIN)
        else:
            _dyn  = np.ones(len(names))
        dynamic_boost = dict(zip(names, _dyn))
        # 加权混合：30% 静态（含IC-IR调整） + 70% 数据驱动条件夏普
        boost = {
            nm: (WF_BOOST_STATIC_BLEND       * static_boost_ic.get(nm, 1.0)
                 + (1 - WF_BOOST_STATIC_BLEND) * dynamic_boost.get(nm, 1.0))
            for nm in names
        }
    else:
        # IS 窗口内当前制度样本不足 → 退回静态+IC-IR
        boost = static_boost_ic

    # ── 层4：RSP 广度过滤（市场广度收窄 → 降进攻、升防御）──────────────────
    # 优先读调用方传入的 rsp_breadth_z（回测时可注入历史值），
    # 否则调用模块缓存实时下载（生产兜底）。
    _breadth_z = kwargs.get("rsp_breadth_z", _get_rsp_breadth_z())
    _OFFENSIVE = {"横截面动量", "最大分散化", "收缩最大分散", "反转分散化"}
    _DEFENSIVE = {"最小波动", "风险平价"}
    if not np.isnan(_breadth_z) and _breadth_z < RSP_BREADTH_EXIT_Z:
        _breadth_mult = {
            nm: (RSP_OFFENSIV_MULT if nm in _OFFENSIVE else
                 RSP_DEFENSIV_MULT if nm in _DEFENSIVE else 1.0)
            for nm in names
        }
    else:
        _breadth_mult = {nm: 1.0 for nm in names}

    adj    = np.array([composite[nm] * boost.get(nm, 1.0) * _breadth_mult.get(nm, 1.0)
                       for nm in names], dtype=float)
    adj   -= adj.max()
    bw_mix = np.exp(adj) / np.exp(adj).sum()
    w_blend = np.zeros(n)
    for i, nm in enumerate(names):
        w_blend += bw_mix[i] * base_w[nm]
    total = w_blend.sum()
    if total > 0:
        w_blend = w_blend / total
    # V3 组合层风控：市场暴露上限 → Top-35 缓冲截断至 MAX_HOLDINGS(25) → 单向波动率目标
    w_blend = _apply_market_caps(w_blend, tickers)
    w_blend = trim_weights_with_buffer(
        w_blend, tickers, max_holdings=MAX_HOLDINGS,
        buffer_rank=HOLDING_BUFFER_RANK,
        prev_holdings=kwargs.get("prev_holdings"),
    )
    w_blend = _apply_onesided_vol_target_vec(w_blend, returns, tickers)
    return w_blend


def w_predicted_multiscale(returns, rf_daily, price_df, tickers, **_) -> np.ndarray:
    """多尺度趋势预测（20/60/120 天三尺度 OLS 趋势均值）"""
    hist_mu = returns.mean().values
    scales  = [20, 60, 120]
    preds   = {}
    for code in price_df.columns:
        if code == CASH_COL:
            preds[code] = 0.0
            continue
        px = price_df[code].dropna()
        slopes = []
        for win in scales:
            seg = px.iloc[-win:]
            if len(seg) >= win // 2:
                lp = np.log(seg.values.astype(float))
                s, _ = np.polyfit(np.arange(len(lp)), lp, 1)
                slopes.append(s)
        preds[code] = float(np.mean(slopes)) if slopes else 0.0
    pred_mu = pd.Series(preds).reindex(returns.columns).fillna(0).values
    blended = (1 - BLEND_ALPHA) * hist_mu + BLEND_ALPHA * pred_mu
    cov, n  = _cov_ewma(returns), len(blended)
    return _opt(
        lambda w: -(w @ blended - rf_daily) / (np.sqrt(w @ cov @ w) + 1e-10),
        n, tickers,
    )


def _kalman_run(lp: np.ndarray, Q: np.ndarray, R: np.ndarray) -> tuple:
    F = np.array([[1.0, 1.0], [0.0, 1.0]])
    H = np.array([[1.0, 0.0]])
    x = np.array([lp[0], 0.0])
    P = np.diag([1.0, 0.01])
    for z in lp[1:]:
        x = F @ x
        P = F @ P @ F.T + Q
        S = float((H @ P @ H.T)[0, 0]) + R[0, 0]
        K = (P @ H.T) / S
        x = x + K.flatten() * (z - float(np.dot(H[0], x)))
        P = (np.eye(2) - np.outer(K.flatten(), H)) @ P
    return float(x[1]), float(P[1, 1])


def w_predicted_kalman(returns, rf_daily, price_df, tickers, **_) -> np.ndarray:
    """Kalman 滤波趋势（快慢双滤波 + 置信度加权 + 自相关自适应）"""
    hist_mu = returns.mean().values
    preds   = {}

    for code in price_df.columns:
        if code == CASH_COL:
            preds[code] = 0.0
            continue
        px = price_df[code].dropna().iloc[-LOOKBACK_DAYS:]
        if len(px) < 20:
            preds[code] = 0.0
            continue

        lp    = np.log(px.values.astype(float))
        r_var = max(float(np.var(np.diff(lp))), 1e-12)
        R     = np.array([[r_var]])

        acf   = float(pd.Series(np.diff(lp)).autocorr(lag=1))
        acf   = 0.0 if np.isnan(acf) else acf
        speed = float(np.clip(0.5 + acf, 0.1, 2.0))

        Q_fast = np.diag([r_var * 0.1, r_var / 30.0])
        Q_slow = np.diag([r_var * 0.1, r_var * 0.01 * speed])

        d_fast, v_fast = _kalman_run(lp, Q_fast, R)
        d_slow, v_slow = _kalman_run(lp, Q_slow, R)

        conf_fast = float(np.tanh(abs(d_fast) / (np.sqrt(v_fast) + 1e-10)))
        conf_slow = float(np.tanh(abs(d_slow) / (np.sqrt(v_slow) + 1e-10)))
        total_conf = conf_fast + conf_slow
        if total_conf < 1e-10:
            preds[code] = 0.0
            continue

        drift = (conf_fast * d_fast + conf_slow * d_slow) / total_conf
        if np.sign(d_fast) != np.sign(d_slow):
            drift *= 0.5
        preds[code] = drift

    pred_mu = pd.Series(preds).reindex(returns.columns).fillna(0).values
    ps = float(np.std(pred_mu))
    hs = float(np.std(hist_mu))
    if ps > 1e-10:
        pred_mu = pred_mu * (hs / ps)

    blended = (1 - BLEND_ALPHA) * hist_mu + BLEND_ALPHA * pred_mu
    cov, n  = _cov_ewma(returns), len(blended)
    return _opt(
        lambda w: -(w @ blended - rf_daily) / (np.sqrt(w @ cov @ w) + 1e-10),
        n, tickers,
    )


def w_predicted_tsmom(returns, rf_daily, tickers, **_) -> np.ndarray:
    """置信动量（TSMOM，Moskowitz et al. 2012）"""
    hist_mu  = returns.mean().values
    n        = returns.shape[1]
    pred_mu  = np.zeros(n)
    hist_252 = returns.iloc[-252:]
    for i, code in enumerate(returns.columns):
        if code == CASH_COL:
            continue
        r = hist_252[code].dropna()
        if len(r) < 20:
            continue
        excess     = r - rf_daily
        cum_excess = (1 + excess).prod() - 1
        ann_sharpe = excess.mean() / (excess.std() + 1e-10) * np.sqrt(252)
        pred_mu[i] = float(np.sign(cum_excess)) * abs(ann_sharpe)

    ps = float(np.std(pred_mu))
    hs = float(np.std(hist_mu))
    if ps > 1e-10:
        pred_mu = pred_mu * (hs / ps)

    blended = (1 - BLEND_ALPHA) * hist_mu + BLEND_ALPHA * pred_mu
    cov     = _cov_ewma(returns)
    return _opt(
        lambda w: -(w @ blended - rf_daily) / (np.sqrt(w @ cov @ w) + 1e-10),
        n, tickers,
    )


# ─── 新策略 4：横截面动量（12-1 月）────────────────────────────────

def w_momentum_cs(returns, tickers, **kwargs) -> np.ndarray:
    """V3 波动率调整横截面动量（12-1M / 6-1M，市场内标准化 + 港股/OTC 上限 + 换手缓冲）

    核心升级（解决 2026 实盘高波港股动量崩溃）：
      1. 跳过最近 21 个交易日（1 个月），规避短期反转噪音；
      2. 以 63 日实现波动率缩放（Risk-Adjusted Momentum），压制高波投机股冲榜；
      3. 美股 / 港股 / OTC 分别做市场内 Z-score 标准化，并对港股(≤25%)/OTC(≤10%)设仓位上限；
      4. 仅做多正动量领涨标的，并按 Top-35 缓冲区截断至 MAX_HOLDINGS。
    """
    n = returns.shape[1]
    T = len(returns)
    skip_win = min(21, max(0, T - 42))
    r_slice  = returns.iloc[:-skip_win] if skip_win > 0 else returns
    if len(r_slice) < 42:
        r_slice = returns

    w12   = min(231, len(r_slice))
    w6    = min(105, len(r_slice))
    vol_w = min(63, T)

    ret_12_1 = (1.0 + r_slice.iloc[-w12:]).prod().values - 1.0
    ret_6_1  = (1.0 + r_slice.iloc[-w6:]).prod().values - 1.0
    raw_mom  = 0.6 * ret_12_1 + 0.4 * ret_6_1

    vol = returns.iloc[-vol_w:].std().values * np.sqrt(252)
    vol = np.clip(np.nan_to_num(vol, nan=0.25), 0.12, 1.50)
    signal = np.nan_to_num(raw_mom / vol, nan=0.0)

    # 市场内独立 Z-score 标准化（避免高波港股挤占美股配额）
    z = np.zeros(n, dtype=float)
    markets = [_get_market_bucket(t) for t in tickers]
    for mkt in ("US", "HK", "OTC"):
        idx = [i for i, m in enumerate(markets) if m == mkt]
        if len(idx) >= 3:
            vals = signal[idx]
            sd = float(np.std(vals))
            z[idx] = (vals - float(np.mean(vals))) / (sd + 1e-8) if sd > 1e-8 else 0.0
        elif idx:
            z[idx] = 0.0

    valid_mask = np.array([t != CASH_COL for t in tickers], dtype=bool)
    z_pos = np.where(valid_mask & (z > 0), z, -5.0)
    exp_s = np.exp(np.clip(z_pos, -5.0, 4.0))
    exp_s[~valid_mask] = 0.0
    total_exp = exp_s.sum()
    if total_exp < 1e-10:
        w = np.where(valid_mask, 1.0 / max(1, valid_mask.sum()), 0.0)
    else:
        w = exp_s / total_exp

    hi = np.array([MAX_WEIGHT_OTC if _get_market_bucket(t) == "OTC" else MAX_WEIGHT_V2
                   for t in tickers])
    w = np.clip(w, 0.0, hi)
    w = _apply_market_caps(w, tickers)
    w = trim_weights_with_buffer(
        w, tickers, max_holdings=MAX_HOLDINGS,
        buffer_rank=HOLDING_BUFFER_RANK,
        prev_holdings=kwargs.get("prev_holdings"),
    )
    return w / w.sum() if w.sum() > 0 else w


# ─── 策略注册表 ──────────────────────────────────────────────────────
# ── 7 个基础策略 + 1 元策略 ──────────────────────────────────────────
# 去除标准：OOS 衰减比差（预测类 ≥11×）或与保留策略功能高度重叠
# 保留逻辑：进攻(最大分散化/收缩最大分散) + 防御(HRP/风险平价/最小波动) + 反转信号 + 动量(alpha)
STRATEGIES_V2 = {
    "最大分散化":  w_max_div,          # 综合第①，进攻锚点
    "收缩最大分散": w_max_div_shrink,   # 综合第②，最大分散化的OOS增强版
    "HRP层次RP":   w_hrp,              # 综合第③，熊市盾牌(-0.5% in 2022)
    "风险平价":    w_risk_parity,       # 综合第⑤，等风险贡献，与分散化正交
    "最小波动":    w_min_vol,           # 综合第④，纯防御，极端波动压仓
    "反转分散化":  w_contrarian_div,    # 2022最佳(-0.1%)，商品股均值回归信号
    "横截面动量":  w_momentum_cs,       # 12-1月截面动量，唯一纯 alpha 策略
    "制度集成":    w_ensemble,          # 元策略：7策略×制度自适应softmax混合
}

STRAT_DESC = {
    "最大分散化":  "最大化加权平均波动率与组合波动率之比，牛市进攻锚点",
    "收缩最大分散": "Ledoit-Wolf协方差压缩+最大分散化，减少OOS估计误差",
    "HRP层次RP":   "层次聚类风险平价，无需矩阵求逆，2022年仅-0.5%",
    "风险平价":    "令每个标的风险贡献相等，自然分散，与分散化策略正交",
    "最小波动":    "最小化组合波动率，低波动资产优先，极端行情压仓",
    "反转分散化":  "最大分散化+12月中期反转信号(γ=0.10)，2022年仅-0.1%",
    "横截面动量":  "12-1月截面动量(Jegadeesh-Titman)，纯期望收益信号，与协方差族策略正交",
    "制度集成":    "7策略制度自适应softmax集成，牛市进攻/熊市防御动态切换",
}


# ═══════════════════════════════════════════════════════════════════
#  辅助：trim_weights（与 V1 相同）
# ═══════════════════════════════════════════════════════════════════

def trim_weights(weights: np.ndarray, max_holdings: int) -> np.ndarray:
    """保留权重最大的 max_holdings 只，其余归零后重新归一化"""
    if max_holdings >= len(weights):
        return weights
    trimmed = weights.copy()
    cutoff_idx = np.argsort(trimmed)[:-max_holdings]
    trimmed[cutoff_idx] = 0.0
    total = trimmed.sum()
    return trimmed / total if total > 0 else trimmed


def _get_market_bucket(ticker: str) -> str:
    if ticker == CASH_COL:
        return "CASH"
    if ticker.endswith(".HK"):
        return "HK"
    if ticker in OTC_TICKERS or (len(ticker) == 5 and ticker.endswith(("Y", "F")) and "." not in ticker):
        return "OTC"
    return "US"


def _apply_market_caps(weights: np.ndarray, tickers: list,
                       hk_cap: float = HK_MARKET_CAP_WEIGHT,
                       otc_cap: float = OTC_MARKET_CAP_WEIGHT) -> np.ndarray:
    """对港股与 OTC 总仓位施加组合层上限，防止高波/高摩擦标的扎堆。"""
    w = weights.copy().astype(float)
    markets = [_get_market_bucket(t) for t in tickers]
    for mkt, cap in (("HK", hk_cap), ("OTC", otc_cap)):
        idx = [i for i, m in enumerate(markets) if m == mkt]
        s_m = w[idx].sum()
        if s_m > cap and s_m > 0:
            w[idx] *= (cap / s_m)
    tot = w.sum()
    return w / tot if tot > 0 else w


def trim_weights_with_buffer(weights: np.ndarray, tickers: list,
                             max_holdings: int = MAX_HOLDINGS,
                             buffer_rank: int = HOLDING_BUFFER_RANK,
                             prev_holdings: set = None) -> np.ndarray:
    """带换手缓冲区的持仓截断（Buffer Rule）：
    - 保留 CASH 槽位不计入股票只数上限；
    - 若传入 prev_holdings，当前仍在权重排名前 buffer_rank（默认 Top 35）的已有持仓优先保留，
      剩余名额按权重从高到低补足至 max_holdings，大幅降低无效月度换手。
    """
    w = weights.copy().astype(float)
    cash_idx = tickers.index(CASH_COL) if CASH_COL in tickers else -1
    stock_idx = [i for i in range(len(tickers)) if i != cash_idx]
    if len(stock_idx) <= max_holdings:
        return w

    ranked = sorted(stock_idx, key=lambda i: w[i], reverse=True)
    selected = []
    if prev_holdings:
        top_buf = ranked[:min(buffer_rank, len(ranked))]
        for i in top_buf:
            if tickers[i] in prev_holdings and w[i] > 0 and len(selected) < max_holdings:
                selected.append(i)
    for i in ranked:
        if i not in selected and len(selected) < max_holdings:
            selected.append(i)

    keep = set(selected)
    if cash_idx >= 0:
        keep.add(cash_idx)
    for i in range(len(w)):
        if i not in keep:
            w[i] = 0.0
    tot = w.sum()
    return w / tot if tot > 0 else w


def _apply_onesided_vol_target_vec(weights: np.ndarray, returns: pd.DataFrame,
                                   tickers: list,
                                   target_vol: float = VOL_TARGET,
                                   min_scale: float = VOL_SCALE_MIN) -> np.ndarray:
    """单向波动率目标：仅在近 63 日年化波动 > target_vol 时按比例降仓至 CASH，不加杠杆。"""
    if CASH_COL not in tickers or len(returns) < 42 or min_scale >= 1.0:
        return weights
    cash_idx = tickers.index(CASH_COL)
    w = weights.copy().astype(float)
    port_r = returns.iloc[-min(63, len(returns)):].values @ w
    real_vol = float(np.std(port_r, ddof=1) * np.sqrt(252))
    if real_vol > target_vol and real_vol > 1e-6:
        scale = max(min_scale, target_vol / real_vol)
        for i in range(len(w)):
            if i != cash_idx:
                w[i] *= scale
        w[cash_idx] = max(0.0, 1.0 - sum(w[i] for i in range(len(w)) if i != cash_idx))
    tot = w.sum()
    return w / tot if tot > 0 else w


# ═══════════════════════════════════════════════════════════════════
#  Top-K softmax 混合（V2 新增）
# ═══════════════════════════════════════════════════════════════════

def apply_cluster_caps(weights: np.ndarray, tickers: list) -> np.ndarray:
    """
    集群集中度后处理约束（在单票上限之外的组合层约束）：
      · 黄金相关标的（GLD/矿商）总仓位 ≤ GOLD_CLUSTER_MAX (15%)
      · OTC 标的总仓位 ≤ OTC_CLUSTER_MAX (25%)

    Fix 5：free_idx 排除 GOLD ∪ OTC 两个集群的并集，
    防止黄金溢出流入 OTC 后再次被截断，避免 CASH 异常堆积。
    （原来 free_idx 只排除当前集群，NEMCL/ZIJMF 等既属 OTC 又属黄金的
    标的会在两次 _cap_cluster 中各被削减一次，溢出无处可去最终进 CASH）
    """
    w = weights.copy().astype(float)

    # 港股集群（动态生成）
    hk_set = frozenset(t for t in tickers if t.endswith('.HK'))

    # 所有受限集群并集：溢出只流向完全自由的主板标的（非HK/非OTC/非黄金）
    all_restricted = GOLD_TICKERS | OTC_TICKERS | hk_set

    def _cap_cluster(w: np.ndarray, cluster_set: set, cap: float) -> np.ndarray:
        idx_c   = [i for i, t in enumerate(tickers) if t in cluster_set]
        total_c = float(w[idx_c].sum())
        if total_c <= cap + 1e-9 or total_c < 1e-9:
            return w
        excess  = total_c - cap
        w[idx_c] *= cap / total_c          # 按比例削减集群

        # 超出权重分配给「非任何受限集群 + 非CASH + 有持仓」的普通主板标的
        free_idx = [i for i, t in enumerate(tickers)
                    if t not in all_restricted and t != CASH_COL and w[i] > 1e-6]
        if free_idx:
            free_total = float(w[free_idx].sum())
            if free_total > 1e-9:
                for i in free_idx:
                    w[i] += excess * (w[i] / free_total)
                # 二次检查：再分配后不得超过主板单票上限，溢出转入 CASH
                cap_overflow = 0.0
                for i in free_idx:
                    if w[i] > MAX_WEIGHT_V2:
                        cap_overflow += w[i] - MAX_WEIGHT_V2
                        w[i] = MAX_WEIGHT_V2
                if cap_overflow > 1e-9:
                    cash_idx_c = [i for i, t in enumerate(tickers) if t == CASH_COL]
                    if cash_idx_c:
                        w[cash_idx_c[0]] += cap_overflow
                return w

        # 兜底：无自由主板标的可接收，释放到 CASH
        cash_idx = [i for i, t in enumerate(tickers) if t == CASH_COL]
        if cash_idx:
            w[cash_idx[0]] += excess
        return w

    w = _cap_cluster(w, GOLD_TICKERS, GOLD_CLUSTER_MAX)
    w = _cap_cluster(w, OTC_TICKERS,  OTC_CLUSTER_MAX)
    w = _cap_cluster(w, hk_set,       HK_CLUSTER_MAX)
    total = w.sum()
    return w / total if total > 0 else w


def blend_strategies(weights_dict: dict, scores: dict,
                     top_k: int = 3) -> np.ndarray:
    """
    取 Top-K 策略，按 softmax(综合得分) 加权混合仓位向量。

    weights_dict: {策略名: 权重向量 np.ndarray}
    scores:       {策略名: 综合得分 0~1}
    返回归一化后的混合权重向量。
    """
    top = sorted(scores, key=scores.get, reverse=True)[:top_k]
    raw = np.array([scores[s] for s in top], dtype=float)
    # softmax 归一化
    raw_shifted = raw - raw.max()   # 数值稳定
    blend_w = np.exp(raw_shifted) / np.exp(raw_shifted).sum()
    combined = sum(blend_w[i] * weights_dict[top[i]] for i in range(top_k))
    total = combined.sum()
    return combined / total if total > 0 else combined
