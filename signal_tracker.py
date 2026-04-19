"""
信号事后追踪 → 推送 Cloudflare KV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
每日运行，做三件事：
  1. 读 signal:ma200:latest → 追加到 signal:ma200:history（TTL 90天）
  2. 读 tracker:squeeze:latest → 追加到 tracker:squeeze:history（TTL 60天）
  3. 对 45天前的 squeeze 信号，计算今日价格 vs 入场价，统计胜率
  4. 推送 tracker:signal_perf:latest

运行   : python3 signal_tracker.py
"""

import json, os, shutil, subprocess, sys, tempfile, time
from datetime import date, datetime, timedelta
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

HOLD_DAYS = 45   # 轧空信号回测持有天数
MA_HISTORY_MAX = 90  # MA200历史保留条数（近90天，每天1条）
SQ_HISTORY_MAX = 60  # Squeeze历史保留条数（近60天）


# ── KV 工具 ─────────────────────────────────────────────────────────────────

def _kv_get(key: str):
    """从 KV 读取 JSON，失败返回 None"""
    r = subprocess.run(
        [*_WRANGLER, "kv", "key", "get", "--remote",
         f"--namespace-id={_KV_NS_ID}", key],
        capture_output=True, text=True, timeout=60,
        cwd=str(_BASE), env=_WRANGLER_ENV,
    )
    if r.returncode == 0 and r.stdout.strip():
        try:
            return json.loads(r.stdout)
        except json.JSONDecodeError:
            return None
    return None


def _kv_put(key: str, data, ttl_days: int = None):
    """写入 KV，可选 TTL（天）"""
    value = json.dumps(data, ensure_ascii=False)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json",
                                     encoding="utf-8", delete=False) as tf:
        tf.write(value)
        tmp = tf.name
    cmd = [*_WRANGLER, "kv", "key", "put", "--remote",
           f"--namespace-id={_KV_NS_ID}", "--path", tmp]
    if ttl_days:
        cmd += [f"--expiration-ttl={ttl_days * 86400}"]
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


# ── 步骤1：更新 MA200 历史 ────────────────────────────────────────────────────

def update_ma200_history(today_str: str):
    ma200 = _kv_get("signal:ma200:latest")
    if not ma200:
        print("  [MA200历史] KV 无数据，跳过")
        return None

    history = _kv_get("signal:ma200:history") or []

    # 防止重复追加（同一天多次运行）
    if history and history[-1].get("date") == today_str:
        print(f"  [MA200历史] 今日已记录，跳过追加")
    else:
        entry = {
            "date":      today_str,
            "level":     ma200.get("level", ""),
            "level_key": ma200.get("level_key", ""),
            "score":     ma200.get("score"),
            "score_max": ma200.get("score_max"),
            "deviation": ma200.get("deviation"),
            "vix":       ma200.get("vix"),
        }
        history.append(entry)
        history = history[-MA_HISTORY_MAX:]  # 只保留最近 N 条
        _kv_put("signal:ma200:history", history, ttl_days=95)
        print(f"  [MA200历史] 已追加，共 {len(history)} 条")

    return history


# ── 步骤2：更新 Squeeze 历史 ──────────────────────────────────────────────────

def update_squeeze_history(today_str: str):
    squeeze = _kv_get("tracker:squeeze:latest")
    if not squeeze or not squeeze.get("results"):
        print("  [Squeeze历史] KV 无数据，跳过")
        return None

    history = _kv_get("tracker:squeeze:history") or []

    if history and history[-1].get("date") == today_str:
        print(f"  [Squeeze历史] 今日已记录，跳过追加")
    else:
        entry = {
            "date": today_str,
            "results": [
                {"ticker": r["ticker"], "score": r["score"], "price": r["price"]}
                for r in (squeeze.get("results") or [])[:20]
            ],
        }
        history.append(entry)
        history = history[-SQ_HISTORY_MAX:]
        _kv_put("tracker:squeeze:history", history, ttl_days=65)
        print(f"  [Squeeze历史] 已追加，共 {len(history)} 条")

    return history


# ── 步骤3：计算 45天前 Squeeze 信号的事后表现 ─────────────────────────────────

