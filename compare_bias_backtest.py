"""
compare_bias_backtest.py — 四方案偏差对比（10年回测）
=======================================================
方案A（当前）：固定池，filter_liquidity 使用全量数据末尾60天（含前视偏差）
方案B（PIT）：固定池，filter_liquidity 只用 anchor_date 附近数据（点时过滤）
方案C（Walk-Forward）：每次调仓日动态计算可用池（只含截至当日有足够历史的标的）
方案D（滚动年度筛选）：每年用当时的历史数据重跑 screen，只允许当时排名靠前的股票入选

输出：
  marketing/posts/nav_compare_bias.csv         ← 四方案净值
  marketing/posts/nav_compare_bias.png         ← 等权均值 vs SPY 对比曲线
  marketing/posts/nav_compare_bias_table.png   ← 指标热力图
"""

import os, sys, warnings
warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import matplotlib.font_manager as _fm
from matplotlib import rcParams

_CJK = ["PingFang HK", "PingFang SC", "Arial Unicode MS", "Heiti TC", "SimHei"]
_avail = {f.name for f in _fm.fontManager.ttflist}
for _f in _CJK:
    if _f in _avail:
        rcParams["font.sans-serif"] = [_f] + rcParams.get("font.sans-serif", [])
        rcParams["font.family"] = "sans-serif"
        break
rcParams["axes.unicode_minus"] = False

_BASE = os.path.dirname(os.path.abspath(__file__))
_OUT  = os.path.join(_BASE, "marketing", "posts")
sys.path.insert(0, _BASE)

from config_v2 import (
    RISK_FREE_RATE, LOOKBACK_DAYS, CASH_COL, CASH_VOL,
    MAX_HOLDINGS, OTC_TICKERS,
    COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS,
)
from data_v2 import get_fixed_pool, filter_liquidity
from strategies_v2 import STRATEGIES_V2, trim_weights, apply_cluster_caps
from backtest_v2 import apply_vol_target, apply_drawdown_cb

REBAL_DAYS = 21


# ══════════════════════════════════════════════════════════════════
#  数据加载
# ══════════════════════════════════════════════════════════════════

def _load():
    ten_y = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    vol_c = os.path.join(_BASE, "universe_price_cache_v2_volume.csv")
    price_df = pd.read_csv(ten_y, index_col=0, parse_dates=True)
    price_df.index = pd.to_datetime(price_df.index).tz_localize(None)
    if os.path.exists(vol_c):
        volume_df = pd.read_csv(vol_c, index_col=0, parse_dates=True)
        volume_df.index = pd.to_datetime(volume_df.index).tz_localize(None)
    else:
        volume_df = pd.DataFrame(
            index=price_df.index, columns=price_df.columns, dtype=float).fillna(0)
    return price_df, volume_df


# ══════════════════════════════════════════════════════════════════
#  三种标的池选取
# ══════════════════════════════════════════════════════════════════

def _pool_current(price_df, volume_df):
    """方案A：现有逻辑，filter_liquidity 用全量数据末尾60天"""
    non_cash = [c for c in price_df.columns if c != CASH_COL]
    pool = get_fixed_pool(price_df[non_cash],
                          volume_df.reindex(columns=non_cash),
                          price_df.index[0])
    return [c for c in pool if c != CASH_COL]


def _pool_pit(price_df, volume_df):
    """方案B：PIT流动性，只用 anchor_date + 90天内的数据做过滤"""
    anchor = price_df.index[0]
    non_cash = [c for c in price_df.columns if c != CASH_COL]
    # 1. 只保留从 anchor_date 就存在的股票
    available = [col for col in non_cash
                 if price_df[col].dropna().index[0] <= anchor + pd.Timedelta(days=30)]
    # 2. 切片到 anchor + 90天，filter_liquidity 的 tail(60) 作用在切片上
    cutoff = anchor + pd.Timedelta(days=90)
    p_cut = price_df[available].loc[:cutoff]
    v_cut = volume_df.reindex(columns=available).loc[:cutoff]
    liquid = filter_liquidity(p_cut, v_cut)
    return [c for c in liquid if c != CASH_COL]


