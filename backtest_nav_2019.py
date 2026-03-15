"""
backtest_nav_2019.py — 2019 年起各策略净值曲线 + 指标对比图
========================================================
用法:
    python3 backtest_nav_2019.py

改进版：每个调仓周期滚动筛选股票池（仅使用当期 t0 之前的数据），
消除固定池带来的前视偏差（look-ahead bias）。

输出:
    marketing/posts/nav_2019.png     — 总览净值图
    marketing/posts/nav_2019.csv     — 净值数据
    marketing/posts/nav_XXX_spy.png  — 各策略单图（7张）
"""

import os
import sys
import numpy as np
import pandas as pd
from concurrent.futures import ThreadPoolExecutor

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
from matplotlib.lines import Line2D
import matplotlib.font_manager as _fm

for _f in ['PingFang HK', 'Hiragino Sans GB', 'STHeiti', 'Arial Unicode MS']:
    if any(_f == ff.name for ff in _fm.fontManager.ttflist):
        plt.rcParams['font.family'] = _f
        plt.rcParams['axes.unicode_minus'] = False
        break

# ── 项目内部导入 ──────────────────────────────────────────────────
from config_v2 import (
    _BASE, RISK_FREE_RATE, LOOKBACK_DAYS, CASH_COL, CASH_VOL,
    OTC_TICKERS, FORCE_EXCLUDE,
    COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS,
    MAX_HOLDINGS, MIN_ADV_USD, MIN_ADV_HKD, HK_ZERO_VOL_MAX,
)
from strategies_v2 import STRATEGIES_V2, trim_weights, apply_cluster_caps
from backtest_v2    import calc_metrics, apply_vol_target, apply_drawdown_cb

# ── 配置 ──────────────────────────────────────────────────────────
REBAL_DAYS    = 21
START_DATE    = "2019-01-01"
END_DATE      = "2025-12-31"      # 回测截止日
TOP_N_ROLLING = 35                # 每期最多纳入的股票数（策略再从中选 MAX_HOLDINGS=20）

OUT_PNG = os.path.join(_BASE, "marketing/posts/nav_2019.png")
OUT_CSV = os.path.join(_BASE, "marketing/posts/nav_2019.csv")

STRATEGY_ORDER = [
    "制度集成",
    "横截面动量", "最大分散化", "收缩最大分散",
    "HRP层次RP", "风险平价", "最小波动", "反转分散化",
]
COLORS = {
    "制度集成":    "#FFFFFF",
    "横截面动量":  "#3B82F6",
    "最大分散化":  "#10B981",
    "收缩最大分散":"#A78BFA",
    "HRP层次RP":  "#F59E0B",
    "风险平价":    "#F87171",
    "最小波动":    "#22D3EE",
    "反转分散化":  "#FB923C",
    "SPY":         "#64748B",
}


