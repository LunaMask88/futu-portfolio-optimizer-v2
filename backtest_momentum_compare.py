#!/usr/bin/env python3
"""
动量策略对比回测
================
比较：
  A) 原始横截面动量（Jegadeesh-Titman 12-1 月）
  B) 成交量确认增强动量（信号 × 量价方向系数）
  C) SPY 买入持有

时间段：最近 1年 / 2年 / 3年 / 5年 / 10年
含交易成本：美股 10bps, HK 20bps, OTC 150bps

用法：
  python3 backtest_momentum_compare.py
"""

import os, sys, warnings
import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

# ─── 路径 ────────────────────────────────────────────────────────
_BASE       = os.path.dirname(os.path.abspath(__file__))
PRICE_CSV   = os.path.join(_BASE, "universe_price_cache_v2.csv")
VOL_CSV     = os.path.join(_BASE, "universe_price_cache_v2_volume.csv")

# ─── 回测参数 ────────────────────────────────────────────────────
RF_DAILY      = 0.045 / 252   # 无风险利率（日）
LOOKBACK      = 252            # 训练窗口（1 年）
SKIP          = 21             # 跳过最近 1 月（防短期反转）
REBAL         = 21             # 再平衡频率（月）
MAX_HOLD      = 20             # 最大持仓数
MAX_W         = 0.10           # 单票上限（主板）
MAX_W_OTC     = 0.05           # 单票上限（OTC）
MIN_W_POS     = 0.005          # 最小仓位（已选入时）
POOL_SIZE     = 60             # 候选池大小
MIN_HIST      = 400            # 最少历史交易日（进入候选池）

# 成交量确认参数
VOL_WIN_S     = 20             # 近期窗口（信号计算）
VOL_WIN_L     = 60             # 基准窗口（均量计算）

# 交易成本
COST_US_BPS   = 10
COST_HK_BPS   = 20
COST_OTC_BPS  = 150

FORCE_INCLUDE = ["SPY", "GLD", "QQQ"]

OTC_TICKERS = {
    "MARUY", "ITOCY", "ENGIY", "NEMCL", "CMCLF",
    "MARUF", "GMBXF", "SMEGF", "MSBHF", "ZIJMF",
    "ATEYY", "SMERY", "MTSUY", "MITSY", "ZIJMY", "MIELY",
}

HORIZONS = [
    ("1年",  252),
    ("2年",  504),
    ("3年",  756),
    ("5年",  1260),
    ("10年", 2520),
]


# ═══════════════════════════════════════════════════════════════════
#  1. 数据加载 & 候选池选择
# ═══════════════════════════════════════════════════════════════════

def load_data():
    print("加载价格缓存 ...", end=" ", flush=True)
    price = pd.read_csv(PRICE_CSV, index_col=0, parse_dates=True)
    price.sort_index(inplace=True)
    price = price.select_dtypes(include=[np.number])
    print(f"✓  {price.shape}  {price.index[0].date()} ~ {price.index[-1].date()}")

    print("加载成交量缓存 ...", end=" ", flush=True)
    try:
        vol = pd.read_csv(VOL_CSV, index_col=0, parse_dates=True)
        vol.sort_index(inplace=True)
        vol = vol.select_dtypes(include=[np.number])
        print(f"✓  {vol.shape}")
    except Exception as e:
        print(f"  [跳过，无法加载: {e}]")
        vol = pd.DataFrame(index=price.index, dtype=float)

    # 对齐日期
    if not vol.empty and len(vol) > 0:
        common = price.index.intersection(vol.index)
        price = price.loc[common]
        vol   = vol.reindex(common)
    return price, vol


def build_pool(price: pd.DataFrame, vol: pd.DataFrame):
    """选出历史最长的 POOL_SIZE 只股票（含强制名单），要求 >= MIN_HIST 天"""
    hist_len = price.notna().sum()
    eligible = hist_len[hist_len >= MIN_HIST].sort_values(ascending=False)

    forced = [t for t in FORCE_INCLUDE if t in eligible.index]
    rest   = [t for t in eligible.index if t not in forced]
    pool   = forced + rest[:max(0, POOL_SIZE - len(forced))]

    p = price[pool].copy()
    v = vol.reindex(columns=pool).copy() if not vol.empty and len(vol.columns) > 0 \
        else pd.DataFrame(index=p.index, columns=pool, dtype=float)

    # 前向填充（最多 3 天，避免长期停牌误导）
    p.ffill(limit=3, inplace=True)

    print(f"候选池: {len(pool)} 只  ({'、'.join(forced)} 强制含)")
    return pool, p, v