def _build_stock_start(price_df):
    """预计算各股票首个有效价格日期，供方案C/D使用"""
    non_cash = [c for c in price_df.columns if c != CASH_COL]
    return {col: price_df[col].dropna().index[0] for col in non_cash}


# ── 方案D：历史时点上的简化 screen ────────────────────────────────
SCREEN_TOP_N    = 20   # 每年从31只候选中选 TOP-N
SCREEN_INTERVAL = 252  # 每 252 个交易日重新筛选一次（约每年）

def _screen_at(rets_up_to_t: pd.DataFrame, rf_daily: float, top_n: int) -> list:
    """
    在截至 t 的收益率数据上，用三因子（动量、夏普、趋势）打分，
    返回得分最高的 top_n 只股票（不含 CASH）。
    只用传入数据，绝不看未来。
    """
    cols = [c for c in rets_up_to_t.columns if c != CASH_COL]
    if len(cols) == 0:
        return []

    ret = rets_up_to_t[cols].copy()
    n   = len(ret)
    scores = pd.DataFrame(index=cols)

    # 因子1：12-1 动量（跳过最近1月，看前11月）
    if n >= 252:
        r12 = (1 + ret.iloc[-252:]).prod() - 1
        r1  = (1 + ret.iloc[-21:]).prod()  - 1
        scores['momentum'] = (r12 - r1).reindex(cols)
    else:
        scores['momentum'] = 0.0

    # 因子2：夏普比率（全段）
    excess = ret - rf_daily
    scores['sharpe'] = (
        excess.mean() / (excess.std() + 1e-10) * np.sqrt(252)
    ).reindex(cols)

    # 因子3：价格趋势（近60日对数线性斜率）
    trend = {}
    price_idx = (1 + ret).cumprod()
    for c in cols:
        px = price_idx[c].dropna().iloc[-60:]
        if len(px) >= 20:
            lp = np.log(px.values.astype(float))
            slope, _ = np.polyfit(np.arange(len(lp)), lp, 1)
            trend[c] = slope
        else:
            trend[c] = 0.0
    scores['trend'] = pd.Series(trend)

    # 综合得分：各因子百分位均值
    for col in scores.columns:
        scores[col] = scores[col].rank(pct=True)
    scores['composite'] = scores.mean(axis=1)
    scores = scores.dropna(subset=['composite'])

    top = scores.nlargest(min(top_n, len(scores)), 'composite').index.tolist()
    return top


# ══════════════════════════════════════════════════════════════════
#  通用回测函数（支持三种方案）
# ══════════════════════════════════════════════════════════════════