# ── 滚动流动性筛选 ────────────────────────────────────────────────
def _rolling_liquid(price_up_to_t0: pd.DataFrame,
                    volume_up_to_t0: pd.DataFrame,
                    top_n: int,
                    rf_daily: float) -> list:
    """
    仅使用 t0 之前的历史数据筛选当期流动性合格股票。
    步骤：
      1. 近60日流动性过滤（ADV 阈值）
      2. 按 12-1月动量 + Sharpe 综合打分，取 top_n
    返回股票代码列表（不含CASH）。
    """
    if len(price_up_to_t0) < 63:
        return []

    non_cash = [c for c in price_up_to_t0.columns if c != CASH_COL]
    p60 = price_up_to_t0[non_cash].tail(60)
    v60 = (volume_up_to_t0.reindex(columns=non_cash)
           .tail(60).reindex(index=p60.index).fillna(0))
    adv = (p60 * v60).mean()

    # ── 步骤1：流动性过滤 ─────────────────────────────────────────
    liquid = []
    for ticker in adv.index:
        if ticker in FORCE_EXCLUDE:
            continue
        if ticker in OTC_TICKERS:
            liquid.append(ticker)           # OTC 豁免流动性检查
            continue
        if ticker.endswith('.HK'):
            # 港股壳股排除
            v252 = volume_up_to_t0[ticker].tail(252) if ticker in volume_up_to_t0.columns else pd.Series()
            zero_ratio = (v252 == 0).mean() if len(v252) > 0 else 1.0
            if adv[ticker] >= MIN_ADV_HKD and zero_ratio <= HK_ZERO_VOL_MAX:
                liquid.append(ticker)
        else:
            if adv[ticker] >= MIN_ADV_USD:
                liquid.append(ticker)

    if not liquid:
        return []
    if len(liquid) <= top_n:
        return liquid

    # ── 步骤2：动量+Sharpe 打分，取 top_n ────────────────────────
    p = price_up_to_t0[liquid]
    ret = p.ffill().pct_change().dropna()

    if len(ret) < 252:
        return liquid[:top_n]

    # 12-1 月动量
    r12 = (1 + ret.iloc[-252:]).prod() - 1
    r1  = (1 + ret.iloc[-21:]).prod()  - 1
    mom = (r12 - r1).reindex(liquid)

    # Sharpe
    exc = ret.iloc[-252:] - rf_daily
    sharpe = (exc.mean() / (exc.std() + 1e-10) * np.sqrt(252)).reindex(liquid)

    score = (mom.rank(pct=True).fillna(0.5) +
             sharpe.rank(pct=True).fillna(0.5)) / 2

    return score.nlargest(top_n).index.tolist()


