"""
每日 MA200 综合信号计算 → 推送 Cloudflare KV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KV key: signal:ma200:latest

历史统计（30年回测，1996-2026，★★★阈值9分）预编译：
  ★★★ 极强 (≥9分, bear): 30日胜率75.9%, 均涨+4.03%, 年均触发~4次
  ★★  强   (≥6分):       30日胜率67.2%, 均涨+1.52%, 年均触发~110次

运行：python3 sp500_signal_push.py
"""

import json, os, shutil, subprocess, sys, tempfile
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

# ── KV 配置（与 tier_delivery.py 一致）────────────────────────────────
_BASE     = Path(__file__).parent
_KV_NS_ID = "a19249b2148042b38f7830b98b6f58aa"
_NPX      = "/usr/local/bin/npx"
_LOCAL_WRANGLER = _BASE / "node_modules" / ".bin" / "wrangler"
_WRANGLER: list = (
    ["wrangler"] if shutil.which("wrangler")
    else [str(_LOCAL_WRANGLER)] if _LOCAL_WRANGLER.is_file()
    else [_NPX, "--yes", "wrangler@4"]
)
_WRANGLER_ENV = {**os.environ, "CLOUDFLARE_API_TOKEN": os.environ.get("CLOUDFLARE_API_TOKEN", "")}

# ── 策略参数（与 sp500_composite_signal.py 完全一致）──────────────────
MA_WINDOW        = 200
VIX_THRESH_BULL  = 25
VIX_THRESH_BEAR  = 30
VIX_EXTREME      = 40
DIR_WINDOW       = 3
SLOPE_WINDOW     = 20
DEAD_LOW,  DEAD_HIGH   = -12.0,  -4.0
SWEET_LOW, SWEET_HIGH  = -25.0, -12.0
NEAR_LOW,  NEAR_HIGH   = -4.0,   0.0
TREND_LOW, TREND_HIGH  =  0.0,  15.0

# ── 预编译历史回测统计（直接写死，无需每日重跑30年数据）────────────────
# 多头入场（1994-2026，30年回测）
HIST_STATS = {
    "★★★": {"win_30d": 75.9, "avg_30d": 4.03, "annual_triggers": 3.9},
    "★★":  {"win_30d": 67.2, "avg_30d": 1.52, "annual_triggers": 110},
}

# 空头警示（偏离度>+5% 时展示，说明做空胜率不支持）
# 数据含义：short_win_30d = 未来30日下跌概率，long_avg_30d = 多头平均涨幅（动量延续）
SHORT_STATS = {
    "+5~+10":  {"short_win_30d": 31.1, "long_avg_30d": 1.44, "annual_triggers":  79},
    "+10~+15": {"short_win_30d": 38.0, "long_avg_30d": 0.85, "annual_triggers":  42},
    "+15~+25": {"short_win_30d": 33.0, "long_avg_30d": 1.26, "annual_triggers":   7},
}


# ── 数据下载 ───────────────────────────────────────────────────────────

def load_data() -> pd.DataFrame:
    sp  = yf.Ticker("^GSPC").history(period="2y", interval="1d")[["Close"]]
    vix = yf.Ticker("^VIX" ).history(period="2y", interval="1d")[["Close"]]
    sp.index  = pd.to_datetime(sp.index ).tz_localize(None)
    vix.index = pd.to_datetime(vix.index).tz_localize(None)
    df = (sp.rename(columns={"Close": "sp_close"})
            .join(vix.rename(columns={"Close": "vix_raw"}), how="left"))
    df["vix"]         = df["vix_raw"].rolling(3, min_periods=1).median()
    df["MA200"]       = df["sp_close"].rolling(MA_WINDOW).mean()
    df["deviation"]   = (df["sp_close"] - df["MA200"]) / df["MA200"] * 100
    df["ma200_slope"] = (df["MA200"] / df["MA200"].shift(SLOPE_WINDOW) - 1) * 100
    return df.dropna(subset=["MA200"])


# ── 评分函数（与 sp500_composite_signal.py 完全一致）─────────────────

def _score_deviation(dev: float) -> int:
    if DEAD_LOW <= dev < DEAD_HIGH:      return -99
    if SWEET_LOW <= dev < SWEET_HIGH:    return 4
    if dev < SWEET_LOW:                  return 2
    if NEAR_LOW <= dev < NEAR_HIGH:      return 2
    if TREND_LOW <= dev < TREND_HIGH:    return 3
    if dev >= TREND_HIGH:                return 1
    return 0

def _score_vix(vix_val: float, regime: str) -> int:
    if np.isnan(vix_val):             return 1
    if vix_val >= VIX_EXTREME:        return 1
    if regime == "bear_hv":           return 3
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


# ── 综合信号计算 ────────────────────────────────────────────────────────

