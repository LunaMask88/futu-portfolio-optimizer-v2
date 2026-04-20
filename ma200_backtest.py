"""
MA200 × 情绪矩阵 历史回测 → 推送 Cloudflare KV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KV key : signal:ma200:backtest

逻辑：
  1. 下载 12年 SPY（^GSPC）+ VIX（^VIX）日线数据
  2. 每个交易日计算 MA200 信号强度（复用 sp500_signal_push.py 评分逻辑）
  3. 用 VIX 水平映射情绪代理（极度恐慌/恐慌/中性/贪婪/极度贪婪）
  4. 对每个"信号触发日"，计算 45 个交易日后的 SPY 收益
  5. 按 (信号强度 × 情绪) 聚合：样本数、胜率、均收益、中位数、最大回撤

情绪代理（VIX → 情绪标签）：
  VIX ≥ 35   → extreme_fear
  VIX 25~35  → fear
  VIX 17~25  → neutral
  VIX 13~17  → greed
  VIX < 13   → extreme_greed

运行：python3 ma200_backtest.py
"""

import json, os, shutil, subprocess, sys, tempfile, warnings
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

warnings.filterwarnings("ignore")

_BASE = Path(__file__).parent
_LOCAL_WRANGLER = _BASE / "node_modules" / ".bin" / "wrangler"
_WRANGLER: list = (
    ["wrangler"] if shutil.which("wrangler")
    else [str(_LOCAL_WRANGLER)] if _LOCAL_WRANGLER.is_file()
    else ["/usr/local/bin/npx", "--yes", "wrangler@4"]
)
_KV_NS_ID   = "a19249b2148042b38f7830b98b6f58aa"
_WRANGLER_ENV = {**os.environ,
                 "CLOUDFLARE_API_TOKEN": os.environ.get("CLOUDFLARE_API_TOKEN", "")}

# ── 参数（与 sp500_signal_push.py 保持一致）──────────────────────────────
MA_WINDOW        = 200
SLOPE_WINDOW     = 20
DIR_WINDOW       = 3
VIX_THRESH_BULL  = 25
VIX_THRESH_BEAR  = 30
VIX_EXTREME      = 40
DEAD_LOW,  DEAD_HIGH   = -12.0,  -4.0
SWEET_LOW, SWEET_HIGH  = -25.0, -12.0
NEAR_LOW,  NEAR_HIGH   = -4.0,   0.0
TREND_LOW, TREND_HIGH  =  0.0,  15.0

HOLD_DAYS    = 45   # 持有天数（交易日）
BACKTEST_YEARS = 12  # 历史回测年数


# ── VIX → 情绪标签 ───────────────────────────────────────────────────────
def vix_to_sentiment(vix: float) -> str:
    if vix >= 35: return "extreme_fear"
    if vix >= 25: return "fear"
    if vix >= 17: return "neutral"
    if vix >= 13: return "greed"
    return "extreme_greed"


# ── 评分函数（完全复制自 sp500_signal_push.py）───────────────────────────
def _score_deviation(dev: float) -> int:
    if DEAD_LOW <= dev < DEAD_HIGH:      return -99
    if SWEET_LOW <= dev < SWEET_HIGH:    return 4
    if dev < SWEET_LOW:                  return 2
    if NEAR_LOW <= dev < NEAR_HIGH:      return 2
    if TREND_LOW <= dev < TREND_HIGH:    return 3
    if dev >= TREND_HIGH:                return 1
    return 0

def _score_vix(vix_val: float, regime: str) -> int:
    if np.isnan(vix_val):              return 1
    if vix_val >= VIX_EXTREME:         return 1
    if regime == "bear_hv":            return 3
    if regime in ("bull_hv","bear_lv"): return 2
    return 0

def _score_direction(dev_today: float, dev_past: float) -> int:
    if np.isnan(dev_past): return 1
    n = abs(dev_past) - abs(dev_today)
    if n > 2.0: return 3
    if n > 0.5: return 2
    if n > 0:   return 1
    return 0

