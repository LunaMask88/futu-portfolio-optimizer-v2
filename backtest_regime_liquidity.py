#!/usr/bin/env python3
"""
宏观流动性制度集成优化 — 回测对比
====================================
对比：
  A) 原始制度集成  —— SPY 200MA（二制度）
  B) VIX 四制度   —— SPY 200MA × VIX（已有，但 w_ensemble 仍用旧版）
  C) 流动性三维制度 —— SPY 200MA × VIX × Fed净流动性趋势

净流动性 = Fed资产(WALCL) - 隔夜逆回购(RRPONTSYD) - 财政部账户(WDTGAL)
流动性趋势: 21日均 vs 63日均 + 21日变化率

用法：
  python3 backtest_regime_liquidity.py
"""

import os, sys, warnings, urllib.request, io, time
import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── 从现有模块导入 ────────────────────────────────────────────────
from strategies_v2 import (
    w_max_div, w_max_div_shrink, w_hrp, w_risk_parity,
    w_min_vol, w_contrarian_div, w_momentum_cs,
    trim_weights, apply_cluster_caps,
)
from config_v2 import (
    RISK_FREE_RATE, LOOKBACK_DAYS, MAX_HOLDINGS,
    RANK_W_SHARPE, RANK_W_ANNUAL, RANK_W_DRAWDOWN,
    REGIME_MA_DAYS, REGIME_BOOST, VIX_THRESH_BULL, VIX_THRESH_BEAR,
    COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS, OTC_TICKERS,
    CASH_COL, MIN_WEIGHT,
)

_BASE      = os.path.dirname(os.path.abspath(__file__))
PRICE_CSV  = os.path.join(_BASE, "universe_price_cache_v2.csv")

RF_DAILY   = RISK_FREE_RATE / 252
LOOKBACK   = LOOKBACK_DAYS
REBAL      = 21
POOL_SIZE  = 60
MIN_HIST   = 400
FORCE_INC  = ["SPY", "GLD", "QQQ"]

HORIZONS = [
    ("1年",  252),
    ("2年",  504),
    ("3年",  756),
    ("5年",  1260),
]

_BASE_FNS = {
    "最大分散化":  w_max_div,
    "收缩最大分散": w_max_div_shrink,
    "HRP层次RP":   w_hrp,
    "风险平价":    w_risk_parity,
    "最小波动":    w_min_vol,
    "反转分散化":  w_contrarian_div,
    "横截面动量":  w_momentum_cs,
}

# ── 各策略的风险属性（用于流动性叠加乘子）─────────────────────────
_RISK_ON  = {"最大分散化", "收缩最大分散", "横截面动量"}
_RISK_OFF = {"HRP层次RP", "风险平价", "最小波动"}

# ── 流动性叠加乘子（在原始 REGIME_BOOST 基础上再乘）────────────────
LIQ_MULTIPLIER = {
    "expanding": {
        "最大分散化":  1.20,
        "收缩最大分散": 1.18,
        "横截面动量":  1.25,   # 流动性扩张时动量因子最强
        "HRP层次RP":  0.85,
        "风险平价":   0.82,
        "最小波动":   0.78,
        "反转分散化":  0.95,
    },
    "contracting": {
        "最大分散化":  0.80,
        "收缩最大分散": 0.82,
        "横截面动量":  0.75,   # 流动性收缩时动量崩溃风险高
        "HRP层次RP":  1.20,
        "风险平价":   1.18,
        "最小波动":   1.28,
        "反转分散化":  1.15,
    },
    "neutral": {nm: 1.0 for nm in _BASE_FNS},
}


# ═══════════════════════════════════════════════════════════════════
#  1. 数据获取
# ═══════════════════════════════════════════════════════════════════

def _fetch_fred_csv(series_id: str, retries: int = 3) -> pd.Series:
    """
    直接从 FRED 下载 CSV（无需 API Key）。
    返回以日期为索引的 float Series，列名 = series_id。
    """
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read()
            df = pd.read_csv(
                io.BytesIO(raw),
                index_col=0,
                parse_dates=True,
                na_values="."
            )
            df.columns = [series_id]
            return df[series_id].dropna().astype(float)
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(2)
            else:
                print(f"    ⚠ FRED {series_id} 下载失败: {e}")
                return pd.Series(dtype=float, name=series_id)


