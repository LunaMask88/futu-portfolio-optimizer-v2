#!/usr/bin/env python3
"""
weekly_summary.py — 周六运行，汇总本周5个交易日数据，推 KV，发送周报邮件

触发：run_daily_v2.sh 检测到周六 (date +%u == 6) 时调用
输出：
  - KV key: week:summary:latest
  - POST /api/admin/send-weekly-emails
"""
import os, sys, json, glob, shutil, subprocess, tempfile, urllib.request, time
from datetime import datetime
from collections import Counter

_BASE = os.path.dirname(os.path.abspath(__file__))


# ── 环境变量（兜底读 .env.local）─────────────────────────────────────
def _load_env() -> dict:
    env_file = os.path.join(_BASE, ".env.local")
    result = {}
    if os.path.exists(env_file):
        with open(env_file) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, _, v = line.partition("=")
                    result[k.strip()] = v.strip()
    return result

_ENV_LOCAL = _load_env()

def _getenv(key: str, default: str = "") -> str:
    return os.environ.get(key) or _ENV_LOCAL.get(key, default)


# ── 读取最近 N 个唯一交易日（取每天最后一次运行）────────────────────
def load_week_data(n: int = 5) -> list:
    files = sorted(glob.glob(os.path.join(_BASE, "run_history_v2", "2*.json")))
    by_date: dict = {}
    for f in files:
        try:
            d = json.load(open(f))
            date = d.get("run_date")
            if date:
                by_date[date] = d   # 同一天取最后一个（文件名时间戳递增）
        except Exception:
            pass
    sorted_dates = sorted(by_date)[-n:]
    return [by_date[d] for d in sorted_dates]


