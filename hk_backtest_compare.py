"""
hk_backtest_compare.py
======================
对比 US-only vs US+港股蓝筹 10年回测效果

输出：
  marketing/posts/nav_hk_compare.png   — 4格对比图
  marketing/posts/nav_hk_compare.csv   — 净值时间序列

运行：
  python3 hk_backtest_compare.py
"""

import os, sys, time, warnings
warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
import yfinance as yf
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import matplotlib.font_manager as _fm
from matplotlib import rcParams

_BASE = os.path.dirname(os.path.abspath(__file__))
_OUT  = os.path.join(_BASE, "marketing", "posts")
sys.path.insert(0, _BASE)

# ── 中文字体 ──────────────────────────────────────────────────────────
for _f in ["PingFang HK", "PingFang SC", "Arial Unicode MS", "SimHei"]:
    if _f in {f.name for f in _fm.fontManager.ttflist}:
        rcParams["font.sans-serif"] = [_f] + rcParams.get("font.sans-serif", [])
        rcParams["font.family"] = "sans-serif"
        break
rcParams["axes.unicode_minus"] = False

from config_v2 import RISK_FREE_RATE, CASH_COL, LOOKBACK_DAYS, CASH_VOL
from gen_nav_charts_10y import _run_10y, _metrics, REBAL_DAYS
from strategies_v2 import STRATEGIES_V2

# ── 港股蓝筹池（上市超10年、流动性充足）────────────────────────────────
HK_TICKERS = [
    '0700.HK',   # 腾讯
    '0005.HK',   # 汇丰
    '0939.HK',   # 建设银行
    '1398.HK',   # 工商银行
    '3988.HK',   # 中国银行
    '0388.HK',   # 港交所
    '2318.HK',   # 平安保险
    '1299.HK',   # 友邦保险
    '0001.HK',   # 长和
    '0016.HK',   # 新鸿基地产
    '0941.HK',   # 中国移动
    '0857.HK',   # 中国石油
    '0883.HK',   # 中国海油
    '0386.HK',   # 中国石化
    '2628.HK',   # 中国人寿
    '0011.HK',   # 恒生银行
    '0669.HK',   # 创科实业
    '0762.HK',   # 中国联通
    '0728.HK',   # 中国电信
    '2388.HK',   # 中银香港
    '0267.HK',   # 中信股份
    '0175.HK',   # 吉利汽车
    '1211.HK',   # 比亚迪股份
    '1088.HK',   # 中国神华
    '0002.HK',   # 中电控股
    '0006.HK',   # 香港中华煤气
]


# ══════════════════════════════════════════════════════════════════════
#  1. 港股数据下载
# ══════════════════════════════════════════════════════════════════════

def download_hk_data(tickers, start, end):
    """下载港股收盘价 + 成交量，返回 (price_df, volume_df)"""
    prices, volumes = {}, {}
    print(f"下载 {len(tickers)} 只港股 ({start} → {end})...")

    for i, ticker in enumerate(tickers):
        print(f"  [{i+1:02d}/{len(tickers)}] {ticker}", end="\r")
        try:
            raw = yf.download(ticker, start=start, end=end,
                              auto_adjust=True, progress=False)
            if raw is None or len(raw) < 252:
                continue
            # 处理 MultiIndex（yfinance >= 0.2.x）
            if isinstance(raw.columns, pd.MultiIndex):
                close = raw[("Close",  ticker)]
                vol   = raw[("Volume", ticker)]
            else:
                close = raw["Close"]
                vol   = raw["Volume"]
            close.index = pd.to_datetime(close.index).tz_localize(None)
            vol.index   = pd.to_datetime(vol.index).tz_localize(None)
            prices[ticker]  = close
            volumes[ticker] = vol
        except Exception as e:
            print(f"\n  {ticker}: 失败 ({e})")
        time.sleep(0.35)

    print(f"\n  成功: {len(prices)} 只")
    if not prices:
        return pd.DataFrame(), pd.DataFrame()
    price_df  = pd.DataFrame(prices)
    volume_df = pd.DataFrame(volumes)
    return price_df, volume_df


# ══════════════════════════════════════════════════════════════════════
#  2. 对齐到 US 交易日历
# ══════════════════════════════════════════════════════════════════════

def align_to_us(hk_price, hk_vol, us_index):
    """
    将港股数据 reindex 到美股交易日：
    - 港股假期（中国新年等）→ ffill 填入前一交易日价格
    - 港股假期 → 成交量填 0（不交易）
    """
    price_aligned  = hk_price.reindex(us_index).ffill().bfill()
    volume_aligned = hk_vol.reindex(us_index).fillna(0)
    return price_aligned, volume_aligned