def fetch_net_liquidity() -> pd.Series:
    """
    下载 FRED 三个序列，计算 Fed 净流动性（十亿美元）：
      净流动性 = 联储总资产(WALCL) - 隔夜逆回购(RRPONTSYD) - 财政部账户(WDTGAL)
    前两者为周频（周四/每日），第三个为周频（周三）→ 重采样到日频，前向填充。
    """
    print("  下载 FRED WALCL  ...", end=" ", flush=True)
    walcl = _fetch_fred_csv("WALCL")
    print(f"✓ ({len(walcl)} 个观测)")

    print("  下载 FRED RRPONTSYD ...", end=" ", flush=True)
    rrp   = _fetch_fred_csv("RRPONTSYD")
    print(f"✓ ({len(rrp)} 个观测)")

    print("  下载 FRED WDTGAL ...", end=" ", flush=True)
    tga   = _fetch_fred_csv("WDTGAL")
    print(f"✓ ({len(tga)} 个观测)")

    if walcl.empty or rrp.empty or tga.empty:
        print("  ⚠ 部分 FRED 数据缺失，流动性制度退化为中性")
        return pd.Series(dtype=float, name="net_liq")

    # 合并为日频（工作日），前向填充最多 7 天（跨越周末/假日）
    biz_idx = pd.bdate_range(
        start=max(walcl.index[0], rrp.index[0], tga.index[0]),
        end=min(walcl.index[-1], rrp.index[-1], tga.index[-1]),
    )
    w = walcl.reindex(biz_idx).ffill(limit=7)
    r = rrp.reindex(biz_idx).ffill(limit=7)
    t = tga.reindex(biz_idx).ffill(limit=7)

    net = (w - r - t).dropna()
    net.name = "net_liq"
    return net


def fetch_vix(start: str = "2015-01-01") -> pd.Series:
    """用 yfinance 下载 VIX 收盘价"""
    try:
        import yfinance as yf
        vix = yf.download("^VIX", start=start, auto_adjust=False, progress=False)
        # 处理 yfinance 多级列名（新版本返回 MultiIndex columns）
        if isinstance(vix.columns, pd.MultiIndex):
            vix.columns = vix.columns.get_level_values(0)
        col = "Close" if "Close" in vix.columns else vix.columns[0]
        s   = vix[col].squeeze().dropna()
        s.index = pd.to_datetime(s.index).tz_localize(None)
        s.name = "VIX"
        return s
    except Exception as e:
        print(f"  ⚠ VIX 下载失败: {e}")
        return pd.Series(dtype=float, name="VIX")


# ═══════════════════════════════════════════════════════════════════
#  2. 制度检测函数
# ═══════════════════════════════════════════════════════════════════

def get_liq_regime(net_liq: pd.Series, date=None,
                   ma_short: int = 21, ma_long: int = 63) -> str:
    """
    判断流动性趋势制度：expanding / contracting / neutral

    条件（双重确认，防假信号）：
      expanding  : 短均 > 长均  AND  21日变化率 > +0.5%
      contracting: 短均 < 长均  AND  21日变化率 < -0.5%
      neutral    : 其余
    """
    s = net_liq.loc[:date] if date is not None else net_liq
    s = s.dropna()
    if len(s) < ma_long + 5:
        return "neutral"

    ma_s = float(s.rolling(ma_short).mean().iloc[-1])
    ma_l = float(s.rolling(ma_long).mean().iloc[-1])
    chg  = float((s.iloc[-1] - s.iloc[-(ma_short + 1)]) / (abs(s.iloc[-(ma_short + 1)]) + 1e-6))

    if ma_s > ma_l and chg > 0.005:
        return "expanding"
    elif ma_s < ma_l and chg < -0.005:
        return "contracting"
    return "neutral"


def get_base_regime(spy: pd.Series, vix: pd.Series, date=None,
                    use_vix: bool = True) -> str:
    """
    原始制度判断：SPY 200MA + VIX（四制度）
    use_vix=False → 退化为二制度（向后兼容）
    """
    s = spy.loc[:date].dropna() if date is not None else spy.dropna()
    if len(s) < REGIME_MA_DAYS:
        return "bull_lv" if use_vix else "bull"

    is_bull = float(s.iloc[-1]) > float(s.iloc[-REGIME_MA_DAYS:].mean())

    if not use_vix:
        return "bull" if is_bull else "bear"

    v = vix.loc[:date].dropna() if date is not None else vix.dropna()
    vix_val = float(np.nanmedian(v.iloc[-3:].values.ravel())) if len(v) >= 3 else float("nan")

    if np.isnan(vix_val):
        return "bull" if is_bull else "bear"

    if is_bull:
        return "bull_lv" if vix_val < VIX_THRESH_BULL else "bull_hv"
    else:
        return "bear_lv" if vix_val < VIX_THRESH_BEAR else "bear_hv"