# ── 核心回测（滚动选股版）────────────────────────────────────────
def run_backtest_rolling(all_rets:   pd.DataFrame,
                         price_sel:  pd.DataFrame,
                         volume_sel: pd.DataFrame,
                         rf_daily:   float,
                         rebal_days: int = 21):
    """
    每个调仓期在 t0 之前的数据上滚动筛选股票池，消除前视偏差。
    额外收集每日收益序列用于绘制净值曲线。
    """
    T, n    = all_rets.shape
    n_rebal = (T - LOOKBACK_DAYS) // rebal_days
    if n_rebal < 2:
        return {}, {}, None, None

    columns  = list(all_rets.columns)
    t_start  = all_rets.index[LOOKBACK_DAYS]
    t_end    = all_rets.index[LOOKBACK_DAYS + n_rebal * rebal_days - 1]
    spy_idx  = columns.index("SPY") if "SPY" in columns else None

    # 成本向量（全宇宙，按列对齐）
    cost_vec = np.array([
        COST_HK_BPS    / 10000 if col.endswith('.HK') else
        COST_OTC_BPS   / 10000 if col in OTC_TICKERS else
        COST_LISTED_BPS / 10000
        for col in columns
    ])

    _run_names = list(STRATEGIES_V2.keys())
    strat_rets: dict = {nm: []            for nm in _run_names}
    date_list:  list = []
    spy_rets_all: list = []
    # 权重和熔断状态在全宇宙空间跟踪
    w_prev    = {nm: np.zeros(n) for nm in _run_names}
    cb_state  = {nm: False       for nm in _run_names}

    for i in range(n_rebal):
        t0 = LOOKBACK_DAYS + i * rebal_days
        t1 = min(t0 + rebal_days, T)

        print(f"    期 {i+1:>3}/{n_rebal}  {all_rets.index[t0].date()}", end="\r")
        date_list.extend(all_rets.index[t0:t1].tolist())

        # ── 滚动筛选：仅用 t0 之前数据 ───────────────────────────
        price_hist  = price_sel.iloc[:t0]
        volume_hist = volume_sel.iloc[:t0]
        selected    = _rolling_liquid(price_hist, volume_hist, TOP_N_ROLLING, rf_daily)

        # 保证 CASH 存在
        sel_with_cash = selected + ([CASH_COL] if CASH_COL in columns else [])
        sel_with_cash = [s for s in sel_with_cash if s in columns]

        if not sel_with_cash:
            # 兜底：全现金
            for name in STRATEGIES_V2:
                strat_rets[name].extend([rf_daily] * (t1 - t0))
            if spy_idx is not None:
                spy_rets_all.extend(all_rets.iloc[t0:t1, spy_idx].tolist())
            continue

        # 子集索引（在全宇宙中的位置）
        sel_idx = [columns.index(s) for s in sel_with_cash]

        # 训练数据和价格（仅选中股票，含预热窗口）
        train   = all_rets.iloc[t0 - LOOKBACK_DAYS: t0, sel_idx]
        p_tr    = price_sel.iloc[t0 - LOOKBACK_DAYS: t0, sel_idx]
        hold    = all_rets.iloc[t0: t1]           # 全宇宙（用于持仓期收益）
        hist_full = all_rets.iloc[:t0]            # 全宇宙历史（vol_target 用）
        period_len = t1 - t0
        sel_tickers = list(train.columns)
        cash_col_in_sel = CASH_COL if CASH_COL in sel_tickers else None

        # ── 并行计算各策略在子集上的原始权重 ─────────────────────
        def _one_weight(args):
            nm, func = args
            try:
                ww = func(returns=train, rf_daily=rf_daily,
                          price_df=p_tr, tickers=sel_tickers)
                ww = trim_weights(ww, MAX_HOLDINGS)
            except Exception:
                ww = np.ones(len(sel_tickers)) / len(sel_tickers)
            return nm, apply_cluster_caps(ww, sel_tickers)

        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as ex:
            raw_w_sel = dict(ex.map(_one_weight, STRATEGIES_V2.items()))

        # ── 顺序应用风控，映射回全宇宙 ────────────────────────────
        for name in STRATEGIES_V2:
            # 子集权重 → 全宇宙权重（非选中=0）
            w_sub   = raw_w_sel[name]
            w_full  = np.zeros(n)
            for j, s in enumerate(sel_with_cash):
                w_full[columns.index(s)] = w_sub[j]

            # Vol 目标（用全宇宙权重 + 全宇宙历史收益）
            w_full, _, _ = apply_vol_target(w_full, hist_full, columns)

            # 回撤熔断（用已有收益序列）
            if len(strat_rets[name]) >= 20:
                recent_pr = pd.Series(strat_rets[name][-60:])
                w_full, _, cb_state[name] = apply_drawdown_cb(
                    w_full, recent_pr, columns, prev_triggered=cb_state[name])

            # 成本（全宇宙换手率）
            turnover   = np.abs(w_full - w_prev[name])
            daily_cost = (turnover * cost_vec).sum() / max(period_len, 1)

            daily_rets = hold.values @ w_full - daily_cost
            strat_rets[name].extend(daily_rets.tolist())
            w_prev[name] = w_full.copy()

        if spy_idx is not None:
            spy_rets_all.extend(hold.iloc[:, spy_idx].tolist())

    print()

    date_idx   = pd.DatetimeIndex(date_list)
    nav_series: dict = {}
    metrics:    dict = {}

    for name, rets in strat_rets.items():
        s = pd.Series(rets, index=date_idx, dtype=float)
        nav_series[name] = (1 + s).cumprod()
        metrics[name]    = calc_metrics(s, rf_daily)

    if spy_rets_all:
        s_spy = pd.Series(spy_rets_all, index=date_idx, dtype=float)
        nav_series["SPY"] = (1 + s_spy).cumprod()
        metrics["SPY"]    = calc_metrics(s_spy, rf_daily)

    return metrics, nav_series, t_start, t_end


