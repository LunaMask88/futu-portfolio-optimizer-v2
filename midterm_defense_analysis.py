"""
中期选举年 & 防御板块估值低谷 → 后6个月表现分析
输出: marketing/posts/midterm_defense_analysis.png
"""
import warnings
warnings.filterwarnings("ignore")

import yfinance as yf
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.gridspec import GridSpec
import matplotlib.font_manager as fm

# 中文字体支持（macOS）
for fname in ["Arial Unicode MS", "STHeiti", "PingFang SC", "Heiti TC"]:
    if any(fname.lower() in f.name.lower() for f in fm.fontManager.ttflist):
        plt.rcParams["font.family"] = fname
        plt.rcParams["axes.unicode_minus"] = False
        break
from pathlib import Path

# ── 参数 ─────────────────────────────────────────────────────
TICKERS = {
    "DEF": ["XLV", "XLP", "XLU"],   # 防御板块（医疗/必需消费/公用事业）
    "TECH": ["XLK", "QQQ"],          # 科技板块
    "SPY": ["SPY"],
}
START = "2000-01-01"

# 中期选举日期（美国）
MIDTERM_DATES = {
    "2002-11-05": "2002中期选举",
    "2006-11-07": "2006中期选举",
    "2010-11-02": "2010中期选举",
    "2014-11-04": "2014中期选举",
    "2018-11-06": "2018中期选举",
    "2022-11-08": "2022中期选举",
}

OUT_DIR = Path("/Users/10026259/Desktop/Futu Portfolio Optimizer V2/marketing/posts")
OUT_DIR.mkdir(exist_ok=True)

# ── 下载数据 ──────────────────────────────────────────────────
print("下载数据中...")
all_tickers = [t for grp in TICKERS.values() for t in grp]
raw = yf.download(all_tickers, start=START, auto_adjust=True, progress=False)
prices = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw
prices.index = pd.to_datetime(prices.index)
prices = prices.sort_index().dropna(how="all")
print(f"  数据范围: {prices.index[0].date()} → {prices.index[-1].date()}")

# ── 计算各组合价格指数 ─────────────────────────────────────────
def avg_index(df, cols):
    sub = df[cols].dropna(how="all")
    norm = sub.div(sub.iloc[0])
    return norm.mean(axis=1)

def_idx  = avg_index(prices, TICKERS["DEF"])   # 防御板块等权
tech_idx = avg_index(prices, TICKERS["TECH"])  # 科技板块等权
spy_idx  = (prices["SPY"] / prices["SPY"].iloc[0])

# 防御相对于科技的比值（越低=防御越便宜）
rel_def_tech = def_idx / tech_idx
rel_def_spy  = def_idx / spy_idx

# ── 工具函数：6个月前向收益 ────────────────────────────────────
def fwd_return(series, date_str, months=6):
    date  = pd.Timestamp(date_str)
    idx   = series.index
    i0    = idx.get_indexer([date], method="nearest")[0]
    t0    = idx[i0]
    end   = t0 + pd.DateOffset(months=months)
    i1    = idx.get_indexer([end], method="nearest")[0]
    t1    = idx[i1]
    r     = series.iloc[i1] / series.iloc[i0] - 1
    return t0, t1, r

# ── 中期选举：6个月前向收益统计 ─────────────────────────────────
print("\n=== 中期选举后6个月表现 ===")
rows_midterm = []
for dstr, label in MIDTERM_DATES.items():
    try:
        t0d, t1d, r_def  = fwd_return(def_idx,  dstr)
        _,   _,   r_tech = fwd_return(tech_idx, dstr)
        _,   _,   r_spy  = fwd_return(spy_idx,  dstr)
        rows_midterm.append({
            "事件": label,
            "日期": t0d.strftime("%Y-%m-%d"),
            "防御板块": r_def,
            "科技板块": r_tech,
            "SPY": r_spy,
            "超额(防御-科技)": r_def - r_tech,
        })
        print(f"  {label}: 防御{r_def:+.1%} vs 科技{r_tech:+.1%}, 超额{r_def-r_tech:+.1%}")
    except Exception as e:
        print(f"  {dstr} 跳过: {e}")

df_midterm = pd.DataFrame(rows_midterm)

# ── 防御估值低谷识别：rel_def_spy 最低点 ────────────────────────
# 用36个月滚动最低分位 < 5th percentile 标记极端低谷
rolling_min_pct = rel_def_spy.rank(pct=True).rolling(252*3, min_periods=252).mean()
# 直接找历史上 rel_def_spy 处于最低10%的时段起始点（相邻>6个月才算独立事件）

# 更直接：找所有时间点中 rel_def_spy 的历史分位数
def hist_pctile(series):
    return series.rank(pct=True)

pctile = hist_pctile(rel_def_spy)

# 识别分位数跌破5%的"极端低谷"时段，每个独立事件取最低点
THRESH = 0.06  # 历史分位 < 6%，更严格
MIN_GAP_DAYS = 180  # 两个独立事件最少间隔天数