def get_combined_boost(base_regime: str, liq_regime: str) -> dict:
    """
    组合制度加成 = 原始 REGIME_BOOST × 流动性叠加乘子
    """
    base_b = REGIME_BOOST.get(base_regime, {nm: 1.0 for nm in _BASE_FNS})
    liq_b  = LIQ_MULTIPLIER.get(liq_regime, LIQ_MULTIPLIER["neutral"])
    return {nm: base_b.get(nm, 1.0) * liq_b.get(nm, 1.0)
            for nm in _BASE_FNS}


# ═══════════════════════════════════════════════════════════════════
#  3. 集成策略核心（可插拔制度）
# ═══════════════════════════════════════════════════════════════════

def _composite_scores(base_w: dict, train: pd.DataFrame) -> dict:
    """三窗口（63/126/252天）夏普/年化/回撤百分位综合评分"""
    eval_wins = [w for w in [63, 126, 252] if len(train) >= w]
    names = list(base_w.keys())
    sharpes, annuals, draws = [], [], []

    for nm in names:
        bw = base_w[nm]
        sh_l, an_l, dd_l = [], [], []
        for win in eval_wins:
            pr  = pd.Series(train.iloc[-win:].values @ bw)
            cum = (1 + pr).cumprod()
            tot = float(cum.iloc[-1] - 1)
            ann = float((1 + tot) ** (252 / win) - 1)
            mdd = float(((cum - cum.cummax()) / cum.cummax()).min())
            sh  = float((pr - RF_DAILY).mean() / ((pr - RF_DAILY).std() + 1e-10) * np.sqrt(252))
            sh_l.append(sh); an_l.append(ann); dd_l.append(mdd)
        sharpes.append(np.mean(sh_l) if sh_l else 0.0)
        annuals.append(np.mean(an_l) if an_l else 0.0)
        draws.append(np.mean(dd_l)   if dd_l else -0.5)

    def _scale(arr):
        a = np.array(arr, dtype=float)
        lo, hi = np.nanmin(a), np.nanmax(a)
        if hi - lo < 1e-12:
            return np.full_like(a, 0.5)
        return np.nan_to_num((a - lo) / (hi - lo), nan=0.0)

    sp = _scale(sharpes)
    ap = _scale(annuals)
    dp = _scale([-d for d in draws])
    return {nm: RANK_W_SHARPE * sp[i] + RANK_W_ANNUAL * ap[i] + RANK_W_DRAWDOWN * dp[i]
            for i, nm in enumerate(names)}


def _blend(base_w: dict, composite: dict, boost: dict, tickers: list) -> np.ndarray:
    """composite × boost → softmax → 加权混合 → apply_cluster_caps"""
    names = list(base_w.keys())
    n     = len(tickers)
    adj   = np.array([composite[nm] * boost.get(nm, 1.0) for nm in names], dtype=float)
    adj  -= adj.max()
    mix   = np.exp(adj) / np.exp(adj).sum()
    w     = np.zeros(n)
    for i, nm in enumerate(names):
        w += mix[i] * base_w[nm]
    total = w.sum()
    w     = w / total if total > 1e-10 else w
    return apply_cluster_caps(w, tickers)


# ═══════════════════════════════════════════════════════════════════
#  4. 数据加载 & 候选池
# ═══════════════════════════════════════════════════════════════════

def load_price_cache() -> pd.DataFrame:
    print("加载价格缓存 ...", end=" ", flush=True)
    p = pd.read_csv(PRICE_CSV, index_col=0, parse_dates=True)
    p.sort_index(inplace=True)
    p = p.select_dtypes(include=[np.number])
    p.ffill(limit=3, inplace=True)
    print(f"✓  {p.shape}  {p.index[0].date()} ~ {p.index[-1].date()}")
    return p


