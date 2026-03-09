"""
plot_strategy_equity.py — 策略10年净值曲线对比图
===================================================
画出所有策略 + SPY 的10年逐日净值（起始值=100），月度调仓含成本。
用法：python3 plot_strategy_equity.py
"""

import os, sys
import warnings
warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")          # 无头模式，兼容无 Display 环境
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
from matplotlib.lines import Line2D
from matplotlib import rcParams

# 中文字体（macOS 优先 Arial Unicode MS / Heiti TC）
import matplotlib.font_manager as _fm
_cjk_pref = ["Arial Unicode MS", "Heiti TC", "Hiragino Sans GB", "PingFang SC", "SimHei"]
_avail = {f.name for f in _fm.fontManager.ttflist}
for _font in _cjk_pref:
    if _font in _avail:
        rcParams["font.sans-serif"] = [_font] + rcParams.get("font.sans-serif", [])
        rcParams["font.family"] = "sans-serif"
        break
rcParams["axes.unicode_minus"] = False

_BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _BASE)

from config_v2 import (
    RISK_FREE_RATE, LOOKBACK_DAYS, CASH_COL, CASH_VOL,
    MAX_HOLDINGS, OTC_TICKERS,
    COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS,
    VOL_TARGET, VOL_LOOKBACK, VOL_SCALE_MAX, VOL_SCALE_MIN,
    DD_THRESHOLD, DD_RECOVERY, DD_SCALE,
    REBAL_DRIFT_THRESHOLD,
)
from data_v2 import get_fixed_pool
from strategies_v2 import STRATEGIES_V2, trim_weights, apply_cluster_caps
from backtest_v2 import apply_vol_target, apply_drawdown_cb

REBAL_DAYS       = 21
DRIFT_CHECK_DAYS = 5                       # 漂移检测间隔（交易日）
DRIFT_STRAT      = "收缩最大分散"           # 用于月度 vs 漂移对比的策略
DRIFT_THRESHOLDS = [0.15, 0.20, 0.25]     # 待对比的漂移触发阈值
OUT_FILE         = os.path.join(_BASE, "strategy_equity_10y.png")

# ── 颜色 / 线型配置 ────────────────────────────────────────────────
STYLE = {
    "收缩最大分散":  dict(color="#E63946", lw=2.2, ls="-",  zorder=5),
    "最大分散化":    dict(color="#F4A261", lw=1.6, ls="-",  zorder=4),
    "制度集成":      dict(color="#2A9D8F", lw=1.6, ls="-",  zorder=4),
    "HRP层次RP":    dict(color="#457B9D", lw=1.4, ls="--", zorder=3),
    "风险平价":      dict(color="#6A0572", lw=1.4, ls="--", zorder=3),
    "最小波动":      dict(color="#A8DADC", lw=1.4, ls="--", zorder=3),
    "反转分散化":    dict(color="#FF6B35", lw=1.4, ls="-.", zorder=3),
    "横截面动量":    dict(color="#1D3557", lw=1.4, ls=":",  zorder=3),
    "SPY买入持有":   dict(color="#888888", lw=2.0, ls="-",  zorder=6),
    # 漂移阈值对比曲线：同色系，不同虚线区分
    "收缩最大分散（漂移15%）": dict(color="#E63946", lw=1.4, ls=":",  zorder=5),
    "收缩最大分散（漂移20%）": dict(color="#FF6B6B", lw=1.4, ls="--", zorder=5),
    "收缩最大分散（漂移25%）": dict(color="#FFB3B3", lw=1.4, ls="-.", zorder=5),
}


# ═══════════════════════════════════════════════════════════════
#  数据加载
# ═══════════════════════════════════════════════════════════════

def _load():
    ten_y = os.path.join(_BASE, "universe_price_cache_v2_10y.csv")
    vol_c = os.path.join(_BASE, "universe_price_cache_v2_volume.csv")

    price_df = pd.read_csv(ten_y, index_col=0, parse_dates=True)
    if os.path.exists(vol_c):
        volume_df = pd.read_csv(vol_c, index_col=0, parse_dates=True)
    else:
        volume_df = pd.DataFrame(index=price_df.index,
                                 columns=price_df.columns, dtype=float).fillna(0)
    return price_df, volume_df


