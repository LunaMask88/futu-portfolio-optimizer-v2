"""
单独导出：防御极端低估后6个月 vs 科技 — 精简版配图
输出: marketing/posts/defense_trough_6m.png
"""
import warnings; warnings.filterwarnings("ignore")
import yfinance as yf
import pandas as pd
import numpy as np
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
from pathlib import Path

for fname in ["Arial Unicode MS", "STHeiti", "PingFang SC", "Heiti TC"]:
    if any(fname.lower() in f.name.lower() for f in fm.fontManager.ttflist):
        plt.rcParams["font.family"] = fname
        plt.rcParams["axes.unicode_minus"] = False
        break

# ── 下载 & 计算 ────────────────────────────────────────────────
print("下载数据...")
tickers = ["XLV","XLP","XLU","XLK","QQQ","SPY"]
raw = yf.download(tickers, start="2000-01-01", auto_adjust=True, progress=False)
prices = raw["Close"].sort_index()

def avg_idx(df, cols):
    s = df[cols].dropna(how="all")
    return s.div(s.iloc[0]).mean(axis=1)

def_idx  = avg_idx(prices, ["XLV","XLP","XLU"])
tech_idx = avg_idx(prices, ["XLK","QQQ"])
spy_idx  = prices["SPY"] / prices["SPY"].iloc[0]
rel      = def_idx / spy_idx
pctile   = rel.rank(pct=True)

def fwd(series, date_str, months=6):
    idx = series.index
    i0  = idx.get_indexer([pd.Timestamp(date_str)], method="nearest")[0]
    t0  = idx[i0]
    i1  = idx.get_indexer([t0 + pd.DateOffset(months=months)], method="nearest")[0]
    return t0, series.iloc[i1] / series.iloc[i0] - 1

# 3 个极端低谷
EVENTS = [
    ("2000-03-24", "2000年3月\ndot-com泡沫顶"),
    ("2025-01-22", "2025年1月"),
    ("2025-09-22", "2025年9月"),
]

curr_pctile = pctile.iloc[-1]
curr_date   = pctile.index[-1].strftime("%Y-%m-%d")

rows = []
for dstr, label in EVENTS:
    t0, r_def  = fwd(def_idx,  dstr)
    _,  r_tech = fwd(tech_idx, dstr)
    _,  r_spy  = fwd(spy_idx,  dstr)
    q = pctile.loc[t0]
    rows.append(dict(label=label, date=t0.strftime("%Y-%m-%d"),
                     pct=q, def_=r_def, tech=r_tech, spy=r_spy))
    print(f"  {label.replace(chr(10),' ')}: 防御{r_def:+.1%} 科技{r_tech:+.1%}")

# ── 绘图 ─────────────────────────────────────────────────────
fig, axes = plt.subplots(1, 2, figsize=(12, 6),
                         facecolor="#0D1421",
                         gridspec_kw={"width_ratios": [1.15, 1]})
fig.subplots_adjust(left=0.07, right=0.97, top=0.84, bottom=0.18, wspace=0.38)

# 主标题
fig.text(0.5, 0.95,
         "防御板块极端低估后的历史规律",
         ha="center", va="top", color="white",
         fontsize=17, fontweight="bold")
fig.text(0.5, 0.895,
         f"当前防御/SPY 历史分位：{curr_pctile:.1%}  |  过去 26 年仅 {curr_pctile:.0%} 的时间比现在更便宜",
         ha="center", va="top", color="#94A3B8", fontsize=11)

# ─ 左图：极端低谷后6个月柱状图 ──────────────────────────────
ax = axes[0]
ax.set_facecolor("#121F35")
for sp in ax.spines.values(): sp.set_edgecolor("#1E2E45")

x = np.arange(len(rows))
w = 0.26
GREEN, BLUE, GRAY = "#34D399", "#60A5FA", "#64748B"