def build_pool(price_df: pd.DataFrame) -> tuple:
    hist_len = price_df.notna().sum()
    eligible = hist_len[hist_len >= MIN_HIST].sort_values(ascending=False)
    forced   = [t for t in FORCE_INC if t in eligible.index]
    rest     = [t for t in eligible.index if t not in forced]
    pool     = forced + rest[:max(0, POOL_SIZE - len(forced))]
    print(f"候选池: {len(pool)} 只  (强制含 {forced})")
    return pool, price_df[pool].copy()


# ═══════════════════════════════════════════════════════════════════
#  5. 走前向回测（三个制度版本可选）
# ═══════════════════════════════════════════════════════════════════

def run_ensemble_backtest(price_pool: pd.DataFrame,
                          pool: list,
                          oos_days: int,
                          mode: str,            # "old2" | "old4" | "new"
                          spy_full: pd.Series,
                          vix_full: pd.Series,
                          net_liq:  pd.Series) -> pd.Series:
    """
    mode:
      "old2" — 原始二制度 (bull/bear)，当前 w_ensemble 实际使用的逻辑
      "old4" — VIX 四制度 (bull_lv/hv, bear_lv/hv)，无流动性叠加
      "new"  — VIX 四制度 + 流动性叠加（本次优化）
    """
    rets  = price_pool.pct_change().fillna(0)
    T     = len(rets)
    n     = len(pool)
    actual_oos = min(oos_days, T - LOOKBACK)

    if actual_oos < REBAL * 4:
        return pd.Series(dtype=float)

    start = T - LOOKBACK - actual_oos
    r_all = rets.iloc[start:].copy()
    p_all = price_pool.iloc[start:].copy()

    cost_v = np.array([
        COST_HK_BPS  / 10000 if t.endswith(".HK") else
        COST_OTC_BPS / 10000 if t in OTC_TICKERS else
        COST_LISTED_BPS / 10000
        for t in pool
    ])

    port_rets = []
    date_idx  = []
    w_prev    = np.zeros(n)
    n_reb     = actual_oos // REBAL

    for i in range(n_reb):
        t0 = LOOKBACK + i * REBAL
        t1 = min(t0 + REBAL, LOOKBACK + actual_oos)
        if t0 >= len(r_all) or t1 > len(r_all):
            break

        train_r = r_all.iloc[t0 - LOOKBACK: t0]
        price_tr = p_all.iloc[t0 - LOOKBACK: t0]
        hold_r  = r_all.iloc[t0: t1]
        if len(hold_r) == 0:
            break

        date = r_all.index[t0 - 1]   # 训练期最后一天

        # ── 1. 计算7个基础策略权重 ────────────────────────────────
        base_w = {}
        for nm, fn in _BASE_FNS.items():
            try:
                bw = fn(returns=train_r, rf_daily=RF_DAILY,
                        price_df=price_tr, tickers=pool)
                bw = trim_weights(bw, MAX_HOLDINGS)
                base_w[nm] = apply_cluster_caps(bw, pool)
            except Exception:
                base_w[nm] = np.ones(n) / n

        # ── 2. 综合评分 ───────────────────────────────────────────
        comp = _composite_scores(base_w, train_r)

        # ── 3. 制度检测 + 混合权重 ────────────────────────────────
        spy_at = spy_full.loc[:date]
        vix_at = vix_full.loc[:date]
        liq_at = net_liq.loc[:date] if len(net_liq) > 0 else pd.Series(dtype=float)

        if mode == "old2":
            regime = get_base_regime(spy_at, vix_at, use_vix=False)
            boost  = REGIME_BOOST.get(regime, {nm: 1.0 for nm in comp})
        elif mode == "old4":
            regime = get_base_regime(spy_at, vix_at, use_vix=True)
            boost  = REGIME_BOOST.get(regime, {nm: 1.0 for nm in comp})
        else:  # "new"
            regime     = get_base_regime(spy_at, vix_at, use_vix=True)
            liq_regime = get_liq_regime(liq_at, date)
            boost      = get_combined_boost(regime, liq_regime)

        w_new = _blend(base_w, comp, boost, pool)

        # ── 4. 交易成本 & 持有期收益 ─────────────────────────────
        one_time_cost = float(np.sum(cost_v * np.abs(w_new - w_prev)))
        w_prev = w_new.copy()

        for j in range(len(hold_r)):
            dr = float(hold_r.iloc[j].values @ w_new)
            if j == 0:
                dr -= one_time_cost
            port_rets.append(dr)
            date_idx.append(hold_r.index[j])

    return pd.Series(port_rets, index=date_idx) if port_rets else pd.Series(dtype=float)