def _run_variant(price_df, volume_df, method='A'):
    """
    method: 'A' | 'B' | 'C'
    返回 (equity_dict, returns_dict)，key = 策略名 + 'SPY'
    """
    rf_daily = RISK_FREE_RATE / 252

    # ── 1. 确定初始宇宙和标的池 ────────────────────────────────
    non_cash = [c for c in price_df.columns if c != CASH_COL]

    if method == 'A':
        pool = _pool_current(price_df, volume_df)
        print(f"  [方案A] 固定池: {len(pool)} 个标的")
    elif method == 'B':
        pool = _pool_pit(price_df, volume_df)
        print(f"  [方案B] PIT池:  {len(pool)} 个标的 (anchor={price_df.index[0].date()})")
    elif method == 'C':
        pool = non_cash  # 方案C：宇宙 = 全部列，每期动态缩减
        stock_start = _build_stock_start(price_df)
        print(f"  [方案C] 全宇宙: {len(pool)} 个标的（每期动态缩减）")
    else:  # D
        pool = non_cash  # 方案D：宇宙 = 全部列，但每年重新 screen
        stock_start = _build_stock_start(price_df)
        d_active_pool: list = []   # 当前激活的子集，在循环中动态更新
        d_last_screen: int  = -1   # 上次 screen 的 t0
        print(f"  [方案D] 候选宇宙: {len(pool)} 个标的（每{SCREEN_INTERVAL}期重筛 TOP{SCREEN_TOP_N}）")

    # ── 2. 准备价格矩阵 ────────────────────────────────────────
    # 方案A/B：只保留固定池列；方案C：保留全部列
    use_cols = pool if method in ('A', 'B') else non_cash
    price_sel = price_df[use_cols].copy()

    # 注入现金列
    rng = np.random.default_rng(42)
    cash_rets_arr = rf_daily + rng.normal(0, CASH_VOL, len(price_sel))
    price_sel[CASH_COL] = 100.0 * np.cumprod(1.0 + cash_rets_arr)

    all_rets = price_sel.ffill().bfill().pct_change().dropna()

    # 切最后10年
    needed = int(10 * 252) + LOOKBACK_DAYS + 10
    all_rets  = all_rets.iloc[-needed:]
    price_sel = price_sel.iloc[-needed:]

    T, n_full = all_rets.shape
    n_rebal   = (T - LOOKBACK_DAYS) // REBAL_DAYS
    columns   = list(all_rets.columns)

    # 全局列索引（方案C用于权重映射）
    global_idx = {col: i for i, col in enumerate(columns)}

    cost_vec = np.array([
        COST_HK_BPS  / 10000 if col.endswith(".HK") else
        COST_OTC_BPS / 10000 if col in OTC_TICKERS  else
        COST_LISTED_BPS / 10000
        for col in columns
    ])
    spy_idx = columns.index("SPY") if "SPY" in columns else None

    strat_series: dict = {nm: [] for nm in STRATEGIES_V2}
    date_series:  dict = {nm: [] for nm in STRATEGIES_V2}
    spy_series, spy_dates = [], []
    w_prev   = {nm: np.zeros(n_full) for nm in STRATEGIES_V2}
    cb_state = {nm: False            for nm in STRATEGIES_V2}

    # ── 3. 主循环 ──────────────────────────────────────────────
    for i in range(n_rebal):
        t0  = LOOKBACK_DAYS + i * REBAL_DAYS
        t1  = min(t0 + REBAL_DAYS, T)
        period_len = t1 - t0
        rebal_date = all_rets.index[t0]
        hold_dates = list(all_rets.index[t0: t1])
        hist_rets  = all_rets.iloc[:t0]
        print(f"  [{method}] 期 {i+1:>3}/{n_rebal}  {rebal_date.date()}", end="\r")

        if method == 'C':
            # 动态计算当期可用标的（需要有 LOOKBACK_DAYS 的历史）
            req_start = rebal_date - pd.Timedelta(days=int(LOOKBACK_DAYS * 1.6))
            eligible  = [col for col, s in stock_start.items() if s <= req_start
                         and col in columns]
            local_cols = eligible + [CASH_COL]
            local_cols = [c for c in local_cols if c in all_rets.columns]
            train_local = all_rets[local_cols].iloc[t0 - LOOKBACK_DAYS: t0]
            p_tr_local  = price_sel[local_cols].iloc[t0 - LOOKBACK_DAYS: t0]
            hold_local  = all_rets[local_cols].iloc[t0: t1]
            n_local     = len(local_cols)
            tickers_l   = local_cols
        elif method == 'D':
            # 判断是否需要重新 screen（每 SCREEN_INTERVAL 期，或首次）
            if d_last_screen < 0 or (t0 - d_last_screen) >= SCREEN_INTERVAL:
                # 只用截至 t0 的历史数据重新打分
                rets_hist = all_rets.iloc[:t0]
                # 只考虑截至此时有足够数据的股票
                req_start = rebal_date - pd.Timedelta(days=int(LOOKBACK_DAYS * 1.6))
                eligible_now = [col for col, s in stock_start.items()
                                if s <= req_start and col in columns]
                if len(eligible_now) >= 5:
                    selected = _screen_at(
                        rets_hist[eligible_now + [CASH_COL]
                                  if CASH_COL in rets_hist.columns else eligible_now],
                        rf_daily, SCREEN_TOP_N
                    )
                    d_active_pool = [c for c in selected if c in columns]
                else:
                    d_active_pool = eligible_now
                d_last_screen = t0
                print(f"  [D] {rebal_date.date()} 重新筛选 → {len(d_active_pool)} 只: "
                      f"{d_active_pool[:5]}{'...' if len(d_active_pool)>5 else ''}")

            local_cols  = d_active_pool + [CASH_COL]
            local_cols  = [c for c in local_cols if c in all_rets.columns]
            train_local = all_rets[local_cols].iloc[t0 - LOOKBACK_DAYS: t0]
            p_tr_local  = price_sel[local_cols].iloc[t0 - LOOKBACK_DAYS: t0]
            hold_local  = all_rets[local_cols].iloc[t0: t1]
            n_local     = len(local_cols)
            tickers_l   = local_cols
        else:
            train_local = all_rets.iloc[t0 - LOOKBACK_DAYS: t0]
            p_tr_local  = price_sel.iloc[t0 - LOOKBACK_DAYS: t0]
            hold_local  = all_rets.iloc[t0: t1]
            n_local     = n_full
            tickers_l   = columns

        hold_full = all_rets.iloc[t0: t1]  # 方案C也用全局列计算SPY

        for name, fn in STRATEGIES_V2.items():
            try:
                w_local = fn(returns=train_local, rf_daily=rf_daily,
                             price_df=p_tr_local, tickers=tickers_l)
                w_local = trim_weights(w_local, MAX_HOLDINGS)
            except Exception:
                w_local = np.ones(n_local) / n_local

            w_local = apply_cluster_caps(w_local, tickers_l)

            # 方案C/D：映射到全局维度
            if method in ('C', 'D'):
                w_full = np.zeros(n_full)
                for j, col in enumerate(local_cols):
                    if col in global_idx:
                        w_full[global_idx[col]] = w_local[j]
                w = w_full
            else:
                w = w_local

            # 风险目标（hist_rets 始终用全局）
            w, _, _ = apply_vol_target(w, hist_rets, columns)

            # 回撤熔断
            if len(strat_series[name]) >= 20:
                recent = pd.Series(strat_series[name][-60:])
                w, _, cb_state[name] = apply_drawdown_cb(
                    w, recent, columns, prev_triggered=cb_state[name])

            daily_cost = (np.abs(w - w_prev[name]) * cost_vec).sum() / max(period_len, 1)
            daily_rets = hold_full.values @ w - daily_cost
            strat_series[name].extend(daily_rets.tolist())
            date_series[name].extend(hold_dates)
            w_prev[name] = w.copy()

        if spy_idx is not None:
            spy_series.extend(hold_full.iloc[:, spy_idx].tolist())
            spy_dates.extend(hold_dates)

    # 尾部残余
    t0_tail = LOOKBACK_DAYS + n_rebal * REBAL_DAYS
    if t0_tail < T:
        hold_tail  = all_rets.iloc[t0_tail: T]
        dates_tail = list(all_rets.index[t0_tail: T])
        for name in STRATEGIES_V2:
            strat_series[name].extend((hold_tail.values @ w_prev[name]).tolist())
            date_series[name].extend(dates_tail)
        if spy_idx is not None:
            spy_series.extend(hold_tail.iloc[:, spy_idx].tolist())
            spy_dates.extend(dates_tail)

    print()

    equity:  dict = {}
    returns: dict = {}
    for name in STRATEGIES_V2:
        s = pd.Series(strat_series[name], index=date_series[name])
        returns[name] = s
        equity[name]  = 100 * (1 + s).cumprod()

    if spy_series:
        s_spy = pd.Series(spy_series, index=spy_dates)
        returns["SPY"] = s_spy
        equity["SPY"]  = 100 * (1 + s_spy).cumprod()

    return equity, returns