b_def  = ax.bar(x - w, [r["def_"]*100  for r in rows], w, color=GREEN, label="防御板块\n(XLV+XLP+XLU)")
b_tech = ax.bar(x,     [r["tech"]*100  for r in rows], w, color=BLUE,  label="科技板块\n(XLK+QQQ)")
b_spy  = ax.bar(x + w, [r["spy"]*100   for r in rows], w, color=GRAY,  label="SPY")

ax.axhline(0, color="#475569", lw=0.8)
ax.set_xticks(x)
ax.set_xticklabels([r["label"] for r in rows], color="#CBD5E1", fontsize=10)
ax.tick_params(axis="y", colors="#64748B")
ax.set_ylabel("6 个月收益 (%)", color="#94A3B8", fontsize=10)
ax.set_title("防御极端低估后 6 个月", color="#CBD5E1", fontsize=12, pad=10)

# 数值标注
for bars, col in [(b_def, GREEN), (b_tech, BLUE), (b_spy, GRAY)]:
    for bar in bars:
        h = bar.get_height()
        va = "bottom" if h >= 0 else "top"
        y_off = 0.4 if h >= 0 else -0.4
        ax.text(bar.get_x() + bar.get_width()/2,
                h + y_off, f"{h:+.1f}%",
                ha="center", va=va, color=col,
                fontsize=8.5, fontweight="bold")

ax.legend(facecolor="#1E2E45", edgecolor="#1E2E45",
          labelcolor="white", fontsize=8.5,
          loc="lower right")

# 超额收益标注
for i, r in enumerate(rows):
    exc = (r["def_"] - r["tech"]) * 100
    col = GREEN if exc >= 0 else "#F87171"
    ax.text(x[i], ax.get_ylim()[0] - 4.5,
            f"超额 {exc:+.1f}pp",
            ha="center", color=col, fontsize=9, fontweight="bold")
ax.set_ylim(ax.get_ylim()[0] - 2, ax.get_ylim()[1])

# ─ 右图：防御/SPY 历史比值走势（近5年放大）────────────────────
ax2 = axes[1]
ax2.set_facecolor("#121F35")
for sp in ax2.spines.values(): sp.set_edgecolor("#1E2E45")

# 全历史浅色
ax2.plot(rel.index, rel.values, color="#60A5FA", lw=0.8, alpha=0.35)

# 近5年加深
cutoff = rel.index[-1] - pd.DateOffset(years=5)
recent = rel[rel.index >= cutoff]
ax2.plot(recent.index, recent.values, color="#60A5FA", lw=1.8, label="防御/SPY 相对比值")

# 当前水平
ax2.axhline(rel.iloc[-1], color="#F87171", ls="--", lw=1.2,
            label=f"当前 ({curr_pctile:.0%} 历史分位)")

# 2000年峰值标注
peak_2000 = pd.Timestamp("2000-03-24")
if peak_2000 in rel.index:
    v = rel.loc[peak_2000]
    ax2.scatter([peak_2000], [v], color="#FBBF24", s=60, zorder=5)
    ax2.annotate("2000年dot-com\n泡沫顶", xy=(peak_2000, v),
                 xytext=(pd.Timestamp("2001-06-01"), v + 0.06),
                 color="#FBBF24", fontsize=8,
                 arrowprops=dict(arrowstyle="->", color="#FBBF24", lw=0.8))

ax2.tick_params(colors="#64748B")
ax2.set_title("防御/SPY 比值历史走势", color="#CBD5E1", fontsize=12, pad=10)
ax2.legend(facecolor="#1E2E45", edgecolor="#1E2E45",
           labelcolor="white", fontsize=8.5, loc="upper right")

# 底部注释
fig.text(0.5, 0.02,
         "数据来源：Yahoo Finance  |  防御板块 = XLV+XLP+XLU 等权  |  科技板块 = XLK+QQQ 等权  |  quantedgefund.com",
         ha="center", color="#475569", fontsize=8)

OUT = Path("/Users/10026259/Desktop/Futu Portfolio Optimizer V2/marketing/posts/defense_trough_6m.png")
fig.savefig(OUT, dpi=160, bbox_inches="tight", facecolor=fig.get_facecolor())
plt.close()
print(f"\n已保存: {OUT}")