# ═══════════════════════════════════════════════════════════════
#  回测（保留逐日收益序列 + 日期索引）
# ═══════════════════════════════════════════════════════════════

def _run_10y(price_df, volume_df):
    rf_daily = RISK_FREE_RATE / 252

    # 固定池
    non_cash  = [c for c in price_df.columns if c != CASH_COL]
    pool_raw  = get_fixed_pool(price_df[non_cash],
                               volume_df.reindex(columns=non_cash),
                               price_df.index[0])
    # 只取 price_df 中实际存在的列（CASH 列由下方合成，不在原始缓存中）
    all_pool  = [c for c in pool_raw if c in price_df.columns and c != CASH_COL]

    price_sel = price_df[all_pool].copy()
    rng       = np.random.default_rng(42)
    cash_rets = rf_daily + rng.normal(0, CASH_VOL, len(price_sel))
    price_sel[CASH_COL] = 100.0 * np.cumprod(1.0 + cash_rets)

    all_rets   = price_sel.ffill().bfill().pct_change().dropna()
    years      = 10
    needed     = int(years * 252) + LOOKBACK_DAYS + 10
    all_rets   = all_rets.iloc[-needed:]
    price_sel  = price_sel.iloc[-needed:]

    T, n       = all_rets.shape
    n_rebal    = (T - LOOKBACK_DAYS) // REBAL_DAYS
    columns    = list(all_rets.columns)
    cash_idx   = columns.index(CASH_COL)

    cost_vec = np.array([
        COST_HK_BPS     / 10000 if col.endswith('.HK') else
        COST_OTC_BPS    / 10000 if col in OTC_TICKERS  else
        COST_LISTED_BPS / 10000
        for col in columns
    ])

    spy_idx = columns.index("SPY") if "SPY" in columns else None

    # 每条策略：存 (date, daily_ret) 列表
    strat_series: dict = {nm: [] for nm in STRATEGIES_V2}
    spy_series:   list = []
    date_series:  dict = {nm: [] for nm in STRATEGIES_V2}
    spy_dates:    list = []

    w_prev   = {nm: np.zeros(n) for nm in STRATEGIES_V2}
    cb_state = {nm: False       for nm in STRATEGIES_V2}

    for i in range(n_rebal):
        t0  = LOOKBACK_DAYS + i * REBAL_DAYS
        t1  = min(t0 + REBAL_DAYS, T)
        train   = all_rets.iloc[t0 - LOOKBACK_DAYS: t0]
        p_tr    = price_sel.iloc[t0 - LOOKBACK_DAYS: t0]
        hold    = all_rets.iloc[t0: t1]
        period_len = t1 - t0
        hist_rets  = all_rets.iloc[:t0]
        tickers_list = list(train.columns)
        hold_dates   = list(all_rets.index[t0: t1])

        print(f"  期 {i+1:>3}/{n_rebal}  {all_rets.index[t0].date()}", end="\r")

        for name, fn in STRATEGIES_V2.items():
            try:
                w = fn(returns=train, rf_daily=rf_daily,
                       price_df=p_tr, tickers=tickers_list)
                w = trim_weights(w, MAX_HOLDINGS)
            except Exception:
                w = np.ones(n) / n
            w = apply_cluster_caps(w, tickers_list)
            w, _, _ = apply_vol_target(w, hist_rets, tickers_list)
            if len(strat_series[name]) >= 20:
                recent = pd.Series(strat_series[name][-60:])
                w, _, cb_state[name] = apply_drawdown_cb(
                    w, recent, tickers_list, prev_triggered=cb_state[name])

            daily_cost = (np.abs(w - w_prev[name]) * cost_vec).sum() / max(period_len, 1)
            daily_rets = (hold.values @ w - daily_cost).tolist()
            strat_series[name].extend(daily_rets)
            date_series[name].extend(hold_dates)
            w_prev[name] = w.copy()

        if spy_idx is not None:
            spy_series.extend(hold.iloc[:, spy_idx].tolist())
            spy_dates.extend(hold_dates)

    print()

    # 构建 pd.Series（日度净值，起始=100）及日度收益
    equity:  dict = {}
    returns: dict = {}
    for name in STRATEGIES_V2:
        s = pd.Series(strat_series[name], index=date_series[name])
        returns[name] = s
        equity[name]  = 100 * (1 + s).cumprod()

    if spy_series:
        s_spy = pd.Series(spy_series, index=spy_dates)
        returns["SPY买入持有"] = s_spy
        equity["SPY买入持有"]  = 100 * (1 + s_spy).cumprod()

    # ── 漂移调仓对比：对 DRIFT_THRESHOLDS 中每个阈值各跑一次 ──────
    def _one_drift(threshold: float):
        """用指定换手阈值运行漂移模拟，返回 (label, pd.Series日度收益)。"""
        label  = f"{DRIFT_STRAT}（漂移{int(threshold*100)}%）"
        ds, dd = [], []
        w_d    = np.zeros(n)
        last_t = LOOKBACK_DAYS
        cb     = False
        fn     = STRATEGIES_V2[DRIFT_STRAT]
        t      = LOOKBACK_DAYS
        n_c    = (T - LOOKBACK_DAYS + DRIFT_CHECK_DAYS - 1) // DRIFT_CHECK_DAYS

        while t < T:
            end = min(t + DRIFT_CHECK_DAYS, T)
            pl  = end - t
            ci  = (t - LOOKBACK_DAYS) // DRIFT_CHECK_DAYS + 1
            print(f"  阈值{int(threshold*100)}% 检测 {ci:>4}/{n_c}  "
                  f"{all_rets.index[t].date()}", end="\r")

            tr_d = all_rets.iloc[t - LOOKBACK_DAYS: t]
            pt_d = price_sel.iloc[t - LOOKBACK_DAYS: t]
            hi_d = all_rets.iloc[:t]
            tk_d = list(tr_d.columns)
            h_d  = all_rets.iloc[t: end]
            hd_d = list(all_rets.index[t: end])

            try:
                wn = fn(returns=tr_d, rf_daily=rf_daily,
                        price_df=pt_d, tickers=tk_d)
                wn = trim_weights(wn, MAX_HOLDINGS)
            except Exception:
                wn = np.ones(n) / n
            wn = apply_cluster_caps(wn, tk_d)
            wn, _, _ = apply_vol_target(wn, hi_d, tk_d)
            if len(ds) >= 20:
                rc = pd.Series(ds[-60:])
                wn, _, cb = apply_drawdown_cb(wn, rc, tk_d, prev_triggered=cb)

            to = np.abs(wn - w_d).sum() / 2
            do = (to >= threshold) or (t - last_t >= REBAL_DAYS)

            if do:
                dc = (np.abs(wn - w_d) * cost_vec).sum() / max(pl, 1)
                w_d    = wn.copy()
                last_t = t
            else:
                wn = w_d.copy()
                dc = 0.0

            ds.extend((h_d.values @ wn - dc).tolist())
            dd.extend(hd_d)
            t = end

        print()
        return label, pd.Series(ds, index=dd)

    for thr in DRIFT_THRESHOLDS:
        print(f"\n  运行漂移模拟（{DRIFT_STRAT}，阈值{int(thr*100)}%，"
              f"每{DRIFT_CHECK_DAYS}TD检测）...")
        lbl, s = _one_drift(thr)
        returns[lbl] = s
        equity[lbl]  = 100 * (1 + s).cumprod()

    return equity, returns


