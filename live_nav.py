"""实盘段净值：回放每日发布的建议持仓（run_history_v2/*.json），与模拟盘同口径。

规则（与 ib_paper_portfolios.cmd_update 一致）：
- 同一天多份 JSON：出现过调仓信号则取第一份调仓信号，否则取最后一份。
- 仅 rebal_signal 为 monthly / regime_switch 时调仓到当日建议权重（首日建仓）；drift/watch 只估值。
- 历史缺口（无 JSON 的交易日）沿用现有持仓，不交易。
- CASH 部分不计收益、不计成本（与模拟盘一致）。
"""
import glob
import json
import os

import pandas as pd

_BASE = os.path.dirname(os.path.abspath(__file__))
LIVE_START = "2026-03-11"
INITIAL = 30000.0
REBAL_SIGNALS = ("monthly", "regime_switch")


def _load_signals(start=LIVE_START):
    by_day = {}
    for f in sorted(glob.glob(os.path.join(_BASE, "run_history_v2", "2*.json"))):
        try:
            d = json.load(open(f))
        except Exception:
            continue
        day = d.get("run_date") or os.path.basename(f)[:8]
        day = pd.Timestamp(day).strftime("%Y-%m-%d")
        if day < start or not d.get("positions"):
            continue
        cur = by_day.get(day)
        # 当日若出现过调仓信号，取其中第一份（模拟盘当时据此调仓）；否则取最后一份
        if cur is not None and cur.get("rebal_signal") in REBAL_SIGNALS:
            continue
        by_day[day] = d
    return by_day


def replay_live_nav(price_df, start=LIVE_START, initial=INITIAL):
    """返回 (nav: pd.Series, trades: list[(date, signal)], gaps: list[str])。"""
    sig = _load_signals(start)
    px = price_df.ffill()
    days = [d for d in px.index if d >= pd.Timestamp(start)]
    shares, cash = {}, initial
    nav, trades = {}, []
    for dt in days:
        key = dt.strftime("%Y-%m-%d")
        row = px.loc[dt]
        total = cash + sum(s * row[t] for t, s in shares.items() if pd.notna(row.get(t)))
        # 信号日按当日收盘价调仓；当日无 JSON 则不交易
        d = sig.get(key)
        if d and (not shares or d.get("rebal_signal") in REBAL_SIGNALS):
            new, invested = {}, 0.0
            for t, w in d["positions"].items():
                if t == "CASH" or w <= 0:
                    continue
                p = row.get(t)
                if pd.notna(p) and p > 0:
                    new[t] = total * w / p
                    invested += total * w
            shares, cash = new, total - invested
            trades.append((key, d.get("rebal_signal")))
        nav[dt] = total
    gaps = [d.strftime("%Y-%m-%d") for d in days if d.strftime("%Y-%m-%d") not in sig]
    replay_live_nav.last_holdings = (dict(shares), cash)
    return pd.Series(nav), trades, gaps


def sync_state(state, price_df, name="制度集成", usd_hkd=7.78):
    """用建议持仓回放覆盖模拟盘「制度集成」的净值序列与持仓，使首页与模拟盘页同口径。"""
    nav, trades, gaps = replay_live_nav(price_df)
    if nav.empty or name not in state["portfolios"]:
        return state
    port = state["portfolios"][name]
    old = {r["date"]: r.get("regime", "") for r in port["nav_history"]}
    last_reg = next((r.get("regime") for r in reversed(port["nav_history"]) if r.get("regime")), "")
    port["nav_history"] = [
        {"date": d.strftime("%Y-%m-%d"), "nav": round(float(v), 2),
         "regime": old.get(d.strftime("%Y-%m-%d"), last_reg)}
        for d, v in nav.items()
    ]
    shares, cash = replay_live_nav.last_holdings
    last = price_df.ffill().iloc[-1]
    pos = {}
    for t, sh in shares.items():
        hk = t.endswith(".HK")
        px_usd = float(last[t]) / (usd_hkd if hk else 1)
        pos[t] = {"shares": sh * (usd_hkd if hk else 1), "avg_cost_usd": round(px_usd, 4),
                  "current_price_usd": round(px_usd, 4)}
    port["positions"], port["cash_usd"] = pos, cash
    print(f"  [live_nav] 已用建议持仓回放覆盖 {name}：{len(port['nav_history'])} 个交易日，"
          f"调仓 {len(trades)} 次，无信号日 {len(gaps)} 天，末值 {nav.iloc[-1]:,.0f}")
    return state