# ═══════════════════════════════════════════════════════════════════
#  6. 绩效指标 & 打印
# ═══════════════════════════════════════════════════════════════════

def calc_metrics(port_ret: pd.Series, spy_ret: pd.Series = None) -> dict:
    n = len(port_ret)
    if n < 10:
        return {}
    cum    = (1 + port_ret).cumprod()
    total  = float(cum.iloc[-1] - 1)
    ann    = float((1 + total) ** (252 / n) - 1)
    mdd    = float(((cum - cum.cummax()) / cum.cummax()).min())
    ex     = port_ret - RF_DAILY
    sharpe = float(ex.mean() / (ex.std() + 1e-10) * np.sqrt(252))
    ann_vol= float(port_ret.std() * np.sqrt(252))
    calmar = ann / abs(mdd) if abs(mdd) > 1e-9 else float("nan")

    m = {
        "总收益":  total,
        "年化收益": ann,
        "年化波动": ann_vol,
        "最大回撤": mdd,
        "夏普":    sharpe,
        "卡玛":    calmar,
    }

    if spy_ret is not None and len(spy_ret) > 10:
        common = port_ret.index.intersection(spy_ret.index)
        if len(common) > 10:
            p, s = port_ret.loc[common], spy_ret.loc[common]
            s_cum   = (1 + s).cumprod()
            s_ann   = float((1 + float(s_cum.iloc[-1] - 1)) ** (252 / len(s)) - 1)
            s_mdd   = float(((s_cum - s_cum.cummax()) / s_cum.cummax()).min())
            s_sh    = float((s - RF_DAILY).mean() / ((s - RF_DAILY).std() + 1e-10) * np.sqrt(252))
            cov     = np.cov(p.values, s.values)
            beta    = cov[0, 1] / (cov[1, 1] + 1e-10)
            alpha   = ann - (RF_DAILY * 252 + beta * (s_ann - RF_DAILY * 252))
            m["超额年化"]  = ann - s_ann
            m["超额夏普"]  = sharpe - s_sh
            m["回撤差_SPY"] = mdd - s_mdd
            m["Beta"]      = float(beta)
            m["Alpha"]     = float(alpha)
    return m


def _fmt(val, fmt):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "N/A"
    try:
        return fmt.format(val)
    except Exception:
        return str(val)[:10]


DISPLAY = [
    ("总收益",    "总收益率",      "{:+.1%}"),
    ("年化收益",  "年化收益",      "{:+.2%}"),
    ("年化波动",  "年化波动率",    "{:.2%}"),
    ("最大回撤",  "最大回撤",      "{:.2%}"),
    ("夏普",      "夏普比率",      "{:.3f}"),
    ("卡玛",      "卡玛比率",      "{:.3f}"),
    ("超额年化",  "超额年化(vSPY)","{:+.2%}"),
    ("超额夏普",  "超额夏普(vSPY)","{:+.3f}"),
    ("回撤差_SPY","回撤差(vSPY)",  "{:+.2%}"),
    ("Beta",      "Beta",          "{:.3f}"),
    ("Alpha",     "Alpha(年化)",   "{:+.2%}"),
]


def print_table(label: str, data: dict):
    W    = 80
    cols = list(data.keys())
    cw   = 16
    print(f"\n{'═'*W}")
    print(f"  {label}")
    print(f"{'─'*W}")
    hdr = f"  {'指标':<22}"
    for c in cols:
        hdr += f"{c:>{cw}}"
    print(hdr)
    print(f"{'─'*W}")
    for key, label_s, fmt in DISPLAY:
        row = f"  {label_s:<22}"
        for c in cols:
            row += f"{_fmt(data[c].get(key), fmt):>{cw}}"
        print(row)
    print(f"{'═'*W}")