def _score_slope(slope: float) -> int:
    if np.isnan(slope):  return 1
    if slope >  0.3:     return 2
    if slope > -0.5:     return 1
    return 0

def signal_level(score: int, is_veto: bool, regime: str) -> str:
    if is_veto:                                       return "avoid"
    if score >= 9 and regime in ("bear_lv","bear_hv"): return "★★★"
    if score >= 6:                                     return "★★"
    if score >= 4:                                     return "★"
    return "—"


# ── 数据下载 ─────────────────────────────────────────────────────────────
def load_data() -> pd.DataFrame:
    print("  下载历史数据…")
    sp  = yf.Ticker("^GSPC").history(period=f"{BACKTEST_YEARS+1}y", interval="1d")[["Close"]]
    vix = yf.Ticker("^VIX" ).history(period=f"{BACKTEST_YEARS+1}y", interval="1d")[["Close"]]
    sp.index  = pd.to_datetime(sp.index ).tz_localize(None)
    vix.index = pd.to_datetime(vix.index).tz_localize(None)
    df = (sp.rename(columns={"Close":"sp"})
            .join(vix.rename(columns={"Close":"vix"}), how="left"))
    df["vix_sm"] = df["vix"].rolling(3, min_periods=1).median()
    df["MA200"]  = df["sp"].rolling(MA_WINDOW).mean()
    df["dev"]    = (df["sp"] - df["MA200"]) / df["MA200"] * 100
    df["slope"]  = (df["MA200"] / df["MA200"].shift(SLOPE_WINDOW) - 1) * 100
    df["dev_3d_ago"] = df["dev"].shift(DIR_WINDOW)
    return df.dropna(subset=["MA200"])


# ── 计算每日信号 ─────────────────────────────────────────────────────────
def compute_signals(df: pd.DataFrame) -> pd.DataFrame:
    records = []
    for i in range(len(df)):
        row  = df.iloc[i]
        dev  = float(row["dev"])
        vix  = float(row["vix_sm"]) if not np.isnan(row["vix_sm"]) else 20.0
        slope = float(row["slope"]) if not np.isnan(row["slope"]) else 0.0
        dev_past = float(row["dev_3d_ago"]) if not np.isnan(row["dev_3d_ago"]) else float("nan")

        is_bull = row["sp"] > row["MA200"]
        regime  = ("bull_lv" if vix < VIX_THRESH_BULL else "bull_hv") if is_bull \
                  else ("bear_lv" if vix < VIX_THRESH_BEAR else "bear_hv")

        ds = _score_deviation(dev)
        if ds == -99:
            is_veto = True
            score   = 0
        else:
            vs    = _score_vix(vix, regime)
            dirs  = _score_direction(dev, dev_past)
            slps  = _score_slope(slope)
            score = ds + vs + dirs + slps
            is_veto = False

        lv  = signal_level(score, is_veto, regime)
        sent = vix_to_sentiment(vix)
        combo = lv if lv == "avoid" else f"{lv}_{sent}"

        records.append({
            "date":    df.index[i],
            "sp":      row["sp"],
            "level":   lv,
            "sent":    sent,
            "combo":   combo,
        })
    return pd.DataFrame(records).set_index("date")


# ── 计算 45 天后收益 ──────────────────────────────────────────────────────
def compute_forward_returns(sig: pd.DataFrame) -> pd.DataFrame:
    rows = []
    dates = sig.index.tolist()
    for i, dt in enumerate(dates):
        fut_idx = i + HOLD_DAYS
        if fut_idx >= len(dates):
            break
        entry = sig.iloc[i]["sp"]
        fut   = sig.iloc[fut_idx]["sp"]
        ret   = (fut - entry) / entry * 100
        # 中途最低价（回撤）
        drawdowns = [(sig.iloc[j]["sp"] - entry) / entry * 100
                     for j in range(i+1, min(fut_idx+1, len(dates)))]
        max_dd    = min(drawdowns) if drawdowns else 0.0
        rows.append({
            "date":    dt,
            "level":   sig.iloc[i]["level"],
            "sent":    sig.iloc[i]["sent"],
            "combo":   sig.iloc[i]["combo"],
            "ret":     ret,
            "max_dd":  max_dd,
        })
    return pd.DataFrame(rows)