# ══════════════════════════════════════════════════════════════════════
#  3. 对比图
# ══════════════════════════════════════════════════════════════════════

DARK = "#0B0F1A"
CARD = "#0D1626"
BORDER = "#1E2E45"

# 每个场景的颜色 / 线型
SCENARIO_STYLES = {
    "US-only":   dict(color="#6B7280", ls=":",   lw=1.6),
    "HK-40%":    dict(color="#3B82F6", ls="-",   lw=1.6),
    "HK-30%":    dict(color="#10B981", ls="--",  lw=1.6),
    "HK-20%":    dict(color="#F59E0B", ls="-.",  lw=1.6),
}

def _eq_mean(equity, strats):
    df = pd.concat([equity[s] for s in strats if s in equity], axis=1)
    return df.ffill().bfill().mean(axis=1)

def _plot(scenarios: dict, strats: list):
    """
    scenarios: { label: (equity_dict, returns_dict) }
    按 SCENARIO_STYLES 中定义的顺序画图
    """
    scene_labels = list(scenarios.keys())
    means = {lbl: _eq_mean(eq, strats) for lbl, (eq, _) in scenarios.items()}

    fig, axes = plt.subplots(2, 2, figsize=(16, 10), facecolor=DARK)
    fig.suptitle("港股仓位上限敏感性分析：US-only vs HK-40% vs HK-30% vs HK-20%（10年回测）",
                 color="#E2E8F0", fontsize=13, y=0.99)

    for ax in axes.flat:
        ax.set_facecolor(DARK)
        for sp in ax.spines.values():
            sp.set_edgecolor(BORDER)
        ax.tick_params(colors="#94A3B8", labelsize=8)

    # ── 子图1：等权均值净值（对数）──────────────────────────────────
    ax = axes[0, 0]
    for lbl in scene_labels:
        eq, ret = scenarios[lbl]
        m = _metrics(means[lbl].pct_change().dropna())
        st = SCENARIO_STYLES.get(lbl, dict(color="#AAAAAA", ls="-", lw=1.4))
        ax.plot(means[lbl].index, means[lbl].values,
                label=f"{lbl}  年化{m['ann']:+.1%} 夏普{m['sharpe']:.2f}",
                **st)
    # SPY 基准（取第一个场景）
    first_eq, first_ret = next(iter(scenarios.values()))
    if "SPY" in first_eq:
        ms = _metrics(first_ret["SPY"])
        ax.plot(first_eq["SPY"].index, first_eq["SPY"].values,
                color="#94A3B8", lw=1.2, ls=":", alpha=0.7,
                label=f"SPY  年化{ms['ann']:+.1%}")
    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:.0f}"))
    ax.set_title("等权均值净值（对数）", color="#CBD5E1", fontsize=10)
    ax.legend(fontsize=7.5, facecolor=CARD, edgecolor=BORDER, labelcolor="#94A3B8")

    # ── 子图2：等权均值年化收益对比（横向条形）──────────────────────
    ax = axes[0, 1]
    y  = np.arange(len(scene_labels))
    anns = [_metrics(means[lbl].pct_change().dropna())["ann"] for lbl in scene_labels]
    colors = [SCENARIO_STYLES.get(lbl, {}).get("color", "#AAAAAA") for lbl in scene_labels]
    bars = ax.barh(y, anns, color=colors, alpha=0.85)
    ax.set_yticks(y)
    ax.set_yticklabels(scene_labels, fontsize=9, color="#94A3B8")
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x:.0%}"))
    ax.axvline(0, color=BORDER, lw=0.8)
    for bar, v in zip(bars, anns):
        ax.text(v + 0.002, bar.get_y() + bar.get_height()/2,
                f"{v:+.2%}", va="center", fontsize=8, color="#CBD5E1")
    ax.set_title("等权均值年化收益", color="#CBD5E1", fontsize=10)

    # ── 子图3：各策略年化收益（分组条形）───────────────────────────
    ax = axes[1, 0]
    x  = np.arange(len(strats))
    n  = len(scene_labels)
    bw = 0.8 / n
    for i, lbl in enumerate(scene_labels):
        _, ret = scenarios[lbl]
        ann_vals = [_metrics(ret.get(s, pd.Series()))["ann"] for s in strats]
        c = SCENARIO_STYLES.get(lbl, {}).get("color", "#AAAAAA")
        ax.bar(x + (i - n/2 + 0.5) * bw, ann_vals, bw, color=c, alpha=0.85, label=lbl)
    ax.set_xticks(x)
    ax.set_xticklabels([s[:5] for s in strats], rotation=40, ha="right", fontsize=7)
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda y, _: f"{y:.0%}"))
    ax.axhline(0, color=BORDER, lw=0.8)
    ax.set_title("各策略年化收益", color="#CBD5E1", fontsize=10)
    ax.legend(fontsize=7.5, facecolor=CARD, edgecolor=BORDER, labelcolor="#94A3B8")

    # ── 子图4：摘要数字表 ────────────────────────────────────────────
    ax = axes[1, 1]
    ax.axis("off")
    col_labels = ["场景"] + [f"年化" for _ in scene_labels] + [f"夏普" for _ in scene_labels]
    # 简化表格：行=策略+均值，列=各场景年化 + 各场景夏普
    col_labels = ["策略"] + [f"{lbl}\n年化" for lbl in scene_labels] + \
                             [f"{lbl}\n夏普" for lbl in scene_labels]
    rows_data = []
    row_labels = [s[:7] for s in strats] + ["等权均值"]
    for s in strats:
        row = []
        for lbl in scene_labels:
            _, ret = scenarios[lbl]
            m = _metrics(ret.get(s, pd.Series()))
            row.append(f"{m['ann']:+.1%}" if m['ann'] is not None else "-")
        for lbl in scene_labels:
            _, ret = scenarios[lbl]
            m = _metrics(ret.get(s, pd.Series()))
            row.append(f"{m['sharpe']:.2f}" if m['sharpe'] is not None else "-")
        rows_data.append(row)
    # 均值行
    mean_row = []
    for lbl in scene_labels:
        m = _metrics(means[lbl].pct_change().dropna())
        mean_row.append(f"{m['ann']:+.1%}")
    for lbl in scene_labels:
        m = _metrics(means[lbl].pct_change().dropna())
        mean_row.append(f"{m['sharpe']:.2f}")
    rows_data.append(mean_row)

    tbl = ax.table(cellText=rows_data, rowLabels=row_labels, colLabels=col_labels[1:],
                   cellLoc="center", loc="center")
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(6.5)
    for (r, c), cell in tbl.get_celld().items():
        cell.set_facecolor("#0A1828" if r == 0 else
                           "#1a2535" if r == len(strats) + 1 else CARD)
        cell.set_edgecolor(BORDER)
        cell.set_text_props(color="#CBD5E1" if r == 0 else "#94A3B8")
    ax.set_title("各场景指标汇总", color="#CBD5E1", fontsize=10)

    plt.tight_layout(rect=[0, 0, 1, 0.97])
    out = os.path.join(_OUT, "nav_hk_compare.png")
    plt.savefig(out, dpi=150, bbox_inches="tight", facecolor=DARK)
    plt.close()
    print(f"图已保存: {out}")