# ══════════════════════════════════════════════════════════════════
#  指标计算
# ══════════════════════════════════════════════════════════════════

def _metrics(ret: pd.Series) -> dict:
    rf = RISK_FREE_RATE / 252
    n  = len(ret)
    if n < 20:
        return dict(ann=np.nan, sharpe=np.nan, maxdd=np.nan, total=np.nan)
    cum   = (1 + ret).cumprod()
    total = cum.iloc[-1] - 1
    ann   = (1 + total) ** (252 / n) - 1
    ex    = ret - rf
    sharpe = ex.mean() / (ex.std() + 1e-10) * np.sqrt(252)
    roll_max = cum.cummax()
    maxdd = ((cum - roll_max) / roll_max).min()
    return dict(ann=ann, sharpe=sharpe, maxdd=maxdd, total=total)


# ══════════════════════════════════════════════════════════════════
#  绘图
# ══════════════════════════════════════════════════════════════════

DARK_BG = "#070D1A"
METHOD_COLORS = {
    'A': '#3B82F6',   # 蓝色
    'B': '#22C55E',   # 绿色
    'C': '#F97316',   # 橙色
    'D': '#F43F5E',   # 玫红色
    'SPY': '#9CA3AF', # 灰色
}
METHOD_LABELS = {
    'A': '方案A 当前（前视偏差）',
    'B': '方案B PIT流动性',
    'C': '方案C Walk-Forward',
    'D': f'方案D 滚动年度筛选 TOP{SCREEN_TOP_N}',
    'SPY': 'SPY 基准',
}
METHOD_STYLE = {
    'A': '-',
    'B': '--',
    'C': ':',
    'D': '-.',
    'SPY': '-',
}


