"""
每日 Short Squeeze 扫描 → 推送 Cloudflare KV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KV key : tracker:squeeze:latest
逻辑   : 复用 short_squeeze_scanner/scanner.py 的评分引擎
         Finviz 动态拉榜 → 失败降级到静态 WATCHLIST
         passed=True 的标的按评分降序，取前 TOP_N 推入 KV

运行   : python3 short_squeeze_push.py
"""

import json, os, shutil, subprocess, sys, tempfile, time
from datetime import datetime
from pathlib import Path

# ── 添加 scanner 包路径 ────────────────────────────────────────────────────
_BASE  = Path(__file__).parent
_SS    = _BASE / "short_squeeze_scanner"
sys.path.insert(0, str(_SS))

import scanner as sc
import config  as cfg

# ── KV 配置（与其他推送脚本一致）──────────────────────────────────────────
_KV_NS_ID       = "a19249b2148042b38f7830b98b6f58aa"
_NPX            = "/usr/local/bin/npx"
_LOCAL_WRANGLER = _BASE / "node_modules" / ".bin" / "wrangler"
_WRANGLER: list = (
    ["wrangler"] if shutil.which("wrangler")
    else [str(_LOCAL_WRANGLER)] if _LOCAL_WRANGLER.is_file()
    else [_NPX, "--yes", "wrangler@4"]
)
_WRANGLER_ENV = {**os.environ,
                 "CLOUDFLARE_API_TOKEN": os.environ.get("CLOUDFLARE_API_TOKEN", "")}

TOP_N       = 20   # KV 中保留的最大标的数
SLEEP_TICK  = 0.25  # 每只股票间隔（避免速率限制）


# ── KV 推送（与 sp500_signal_push.py 相同模式）──────────────────────────────

def push_kv(key: str, data: dict):
    value = json.dumps(data, ensure_ascii=False)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json",
                                     encoding="utf-8", delete=False) as tf:
        tf.write(value)
        tmp = tf.name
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
        try:
            os.unlink(tmp)
        except:
            pass
        print(f"  [KV] ⚠ 异常: {e}")


# ── 主流程 ──────────────────────────────────────────────────────────────────

def main():
    print("Short Squeeze 扫描开始...")
    scan_time = datetime.now()

    # 1. 获取 watchlist
    if getattr(cfg, "USE_FINVIZ_SCREENER", False):
        print("  拉取 Finviz 动态筛选列表...")
        watchlist = sc.fetch_finviz_watchlist()
        if watchlist:
            print(f"  Finviz 返回 {len(watchlist)} 只")
        else:
            print("  Finviz 失败，降级到静态 WATCHLIST")
            watchlist = [t.upper() for t in cfg.WATCHLIST]
    else:
        watchlist = [t.upper() for t in cfg.WATCHLIST]

    print(f"  监控 {len(watchlist)} 只...")

    # 2. 扫描
    results       = []
    all_evaluated = []
    errors        = []

    for ticker in watchlist:
        data = sc.fetch_stock_data(ticker)
        if data:
            res = sc.analyze(data)
            all_evaluated.append(res)
            if res["passed"]:
                results.append(res)
        else:
            errors.append(ticker)
        time.sleep(SLEEP_TICK)

    results.sort(key=lambda x: x["score"], reverse=True)

    print(f"  扫描完成：{len(watchlist)} 只 | "
          f"命中 {len(results)} 只 | 失败 {len(errors)} 只")

    # 3. 构建 KV payload
    kv_results = []
    for r in results[:TOP_N]:
        m = r["metrics"]
        kv_results.append({
            "ticker":       r["ticker"],
            "score":        r["score"],
            "short_float":  round(m["short_float"], 1),
            "days_cover":   round(m["days_cover"],  1),
            "vol_ratio":    round(m["vol_ratio"],   2),
            "price":        round(m["price"],        2),
            "px_chg_pct":   round(m["px_chg_pct"],  2),
            "rsi":          round(m["rsi"]),
            "float_m":      round(m["float_m"]) if m["float_m"] > 0 else None,
            "ma20_val":     m.get("ma20_val"),
            "ma200_val":    m.get("ma200_val"),
            "above_ma20":   m["above_ma20"],
            "above_ma50":   m["above_ma50"],
            "above_ma200":  m.get("above_ma200", False),
            "breakout":     m["breakout"],
            "vol_sweet":    2.0 <= m["vol_ratio"] < 3.5,  # 回测最优量比区间
            "signals":      r["signals"][:3],
            "post_chg_pct": (round(m["post_chg_pct"], 2)
                             if m.get("post_chg_pct") is not None else None),
        })

    kv_data = {
        "date":          scan_time.strftime("%Y-%m-%d"),
        "scan_time":     scan_time.strftime("%Y-%m-%dT%H:%M:%S"),
        "total_scanned": len(watchlist) - len(errors),
        "total_hits":    len(results),
        "results":       kv_results,
    }

    # 4. 推送 KV
    push_kv("tracker:squeeze:latest", kv_data)

    # 5. 简报
    print(f"\n  Top 命中（前 5）：")
    for r in results[:5]:
        m = r["metrics"]
        print(f"    [{r['score']:3d}] {r['ticker']:<8} "
              f"Short {m['short_float']:.0f}%  "
              f"DtC {m['days_cover']:.0f}d  "
              f"Vol {m['vol_ratio']:.1f}x  "
              f"{'突破' if m['breakout'] else '  '}")


if __name__ == "__main__":
    main()