trough_mask = pctile < THRESH
# 在每个连续低谷区间内只取最低点
trough_candidates = []
in_trough = False
trough_start = None
for dt, val in trough_mask.items():
    if val and not in_trough:
        in_trough = True
        trough_best = dt
        trough_low = rel_def_spy.loc[dt]
    elif val and in_trough:
        if rel_def_spy.loc[dt] < trough_low:
            trough_low = rel_def_spy.loc[dt]
            trough_best = dt
    elif not val and in_trough:
        trough_candidates.append(trough_best)
        in_trough = False
if in_trough:
    trough_candidates.append(trough_best)

# 再按 MIN_GAP_DAYS 过滤，确保独立
trough_dates = []
for dt in trough_candidates:
    if not trough_dates or (dt - trough_dates[-1]).days > MIN_GAP_DAYS:
        trough_dates.append(dt)
    elif rel_def_spy.loc[dt] < rel_def_spy.loc[trough_dates[-1]]:
        trough_dates[-1] = dt  # 替换为更低的那个

print(f"\n=== 识别到 {len(trough_dates)} 个防御板块极端低谷 ===")
rows_trough = []
for t_dt in trough_dates:
    dstr = t_dt.strftime("%Y-%m-%d")
    try:
        t0d, t1d, r_def  = fwd_return(def_idx,  dstr)
        _,   _,   r_tech = fwd_return(tech_idx, dstr)
        _,   _,   r_spy  = fwd_return(spy_idx,  dstr)
        q    = pctile.loc[t0d]
        rows_trough.append({
            "低谷日期": t0d.strftime("%Y-%m-%d"),
            "历史分位": q,
            "防御板块": r_def,
            "科技板块": r_tech,
            "SPY": r_spy,
            "超额(防御-科技)": r_def - r_tech,
        })
        print(f"  {dstr}(分位{q:.1%}): 防御{r_def:+.1%} vs 科技{r_tech:+.1%}")
    except Exception as e:
        print(f"  {dstr} 跳过: {e}")

df_trough = pd.DataFrame(rows_trough)

# ── 现在的位置 ────────────────────────────────────────────────
curr_pctile = pctile.iloc[-1]
curr_date   = pctile.index[-1]
print(f"\n当前 ({curr_date.date()}) 防御/SPY 历史分位: {curr_pctile:.1%}")

# ── 绘图 ─────────────────────────────────────────────────────
fig = plt.figure(figsize=(15, 14), facecolor="#0D1421")
fig.suptitle("防御板块 vs 科技：极端低估后的历史规律",
             color="white", fontsize=16, fontweight="bold", y=0.98)

gs = GridSpec(3, 2, figure=fig, hspace=0.45, wspace=0.35,
              top=0.94, bottom=0.06, left=0.08, right=0.96)

ax1 = fig.add_subplot(gs[0, :])  # 全宽：相对走势历史
ax2 = fig.add_subplot(gs[1, 0])  # 中期选举后6个月柱状图
ax3 = fig.add_subplot(gs[1, 1])  # 低谷后6个月柱状图
ax4 = fig.add_subplot(gs[2, :])  # 全宽：中期选举时间线

for ax in [ax1, ax2, ax3, ax4]:
    ax.set_facecolor("#121F35")
    for spine in ax.spines.values():
        spine.set_edgecolor("#1E2E45")

# ─ 图1：防御/SPY 相对走势 ─────────────────────────────────────
ax1.set_title("防御板块相对于 SPY 的走势（越低=防御越便宜）",
              color="#94A3B8", fontsize=11)
ax1.plot(rel_def_spy.index, rel_def_spy.values, color="#60A5FA", lw=1.2, label="防御/SPY 相对比值")
# 当前水平线
ax1.axhline(rel_def_spy.iloc[-1], color="#F87171", ls="--", lw=1, alpha=0.8,
            label=f"当前水平 (历史{curr_pctile:.0%}分位)")
# 标记中期选举
for dstr in MIDTERM_DATES:
    dt = pd.Timestamp(dstr)
    if dt in rel_def_spy.index or (dt > rel_def_spy.index[0] and dt < rel_def_spy.index[-1]):
        ax1.axvline(dt, color="#FBBF24", ls=":", lw=0.8, alpha=0.6)
# 标记低谷时段
for t_dt in trough_dates:
    ax1.axvline(t_dt, color="#34D399", ls=":", lw=0.8, alpha=0.5)

ax1.tick_params(colors="#64748B")
ax1.set_xlabel("")
leg1 = ax1.legend(facecolor="#1E2E45", edgecolor="#1E2E45", labelcolor="white", fontsize=9)
mid_patch = mpatches.Patch(color="#FBBF24", alpha=0.6, label="中期选举日")
trough_patch = mpatches.Patch(color="#34D399", alpha=0.5, label="极端低谷触发")
ax1.legend(handles=[
    mpatches.Patch(color="#60A5FA", label="防御/SPY 相对比值"),
    mpatches.Patch(color="#F87171", label=f"当前 (历史{curr_pctile:.0%}分位)"),
    mpatches.Patch(color="#FBBF24", alpha=0.8, label="中期选举日"),
    mpatches.Patch(color="#34D399", alpha=0.8, label="极端低谷"),
], facecolor="#1E2E45", edgecolor="#1E2E45", labelcolor="white", fontsize=8)