# ═══════════════════════════════════════════════════════════════
#  绘图
# ═══════════════════════════════════════════════════════════════

def _calc_metrics(ret_series: pd.Series) -> dict:
    """从日度收益序列计算年化收益、夏普比率、最大回撤、卡玛比率。"""
    rf = RISK_FREE_RATE / 252
    n  = len(ret_series)
    if n < 20:
        return dict(ann=np.nan, sharpe=np.nan, maxdd=np.nan, calmar=np.nan)
    cum   = (1 + ret_series).cumprod()
    total = cum.iloc[-1] - 1
    ann   = (1 + total) ** (252 / n) - 1
    maxdd = float(((cum - cum.cummax()) / cum.cummax()).min())
    sharpe = (ret_series - rf).mean() / (ret_series.std() + 1e-10) * np.sqrt(252)
    calmar = ann / abs(maxdd) if abs(maxdd) > 1e-9 else np.nan
    return dict(ann=ann, sharpe=sharpe, maxdd=maxdd, calmar=calmar)


def _plot(equity: dict, returns: dict):
    # ── 布局：主图 + 回撤 + 指标表格 ───────────────────────────
    fig = plt.figure(figsize=(17, 15), facecolor="#F8F9FA")
    gs  = fig.add_gridspec(3, 1, height_ratios=[3.2, 1.1, 1.2],
                           hspace=0.45)
    ax_main  = fig.add_subplot(gs[0])
    ax_dd    = fig.add_subplot(gs[1], sharex=ax_main)
    ax_table = fig.add_subplot(gs[2])

    for ax in [ax_main, ax_dd, ax_table]:
        ax.set_facecolor("#FFFFFF")

    # ── 计算指标（按年化收益排序）──────────────────────────────
    metrics_order = []
    for name, ret in returns.items():
        m = _calc_metrics(ret)
        metrics_order.append((name, m))
    metrics_order.sort(key=lambda x: x[1]["ann"] if not np.isnan(x[1]["ann"]) else -999,
                       reverse=True)

    # ── 主图：净值曲线 ──────────────────────────────────────────
    for name, ser in equity.items():
        st    = STYLE.get(name, dict(color="#AAAAAA", lw=1.2, ls="-", zorder=2))
        ser_m = ser.resample("ME").last()
        m     = _calc_metrics(returns[name])
        label = (f"{name}  "
                 f"终值{ser.iloc[-1]:.0f}  "
                 f"年化{m['ann']:+.1%}  "
                 f"夏普{m['sharpe']:.2f}")
        ax_main.plot(ser_m.index, ser_m.values, label=label, **st)

    ax_main.axvspan(pd.Timestamp("2022-01-01"), pd.Timestamp("2022-12-31"),
                    alpha=0.08, color="red", label="_nolegend_")
    ax_main.text(pd.Timestamp("2022-07-01"), 103,
                 "2022熊市", fontsize=8, color="#CC0000", ha="center", va="bottom")
    ax_main.axhline(100, color="#CCCCCC", lw=0.8, ls="--")
    ax_main.set_ylabel("净值（起始=100）", fontsize=11)
    ax_main.set_title("策略10年净值对比（月度调仓·含成本·动态风险目标）",
                      fontsize=13, fontweight="bold", pad=12)
    ax_main.set_yscale("log")
    ax_main.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:.0f}"))
    ax_main.grid(True, alpha=0.3, which="both")
    ax_main.legend(loc="upper left", fontsize=7.8, ncol=1,
                   framealpha=0.88, edgecolor="#DDDDDD")

    # ── 回撤图 ─────────────────────────────────────────────────
    for name, ser in equity.items():
        st   = STYLE.get(name, dict(color="#AAAAAA", lw=1.0, ls="-", zorder=2))
        cum  = ser / 100
        dd   = (cum - cum.cummax()) / cum.cummax() * 100
        dd_m = dd.resample("ME").min()
        ax_dd.fill_between(dd_m.index, dd_m.values, 0,
                           alpha=0.08, color=st["color"])
        ax_dd.plot(dd_m.index, dd_m.values,
                   color=st["color"], lw=0.9, ls=st["ls"], alpha=0.8)
    ax_dd.axhline(0, color="#888888", lw=0.6)
    ax_dd.set_ylabel("回撤 (%)", fontsize=10)
    ax_dd.set_ylim(bottom=None, top=5)
    ax_dd.grid(True, alpha=0.3)
    ax_dd.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:.0f}%"))

    # ── 指标表格 ────────────────────────────────────────────────
    ax_table.axis("off")

    col_labels = ["策略", "终值", "年化收益", "夏普比率", "最大回撤", "卡玛比率"]
    table_data = []
    row_colors = []

    for name, m in metrics_order:
        ser = equity[name]
        st  = STYLE.get(name, dict(color="#AAAAAA"))
        # 颜色取策略配色，淡化作为背景
        bg  = st["color"] + "22"   # hex + 透明度
        row = [
            name,
            f"{ser.iloc[-1]:.0f}",
            f"{m['ann']:+.1%}" if not np.isnan(m['ann'])    else "N/A",
            f"{m['sharpe']:.2f}" if not np.isnan(m['sharpe']) else "N/A",
            f"{m['maxdd']:.1%}"  if not np.isnan(m['maxdd'])  else "N/A",
            f"{m['calmar']:.2f}" if not np.isnan(m['calmar']) else "N/A",
        ]
        table_data.append(row)
        row_colors.append([bg] * len(col_labels))

    # bbox=[left, bottom, width, height]（轴坐标）：表格占下方 82%，上方留给标题
    tbl = ax_table.table(
        cellText    = table_data,
        colLabels   = col_labels,
        cellLoc     = "center",
        cellColours = row_colors,
        bbox        = [0, 0, 1, 0.82],
    )
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(9)

    # 表头样式
    for j in range(len(col_labels)):
        cell = tbl[0, j]
        cell.set_facecolor("#2B2D42")
        cell.set_text_props(color="white", fontweight="bold")

    # 策略名称列左对齐
    for i in range(1, len(table_data) + 1):
        tbl[i, 0].set_text_props(ha="left")
        tbl[i, 0]._loc = "left"

    # SPY行单独标注（最后一行）— 去掉 style="italic" 避免触发无CJK斜体回退
    spy_row_idx = next((i + 1 for i, (n, _) in enumerate(metrics_order)
                        if n == "SPY买入持有"), None)
    if spy_row_idx:
        for j in range(len(col_labels)):
            tbl[spy_row_idx, j].set_facecolor("#EEEEEE")
            tbl[spy_row_idx, j].set_text_props(color="#555555")

    # 标题放在轴内 y=0.93，表格 bbox 最高到 0.82，两者不重叠
    ax_table.text(0.01, 0.93, "10年绩效指标汇总（按年化收益排序）",
                  transform=ax_table.transAxes,
                  fontsize=10, fontweight="bold", va="bottom")

    # ── x轴共享格式 ────────────────────────────────────────────
    for ax in [ax_main, ax_dd]:
        ax.xaxis.set_major_locator(mticker.MaxNLocator(10))
        ax.tick_params(axis="both", labelsize=9)
        for spine in ax.spines.values():
            spine.set_edgecolor("#DDDDDD")

    plt.savefig(OUT_FILE, dpi=150, bbox_inches="tight",
                facecolor=fig.get_facecolor())
    plt.close()
    print(f"\n  图表已保存：{OUT_FILE}")