def print_regime_stats(net_liq: pd.Series):
    """打印流动性制度分布统计"""
    if net_liq.empty:
        return
    print("\n── 流动性制度分布（历史全段）──")
    expanding = contracting = neutral = 0
    for i in range(63, len(net_liq)):
        r = get_liq_regime(net_liq.iloc[:i+1])
        if r == "expanding":   expanding += 1
        elif r == "contracting": contracting += 1
        else:                  neutral += 1
    total = expanding + contracting + neutral
    if total > 0:
        print(f"  扩张(expanding) : {expanding:4d} 天 ({expanding/total:.0%})")
        print(f"  收缩(contracting): {contracting:4d} 天 ({contracting/total:.0%})")
        print(f"  中性(neutral)   : {neutral:4d} 天 ({neutral/total:.0%})")
    current = get_liq_regime(net_liq)
    last_val = net_liq.iloc[-1]
    print(f"  当前净流动性    : ${last_val:,.0f}亿  制度={current}")


# ═══════════════════════════════════════════════════════════════════
#  7. 主程序
# ═══════════════════════════════════════════════════════════════════

def main():
    print("\n" + "═" * 80)
    print("  宏观流动性制度集成优化 — 回测对比")
    print("  A) 原始二制度(SPY 200MA)  B) VIX四制度  C) 四制度+流动性")
    print("═" * 80 + "\n")

    # ── 数据加载 ─────────────────────────────────────────────────
    price_df         = load_price_cache()
    pool, price_pool = build_pool(price_df)

    spy_full = price_df["SPY"].pct_change().fillna(0) \
               if "SPY" in price_df.columns else pd.Series(dtype=float)
    spy_px   = price_df["SPY"].dropna() \
               if "SPY" in price_df.columns else pd.Series(dtype=float)

    print("\n获取 VIX 数据 ...")
    vix_full = fetch_vix(start="2015-01-01")
    print(f"  VIX: {len(vix_full)} 天  {vix_full.index[0].date() if len(vix_full) else 'N/A'} ~ "
          f"{vix_full.index[-1].date() if len(vix_full) else 'N/A'}")

    print("\n获取 Fed 净流动性数据（FRED）...")
    net_liq = fetch_net_liquidity()
    if not net_liq.empty:
        print(f"  净流动性: {len(net_liq)} 天  "
              f"{net_liq.index[0].date()} ~ {net_liq.index[-1].date()}")
        print_regime_stats(net_liq)
    else:
        print("  ⚠ 净流动性数据不可用，C 方案退化为 B")

    n_avail = len(price_df)
    print(f"\n价格缓存总交易日: {n_avail} ({n_avail/252:.1f}年)\n")

    # ── 逐时段回测 ───────────────────────────────────────────────
    for label, oos_days in HORIZONS:
        actual = min(oos_days, n_avail - LOOKBACK)
        if actual < REBAL * 5:
            print(f"[{label}] 数据不足，跳过")
            continue

        print(f"[{label}]  OOS = {actual} 天 ({actual/252:.1f}年)", flush=True)

        results = {}

        # A) 原始二制度
        print(f"  A) 原始二制度 ...", end=" ", flush=True)
        r_old2 = run_ensemble_backtest(price_pool, pool, actual,
                                       "old2", spy_px, vix_full, net_liq)
        print(f"✓")

        # B) VIX 四制度
        print(f"  B) VIX四制度  ...", end=" ", flush=True)
        r_old4 = run_ensemble_backtest(price_pool, pool, actual,
                                       "old4", spy_px, vix_full, net_liq)
        print(f"✓")

        # C) 四制度 + 流动性
        print(f"  C) 四制度+流动性 ...", end=" ", flush=True)
        r_new  = run_ensemble_backtest(price_pool, pool, actual,
                                       "new",  spy_px, vix_full, net_liq)
        print(f"✓")

        # SPY 同期
        spy_period = spy_full.reindex(r_old2.index).fillna(0) \
                     if len(r_old2) > 0 else None

        if len(r_old2) > 0:
            results["A原始二制度"] = calc_metrics(r_old2, spy_period)
        if len(r_old4) > 0:
            results["B_VIX四制度"] = calc_metrics(r_old4, spy_period)
        if len(r_new) > 0:
            results["C_四制度+流动性"] = calc_metrics(r_new, spy_period)
        if spy_period is not None and len(spy_period) > 0:
            results["SPY买持"] = calc_metrics(spy_period)

        if results:
            print_table(label, results)

    print("\n回测完成。\n")


if __name__ == "__main__":
    main()