# ═══════════════════════════════════════════════════════════════════
#  2. 策略函数
# ═══════════════════════════════════════════════════════════════════

def _momentum_signal_raw(ret_win: pd.DataFrame) -> np.ndarray:
    """12-1 月截面动量原始信号（未标准化）"""
    w  = min(LOOKBACK, len(ret_win))
    sk = min(SKIP, w)
    r_12m = ret_win.iloc[-w:].sum().values
    r_1m  = ret_win.iloc[-sk:].sum().values
    return r_12m - r_1m


def _vol_confirm(price_win: pd.DataFrame, vol_win: pd.DataFrame,
                 tickers: list) -> np.ndarray:
    """
    量价方向系数 ∈ [0.5, 1.5]

    逻辑：
      · 统计近 VOL_WIN_S 天中，成交量 > VOL_WIN_L 天均量的"放量日"
      · 放量上涨日多 → 主力资金推动 → 系数 > 1（增强动量信号）
      · 放量下跌日多 → 主力出货   → 系数 < 1（削弱动量信号）

    score = (放量上涨日 - 放量下跌日) / (放量上涨日 + 放量下跌日)  ∈ [-1, +1]
    系数  = clip(1.0 + 0.5 × score, 0.5, 1.5)
    """
    mults = np.ones(len(tickers))

    if vol_win is None or vol_win.empty:
        return mults

    for i, t in enumerate(tickers):
        if t not in vol_win.columns or t not in price_win.columns:
            continue

        v_long = vol_win[t].iloc[-VOL_WIN_L:]
        p_long = price_win[t].iloc[-VOL_WIN_L:]

        if len(v_long) < VOL_WIN_S or v_long.isna().all():
            continue

        vol_avg = v_long.fillna(0).mean()
        if vol_avg < 1:
            continue

        p_short = p_long.iloc[-VOL_WIN_S:]
        v_short = v_long.iloc[-VOL_WIN_S:]
        ret_s   = p_short.pct_change().fillna(0)
        v_fill  = v_short.fillna(0)

        high_vol   = v_fill > vol_avg
        up_days    = ((ret_s > 0) & high_vol).sum()
        down_days  = ((ret_s < 0) & high_vol).sum()
        denom      = up_days + down_days

        if denom < 3:
            continue

        score     = (up_days - down_days) / denom   # ∈ [-1, +1]
        mults[i]  = float(np.clip(1.0 + 0.5 * score, 0.5, 1.5))

    return mults


def _signal_to_weights(signal: np.ndarray, tickers: list) -> np.ndarray:
    """Z-score → Softmax → Top-N → 仓位约束 → 归一化"""
    n  = len(tickers)
    mu = np.mean(signal)
    sd = np.std(signal)

    if sd < 1e-10:
        # 所有信号相同 → 等权
        w = np.ones(n) / n
    else:
        z     = (signal - mu) / sd
        exp_z = np.exp(np.clip(z, -10, 10))
        w     = exp_z / (exp_z.sum() + 1e-10)

    # Top-MAX_HOLD 截断
    if MAX_HOLD < n:
        cutoff = np.partition(w, -MAX_HOLD)[-MAX_HOLD]
        w      = np.where(w >= cutoff, w, 0.0)

    if w.sum() < 1e-10:
        return np.ones(n) / n

    # 单票上限（迭代收敛，最多 5 轮）
    caps = np.array([MAX_W_OTC if t in OTC_TICKERS else MAX_W for t in tickers])
    for _ in range(5):
        over = w > caps
        if not over.any():
            break
        excess  = (w[over] - caps[over]).sum()
        w[over] = caps[over]
        under   = (w > 0) & ~over
        if under.any():
            w[under] += excess * (w[under] / w[under].sum())

    # 最小仓位（已持有的不得低于 MIN_W_POS）
    held     = w > 1e-8
    too_small = held & (w < MIN_W_POS)
    if too_small.any():
        deficit  = (MIN_W_POS - w[too_small]).sum()
        w[too_small] = MIN_W_POS
        large    = held & ~too_small
        if large.any() and w[large].sum() > deficit:
            w[large] -= deficit * (w[large] / w[large].sum())

    total = w.sum()
    return w / total if total > 1e-10 else np.ones(n) / n