# ═══════════════════════════════════════════════════════════════
#  主流程
# ═══════════════════════════════════════════════════════════════

def main():
    print("═" * 70)
    print("  策略10年净值曲线绘图")
    print("═" * 70)

    print("\n[1/3] 加载数据...")
    price_df, volume_df = _load()
    print(f"  10年缓存: {price_df.shape[1]}只 × {price_df.shape[0]}天  "
          f"({price_df.index[0].date()} → {price_df.index[-1].date()})")

    print("\n[2/3] 运行10年回测（120期 月度 + 漂移模拟）...")
    equity, returns = _run_10y(price_df, volume_df)

    print("\n[3/3] 绘图...")
    _plot(equity, returns)

    # 终值汇总
    print("\n  ── 10年绩效汇总 ──")
    print(f"  {'策略':<14}  {'终值':>7}  {'年化':>8}  {'夏普':>6}  {'最大回撤':>8}  {'卡玛':>6}")
    print("  " + "─" * 60)
    rows = []
    for name, ret in returns.items():
        m = _calc_metrics(ret)
        rows.append((name, equity[name].iloc[-1], m))
    for name, final, m in sorted(rows, key=lambda x: -x[2]["ann"]):
        print(f"  {name:<14}  {final:>7.1f}  "
              f"{m['ann']:>+8.1%}  {m['sharpe']:>6.2f}  "
              f"{m['maxdd']:>8.1%}  {m['calmar']:>6.2f}")

    print("\n═" * 70)


if __name__ == "__main__":
    main()