# ── 计算周报摘要 ──────────────────────────────────────────────────────
def compute_summary(days: list) -> dict:
    week_start = days[0]["run_date"]
    week_end   = days[-1]["run_date"]

    # 制度时间线
    regime_timeline = [
        {
            "date":   d["run_date"],
            "regime": d.get("regime", "?"),
            "vix":    round(float(d["vix"]), 2) if d.get("vix") is not None else None,
            "signal": d.get("rebal_signal", ""),
        }
        for d in days
    ]
    regimes          = [r["regime"] for r in regime_timeline]
    dominant_regime  = Counter(regimes).most_common(1)[0][0]
    regime_switches  = sum(1 for i in range(1, len(regimes)) if regimes[i] != regimes[i - 1])

    # VIX 区间
    vix_vals = [r["vix"] for r in regime_timeline if r["vix"] is not None]
    vix_high = round(max(vix_vals), 2) if vix_vals else None
    vix_low  = round(min(vix_vals), 2) if vix_vals else None
    vix_last = round(vix_vals[-1],  2) if vix_vals else None

    # 调仓/切换事件
    signal_events = [
        {"date": r["date"], "signal": r["signal"], "regime": r["regime"]}
        for r in regime_timeline
        if r["signal"] in ("rebalance", "regime_switch")
    ]

    # 周末最新 top5 持仓
    last_day = days[-1]
    pos  = last_day.get("positions", {})
    top5_end = [
        {"ticker": t, "weight": round(w * 100, 1)}
        for t, w in sorted(pos.items(), key=lambda x: -x[1])[:5]
        if t != "CASH"
    ]

    # 7策略周末权重 top3
    ensemble = last_day.get("ensemble_breakdown", [])
    top3_strategies = [
        {"name": s["name"], "weight": round(s["blend_weight"] * 100, 1)}
        for s in sorted(ensemble, key=lambda x: -x["blend_weight"])[:3]
    ]

    # IB Paper 周收益（按收益排序）
    ib_returns = []
    weekly_perf = []
    try:
        state = json.load(open(os.path.join(_BASE, "ib_paper_state.json")))
        week_dates = {d["run_date"] for d in days}
        for name, p in state.get("portfolios", {}).items():
            nav_h_all  = p.get("nav_history", [])
            # 累计收益（自起始）
            if len(nav_h_all) >= 2:
                w_ret = (nav_h_all[-1]["nav"] - nav_h_all[0]["nav"]) / nav_h_all[0]["nav"] * 100
                ib_returns.append({
                    "name":       name,
                    "return_pct": round(w_ret, 2),
                    "nav":        round(nav_h_all[-1]["nav"]),
                })
            # 本周收益（仅计算本周交易日内的涨跌）
            nav_h_week = sorted(
                [e for e in nav_h_all if e["date"] in week_dates],
                key=lambda e: e["date"]
            )
            if len(nav_h_week) >= 2:
                week_ret = (nav_h_week[-1]["nav"] / nav_h_week[0]["nav"] - 1) * 100
                weekly_perf.append({
                    "name":       name,
                    "return_pct": round(week_ret, 2),
                    "nav_end":    round(nav_h_week[-1]["nav"]),
                    "days":       len(nav_h_week),
                })
        ib_returns.sort(key=lambda x: -x["return_pct"])
        weekly_perf.sort(key=lambda x: -x["return_pct"])
    except Exception as e:
        print(f"  ⚠ IB Paper 读取失败: {e}")

    return {
        "week_start":      week_start,
        "week_end":        week_end,
        "trading_days":    len(days),
        "dominant_regime": dominant_regime,
        "regime_switches": regime_switches,
        "regime_timeline": regime_timeline,
        "vix_high":        vix_high,
        "vix_low":         vix_low,
        "vix_last":        vix_last,
        "signal_events":   signal_events,
        "top5_end":        top5_end,
        "top3_strategies": top3_strategies,
        "ib_returns":      ib_returns,
        "weekly_perf":     weekly_perf,
        "generated_at":    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


# ── 推送 KV ───────────────────────────────────────────────────────────
def push_kv(summary: dict, max_retries: int = 3, retry_delay: int = 10) -> bool:
    """推送到 Cloudflare KV，失败时重试。返回 True 表示成功，False 表示全部失败。"""
    _LOCAL = os.path.join(_BASE, "node_modules", ".bin", "wrangler")
    wrangler = ["wrangler"] if shutil.which("wrangler") else [_LOCAL]
    NS  = "a19249b2148042b38f7830b98b6f58aa"
    env = {
        **os.environ,
        **_ENV_LOCAL,
        "npm_config_cache": "/tmp/npm-cache",
        "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:" + os.environ.get("PATH", ""),
    }

    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", encoding="utf-8", delete=False) as tf:
        json.dump(summary, tf, ensure_ascii=False)
        tmp = tf.name

    try:
        for attempt in range(1, max_retries + 1):
            result = subprocess.run(
                [*wrangler, "kv", "key", "put", "--remote", f"--namespace-id={NS}", "--path", tmp, "week:summary:latest"],
                capture_output=True, text=True, timeout=60, cwd=_BASE, env=env,
            )
            if result.returncode == 0:
                print(f"     [KV] ✓ week:summary:latest（第 {attempt} 次）")
                return True
            else:
                err = result.stderr.strip()[:200]
                if attempt < max_retries:
                    print(f"     [KV] ⚠ 推送失败（第 {attempt}/{max_retries} 次）: {err}，{retry_delay}s 后重试...")
                    time.sleep(retry_delay)
                else:
                    print(f"     [KV] ✘ 推送失败（第 {attempt}/{max_retries} 次，已放弃）: {err}")
    finally:
        os.unlink(tmp)

    return False


# ── 调用邮件 API ──────────────────────────────────────────────────────
def call_send_weekly_emails() -> None:
    secret = _getenv("ADMIN_SECRET")
    if not secret:
        print("     [周报] ADMIN_SECRET 未设置，跳过邮件")
        return

    req = urllib.request.Request(
        "https://www.quantedgefund.com/api/admin/send-weekly-emails",
        data=b"{}",
        headers={
            "Authorization":  f"Bearer {secret}",
            "Content-Type":   "application/json",
            "User-Agent":     "curl/7.88.1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            result = json.loads(resp.read())
            print(f"  [周报邮件] 结果: {json.dumps(result, ensure_ascii=False)}")
    except Exception as e:
        print(f"  [周报邮件] 发送失败: {e}")


# ── 主入口 ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("📊  周度复盘 — 汇总本周数据...")

    days = load_week_data(5)
    if not days:
        print("  ⚠ 没有找到本周交易数据，跳过")
        sys.exit(0)

    summary = compute_summary(days)
    print(f"  本周: {summary['week_start']} ~ {summary['week_end']}  ({summary['trading_days']} 个交易日)")
    print(f"  主要制度: {summary['dominant_regime']}  |  VIX 区间: {summary['vix_low']} ~ {summary['vix_high']}")
    print(f"  制度切换: {summary['regime_switches']} 次  |  调仓事件: {len(summary['signal_events'])} 次")

    # 打印本周收益摘要
    wp = summary.get("weekly_perf", [])
    if wp:
        main_p = next((p for p in wp if p["name"] == "制度集成"), None)
        spy_p  = next((p for p in wp if p["name"] == "SPY基准"), None)
        if main_p and spy_p:
            alpha = main_p["return_pct"] - spy_p["return_pct"]
            print(f"  本周收益  制度集成 {main_p['return_pct']:+.2f}%  |  SPY {spy_p['return_pct']:+.2f}%  |  超额 {alpha:+.2f}%  ({main_p['days']} 交易日)")

    kv_ok = push_kv(summary)
    if kv_ok:
        call_send_weekly_emails()
        print("  周度复盘推送完成")
    else:
        print("  ✘ KV 推送失败，跳过邮件发送（避免发出过期数据）")
        sys.exit(1)
