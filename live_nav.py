"""实盘段净值：回放每日发布的建议持仓（run_history_v2/*.json），与模拟盘同口径。

规则（与 ib_paper_portfolios.cmd_update 一致）：
- 同一天多份 JSON：出现过调仓信号则取第一份调仓信号，否则取最后一份。
- 仅 rebal_signal 为 monthly / regime_switch 时调仓到当日建议权重（首日建仓）；drift/watch 只估值。
- 历史缺口（无 JSON 的交易日）沿用现有持仓，不交易。
- CASH 部分不计收益、不计成本（与模拟盘一致）。
- 各策略权重：制度集成取顶层 positions，其余取 all_strategies[策略名]，SPY基准恒为 SPY 100%。
- 横截面动量：momentum_cooldown 为真时跳过调仓（与模拟盘一致）。
"""
import glob
import json
import os

import pandas as pd

_BASE = os.path.dirname(os.path.abspath(__file__))
LIVE_START = "2026-03-11"
INITIAL = 30000.0
REBAL_SIGNALS = ("monthly", "regime_switch")
# 可由建议持仓 JSON 逐日回放的组合（高股息低波动 / 聪明钱精选无逐日权重历史，保留原记录）
REPLAY_PORTFOLIOS = ["制度集成", "最大分散化", "收缩最大分散", "HRP层次RP", "风险平价",
                     "最小波动", "反转分散化", "横截面动量", "SPY基准"]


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


def _weights_for(d, name):
    if name == "SPY基准":
        return {"SPY": 1.0}
    if name == "制度集成":
        return d.get("positions", {})
    return d.get("all_strategies", {}).get(name, {})


def _replay(price_df, name, start, initial):
    sig = _load_signals(start)
    px = price_df.ffill()
    days = [d for d in px.index if d >= pd.Timestamp(start)]
    shares, cash = {}, initial
    nav, trades, regimes = {}, [], {}
    last_reg = ""
    for dt in days:
        key = dt.strftime("%Y-%m-%d")
        row = px.loc[dt]
        total = cash + sum(s * row[t] for t, s in shares.items() if pd.notna(row.get(t)))
        d = sig.get(key)
        if d:
            last_reg = d.get("regime", last_reg)
        due = d and (not shares or d.get("rebal_signal") in REBAL_SIGNALS)
        if due and name == "横截面动量" and shares and d.get("momentum_cooldown"):
            due = False
        if due:
            w_all = _weights_for(d, name)
            if w_all:
                new, invested = {}, 0.0
                for t, w in w_all.items():
                    if t == "CASH" or w <= 0:
                        continue
                    p = row.get(t)
                    if pd.notna(p) and p > 0:
                        new[t] = total * w / p
                        invested += total * w
                shares, cash = new, total - invested
                trades.append((key, d.get("rebal_signal")))
        nav[dt] = total
        regimes[key] = last_reg
    gaps = [d.strftime("%Y-%m-%d") for d in days if d.strftime("%Y-%m-%d") not in sig]
    return pd.Series(nav), trades, gaps, regimes, dict(shares), cash


def replay_live_nav(price_df, start=LIVE_START, initial=INITIAL, name="制度集成"):
    """返回 (nav: pd.Series, trades: list[(date, signal)], gaps: list[str])。"""
    nav, trades, gaps, _, _, _ = _replay(price_df, name, start, initial)
    return nav, trades, gaps


def sync_state(state, price_df, names=None, usd_hkd=7.78):
    """用建议持仓回放覆盖模拟盘各策略的净值序列与持仓，使首页与模拟盘页同口径、同起点。"""
    last = price_df.ffill().iloc[-1]
    for name in (names or REPLAY_PORTFOLIOS):
        if name not in state["portfolios"]:
            continue
        nav, trades, gaps, regimes, shares, cash = _replay(price_df, name, LIVE_START, INITIAL)
        if nav.empty or not shares:
            continue
        port = state["portfolios"][name]
        port["nav_history"] = [
            {"date": d.strftime("%Y-%m-%d"), "nav": round(float(v), 2),
             "regime": regimes.get(d.strftime("%Y-%m-%d"), "")}
            for d, v in nav.items()
        ]
        pos = {}
        for t, sh in shares.items():
            fx = usd_hkd if t.endswith(".HK") else 1
            px_usd = float(last[t]) / fx
            pos[t] = {"shares": sh * fx, "avg_cost_usd": round(px_usd, 4),
                      "current_price_usd": round(px_usd, 4)}
        port["positions"], port["cash_usd"] = pos, cash
        print(f"  [live_nav] 回放覆盖 {name}：{len(port['nav_history'])} 个交易日，"
              f"调仓 {len(trades)} 次，无信号日 {len(gaps)} 天，末值 {nav.iloc[-1]:,.0f}")
    return state