# ─ 图2：中期选举后6个月 ─────────────────────────────────────
ax2.set_title("中期选举后 6 个月表现", color="#94A3B8", fontsize=11)
if not df_midterm.empty:
    x = np.arange(len(df_midterm))
    w = 0.28
    b1 = ax2.bar(x - w, df_midterm["防御板块"] * 100, w, color="#34D399", label="防御板块")
    b2 = ax2.bar(x,     df_midterm["科技板块"]  * 100, w, color="#60A5FA", label="科技板块")
    b3 = ax2.bar(x + w, df_midterm["SPY"]       * 100, w, color="#94A3B8", label="SPY")
    ax2.set_xticks(x)
    ax2.set_xticklabels([r["事件"].replace("中期选举", "\n中期") for _, r in df_midterm.iterrows()],
                        color="#64748B", fontsize=8)
    ax2.axhline(0, color="#475569", lw=0.8)
    ax2.tick_params(axis='y', colors="#64748B")
    ax2.set_ylabel("6个月收益 (%)", color="#64748B", fontsize=9)
    ax2.legend(facecolor="#1E2E45", edgecolor="#1E2E45", labelcolor="white", fontsize=8)
    # 标注平均
    avg_def  = df_midterm["防御板块"].mean()
    avg_tech = df_midterm["科技板块"].mean()
    ax2.set_xlabel(f"防御平均 {avg_def:+.1%} | 科技平均 {avg_tech:+.1%}",
                   color="#94A3B8", fontsize=9)

# ─ 图3：极端低谷后6个月 ─────────────────────────────────────
ax3.set_title("防御板块极端低估后 6 个月", color="#94A3B8", fontsize=11)
if not df_trough.empty:
    x = np.arange(len(df_trough))
    w = 0.28
    ax3.bar(x - w, df_trough["防御板块"] * 100, w, color="#34D399", label="防御板块")
    ax3.bar(x,     df_trough["科技板块"]  * 100, w, color="#60A5FA", label="科技板块")
    ax3.bar(x + w, df_trough["SPY"]       * 100, w, color="#94A3B8", label="SPY")
    ax3.set_xticks(x)
    ax3.set_xticklabels([r["低谷日期"] for _, r in df_trough.iterrows()],
                        color="#64748B", fontsize=8, rotation=30)
    ax3.axhline(0, color="#475569", lw=0.8)
    ax3.tick_params(axis='y', colors="#64748B")
    ax3.set_ylabel("6个月收益 (%)", color="#64748B", fontsize=9)
    ax3.legend(facecolor="#1E2E45", edgecolor="#1E2E45", labelcolor="white", fontsize=8)
    avg_def2  = df_trough["防御板块"].mean()
    avg_tech2 = df_trough["科技板块"].mean()
    ax3.set_xlabel(f"防御平均 {avg_def2:+.1%} | 科技平均 {avg_tech2:+.1%}",
                   color="#94A3B8", fontsize=9)

# ─ 图4：中期选举时间线 ──────────────────────────────────────
ax4.set_title("历次中期选举：防御 vs 科技 6个月超额收益（防御−科技）",
              color="#94A3B8", fontsize=11)
if not df_midterm.empty:
    excess = df_midterm["超额(防御-科技)"] * 100
    colors_bar = ["#34D399" if v >= 0 else "#F87171" for v in excess]
    ax4.bar(range(len(df_midterm)), excess, color=colors_bar, alpha=0.85)
    ax4.axhline(0, color="#475569", lw=1)
    ax4.set_xticks(range(len(df_midterm)))
    ax4.set_xticklabels(df_midterm["事件"], color="#64748B", fontsize=9)
    ax4.tick_params(axis='y', colors="#64748B")
    ax4.set_ylabel("超额收益 pp", color="#64748B", fontsize=9)
    for i, v in enumerate(excess):
        ax4.text(i, v + (0.3 if v >= 0 else -1.2), f"{v:+.1f}pp",
                 ha="center", color="white", fontsize=9, fontweight="bold")
    avg_exc = excess.mean()
    ax4.set_xlabel(f"平均超额收益: {avg_exc:+.1f}pp（正值=防御跑赢科技）",
                   color="#94A3B8", fontsize=10)

OUT_PATH = OUT_DIR / "midterm_defense_analysis.png"
fig.savefig(OUT_PATH, dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
plt.close()
print(f"\n图表已保存: {OUT_PATH}")

# ── 打印汇总表 ────────────────────────────────────────────────
print("\n━━━ 中期选举后6个月汇总 ━━━")
print(df_midterm.to_string(index=False))
print("\n━━━ 防御低谷后6个月汇总 ━━━")
print(df_trough.to_string(index=False))
print(f"\n当前防御/SPY 历史分位: {curr_pctile:.1%} (低于此水平的时间只有 {curr_pctile:.0%})")