def calc_squeeze_perf(sq_history: list, today_str: str):
    """对 45 天前的 squeeze 信号，批量拉取今日价格并计算收益"""
    if not sq_history:
        return [], {"total": 0, "winners": 0, "win_rate": 0, "avg_ret": 0}

    today = date.fromisoformat(today_str)
    target_date = today - timedelta(days=HOLD_DAYS)

    # 找最接近 target_date 的历史记录（±7天容差）
    candidates = []
    for entry in sq_history:
        entry_date = date.fromisoformat(entry["date"])
        diff = abs((entry_date - target_date).days)
        if diff <= 7:
            candidates.append((diff, entry))

    if not candidates:
        print(f"  [Squeeze性能] 无约 {HOLD_DAYS} 天前的历史记录，跳过")
        return [], {"total": 0, "winners": 0, "win_rate": 0, "avg_ret": 0}

    # 取最接近的一条
    _, old_entry = min(candidates, key=lambda x: x[0])
    signal_date = old_entry["date"]
    old_results = old_entry.get("results", [])

    if not old_results:
        return [], {"total": 0, "winners": 0, "win_rate": 0, "avg_ret": 0}

    tickers = [r["ticker"] for r in old_results if r.get("ticker")]
    if not tickers:
        return [], {"total": 0, "winners": 0, "win_rate": 0, "avg_ret": 0}

    # 批量拉取今日价格
    print(f"  [Squeeze性能] 计算 {signal_date} 的信号（{len(tickers)} 只）...")
    try:
        import yfinance as yf
        price_map = {}
        for ticker in tickers:
            try:
                hist = yf.Ticker(ticker).history(period="1d", interval="1d")
                if not hist.empty:
                    price_map[ticker] = float(hist["Close"].iloc[-1])
                time.sleep(0.1)
            except Exception:
                pass
    except ImportError:
        print("  [Squeeze性能] yfinance 未安装，跳过价格计算")
        return [], {"total": 0, "winners": 0, "win_rate": 0, "avg_ret": 0}

    # 计算每只的收益率
    recent = []
    returns = []
    for r in old_results:
        ticker = r.get("ticker")
        entry_price = r.get("price")
        current_price = price_map.get(ticker)
        if not entry_price or entry_price <= 0 or current_price is None:
            continue
        ret_pct = round((current_price - entry_price) / entry_price * 100, 2)
        returns.append(ret_pct)
        recent.append({
            "ticker":        ticker,
            "signal_date":   signal_date,
            "entry_price":   round(entry_price, 2),
            "current_price": round(current_price, 2),
            "ret_pct":       ret_pct,
            "hold_days":     (today - date.fromisoformat(signal_date)).days,
        })

    # 统计
    if returns:
        winners  = sum(1 for r in returns if r > 0)
        win_rate = round(winners / len(returns) * 100, 1)
        avg_ret  = round(sum(returns) / len(returns), 2)
    else:
        winners, win_rate, avg_ret = 0, 0, 0

    stats = {
        "total":    len(returns),
        "winners":  winners,
        "win_rate": win_rate,
        "avg_ret":  avg_ret,
        "signal_date": signal_date,
        "calc_date": today_str,
    }
    print(f"  [Squeeze性能] {len(returns)} 只 | 胜率 {win_rate}% | 均涨 {avg_ret:+.2f}%")
    return recent, stats


# ── 步骤4：推送 signal_perf:latest ──────────────────────────────────────────

def push_signal_perf(today_str: str, ma200_history, squeeze_recent, squeeze_stats):
    payload = {
        "date":                today_str,
        "ma200_history":       (ma200_history or [])[-10:],   # 只发最近10条给邮件用
        "squeeze_30d_stats":   squeeze_stats,
        "squeeze_recent_perf": squeeze_recent[:10],
    }
    _kv_put("tracker:signal_perf:latest", payload, ttl_days=8)


# ── 主流程 ───────────────────────────────────────────────────────────────────

def main():
    today_str = date.today().isoformat()
    print(f"信号追踪开始... {today_str}")

    # 步骤 1
    ma200_history = update_ma200_history(today_str)

    # 步骤 2
    sq_history = update_squeeze_history(today_str)

    # 步骤 3（只在有历史时计算）
    squeeze_recent, squeeze_stats = [], {"total": 0, "winners": 0, "win_rate": 0, "avg_ret": 0}
    if sq_history and len(sq_history) >= 5:
        squeeze_recent, squeeze_stats = calc_squeeze_perf(sq_history, today_str)
    else:
        print(f"  [Squeeze性能] 历史不足（{len(sq_history or [])} 条），跳过性能计算")

    # 步骤 4
    push_signal_perf(today_str, ma200_history, squeeze_recent, squeeze_stats)
    print("信号追踪完成")


if __name__ == "__main__":
    main()