def _plot_comparison(all_equity: dict, out_path: str):
    """
    all_equity: {'A': {策略: equity_series, ...}, 'B': {...}, 'C': {...}}
    绘制各方案等权均值 + SPY 对比图
    """
    fig, ax = plt.subplots(figsize=(13, 6.5), facecolor=DARK_BG)
    ax.set_facecolor(DARK_BG)

    for method in ['A', 'B', 'C', 'D']:
        eq = all_equity.get(method, {})
        strats = [eq[k] for k in eq if k != 'SPY']
        if not strats:
            continue
        # 对齐日期并计算等权均值
        df = pd.concat(strats, axis=1).ffill()
        # 归一化到100
        df = df / df.iloc[0] * 100
        mean_nav = df.mean(axis=1)
        total_r = mean_nav.iloc[-1] / 100 - 1
        ax.plot(mean_nav.index, mean_nav.values,
                color=METHOD_COLORS[method],
                lw=2.0, ls=METHOD_STYLE[method],
                label=f"{METHOD_LABELS[method]}  总收益 {total_r*100:.0f}%",
                zorder=3)

    # SPY（从方案A取）
    if 'SPY' in all_equity.get('A', {}):
        spy_nav = all_equity['A']['SPY']
        spy_nav = spy_nav / spy_nav.iloc[0] * 100
        total_spy = spy_nav.iloc[-1] / 100 - 1
        ax.plot(spy_nav.index, spy_nav.values,
                color=METHOD_COLORS['SPY'], lw=1.5, ls='-', alpha=0.7,
                label=f"SPY 基准  总收益 {total_spy*100:.0f}%", zorder=2)

    # 装饰
    ax.set_title("回测偏差对比：当前 vs PIT流动性 vs Walk-Forward（10年）",
                 color='white', fontsize=14, pad=12)
    ax.set_ylabel("净值（起始=100）", color='#CBD5E1', fontsize=11)
    ax.tick_params(colors='#94A3B8', labelsize=9)
    for spine in ax.spines.values():
        spine.set_edgecolor('#1E293B')
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:.0f}"))
    ax.xaxis.set_major_locator(mticker.MaxNLocator(8))
    ax.grid(True, color='#1E293B', lw=0.5, alpha=0.8)
    legend = ax.legend(loc='upper left', fontsize=10,
                       facecolor='#0F172A', edgecolor='#334155',
                       labelcolor='white', framealpha=0.9)
    fig.tight_layout(pad=1.5)
    fig.savefig(out_path, dpi=150, facecolor=DARK_BG, bbox_inches='tight')
    plt.close(fig)
    print(f"  → 图表已保存: {out_path}")


