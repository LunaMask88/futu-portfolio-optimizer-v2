"""
宏观事件日历 → 推送 Cloudflare KV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KV key : signal:macro:latest
内容   : {date, upcoming:[{name,type,date,days_until,impact}],
          in_window:bool, next_event:{...}, window_days:5}
运行   : python3 macro_calendar.py
"""

import json, os, shutil, subprocess, sys, tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

_BASE = Path(__file__).parent
_LOCAL_WRANGLER = _BASE / "node_modules" / ".bin" / "wrangler"
_WRANGLER: list = (
    ["wrangler"] if shutil.which("wrangler")
    else [str(_LOCAL_WRANGLER)] if _LOCAL_WRANGLER.is_file()
    else ["/usr/local/bin/npx", "--yes", "wrangler@4"]
)
_KV_NS_ID  = "a19249b2148042b38f7830b98b6f58aa"
_WRANGLER_ENV = {**os.environ,
                 "CLOUDFLARE_API_TOKEN": os.environ.get("CLOUDFLARE_API_TOKEN", "")}

WINDOW_DAYS = 5   # 预警窗口（未来 N 天内）

# ── 宏观事件日历（2026-2027）────────────────────────────────────────────────
# impact: high (FOMC/CPI/NFP) | medium (财报季开始)
MACRO_EVENTS = [
    # ════════ 2026 ════════════════════════════════════════════════
    # ── FOMC 利率决议（8次）────────────────────────────────
    {"date": "2026-01-29", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2026-03-19", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2026-05-07", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2026-06-18", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2026-07-30", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2026-09-17", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2026-10-29", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2026-12-10", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},

    # ── CPI 通胀数据（12次）────────────────────────────────
    {"date": "2026-01-14", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-02-11", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-03-11", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-04-11", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-05-13", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-06-11", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-07-15", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-08-12", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-09-10", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-10-14", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-11-12", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2026-12-10", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},

    # ── NFP 非农就业（12次）────────────────────────────────
    {"date": "2026-01-09", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-02-06", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-03-06", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-04-03", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-05-01", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-06-05", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-07-02", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-08-07", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-09-04", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-10-02", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-11-06", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2026-12-04", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},

    # ── 财报季（4次，以大行开始为标志）─────────────────────
    {"date": "2026-01-13", "type": "EARNINGS", "name": "Q4财报季开始（大行打头）", "impact": "medium"},
    {"date": "2026-04-13", "type": "EARNINGS", "name": "Q1财报季开始（大行打头）", "impact": "medium"},
    {"date": "2026-07-13", "type": "EARNINGS", "name": "Q2财报季开始（大行打头）", "impact": "medium"},
    {"date": "2026-10-13", "type": "EARNINGS", "name": "Q3财报季开始（大行打头）", "impact": "medium"},

    # ════════ 2027 ════════════════════════════════════════════════
    # ── FOMC 利率决议（8次）────────────────────────────────
    {"date": "2027-01-27", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2027-03-17", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2027-05-05", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2027-06-16", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2027-07-28", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2027-09-15", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2027-10-27", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},
    {"date": "2027-12-08", "type": "FOMC", "name": "FOMC利率决议",  "impact": "high"},

    # ── CPI 通胀数据（12次）────────────────────────────────
    {"date": "2027-01-13", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-02-10", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-03-10", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-04-14", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-05-12", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-06-09", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-07-14", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-08-11", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-09-08", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-10-13", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-11-10", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},
    {"date": "2027-12-08", "type": "CPI",  "name": "CPI通胀数据",   "impact": "high"},

    # ── NFP 非农就业（12次）────────────────────────────────
    {"date": "2027-01-08", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-02-05", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-03-05", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-04-02", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-05-07", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-06-04", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-07-02", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-08-06", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-09-03", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-10-01", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-11-05", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},
    {"date": "2027-12-03", "type": "NFP",  "name": "非农就业数据",  "impact": "high"},

    # ── 财报季（4次）───────────────────────────────────────
    {"date": "2027-01-12", "type": "EARNINGS", "name": "Q4财报季开始（大行打头）", "impact": "medium"},
    {"date": "2027-04-12", "type": "EARNINGS", "name": "Q1财报季开始（大行打头）", "impact": "medium"},
    {"date": "2027-07-12", "type": "EARNINGS", "name": "Q2财报季开始（大行打头）", "impact": "medium"},
    {"date": "2027-10-11", "type": "EARNINGS", "name": "Q3财报季开始（大行打头）", "impact": "medium"},
]


def get_upcoming(window: int = WINDOW_DAYS):
    """返回未来 window 天内的宏观事件（含今日）"""
    today = date.today()
    cutoff = today + timedelta(days=window)
    upcoming = []
    for ev in MACRO_EVENTS:
        ev_date = date.fromisoformat(ev["date"])
        if today <= ev_date <= cutoff:
            days_until = (ev_date - today).days
            upcoming.append({
                "name":       ev["name"],
                "type":       ev["type"],
                "date":       ev["date"],
                "days_until": days_until,
                "impact":     ev["impact"],
            })
    upcoming.sort(key=lambda x: x["days_until"])
    return upcoming


def get_next_event():
    """返回距今最近的下一个事件（即使超出窗口期）"""
    today = date.today()
    future = [ev for ev in MACRO_EVENTS if date.fromisoformat(ev["date"]) >= today]
    if not future:
        return None
    ev = min(future, key=lambda x: date.fromisoformat(x["date"]))
    ev_date = date.fromisoformat(ev["date"])
    return {
        "name":       ev["name"],
        "type":       ev["type"],
        "date":       ev["date"],
        "days_until": (ev_date - today).days,
        "impact":     ev["impact"],
    }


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
        try: os.unlink(tmp)
        except: pass
        print(f"  [KV] ⚠ 异常: {e}")


def main():
    today     = date.today()
    upcoming  = get_upcoming(WINDOW_DAYS)
    next_ev   = get_next_event()
    in_window = len(upcoming) > 0

    payload = {
        "date":        today.isoformat(),
        "window_days": WINDOW_DAYS,
        "in_window":   in_window,
        "upcoming":    upcoming,
        "next_event":  next_ev,
    }

    print(f"宏观日历推送 {today}")
    if upcoming:
        for ev in upcoming:
            flag = "🔔 今日" if ev["days_until"] == 0 else f"📅 {ev['days_until']}天后"
            print(f"  {flag}: {ev['name']} ({ev['type']})")
    else:
        nxt = next_ev
        if nxt:
            print(f"  无窗口内事件 | 下一个: {nxt['name']} ({nxt['days_until']}天后)")

    push_kv("signal:macro:latest", payload)


if __name__ == "__main__":
    main()