# ═══════════════════════════════════════════════════════════════════
#  3. 走前向回测
# ═══════════════════════════════════════════════════════════════════

def run_backtest(price_pool: pd.DataFrame, vol_pool: pd.DataFrame,
                 pool: list, oos_days: int, use_volume: bool) -> pd.Series:
    """
    走前向回测（每 REBAL 天调仓），返回 OOS 期日收益序列。

    交易成本：调仓当日一次性扣除 = Σ |Δw_i| × cost_i
    """
    rets = price_pool.pct_change().fillna(0)
    T    = len(rets)

    actual_oos = min(oos_days, T - LOOKBACK)
    if actual_oos < REBAL * 3:
        return pd.Series(dtype=float)

    start = T - LOOKBACK - actual_oos

    r_all = rets.iloc[start:].copy()
    p_all = price_pool.iloc[start:].copy()
    v_all = vol_pool.reindex(index=p_all.index, columns=pool).copy() \
            if (vol_pool is not None and not vol_pool.empty) \
            else pd.DataFrame(index=p_all.index, columns=pool, dtype=float)

    n      = len(pool)
    n_reb  = actual_oos // REBAL

    # 成本向量
    cost_v = np.array([
        COST_HK_BPS  / 10000 if t.endswith('.HK') else
        COST_OTC_BPS / 10000 if t in OTC_TICKERS else
        COST_US_BPS  / 10000
        for t in pool
    ])

    port_rets  = []
    date_idx   = []
    w_prev     = np.zeros(n)

    for i in range(n_reb):
        t0 = LOOKBACK + i * REBAL
        t1 = min(t0 + REBAL, LOOKBACK + actual_oos)

        if t0 >= len(r_all) or t1 > len(r_all):
            break

        train_r = r_all.iloc[t0 - LOOKBACK: t0]
        hold_r  = r_all.iloc[t0: t1]

        if len(hold_r) == 0:
            break

        # ── 计算信号 ────────────────────────────────────────────
        sig = _momentum_signal_raw(train_r)

        if use_volume:
            mults = _vol_confirm(p_all.iloc[:t0], v_all.iloc[:t0], pool)
            sig   = sig * mults

        w_new = _signal_to_weights(sig, pool)

        # ── 交易成本（双边换手 × 费率）────────────────────────
        one_time_cost = float(np.sum(cost_v * np.abs(w_new - w_prev)))
        w_prev        = w_new.copy()

        # ── 持有期收益 ──────────────────────────────────────────
        for j in range(len(hold_r)):
            day_r = float(hold_r.iloc[j].values @ w_new)
            if j == 0:
                day_r -= one_time_cost   # 调仓日扣交易成本
            port_rets.append(day_r)
            date_idx.append(hold_r.index[j])

    if not port_rets:
        return pd.Series(dtype=float)

    return pd.Series(port_rets, index=date_idx)


# ═══════════════════════════════════════════════════════════════════
#  4. 绩效指标
# ═══════════════════════════════════════════════════════════════════