def _plot_table(all_metrics: dict, out_path: str):
    """
    all_metrics: {'A': {策略: {ann, sharpe, maxdd}}, 'B': {...}, 'C': {...}}
    """
    strategies = list(STRATEGIES_V2.keys())
    methods    = ['A', 'B', 'C', 'D']
    col_labels = []
    data_ann, data_sh, data_dd = [], [], []

    for s in strategies:
        row_ann, row_sh, row_dd = [], [], []
        for m in methods:
            mt = all_metrics.get(m, {}).get(s, {})
            row_ann.append(mt.get('ann', np.nan))
            row_sh.append(mt.get('sharpe', np.nan))
            row_dd.append(mt.get('maxdd', np.nan))
        data_ann.append(row_ann)
        data_sh.append(row_sh)
        data_dd.append(row_dd)

    col_labels = [f'{m}\n年化' for m in methods] + \
                 [f'{m}\n夏普' for m in methods] + \
                 [f'{m}\n最大回撤' for m in methods]

    # 合并三组数据（横向排列）
    table_data = np.array([
        r_a + r_s + r_d
        for r_a, r_s, r_d in zip(data_ann, data_sh, data_dd)
    ])

    fig, ax = plt.subplots(figsize=(16, 5), facecolor=DARK_BG)
    ax.axis('off')
    ax.set_facecolor(DARK_BG)

    cell_text = []
    for row in table_data:
        cell_row = []
        for i, v in enumerate(row):
            if np.isnan(v):
                cell_row.append('—')
            elif i < 6:   # 年化 + 夏普
                cell_row.append(f"{v:.2f}" if i >= 3 else f"{v*100:.1f}%")
            else:         # 最大回撤
                cell_row.append(f"{v*100:.1f}%")
        cell_text.append(cell_row)

    # 颜色矩阵
    cell_colors = []
    for row in table_data:
        row_colors = []
        for i, v in enumerate(row):
            if np.isnan(v):
                row_colors.append('#1E293B')
            elif i < 3:   # 年化 — 越高越好
                intensity = min(max((v - 0.10) / 0.30, 0), 1)
                r = int(0x07 + intensity * (0x3B - 0x07))
                g = int(0x0D + intensity * (0x82 - 0x0D))
                b = int(0x1A + intensity * (0xF6 - 0x1A))
                row_colors.append(f'#{r:02x}{g:02x}{b:02x}')
            elif i < 6:   # 夏普 — 越高越好
                intensity = min(max((v - 0.3) / 1.5, 0), 1)
                r = int(0x07 + intensity * (0x22 - 0x07))
                g = int(0x0D + intensity * (0xC5 - 0x0D))
                b = int(0x1A + intensity * (0x5E - 0x1A))
                row_colors.append(f'#{r:02x}{g:02x}{b:02x}')
            else:         # 最大回撤 — 越低（接近0）越好
                intensity = min(max((-v - 0.05) / 0.40, 0), 1)
                r = int(0x07 + intensity * (0xF9 - 0x07))
                g = int(0x0D + intensity * (0x73 - 0x0D))
                b = int(0x1A + intensity * (0x16 - 0x1A))
                row_colors.append(f'#{r:02x}{g:02x}{b:02x}')
        cell_colors.append(row_colors)

    tbl = ax.table(
        cellText=cell_text,
        rowLabels=strategies,
        colLabels=col_labels,
        cellColours=cell_colors,
        rowColours=['#0F172A'] * len(strategies),
        colColours=['#1E293B'] * len(col_labels),
        cellLoc='center', loc='center',
    )
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(8.5)
    tbl.scale(1, 1.5)

    for (r, c), cell in tbl.get_celld().items():
        cell.set_text_props(color='white')
        cell.set_edgecolor('#334155')

    ax.set_title("各策略三方案对比（年化收益 / 夏普 / 最大回撤）",
                 color='white', fontsize=12, pad=10)
    fig.tight_layout(pad=1.0)
    fig.savefig(out_path, dpi=150, facecolor=DARK_BG, bbox_inches='tight')
    plt.close(fig)
    print(f"  → 表格已保存: {out_path}")


# ══════════════════════════════════════════════════════════════════
#  主函数
# ══════════════════════════════════════════════════════════════════