# ── 绘图：总览图 ─────────────────────────────────────────────────
def plot_nav_overview(nav_series, metrics, t_start, t_end, out_path):
    BG, CARD, GRID = "#070D1A", "#0F172A", "#1E293B"
    fig = plt.figure(figsize=(14, 10), facecolor=BG)
    gs  = fig.add_gridspec(2, 1, height_ratios=[3, 1.5], hspace=0.40,
                           left=0.07, right=0.97, top=0.93, bottom=0.10)
    ax1 = fig.add_subplot(gs[0])
    ax2 = fig.add_subplot(gs[1])

    for ax in (ax1, ax2):
        ax.set_facecolor(CARD)
        ax.tick_params(colors='#94A3B8', labelsize=9)
        for spine in ax.spines.values(): spine.set_color(GRID)

    ax1.set_title(
        f"QuantEdge 各策略净值曲线（滚动选股）  ·  {t_start.strftime('%Y-%m-%d')} → {t_end.strftime('%Y-%m-%d')}",
        color='#F1F5F9', fontsize=12, fontweight='bold', pad=10)
    ax1.set_ylabel('累计净值（起始=1）', color='#94A3B8', fontsize=9)
    ax1.yaxis.set_major_formatter(mtick.FormatStrFormatter('%.1fx'))
    ax1.grid(True, alpha=0.18, color=GRID)
    ax1.axhline(1.0, color=GRID, linewidth=0.9, linestyle='--')

    if "SPY" in nav_series:
        ax1.plot(nav_series["SPY"].index, nav_series["SPY"].values,
                 color='#64748B', linewidth=1.4, linestyle='--',
                 label='SPY（基准）', alpha=0.9, zorder=2)

    for name in STRATEGY_ORDER:
        if name not in nav_series: continue
        lw, zo = (2.8, 10) if name == "制度集成" else (1.6, 3)
        ax1.plot(nav_series[name].index, nav_series[name].values,
                 color=COLORS.get(name, '#94A3B8'), linewidth=lw,
                 label=name, zorder=zo,
                 alpha=1.0 if name == "制度集成" else 0.82)

    ax1.legend(loc='upper left', fontsize=8.5, framealpha=0.35,
               facecolor=CARD, edgecolor=GRID, labelcolor='#F1F5F9', ncol=3)
    ax1.set_xlim(nav_series[list(nav_series.keys())[0]].index[0],
                 nav_series[list(nav_series.keys())[0]].index[-1])

    # 下图：Sharpe + 年化双轴
    strats_b = [s for s in STRATEGY_ORDER if s in metrics] + ["SPY"]
    sharpes  = [metrics[s].get("夏普比率", 0) for s in strats_b]
    annuals  = [metrics[s].get("年化收益",  0) for s in strats_b]
    colors_b = [COLORS.get(s, '#94A3B8')       for s in strats_b]
    x_pos    = np.arange(len(strats_b))
    w_bar    = 0.38
    ax2b     = ax2.twinx()
    ax2b.set_facecolor(CARD)
    for spine in ax2b.spines.values(): spine.set_color(GRID)

    ax2.bar(x_pos - w_bar/2, sharpes, w_bar, color=colors_b, alpha=0.90)
    ax2b.bar(x_pos + w_bar/2, [a*100 for a in annuals], w_bar, color=colors_b, alpha=0.45)
    ax2.set_xticks(x_pos)
    ax2.set_xticklabels(strats_b, rotation=28, ha='right', fontsize=8.5, color='#94A3B8')
    ax2.set_ylabel('Sharpe 比率', color='#94A3B8', fontsize=9)
    ax2b.set_ylabel('年化收益 (%)', color='#94A3B8', fontsize=9)
    ax2.tick_params(colors='#94A3B8'); ax2b.tick_params(colors='#94A3B8')
    ax2.axhline(0, color=GRID, linewidth=0.8)
    ax2.grid(True, alpha=0.12, color=GRID, axis='y')
    ax2.set_title('各策略 Sharpe（实色·左轴） / 年化收益（淡色·右轴）',
                  color='#94A3B8', fontsize=9, pad=5)
    for i, val in enumerate(sharpes):
        ax2.text(x_pos[i] - w_bar/2, max(val, 0) + 0.02, f'{val:.2f}',
                 ha='center', va='bottom', color='#F1F5F9', fontsize=7.5)

    ens_m = metrics.get("制度集成", {})
    spy_m = metrics.get("SPY", {})
    fig.text(0.5, 0.03,
             f"制度集成：年化 {ens_m.get('年化收益',0):+.1%}  Sharpe {ens_m.get('夏普比率',0):.2f}  "
             f"最大回撤 {ens_m.get('最大回撤',0):.1%}     "
             f"vs SPY：年化 {spy_m.get('年化收益',0):+.1%}  Sharpe {spy_m.get('夏普比率',0):.2f}  "
             f"最大回撤 {spy_m.get('最大回撤',0):.1%}",
             ha='center', fontsize=9, color='#64748B', style='italic')
    fig.text(0.5, 0.01,
             "滚动选股 · 含交易成本（主板0.10%/OTC1.50%/港股0.20%）· 动态风险目标 · 回撤熔断",
             ha='center', fontsize=7.5, color='#475569')

    plt.savefig(out_path, dpi=150, bbox_inches='tight', facecolor=BG)
    plt.close()
    print(f"总览图已保存：{out_path}")