def calc_metrics(port_ret: pd.Series, spy_ret: pd.Series = None) -> dict:
    n   = len(port_ret)
    if n < 10:
        return {}

    cum   = (1 + port_ret).cumprod()
    total = float(cum.iloc[-1] - 1)
    ann   = float((1 + total) ** (252 / n) - 1)
    mdd   = float(((cum - cum.cummax()) / cum.cummax()).min())

    ex    = port_ret - RF_DAILY
    sharpe = float(ex.mean() / (ex.std() + 1e-10) * np.sqrt(252))
    ann_vol= float(port_ret.std() * np.sqrt(252))
    calmar = ann / abs(mdd) if abs(mdd) > 1e-9 else float('nan')

    result = {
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
            p = port_ret.loc[common]
            s = spy_ret.loc[common]

            s_cum    = (1 + s).cumprod()
            s_total  = float(s_cum.iloc[-1] - 1)
            s_ann    = float((1 + s_total) ** (252 / len(s)) - 1)
            s_mdd    = float(((s_cum - s_cum.cummax()) / s_cum.cummax()).min())
            s_sharpe = float((s - RF_DAILY).mean() / ((s - RF_DAILY).std() + 1e-10) * np.sqrt(252))

            cov      = np.cov(p.values, s.values)
            beta     = cov[0, 1] / (cov[1, 1] + 1e-10)
            alpha    = ann - (RF_DAILY * 252 + beta * (s_ann - RF_DAILY * 252))

            result["超额年化"]  = ann - s_ann
            result["超额夏普"]  = sharpe - s_sharpe
            result["回撤差_SPY"] = mdd - s_mdd   # 负值 = 回撤更小
            result["Beta"]      = float(beta)
            result["Alpha"]     = float(alpha)

    return result


# ═══════════════════════════════════════════════════════════════════
#  5. 打印结果
# ═══════════════════════════════════════════════════════════════════

def _fmt(val, fmt):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "N/A"
    try:
        return fmt.format(val)
    except Exception:
        return str(val)[:10]


METRICS_DISPLAY = [
    ("总收益",    "总收益率",    "{:+.1%}"),
    ("年化收益",  "年化收益",    "{:+.2%}"),
    ("年化波动",  "年化波动率",  "{:.2%}"),
    ("最大回撤",  "最大回撤",    "{:.2%}"),
    ("夏普",      "夏普比率",    "{:.3f}"),
    ("卡玛",      "卡玛比率",    "{:.3f}"),
    ("超额年化",  "超额年化(vSPY)", "{:+.2%}"),
    ("超额夏普",  "超额夏普(vSPY)", "{:+.3f}"),
    ("回撤差_SPY","回撤差(vSPY)",  "{:+.2%}"),
    ("Beta",      "Beta",        "{:.3f}"),
    ("Alpha",     "Alpha(年化)",  "{:+.2%}"),
]


def print_table(horizon_name: str, data: dict):
    W = 72
    cols = list(data.keys())
    col_w = 16

    print(f"\n{'═'*W}")
    print(f"  {horizon_name}")
    print(f"{'─'*W}")

    header = f"  {'指标':<20}"
    for c in cols:
        header += f"{c:>{col_w}}"
    print(header)
    print(f"{'─'*W}")

    for key, label, fmt in METRICS_DISPLAY:
        row = f"  {label:<20}"
        for c in cols:
            v = data[c].get(key) if c in data else None
            row += f"{_fmt(v, fmt):>{col_w}}"
        print(row)

    print(f"{'═'*W}")


# ═══════════════════════════════════════════════════════════════════
#  6. 主程序
# ═══════════════════════════════════════════════════════════════════

def main():
    print("\n" + "═" * 72)
    print("  动量策略对比回测   原始动量 vs 成交量增强动量 vs SPY")
    print("═" * 72 + "\n")

    # 加载数据
    price_df, vol_df = load_data()

    # 建候选池
    pool, p_pool, v_pool = build_pool(price_df, vol_df)
    n_avail = len(price_df)
    print(f"总可用交易日: {n_avail}  ({n_avail/252:.1f} 年)\n")

    # SPY 完整收益序列
    spy_full = price_df["SPY"].pct_change().fillna(0) \
               if "SPY" in price_df.columns else None

    # 逐时段回测
    for label, oos_days in HORIZONS:
        max_oos = n_avail - LOOKBACK
        actual  = min(oos_days, max_oos)

        if actual < REBAL * 4:
            print(f"[{label}]  数据不足（可用 {actual} 天），跳过")
            continue

        years = actual / 252
        print(f"[{label}]  OOS = {actual} 交易日 ({years:.1f} 年)", flush=True)

        # 原始动量
        print(f"  原始动量 ...", end=" ", flush=True)
        orig = run_backtest(p_pool, v_pool, pool, actual, use_volume=False)
        print(f"✓ ({len(orig)} 天)")

        # 增强动量
        print(f"  增强动量 ...", end=" ", flush=True)
        enh = run_backtest(p_pool, v_pool, pool, actual, use_volume=True)
        print(f"✓ ({len(enh)} 天)")

        # SPY 同期
        spy_period = spy_full.reindex(orig.index).fillna(0) \
                     if spy_full is not None and len(orig) > 0 else None

        table = {}
        if len(orig) > 0:
            table["原始动量"] = calc_metrics(orig, spy_period)
        if len(enh) > 0:
            table["增强动量"] = calc_metrics(enh, spy_period)
        if spy_period is not None and len(spy_period) > 0:
            table["SPY买持"] = calc_metrics(spy_period)

        if table:
            print_table(label, table)

    print("\n回测完成。\n")


if __name__ == "__main__":
    main()