def main():
    os.makedirs(_OUT, exist_ok=True)

    print("加载数据...")
    price_df, volume_df = _load()
    print(f"  价格数据: {price_df.shape}  成交量: {volume_df.shape}")
    print(f"  日期范围: {price_df.index[0].date()} → {price_df.index[-1].date()}")

    all_equity:  dict = {}
    all_returns: dict = {}
    all_metrics: dict = {}

    for method in ['A', 'B', 'C', 'D']:
        print(f"\n{'─'*60}")
        print(f"运行方案{method}...")
        eq, ret = _run_variant(price_df, volume_df, method=method)
        all_equity[method]  = eq
        all_returns[method] = ret
        # 计算指标
        mt = {}
        for name, r in ret.items():
            mt[name] = _metrics(r)
        all_metrics[method] = mt

        # 打印摘要
        print(f"\n  方案{method} 结果摘要：")
        strats = [k for k in eq if k != 'SPY']
        ann_vals  = [all_metrics[method][s]['ann']    for s in strats if not np.isnan(all_metrics[method][s]['ann'])]
        sh_vals   = [all_metrics[method][s]['sharpe'] for s in strats if not np.isnan(all_metrics[method][s]['sharpe'])]
        dd_vals   = [all_metrics[method][s]['maxdd']  for s in strats if not np.isnan(all_metrics[method][s]['maxdd'])]
        if ann_vals:
            print(f"    策略均值 — 年化: {np.mean(ann_vals)*100:.1f}%  "
                  f"夏普: {np.mean(sh_vals):.2f}  "
                  f"最大回撤: {np.mean(dd_vals)*100:.1f}%")
        if 'SPY' in all_metrics[method]:
            m = all_metrics[method]['SPY']
            print(f"    SPY      — 年化: {m['ann']*100:.1f}%  "
                  f"夏普: {m['sharpe']:.2f}  "
                  f"最大回撤: {m['maxdd']*100:.1f}%")

    # ── 保存 CSV ─────────────────────────────────────────────────
    print("\n保存 CSV...")
    csv_parts = {}
    for method in ['A', 'B', 'C', 'D']:
        for name, eq in all_equity[method].items():
            col_name = f"{method}_{name}"
            csv_parts[col_name] = eq
    nav_df = pd.DataFrame(csv_parts)
    nav_df.to_csv(os.path.join(_OUT, "nav_compare_bias.csv"))
    print(f"  → {os.path.join(_OUT, 'nav_compare_bias.csv')}")

    # ── 绘图 ─────────────────────────────────────────────────────
    print("\n生成图表...")
    _plot_comparison(all_equity, os.path.join(_OUT, "nav_compare_bias.png"))
    _plot_table(all_metrics, os.path.join(_OUT, "nav_compare_bias_table.png"))

    # ── 最终对比摘要 ─────────────────────────────────────────────
    print("\n" + "═" * 60)
    print("  三方案对比摘要（策略等权均值）")
    print("═" * 60)
    print(f"  {'方案':<24} {'年化收益':>10} {'夏普比率':>10} {'最大回撤':>10}")
    print(f"  {'─'*24} {'─'*10} {'─'*10} {'─'*10}")
    for method in ['A', 'B', 'C', 'D']:
        strats = [k for k in all_metrics[method] if k != 'SPY']
        ann = np.nanmean([all_metrics[method][s]['ann']    for s in strats])
        sh  = np.nanmean([all_metrics[method][s]['sharpe'] for s in strats])
        dd  = np.nanmean([all_metrics[method][s]['maxdd']  for s in strats])
        label = {
            'A': '方案A 当前（前视偏差）',
            'B': '方案B PIT流动性',
            'C': '方案C Walk-Forward',
            'D': f'方案D 滚动筛选TOP{SCREEN_TOP_N}',
        }[method]
        print(f"  {label:<24} {ann*100:>9.1f}%  {sh:>9.2f}  {dd*100:>9.1f}%")
    # SPY
    spy_m = all_metrics['A'].get('SPY', {})
    if spy_m:
        print(f"  {'SPY 基准':<24} {spy_m['ann']*100:>9.1f}%  "
              f"{spy_m['sharpe']:>9.2f}  {spy_m['maxdd']*100:>9.1f}%")
    print("═" * 60)


if __name__ == "__main__":
    main()