# ── 绘图：单策略 vs SPY ──────────────────────────────────────────
def plot_single_strategy(name, color, nav_series, metrics, t_start, t_end):
    BG, CARD, GRID = "#070D1A", "#0F172A", "#1E293B"

    strat_nav = nav_series[name]
    spy_nav   = nav_series["SPY"]
    sm = metrics[name]
    bm = metrics["SPY"]

    dd_s = ((strat_nav - strat_nav.cummax()) / strat_nav.cummax()) * 100
    dd_b = ((spy_nav   - spy_nav.cummax())   / spy_nav.cummax())   * 100

    fig = plt.figure(figsize=(11, 8), facecolor=BG)
    gs  = fig.add_gridspec(3, 1, height_ratios=[2.8, 1.2, 0.75],
                           hspace=0.42, left=0.08, right=0.97,
                           top=0.91, bottom=0.05)
    ax1 = fig.add_subplot(gs[0])
    ax2 = fig.add_subplot(gs[1])
    ax3 = fig.add_subplot(gs[2])

    for ax in (ax1, ax2):
        ax.set_facecolor(CARD)
        ax.tick_params(colors='#94A3B8', labelsize=8.5)
        for spine in ax.spines.values(): spine.set_color(GRID)

    ax1.set_title(
        f"QuantEdge  {name}  vs  SPY  ·  {t_start.strftime('%Y-%m-%d')} → {t_end.strftime('%Y-%m-%d')}",
        color='#F1F5F9', fontsize=12, fontweight='bold', pad=8)
    ax1.set_ylabel('累计净值（起始=1）', color='#94A3B8', fontsize=8.5)
    ax1.yaxis.set_major_formatter(mtick.FormatStrFormatter('%.1fx'))
    ax1.grid(True, alpha=0.15, color=GRID)
    ax1.axhline(1.0, color=GRID, linewidth=0.8, linestyle='--')

    ax1.plot(spy_nav.index, spy_nav.values,
             color='#64748B', linewidth=1.5, linestyle='--', label='SPY', alpha=0.9)
    ax1.plot(strat_nav.index, strat_nav.values,
             color=color, linewidth=2.4, label=name, zorder=5)
    ax1.fill_between(strat_nav.index, strat_nav.values, spy_nav.values,
                     where=(strat_nav.values >= spy_nav.values),
                     alpha=0.12, color=color, interpolate=True)
    ax1.fill_between(strat_nav.index, strat_nav.values, spy_nav.values,
                     where=(strat_nav.values < spy_nav.values),
                     alpha=0.10, color='#EF4444', interpolate=True)
    ax1.legend(loc='upper left', fontsize=9, framealpha=0.3,
               facecolor=CARD, edgecolor=GRID, labelcolor='#F1F5F9')
    ax1.set_xlim(strat_nav.index[0], strat_nav.index[-1])
    ax1.annotate(f"{strat_nav.iloc[-1]:.2f}x",
                 xy=(strat_nav.index[-1], strat_nav.iloc[-1]),
                 xytext=(-44, 5), textcoords='offset points',
                 color=color, fontsize=8.5, fontweight='bold')
    ax1.annotate(f"{spy_nav.iloc[-1]:.2f}x",
                 xy=(spy_nav.index[-1], spy_nav.iloc[-1]),
                 xytext=(-44, -14), textcoords='offset points',
                 color='#64748B', fontsize=8.5)

    ax2.fill_between(dd_s.index, dd_s.values, 0, alpha=0.55, color=color)
    ax2.fill_between(dd_b.index, dd_b.values, 0, alpha=0.25, color='#64748B')
    ax2.plot(dd_s.index, dd_s.values, color=color,     linewidth=0.8)
    ax2.plot(dd_b.index, dd_b.values, color='#64748B', linewidth=0.8, linestyle='--')
    ax2.set_ylabel('回撤 (%)', color='#94A3B8', fontsize=8.5)
    ax2.set_title('最大回撤对比', color='#94A3B8', fontsize=8.5, pad=4)
    ax2.grid(True, alpha=0.12, color=GRID, axis='y')
    ax2.set_xlim(strat_nav.index[0], strat_nav.index[-1])
    ax2.yaxis.set_major_formatter(mtick.FormatStrFormatter('%.0f%%'))

    ax3.set_facecolor(BG)
    for spine in ax3.spines.values(): spine.set_visible(False)
    ax3.set_xticks([]); ax3.set_yticks([])
    ax3.plot([0, 1], [0.38, 0.38], color=GRID, linewidth=0.7,
             transform=ax3.transAxes, clip_on=False)

    METRICS = [
        ("年化收益", f"{sm['年化收益']:+.1%}", f"{bm['年化收益']:+.1%}"),
        ("Sharpe",  f"{sm['夏普比率']:.2f}",  f"{bm['夏普比率']:.2f}"),
        ("最大回撤", f"{sm['最大回撤']:.1%}",  f"{bm['最大回撤']:.1%}"),
        ("卡玛比率", f"{sm['卡玛比率']:.2f}",  f"{bm['卡玛比率']:.2f}"),
        ("总收益",  f"{sm['总收益率']:+.0%}",  f"{bm['总收益率']:+.0%}"),
    ]
    for i, (label, sv, bv) in enumerate(METRICS):
        cx = (i + 0.75) / len(METRICS)
        ax3.text(cx, 0.86, label, ha='center', va='center',
                 color='#64748B', fontsize=7.5, transform=ax3.transAxes)
        ax3.text(cx, 0.55, sv, ha='center', va='center',
                 color=color, fontsize=11, fontweight='bold', transform=ax3.transAxes)
        ax3.text(cx, 0.20, bv, ha='center', va='center',
                 color='#64748B', fontsize=9, transform=ax3.transAxes)
    ax3.text(0.01, 0.55, name,  ha='left', va='center', color=color,
             fontsize=8, fontweight='bold', transform=ax3.transAxes)
    ax3.text(0.01, 0.20, 'SPY', ha='left', va='center', color='#64748B',
             fontsize=8, transform=ax3.transAxes)

    out = os.path.join(_BASE, f"marketing/posts/nav_{name}_spy.png")
    plt.savefig(out, dpi=140, bbox_inches='tight', facecolor=BG)
    plt.close()
    return out