# ══════════════════════════════════════════════════════════════════════
#  主流程
# ══════════════════════════════════════════════════════════════════════

import strategies_v2 as _sv2   # 用于 monkey-patch HK_CLUSTER_MAX

def _run_with_cap(price_df, volume_df, cap, label):
    """修改 HK_CLUSTER_MAX 后运行回测，完成后恢复"""
    original = _sv2.HK_CLUSTER_MAX
    _sv2.HK_CLUSTER_MAX = cap
    print(f"\n[{label}] 运行回测（港股仓位上限 {cap:.0%}）...")
    try:
        eq, ret = _run_10y(price_df, volume_df)
    finally:
        _sv2.HK_CLUSTER_MAX = original   # 无论如何恢复
    return eq, ret


if __name__ == "__main__":
    os.makedirs(_OUT, exist_ok=True)

    # ── 1. 加载现有 US 10y 缓存 ─────────────────────────────────────
    print("=" * 55)
    print("加载 US-only 10y 缓存...")
    price_us = pd.read_csv(
        os.path.join(_BASE, "universe_price_cache_v2_10y.csv"),
        index_col=0, parse_dates=True)
    price_us.index = pd.to_datetime(price_us.index).tz_localize(None)

    vol_path = os.path.join(_BASE, "universe_price_cache_v2_volume.csv")
    if os.path.exists(vol_path):
        volume_us = pd.read_csv(vol_path, index_col=0, parse_dates=True)
        volume_us.index = pd.to_datetime(volume_us.index).tz_localize(None)
    else:
        volume_us = pd.DataFrame(0, index=price_us.index, columns=price_us.columns)

    print(f"  US缓存: {price_us.shape[1]} 只 × {price_us.shape[0]} 天  "
          f"({price_us.index[0].date()} → {price_us.index[-1].date()})")

    # ── 2. 下载港股数据 ──────────────────────────────────────────────
    start_date = price_us.index[0].strftime("%Y-%m-%d")
    end_date   = price_us.index[-1].strftime("%Y-%m-%d")

    hk_price_raw, hk_vol_raw = download_hk_data(HK_TICKERS, start_date, end_date)

    if hk_price_raw.empty:
        print("❌ 港股数据下载全部失败，退出")
        sys.exit(1)

    # ── 3. 对齐到 US 日历 ────────────────────────────────────────────
    hk_price, hk_vol = align_to_us(hk_price_raw, hk_vol_raw, price_us.index)
    min_obs = 504
    valid_hk = [c for c in hk_price.columns
                if hk_price[c].notna().sum() >= min_obs]
    hk_price  = hk_price[valid_hk]
    hk_vol    = hk_vol[valid_hk]
    print(f"  港股有效标的（≥2年数据）: {len(valid_hk)} 只")

    # ── 4. 合并 US + HK ──────────────────────────────────────────────
    price_comb  = pd.concat([price_us,  hk_price], axis=1)
    volume_comb = pd.concat([volume_us, hk_vol],   axis=1)
    price_comb  = price_comb.loc[~price_comb.index.duplicated()]
    volume_comb = volume_comb.loc[~volume_comb.index.duplicated()]
    price_comb  = price_comb.loc[:,  ~price_comb.columns.duplicated()]
    volume_comb = volume_comb.loc[:, ~volume_comb.columns.duplicated()]
    print(f"  合并后: {price_comb.shape[1]} 只 × {price_comb.shape[0]} 天")

    # ── 5. 四组回测 ──────────────────────────────────────────────────
    strats = list(STRATEGIES_V2.keys())

    eq_us, ret_us = _run_with_cap(price_us,   volume_us,   cap=0.0,  label="1/4 US-only")
    eq_40, ret_40 = _run_with_cap(price_comb, volume_comb, cap=0.40, label="2/4 HK-40%")
    eq_30, ret_30 = _run_with_cap(price_comb, volume_comb, cap=0.30, label="3/4 HK-30%")
    eq_20, ret_20 = _run_with_cap(price_comb, volume_comb, cap=0.20, label="4/4 HK-20%")

    scenarios = {
        "US-only": (eq_us, ret_us),
        "HK-40%":  (eq_40, ret_40),
        "HK-30%":  (eq_30, ret_30),
        "HK-20%":  (eq_20, ret_20),
    }

    # ── 6. 保存净值 CSV ──────────────────────────────────────────────
    rows_csv = {}
    for lbl, (eq, _) in scenarios.items():
        for s in strats:
            if s in eq:
                rows_csv[f"{lbl}_{s}"] = eq[s]
    if "SPY" in eq_us:
        rows_csv["SPY"] = eq_us["SPY"]
    csv_df = pd.DataFrame(rows_csv).ffill()
    csv_path = os.path.join(_OUT, "nav_hk_compare.csv")
    csv_df.to_csv(csv_path)
    print(f"\n净值已保存: {csv_path}")

    # ── 7. 生成对比图 ─────────────────────────────────────────────────
    _plot(scenarios, strats)

    # ── 8. 文字摘要 ──────────────────────────────────────────────────
    def mean_ret(equity):
        df = pd.concat([equity[s] for s in strats if s in equity], axis=1).ffill()
        return df.mean(axis=1).pct_change().dropna()

    print("\n" + "=" * 72)
    print(f"{'场景':<12} {'年化':>9} {'夏普':>7} {'最大回撤':>10}  {'vs US-only':>11}")
    print("-" * 72)
    base_ann = _metrics(mean_ret(eq_us))["ann"]
    for lbl, (eq, _) in scenarios.items():
        m = _metrics(mean_ret(eq))
        d = (m["ann"] or 0) - (base_ann or 0)
        sym = "▲" if d > 0.005 else "▼" if d < -0.005 else "≈"
        diff_str = f"{sym}{abs(d):.2%}" if lbl != "US-only" else "  基准"
        print(f"{lbl:<12} {m['ann']:>+9.2%} {m['sharpe']:>7.2f} {m['maxdd']:>10.1%}  {diff_str:>11}")
    print("=" * 72)

    print("\n各策略明细（等权均值年化）:")
    print(f"{'策略':<12}", "  ".join(f"{lbl:>10}" for lbl in scenarios))
    print("-" * (12 + 12 * len(scenarios)))
    for s in strats:
        row = f"{s:<12}"
        for lbl, (eq, ret) in scenarios.items():
            m = _metrics(ret.get(s, pd.Series()))
            row += f"  {(m['ann'] or 0):>+9.2%}"
        print(row)
    print("=" * (12 + 12 * len(scenarios)))
