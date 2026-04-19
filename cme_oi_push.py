"""
CME 期货每日未平仓量（Open Interest）→ 推送 Cloudflare KV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KV key : tracker:cme_oi:latest
KV key : tracker:cme_oi:prev   （存昨日 OI，用于计算日变化，TTL 3天）

合约   : ES=F  S&P500期货  / NQ=F  纳指期货
         GC=F  黄金期货    / ZB=F  30年国债期货
         CL=F  原油期货

信号逻辑（价格方向 × OI变化）：
  价格↑ + OI↑ → 新多头入场（看涨确认）
  价格↓ + OI↑ → 新空头入场（看跌确认）
  价格↑ + OI↓ → 空头回补（上涨持续性存疑）
  价格↓ + OI↓ → 多头离场（下跌压力有限）

运行   : python3 cme_oi_push.py
"""

import json, os, shutil, subprocess, sys, tempfile, time
from datetime import date, datetime
from pathlib import Path

_BASE = Path(__file__).parent
_LOCAL_WRANGLER = _BASE / "node_modules" / ".bin" / "wrangler"
_WRANGLER: list = (
    ["wrangler"] if shutil.which("wrangler")
    else [str(_LOCAL_WRANGLER)] if _LOCAL_WRANGLER.is_file()
    else ["/usr/local/bin/npx", "--yes", "wrangler@4"]
)
_KV_NS_ID = "a19249b2148042b38f7830b98b6f58aa"
_WRANGLER_ENV = {**os.environ,
                 "CLOUDFLARE_API_TOKEN": os.environ.get("CLOUDFLARE_API_TOKEN", "")}

CONTRACTS = [
    {"ticker": "ES=F", "name": "S&P500期货",  "asset_class": "股票"},
    {"ticker": "NQ=F", "name": "纳指100期货", "asset_class": "股票"},
    {"ticker": "GC=F", "name": "黄金期货",    "asset_class": "大宗商品"},
    {"ticker": "ZB=F", "name": "30年国债期货","asset_class": "债券"},
    {"ticker": "CL=F", "name": "原油期货",    "asset_class": "大宗商品"},
]


def _kv_get(key: str):
    r = subprocess.run(
        [*_WRANGLER, "kv", "key", "get", "--remote",
         f"--namespace-id={_KV_NS_ID}", key],
        capture_output=True, text=True, timeout=60,
        cwd=str(_BASE), env=_WRANGLER_ENV,
    )
    if r.returncode == 0 and r.stdout.strip():
        try:
            return json.loads(r.stdout)
        except Exception:
            return None
    return None


def _kv_put(key: str, data, ttl_days: int = None):
    value = json.dumps(data, ensure_ascii=False)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json",
                                     encoding="utf-8", delete=False) as tf:
        tf.write(value)
        tmp = tf.name
    cmd = [*_WRANGLER, "kv", "key", "put", "--remote",
           f"--namespace-id={_KV_NS_ID}", "--path", tmp]
    if ttl_days:
        cmd += [f"--ttl={ttl_days * 86400}"]
    cmd.append(key)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                           cwd=str(_BASE), env=_WRANGLER_ENV)
        os.unlink(tmp)
        if r.returncode == 0:
            print(f"  [KV] ✓ {key}")
        else:
            print(f"  [KV] ⚠ {key}: {r.stderr.strip()[:150]}")
    except Exception as e:
        try: os.unlink(tmp)
        except: pass
        print(f"  [KV] ⚠ 异常({key}): {e}")


def fetch_oi(ticker: str) -> dict | None:
    """通过 yfinance 获取期货当日 OI 和价格变化"""
    try:
        import yfinance as yf
        tk = yf.Ticker(ticker)
        hist = tk.history(period="3d", interval="1d")
        if hist.empty or len(hist) < 1:
            return None

        # 最新收盘价和涨跌
        last_close = float(hist["Close"].iloc[-1])
        prev_close = float(hist["Close"].iloc[-2]) if len(hist) >= 2 else last_close
        px_chg_pct = round((last_close - prev_close) / prev_close * 100, 2) if prev_close else 0

        # OI（yfinance history 不含 OI 列，从 info 取当前值）
        info = tk.info
        oi = info.get("openInterest") or info.get("open_interest")
        if not oi:
            return None

        return {
            "ticker":     ticker,
            "oi":         int(oi),
            "last_close": round(last_close, 2),
            "px_chg_pct": px_chg_pct,
        }
    except Exception as e:
        print(f"  ⚠ {ticker} 获取失败: {e}")
        return None


def oi_signal(px_chg: float, oi_chg: int) -> str:
    """价格方向 × OI变化 → 四象限信号"""
    px_up = px_chg > 0.1
    px_dn = px_chg < -0.1
    oi_up = oi_chg > 0
    oi_dn = oi_chg < 0
    if px_up and oi_up:   return "new_longs"      # 新多入场，看涨确认
    if px_dn and oi_up:   return "new_shorts"     # 新空入场，看跌确认
    if px_up and oi_dn:   return "short_cover"    # 空头回补，涨势持续性存疑
    if px_dn and oi_dn:   return "long_exit"      # 多头离场，跌势压力有限
    return "neutral"


SIGNAL_CN = {
    "new_longs":   "新多入场",
    "new_shorts":  "新空入场",
    "short_cover": "空头回补",
    "long_exit":   "多头离场",
    "neutral":     "持平",
}


def main():
    today = date.today().isoformat()
    print(f"CME 未平仓量扫描开始... {today}")

    # 读昨日 OI 快照（用于计算日变化）
    prev = _kv_get("tracker:cme_oi:prev") or {}
    prev_ois = {item["ticker"]: item["oi"] for item in prev.get("contracts", [])}

    contracts_out = []
    new_prev = []

    for meta in CONTRACTS:
        ticker = meta["ticker"]
        print(f"  获取 {ticker}...", end=" ", flush=True)
        result = fetch_oi(ticker)
        if not result:
            print("跳过")
            continue

        oi_today = result["oi"]
        oi_prev  = prev_ois.get(ticker)
        oi_chg   = (oi_today - oi_prev) if oi_prev else None
        oi_chg_pct = round(oi_chg / oi_prev * 100, 2) if (oi_prev and oi_prev > 0) else None

        sig = oi_signal(result["px_chg_pct"], oi_chg or 0) if oi_chg is not None else "neutral"

        entry = {
            "ticker":       ticker,
            "name":         meta["name"],
            "asset_class":  meta["asset_class"],
            "open_interest": oi_today,
            "oi_change":    oi_chg,
            "oi_change_pct": oi_chg_pct,
            "px_chg_pct":  result["px_chg_pct"],
            "signal":       sig,
            "signal_cn":   SIGNAL_CN[sig],
        }
        contracts_out.append(entry)
        new_prev.append({"ticker": ticker, "oi": oi_today})

        chg_str = f"{oi_chg:+,}" if oi_chg is not None else "—"
        print(f"OI={oi_today:,}  日变化={chg_str}  价格{result['px_chg_pct']:+.2f}%  → {SIGNAL_CN[sig]}")
        time.sleep(0.3)

    if not contracts_out:
        print("  无有效数据，退出")
        return

    kv_data = {
        "date":      today,
        "contracts": contracts_out,
    }

    _kv_put("tracker:cme_oi:latest", kv_data)
    _kv_put("tracker:cme_oi:prev", {"date": today, "contracts": new_prev}, ttl_days=3)
    print(f"\nCME OI 推送完成，共 {len(contracts_out)} 个合约")


if __name__ == "__main__":
    main()