def calc_signal(df: pd.DataFrame) -> dict:
    row      = df.iloc[-1]
    dev      = float(row["deviation"])
    vix_val  = float(row["vix"])
    slope    = float(row["ma200_slope"])
    dev_past = float(df["deviation"].iloc[-(DIR_WINDOW + 1)]) if len(df) > DIR_WINDOW else float("nan")

    sp_close = float(row["sp_close"])
    ma200    = float(row["MA200"])
    is_bull  = sp_close > ma200
    if is_bull:
        regime = "bull_lv" if vix_val < VIX_THRESH_BULL else "bull_hv"
    else:
        regime = "bear_lv" if vix_val < VIX_THRESH_BEAR else "bear_hv"

    ds = _score_deviation(dev)
    if ds == -99:   # 死亡地带 veto
        vs = dirs = slps = total = 0
        is_veto = True
    else:
        vs, dirs, slps = (_score_vix(vix_val, regime),
                          _score_direction(dev, dev_past),
                          _score_slope(slope))
        total   = ds + vs + dirs + slps
        is_veto = False

    # 信号等级
    if is_veto:
        level = "✗ 回避"; lk = None
    elif total >= 9 and regime in ("bear_lv", "bear_hv"):
        level = "★★★ 极强"; lk = "★★★"
    elif total >= 6:
        level = "★★  强";  lk = "★★"
    elif total >= 4:
        level = "★   中";  lk = "★"
    else:
        level = "—   观望"; lk = None

    hist = HIST_STATS.get(lk)
    result = {
        "date":        df.index[-1].strftime("%Y-%m-%d"),
        "level":       level,
        "level_key":   lk,
        "score":       int(total),
        "score_max":   12,
        "dev_score":   int(ds) if not is_veto else 0,
        "vix_score":   int(vs),
        "dir_score":   int(dirs),
        "slp_score":   int(slps),
        "deviation":   round(dev,      2),
        "vix":         round(vix_val,  1),
        "ma200_slope": round(slope,    2),
        "regime":      regime,
        "sp_close":    round(sp_close, 2),
        "ma200":       round(ma200,    2),
    }
    if hist:
        result["hist_win_30d"]         = hist["win_30d"]
        result["hist_avg_30d"]         = hist["avg_30d"]
        result["hist_annual_triggers"] = hist["annual_triggers"]

    # 空头警示：偏离度为正时附上历史做空胜率
    if dev >= 15:
        short_key = "+15~+25"
    elif dev >= 10:
        short_key = "+10~+15"
    elif dev >= 5:
        short_key = "+5~+10"
    else:
        short_key = None

    if short_key:
        sh = SHORT_STATS[short_key]
        result["short_warning"] = {
            "dev_bucket":      short_key,
            "short_win_30d":   sh["short_win_30d"],   # 做空30日胜率
            "long_avg_30d":    sh["long_avg_30d"],     # 多头30日均涨（动量延续参考）
            "annual_triggers": sh["annual_triggers"],
            "note": f"偏离MA200 {dev:+.1f}%，历史做空30日胜率仅 {sh['short_win_30d']}%，动量仍偏多",
        }

    return result


# ── KV 推送 ────────────────────────────────────────────────────────────

def push_kv(key: str, data: dict):
    value = json.dumps(data, ensure_ascii=False)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json",
                                     encoding="utf-8", delete=False) as tf:
        tf.write(value); tmp = tf.name
    try:
        r = subprocess.run(
            [*_WRANGLER, "kv", "key", "put", "--remote",
             f"--namespace-id={_KV_NS_ID}", "--path", tmp, key],
            capture_output=True, text=True, timeout=60,
            cwd=str(_BASE), env=_WRANGLER_ENV,
        )
        os.unlink(tmp)
        if r.returncode == 0:
            print(f"  [KV] ✓ {key}")
        else:
            print(f"  [KV] ⚠ {key} 失败: {r.stderr.strip()[:200]}")
    except Exception as e:
        try: os.unlink(tmp)
        except: pass
        print(f"  [KV] ⚠ 异常: {e}")


# ── 入口 ───────────────────────────────────────────────────────────────

def main():
    print("计算 MA200 综合入场信号...")
    df     = load_data()
    signal = calc_signal(df)
    lv     = signal["level"]
    sc     = signal["score"]
    print(f"  日期：{signal['date']}")
    print(f"  信号：{lv}  ({sc}/{signal['score_max']}分)")
    print(f"  偏离度 {signal['deviation']:+.2f}%  |  VIX {signal['vix']}  |  MA200斜率 {signal['ma200_slope']:+.2f}%")
    print(f"  分解：偏离{signal['dev_score']} + VIX{signal['vix_score']} + 方向{signal['dir_score']} + 斜率{signal['slp_score']}")
    if "hist_win_30d" in signal:
        print(f"  历史30日胜率 {signal['hist_win_30d']}%  |  均涨 +{signal['hist_avg_30d']}%")
    if "short_warning" in signal:
        sw = signal["short_warning"]
        print(f"  ⚠ 空头警示：{sw['note']}")
    push_kv("signal:ma200:latest", signal)


if __name__ == "__main__":
    main()