# ── 打印指标表 ────────────────────────────────────────────────────
def print_metrics(metrics, t_start, t_end):
    print("\n" + "═"*82)
    print(f"  策略回测指标（滚动选股）  {t_start.date()} → {t_end.date()}")
    print("═"*82)
    print(f"  {'策略':<14} {'年化收益':>10} {'Sharpe':>8} {'最大回撤':>10} {'卡玛':>8} {'总收益':>10}")
    print("  " + "─"*62)
    for s in STRATEGY_ORDER + ["SPY"]:
        if s not in metrics: continue
        m = metrics[s]
        marker = " ←集成" if s == "制度集成" else ("  ←基准" if s == "SPY" else "")
        print(f"  {s:<14} {m.get('年化收益',0):>+10.1%} {m.get('夏普比率',0):>8.2f} "
              f"{m.get('最大回撤',0):>10.1%} {m.get('卡玛比率',0):>8.2f} "
              f"{m.get('总收益率',0):>+10.0%}{marker}")
    print("═"*82)
    print("  注：滚动选股（每期仅用t0前数据）· 含交易成本 · 动态风险目标 · 回撤熔断")
    print("═"*82)


# ── 主流程 ─────────────────────────────────────────────────────────
def main():
    rf_daily = RISK_FREE_RATE / 252

    # 1. 加载缓存
    ten_y = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    vol_c = os.path.join(_BASE, "universe_price_cache_v2_volume.csv")
    print("[1/5] 加载价格数据...")
    if not os.path.exists(ten_y):
        print(f"  ⚠ 未找到10年缓存，请先运行 backtest_v2.py")
        sys.exit(1)

    price_df  = pd.read_csv(ten_y, index_col=0, parse_dates=True)
    volume_df = (pd.read_csv(vol_c, index_col=0, parse_dates=True)
                 if os.path.exists(vol_c)
                 else pd.DataFrame(index=price_df.index,
                                   columns=price_df.columns, dtype=float).fillna(0))
    print(f"  数据范围：{price_df.index[0].date()} → {price_df.index[-1].date()}")

    # 2. 裁剪到 END_DATE
    end_dt = pd.Timestamp(END_DATE)
    price_df  = price_df[price_df.index <= end_dt]
    volume_df = volume_df[volume_df.index <= end_dt]
    print(f"  裁剪至：{price_df.index[-1].date()}")

    # 3. 全宇宙（含CASH）+ 收益率
    all_cols  = list(price_df.columns)
    price_sel = price_df.copy()
    rng = np.random.default_rng(42)
    cash_rets = rf_daily + rng.normal(0, CASH_VOL, len(price_sel))
    price_sel[CASH_COL] = 100.0 * np.cumprod(1.0 + cash_rets)
    volume_sel = volume_df.reindex(columns=price_sel.columns).fillna(0)
    all_rets   = price_sel.ffill().bfill().pct_change().dropna()

    # 4. 截取 START_DATE（含 LOOKBACK_DAYS 预热）
    start_dt  = pd.Timestamp(START_DATE)
    idx_start = max(0, all_rets.index.searchsorted(start_dt) - LOOKBACK_DAYS - 10)
    rets_w    = all_rets.iloc[idx_start:]
    price_w   = price_sel.iloc[idx_start:]
    volume_w  = volume_sel.iloc[idx_start:]

    print(f"\n[2/5] 回测区间：{rets_w.index[0].date()} → {rets_w.index[-1].date()}")
    print(f"      全宇宙：{len(all_rets.columns)} 只  ·  每期动态筛选 top {TOP_N_ROLLING}")

    # 5. 运行回测
    print(f"\n[3/5] 运行滚动回测...")
    metrics, nav_series, t_start, t_end = run_backtest_rolling(
        rets_w, price_w, volume_w, rf_daily, REBAL_DAYS)

    if not nav_series:
        print("  ⚠ 回测无结果")
        sys.exit(1)

    print_metrics(metrics, t_start, t_end)

    # 6. 保存 CSV
    nav_df = pd.DataFrame(nav_series)
    nav_df.to_csv(OUT_CSV)
    print(f"\n净值数据已保存：{OUT_CSV}")

    # 7. 总览图
    print(f"\n[4/5] 生成总览净值图...")
    plot_nav_overview(nav_series, metrics, t_start, t_end, OUT_PNG)

    # 8. 各策略单图
    print(f"\n[5/5] 生成各策略单图...")
    single_colors = {
        "横截面动量": "#3B82F6", "最大分散化":  "#10B981",
        "收缩最大分散":"#A78BFA", "HRP层次RP":  "#F59E0B",
        "风险平价":   "#F87171", "最小波动":    "#22D3EE",
        "反转分散化": "#FB923C",
    }
    for name, color in single_colors.items():
        if name in nav_series and "SPY" in nav_series:
            out = plot_single_strategy(name, color, nav_series, metrics, t_start, t_end)
            print(f"  ✓ {name:14} → {os.path.basename(out)}")

    print("\n✓ 全部完成")


if __name__ == "__main__":
    main()
