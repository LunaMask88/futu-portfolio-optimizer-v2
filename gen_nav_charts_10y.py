"""
gen_nav_charts_10y.py — 用 strategy_equity_latest.png 同源数据生成文章配图
==========================================================================
复用 plot_strategy_equity.py 的数据和回测逻辑（universe_price_cache_v2_10y.csv
+ get_fixed_pool），生成：
  marketing/posts/nav_10y.csv               ← 全策略 + SPY 日度净值
  marketing/posts/nav_10y.png               ← 总览图（简化版）
  marketing/posts/nav_10y_横截面动量_spy.png ← 7 张单策略 vs SPY（3 panel）
  ...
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

# ── 中文字体 ─────────────────────────────────────────────────────────
_CJK = ["PingFang HK", "PingFang SC", "Arial Unicode MS",
        "Heiti TC", "Hiragino Sans GB", "SimHei"]
_avail = {f.name for f in _fm.fontManager.ttflist}
for _f in _CJK:
    if _f in _avail:
        rcParams["font.sans-serif"] = [_f] + rcParams.get("font.sans-serif", [])
        rcParams["font.family"] = "sans-serif"
        break
rcParams["axes.unicode_minus"] = False

_BASE  = os.path.dirname(os.path.abspath(__file__))
_OUT   = os.path.join(_BASE, "marketing", "posts")
sys.path.insert(0, _BASE)

from config_v2 import (
    RISK_FREE_RATE, LOOKBACK_DAYS, CASH_COL, CASH_VOL,
    MAX_HOLDINGS, OTC_TICKERS,
    COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS,
    VOL_TARGET, VOL_LOOKBACK, VOL_SCALE_MAX, VOL_SCALE_MIN,
    DD_THRESHOLD, DD_RECOVERY, DD_SCALE,
    HK_CAP_PER_STRATEGY,
)
from data_v2 import get_fixed_pool
from strategies_v2 import STRATEGIES_V2, trim_weights, apply_cluster_caps
from backtest_v2 import apply_vol_target, apply_drawdown_cb

REBAL_DAYS = 21

# ── 颜色配置（与 plot_strategy_equity.py 对齐）────────────────────
COLORS = {
    "横截面动量":  "#1D3557",
    "最大分散化":  "#F4A261",
    "收缩最大分散": "#E63946",
    "HRP层次RP":  "#457B9D",
    "风险平价":    "#6A0572",
    "最小波动":    "#A8DADC",
    "反转分散化":  "#FF6B35",
    "SPY":        "#888888",
}


# ══════════════════════════════════════════════════════════════════════
#  1. 数据加载
# ══════════════════════════════════════════════════════════════════════

def _load():
    ten_y = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    vol_c = os.path.join(_BASE, "universe_price_cache_v2_volume.csv")
    price_df  = pd.read_csv(ten_y, index_col=0, parse_dates=True)
    price_df.index = pd.to_datetime(price_df.index).tz_localize(None)
    if os.path.exists(vol_c):
        volume_df = pd.read_csv(vol_c, index_col=0, parse_dates=True)
        volume_df.index = pd.to_datetime(volume_df.index).tz_localize(None)
    else:
        volume_df = pd.DataFrame(
            index=price_df.index, columns=price_df.columns, dtype=float).fillna(0)
    return price_df, volume_df


# ══════════════════════════════════════════════════════════════════════
#  2. 回测（完整复现 plot_strategy_equity._run_10y，不含漂移模拟）
# ══════════════════════════════════════════════════════════════════════

def _run_10y(price_df, volume_df):
    rf_daily = RISK_FREE_RATE / 252

    non_cash = [c for c in price_df.columns if c != CASH_COL]
    pool_raw = get_fixed_pool(price_df[non_cash],
                              volume_df.reindex(columns=non_cash),
                              price_df.index[0])
    all_pool  = [c for c in pool_raw if c in price_df.columns and c != CASH_COL]

    price_sel = price_df[all_pool].copy()
    rng = np.random.default_rng(42)
    cash_rets = rf_daily + rng.normal(0, CASH_VOL, len(price_sel))
    price_sel[CASH_COL] = 100.0 * np.cumprod(1.0 + cash_rets)

    all_rets = price_sel.ffill().bfill().pct_change().dropna()
    years    = 10
    needed   = int(years * 252) + LOOKBACK_DAYS + 10
    all_rets  = all_rets.iloc[-needed:]
    price_sel = price_sel.iloc[-needed:]

    T, n       = all_rets.shape
    n_rebal    = (T - LOOKBACK_DAYS) // REBAL_DAYS
    columns    = list(all_rets.columns)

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
    w_prev   = {nm: np.zeros(n) for nm in STRATEGIES_V2}
    cb_state = {nm: False       for nm in STRATEGIES_V2}

    for i in range(n_rebal):
        t0  = LOOKBACK_DAYS + i * REBAL_DAYS
        t1  = min(t0 + REBAL_DAYS, T)
        train      = all_rets.iloc[t0 - LOOKBACK_DAYS: t0]
        p_tr       = price_sel.iloc[t0 - LOOKBACK_DAYS: t0]
        hold       = all_rets.iloc[t0: t1]
        period_len = t1 - t0
        hist_rets  = all_rets.iloc[:t0]
        tickers_l  = list(train.columns)
        hold_dates = list(all_rets.index[t0: t1])
        print(f"  期 {i+1:>3}/{n_rebal}  {all_rets.index[t0].date()}", end="\r")

        for name, fn in STRATEGIES_V2.items():
            try:
                w = fn(returns=train, rf_daily=rf_daily,
                       price_df=p_tr, tickers=tickers_l)
                w = trim_weights(w, MAX_HOLDINGS)
            except Exception:
                w = np.ones(n) / n
            w = apply_cluster_caps(w, tickers_l,
                                   hk_cap=HK_CAP_PER_STRATEGY.get(name, 0.0))
            w, _, _ = apply_vol_target(w, hist_rets, tickers_l)
            if len(strat_series[name]) >= 20:
                recent = pd.Series(strat_series[name][-60:])
                w, _, cb_state[name] = apply_drawdown_cb(
                    w, recent, tickers_l, prev_triggered=cb_state[name])
            daily_cost = (np.abs(w - w_prev[name]) * cost_vec).sum() / max(period_len, 1)
            strat_series[name].extend((hold.values @ w - daily_cost).tolist())
            date_series[name].extend(hold_dates)
            w_prev[name] = w.copy()

        if spy_idx is not None:
            spy_series.extend(hold.iloc[:, spy_idx].tolist())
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


# ══════════════════════════════════════════════════════════════════════
#  3. 指标计算
# ══════════════════════════════════════════════════════════════════════

def _metrics(ret: pd.Series) -> dict:
    rf = RISK_FREE_RATE / 252
    n  = len(ret)
    if n < 20:
        return dict(ann=np.nan, sharpe=np.nan, maxdd=np.nan, calmar=np.nan, total=np.nan)
    cum    = (1 + ret).cumprod()
    total  = cum.iloc[-1] - 1
    ann    = (1 + total) ** (252 / n) - 1
    maxdd  = float(((cum - cum.cummax()) / cum.cummax()).min())
    sharpe = (ret - rf).mean() / (ret.std() + 1e-10) * np.sqrt(252)
    calmar = ann / abs(maxdd) if abs(maxdd) > 1e-9 else np.nan
    return dict(ann=ann, sharpe=sharpe, maxdd=maxdd, calmar=calmar, total=total)


# ══════════════════════════════════════════════════════════════════════
#  4. 总览图
# ══════════════════════════════════════════════════════════════════════

def _plot_overview(equity: dict, returns: dict):
    fig, axes = plt.subplots(2, 1, figsize=(14, 9),
                             gridspec_kw={"height_ratios": [3, 1]},
                             facecolor="#0B0F1A")
    fig.subplots_adjust(hspace=0.1)
    ax1, ax2 = axes
    for ax in axes:
        ax.set_facecolor("#0B0F1A")
        for sp in ax.spines.values():
            sp.set_edgecolor("#2A2D3E")

    strat_names = [n for n in equity if n != "SPY"]

    for name in strat_names:
        c = COLORS.get(name, "#AAAAAA")
        m = _metrics(returns[name])
        lbl = f"{name}  年化{m['ann']:+.1%}  夏普{m['sharpe']:.2f}"
        ax1.plot(equity[name].index, equity[name].values,
                 color=c, lw=1.4, alpha=0.85, label=lbl)

    if "SPY" in equity:
        m = _metrics(returns["SPY"])
        lbl = f"SPY买入持有  年化{m['ann']:+.1%}  夏普{m['sharpe']:.2f}"
        ax1.plot(equity["SPY"].index, equity["SPY"].values,
                 color="#888888", lw=2.2, ls="--", label=lbl, zorder=10)

    ax1.set_yscale("log")
    ax1.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:.0f}"))
    ax1.axhline(100, color="#333355", lw=0.7, ls="--")
    ax1.set_ylabel("净值（起始=100）", color="#8892A4", fontsize=10)
    ax1.set_title("策略10年净值对比（月度调仓·含成本·动态风险目标）",
                  color="#E2E8F0", fontsize=12, fontweight="bold", pad=10)
    ax1.legend(loc="upper left", fontsize=7.5, framealpha=0.7,
               facecolor="#131825", edgecolor="#2A2D3E",
               labelcolor="#CBD5E1", ncol=1)
    ax1.tick_params(colors="#8892A4", labelsize=8)
    ax1.grid(True, alpha=0.2, color="#2A2D3E", which="both")

    for name in list(strat_names) + (["SPY"] if "SPY" in equity else []):
        c  = COLORS.get(name, "#888888")
        ls = "--" if name == "SPY" else "-"
        cum = equity[name] / 100
        dd  = (cum - cum.cummax()) / cum.cummax() * 100
        ax2.fill_between(dd.index, dd.values, 0, alpha=0.15, color=c)
        ax2.plot(dd.index, dd.values, color=c, lw=0.9, ls=ls, alpha=0.8)

    ax2.axhline(0, color="#555566", lw=0.6)
    ax2.set_ylabel("回撤 (%)", color="#8892A4", fontsize=9)
    ax2.tick_params(colors="#8892A4", labelsize=8)
    ax2.grid(True, alpha=0.2, color="#2A2D3E")
    ax2.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:.0f}%"))

    out = os.path.join(_OUT, "nav_10y.png")
    plt.savefig(out, dpi=150, bbox_inches="tight",
                facecolor=fig.get_facecolor())
    plt.close()
    print(f"  总览图 → {out}")


# ══════════════════════════════════════════════════════════════════════
#  5. 单策略 vs SPY 三面板图
# ══════════════════════════════════════════════════════════════════════

def _plot_single(name: str, eq_s: pd.Series, ret_s: pd.Series,
                 eq_spy: pd.Series, ret_spy: pd.Series):
    m_s   = _metrics(ret_s)
    m_spy = _metrics(ret_spy)
    c_s   = COLORS.get(name, "#3B82F6")

    fig = plt.figure(figsize=(12, 9), facecolor="#0B0F1A")
    gs  = fig.add_gridspec(3, 2,
                           height_ratios=[2.8, 1.0, 0.9],
                           hspace=0.45, wspace=0.35)
    ax1 = fig.add_subplot(gs[0, :])   # NAV曲线（跨两列）
    ax2 = fig.add_subplot(gs[1, :], sharex=ax1)  # 回撤
    ax3 = fig.add_subplot(gs[2, :])   # 指标卡

    for ax in [ax1, ax2, ax3]:
        ax.set_facecolor("#0F1420")
        for sp in ax.spines.values():
            sp.set_edgecolor("#1E2235")

    # — NAV曲线 —
    ax1.plot(eq_s.index,   eq_s.values,   color=c_s,     lw=2.2,
             label=f"{name}")
    ax1.plot(eq_spy.index, eq_spy.values, color="#888888", lw=1.8,
             ls="--", label="SPY 买入持有")
    ax1.set_yscale("log")
    ax1.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:.0f}"))
    ax1.axhline(100, color="#222240", lw=0.7, ls="--")
    ax1.set_ylabel("净值（起始=100）", color="#8892A4", fontsize=9)
    ax1.set_title(f"{name}  vs  SPY  — 10年回测净值对比\n"
                  f"月度调仓 · 含交易成本 · 动态风险目标 · 回撤熔断",
                  color="#E2E8F0", fontsize=11, fontweight="bold", pad=8)
    ax1.legend(loc="upper left", fontsize=9, framealpha=0.7,
               facecolor="#131825", edgecolor="#2A2D3E", labelcolor="#CBD5E1")
    ax1.tick_params(colors="#8892A4", labelsize=8)
    ax1.grid(True, alpha=0.18, color="#1E2235", which="both")

    # — 回撤 —
    for eq_c, ret_c, color, ls in [
        (eq_s,   ret_s,   c_s,       "-"),
        (eq_spy, ret_spy, "#888888", "--"),
    ]:
        cum = eq_c / 100
        dd  = (cum - cum.cummax()) / cum.cummax() * 100
        ax2.fill_between(dd.index, dd.values, 0, alpha=0.18, color=color)
        ax2.plot(dd.index, dd.values, color=color, lw=1.0, ls=ls, alpha=0.85)
    ax2.axhline(0, color="#444455", lw=0.6)
    ax2.set_ylabel("回撤 (%)", color="#8892A4", fontsize=9)
    ax2.tick_params(colors="#8892A4", labelsize=8)
    ax2.grid(True, alpha=0.18, color="#1E2235")
    ax2.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:.0f}%"))

    # — 指标卡 —
    ax3.axis("off")
    metrics_rows = [
        ["指标",        name,
         f"年化收益",   f"{m_s['ann']:+.1%}",    f"{m_spy['ann']:+.1%}"],
        ["",            "SPY",
         f"Sharpe",     f"{m_s['sharpe']:.2f}",  f"{m_spy['sharpe']:.2f}"],
        ["",            "",
         f"最大回撤",   f"{m_s['maxdd']:.1%}",   f"{m_spy['maxdd']:.1%}"],
        ["",            "",
         f"总收益",     f"{m_s['total']:+.0%}",  f"{m_spy['total']:+.0%}"],
    ]

    # 改用简洁文本形式
    labels = ["年化收益", "Sharpe", "最大回撤", "总收益"]
    vals_s   = [f"{m_s['ann']:+.1%}",   f"{m_s['sharpe']:.2f}",
                f"{m_s['maxdd']:.1%}",  f"{m_s['total']:+.0%}"]
    vals_spy = [f"{m_spy['ann']:+.1%}", f"{m_spy['sharpe']:.2f}",
                f"{m_spy['maxdd']:.1%}",f"{m_spy['total']:+.0%}"]

    col_labels = ["指标", name, "SPY 买入持有"]
    col_data   = list(zip(labels, vals_s, vals_spy))
    tbl = ax3.table(
        cellText   = col_data,
        colLabels  = col_labels,
        cellLoc    = "center",
        bbox       = [0.05, 0.0, 0.9, 0.95],
    )
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(10)

    # 表头
    for j in range(3):
        tbl[0, j].set_facecolor("#1A2040")
        tbl[0, j].set_text_props(color="#E2E8F0", fontweight="bold")
    # 数据行
    highlight_cols = {1: c_s + "30", 2: "#88888830"}
    for i in range(1, len(col_data) + 1):
        tbl[i, 0].set_facecolor("#0F1420")
        tbl[i, 0].set_text_props(color="#8892A4")
        tbl[i, 1].set_facecolor(c_s + "22")
        tbl[i, 1].set_text_props(color=c_s, fontweight="bold")
        tbl[i, 2].set_facecolor("#88888815")
        tbl[i, 2].set_text_props(color="#AAAAAA")

    out = os.path.join(_OUT, f"nav_10y_{name}_spy.png")
    plt.savefig(out, dpi=150, bbox_inches="tight",
                facecolor=fig.get_facecolor())
    plt.close()
    print(f"  ✓ {name:<12} → nav_10y_{name}_spy.png")


# ══════════════════════════════════════════════════════════════════════
#  主流程
# ══════════════════════════════════════════════════════════════════════

def main():
    print("=" * 68)
    print("  10年策略净值图 — 复用 strategy_equity_latest.png 同源数据")
    print("=" * 68)

    print("\n[1/4] 加载数据...")
    price_df, volume_df = _load()
    print(f"  10y缓存: {price_df.shape[1]}只 × {price_df.shape[0]}天  "
          f"({price_df.index[0].date()} → {price_df.index[-1].date()})")

    print("\n[2/4] 运行10年回测...")
    equity, returns = _run_10y(price_df, volume_df)

    print("\n[3/4] 保存净值 CSV...")
    nav_df = pd.DataFrame(equity)
    csv_path = os.path.join(_OUT, "nav_10y.csv")
    nav_df.to_csv(csv_path)
    print(f"  CSV → {csv_path}")

    # 打印指标
    print("\n  ── 10年绩效汇总 ──")
    print(f"  {'策略':<14}  {'年化':>8}  {'夏普':>6}  {'最大回撤':>8}  {'总收益':>8}")
    print("  " + "─" * 55)
    rows = []
    for name, ret in returns.items():
        m = _metrics(ret)
        rows.append((name, m))
    spy_row = None
    for name, m in sorted(rows, key=lambda x: x[1]["ann"] if not np.isnan(x[1]["ann"]) else -999, reverse=True):
        marker = " ←SPY" if name == "SPY" else ""
        print(f"  {name:<14}  {m['ann']:>+8.1%}  {m['sharpe']:>6.2f}  "
              f"{m['maxdd']:>8.1%}  {m['total']:>+8.0%}{marker}")

    print("\n[4/4] 绘图...")
    _plot_overview(equity, returns)

    if "SPY" in equity:
        for name in STRATEGIES_V2:
            if name in equity:
                _plot_single(name, equity[name], returns[name],
                             equity["SPY"], returns["SPY"])

    print("\n✓ 全部完成")
    print(f"  输出目录: {_OUT}")


if __name__ == "__main__":
    main()