# ── 聚合统计 ──────────────────────────────────────────────────────────────
def aggregate(df: pd.DataFrame, group_col: str) -> dict:
    out = {}
    for key, grp in df.groupby(group_col):
        rets = grp["ret"].values
        dds  = grp["max_dd"].values
        n    = len(rets)
        if n < 3:
            continue
        out[str(key)] = {
            "n":          int(n),
            "win_rate":   round(float((rets > 0).mean() * 100), 1),
            "avg_ret":    round(float(rets.mean()), 2),
            "median_ret": round(float(np.median(rets)), 2),
            "avg_dd":     round(float(dds.mean()), 2),
            "best":       round(float(rets.max()), 2),
            "worst":      round(float(rets.min()), 2),
        }
    return out


# ── KV 写入 ──────────────────────────────────────────────────────────────
def _kv_put(key: str, data: dict):
    value = json.dumps(data, ensure_ascii=False)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json",
                                     encoding="utf-8", delete=False) as tf:
        tf.write(value)
        tmp = tf.name
    cmd = [*_WRANGLER, "kv", "key", "put", "--remote",
           f"--namespace-id={_KV_NS_ID}", "--path", tmp, key]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                           cwd=str(_BASE), env=_WRANGLER_ENV)
        os.unlink(tmp)
        print(f"  [KV] {'✓' if r.returncode==0 else '⚠'} {key}")
        if r.returncode != 0:
            print(f"       {r.stderr.strip()[:150]}")
    except Exception as e:
        try: os.unlink(tmp)
        except: pass
        print(f"  [KV] ⚠ 异常: {e}")


# ── 主函数 ────────────────────────────────────────────────────────────────
def main():
    print(f"MA200 历史回测开始... (持有={HOLD_DAYS}日, 历史={BACKTEST_YEARS}年)")

    df   = load_data()
    sig  = compute_signals(df)
    fwd  = compute_forward_returns(sig)

    # 各维度聚合
    by_level = aggregate(fwd, "level")
    by_sent  = aggregate(fwd, "sent")
    by_combo = aggregate(fwd, "combo")

    # 排版打印
    print("\n  ── 按信号强度 ──")
    for k, v in sorted(by_level.items()):
        print(f"    {k:8s} n={v['n']:4d}  胜率={v['win_rate']:5.1f}%  "
              f"均收益={v['avg_ret']:+6.2f}%  中位={v['median_ret']:+6.2f}%")

    print("\n  ── 按组合（前10）──")
    for k, v in sorted(by_combo.items(), key=lambda x: -x[1]["win_rate"])[:10]:
        print(f"    {k:35s} n={v['n']:4d}  胜率={v['win_rate']:5.1f}%  均={v['avg_ret']:+6.2f}%")

    # 数据结构
    kv_data = {
        "computed_date": datetime.utcnow().strftime("%Y-%m-%d"),
        "horizon_days":  HOLD_DAYS,
        "n_years":       BACKTEST_YEARS,
        "from_date":     sig.index[0].strftime("%Y-%m-%d"),
        "to_date":       fwd["date"].iloc[-1].strftime("%Y-%m-%d") if len(fwd) else "",
        "by_level":      by_level,
        "by_sent":       by_sent,
        "by_combo":      by_combo,
    }

    _kv_put("signal:ma200:backtest", kv_data)
    print(f"\n回测完成，共 {len(fwd)} 个信号，推送完毕")


if __name__ == "__main__":
    main()
