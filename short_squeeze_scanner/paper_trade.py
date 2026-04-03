#!/usr/bin/env python3
"""
模拟交易系统
────────────
基于 scanner.py 的每日信号，模拟入场/出场，跟踪净值表现。

初始资金 : $30,000
风险/笔  : 2% of 当前净值
最大持仓 : 6 只
持有上限 : 10 天

用法：
    python paper_trade.py          # 日常运行（填单→更新持仓→获取新信号→刷新净值）
    python paper_trade.py --init   # 初始化状态文件（首次运行）
    python paper_trade.py --show   # 只显示当前状态，不更新
"""

import argparse
import contextlib
import io
import json
import os
import sys
import warnings
from datetime import date, datetime
from typing import Optional

import numpy as np
import pandas as pd
import yfinance as yf
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

sys.path.insert(0, os.path.dirname(__file__))
import config as cfg
from scanner import (
    fetch_finviz_watchlist,
    fetch_stock_data,
    analyze,
    score_label,
)

warnings.filterwarnings("ignore")
console = Console()

# ── 模拟交易参数 ─────────────────────────────────────────────
INITIAL_CAPITAL = 30_000
RISK_PER_TRADE  = 0.02       # 每笔风险 2%
MAX_POSITIONS   = 6          # 最多同时持仓
MAX_HOLD_DAYS   = 10         # 最大持仓天数
ATR_MULT        = cfg.ATR_STOP_MULT
RR1             = 2.0        # 目标① 风险回报比
RR2             = 3.0        # 目标② 风险回报比

DIR         = os.path.dirname(os.path.abspath(__file__))
STATE_FILE  = os.path.join(DIR, "output", "paper_trade_state.json")
EXCEL_FILE  = os.path.join(DIR, "output", "paper_trade.xlsx")


# ============================================================
# 状态管理
# ============================================================

def init_state() -> dict:
    return {
        "initial_capital": INITIAL_CAPITAL,
        "cash":            float(INITIAL_CAPITAL),
        "positions":       [],   # 当前持仓
        "pending_signals": [],   # 等待次日入场
        "closed_trades":   [],   # 已平仓记录
        "nav_history":     [],   # 每日净值
    }


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return init_state()


def save_state(state: dict):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, default=str)


# ============================================================
# 价格数据（带缓存）
# ============================================================

_ohlc_cache: dict = {}


def get_ohlc(ticker: str) -> Optional[dict]:
    """获取最新一日 OHLC，缓存避免重复请求"""
    if ticker in _ohlc_cache:
        return _ohlc_cache[ticker]
    try:
        stock = yf.Ticker(ticker)
        with contextlib.redirect_stderr(io.StringIO()):
            hist = stock.history(period="5d", auto_adjust=True)
        if hist.empty:
            _ohlc_cache[ticker] = None
            return None
        row = hist.iloc[-1]
        result = {
            "date":  hist.index[-1].date().isoformat(),
            "open":  float(row["Open"]),
            "high":  float(row["High"]),
            "low":   float(row["Low"]),
            "close": float(row["Close"]),
        }
        _ohlc_cache[ticker] = result
        return result
    except Exception:
        _ohlc_cache[ticker] = None
        return None


def current_price(ticker: str, pos_entry: float) -> float:
    """返回当前收盘价，失败时返回入场价（保守）"""
    ohlc = get_ohlc(ticker)
    return ohlc["close"] if ohlc else pos_entry


# ============================================================
# 净值计算
# ============================================================

def calc_nav(state: dict) -> dict:
    open_value = sum(
        current_price(p["ticker"], p["entry_price"]) * p["shares"]
        for p in state["positions"]
    )
    nav          = state["cash"] + open_value
    realized     = sum(t["pnl"] for t in state["closed_trades"])
    unrealized   = sum(
        (current_price(p["ticker"], p["entry_price"]) - p["entry_price"]) * p["shares"]
        for p in state["positions"]
    )
    total_return = (nav - INITIAL_CAPITAL) / INITIAL_CAPITAL * 100
    return {
        "nav":            round(nav, 2),
        "cash":           round(state["cash"], 2),
        "open_value":     round(open_value, 2),
        "unrealized_pnl": round(unrealized, 2),
        "realized_pnl":   round(realized, 2),
        "total_return":   round(total_return, 2),
        "n_positions":    len(state["positions"]),
    }


# ============================================================
# 持仓更新：检查止损 / 目标 / 到期
# ============================================================

def update_positions(state: dict, today_str: str) -> list[dict]:
    """遍历持仓，检查今日 OHLC 是否触发出场。返回今日平仓列表。"""
    closed_today = []
    still_open   = []

    for pos in state["positions"]:
        ohlc = get_ohlc(pos["ticker"])

        # 无法获取价格 → 继续持有
        if ohlc is None:
            pos["days_held"] = pos.get("days_held", 0) + 1
            still_open.append(pos)
            continue

        # 同一天不重复更新（防止重复调用）
        if ohlc["date"] == pos.get("last_checked_date"):
            still_open.append(pos)
            continue

        hi        = ohlc["high"]
        lo        = ohlc["low"]
        cls       = ohlc["close"]
        entry_px  = pos["entry_price"]
        stop_px   = pos["stop_price"]
        target1   = pos["target1"]
        target2   = pos["target2"]
        shares    = pos["shares"]

        pos["days_held"]          = pos.get("days_held", 0) + 1
        pos["last_checked_date"]  = ohlc["date"]

        exit_px     = None
        exit_reason = None

        # 优先判止损
        if lo <= stop_px:
            exit_px     = stop_px
            exit_reason = "止损"
        elif hi >= target2:
            exit_px     = target2
            exit_reason = "目标②(1:3)"
        elif pos["days_held"] >= MAX_HOLD_DAYS:
            exit_px     = cls
            exit_reason = f"到期平仓({MAX_HOLD_DAYS}天)"
        elif hi >= target1 and not pos.get("breakeven_set"):
            # 目标①达到 → 止损移到保本，继续持有
            pos["stop_price"]    = entry_px
            pos["breakeven_set"] = True
            still_open.append(pos)
            continue

        if exit_px is not None:
            pnl = (exit_px - entry_px) * shares
            state["cash"] += exit_px * shares
            trade = {
                **pos,
                "exit_date":   today_str,
                "exit_price":  round(exit_px, 4),
                "exit_reason": exit_reason,
                "pnl":         round(pnl, 2),
                "pnl_pct":     round((exit_px - entry_px) / entry_px * 100, 2),
            }
            state["closed_trades"].append(trade)
            closed_today.append(trade)
        else:
            still_open.append(pos)

    state["positions"] = still_open
    return closed_today


# ============================================================
# 填入待入场信号
# ============================================================

def fill_pending(state: dict, today_str: str) -> list[dict]:
    """
    用今日 OHLC 尝试填入 pending_signals。
    MARKET  → 以今日开盘价入场
    LIMIT   → Low <= buy_price 才成交，fill = buy_price
    STOP_BUY→ High >= buy_price 才成交，fill = buy_price
    """
    filled    = []
    remaining = []

    held_tickers = {p["ticker"] for p in state["positions"]}

    for sig in state["pending_signals"]:
        # 已有持仓
        if sig["ticker"] in held_tickers:
            continue
        # 超出上限
        if len(state["positions"]) + len(filled) >= MAX_POSITIONS:
            remaining.append(sig)
            continue

        ohlc = get_ohlc(sig["ticker"])
        if ohlc is None:
            continue

        label     = sig.get("entry_label", "MARKET")
        buy_px    = sig["buy_price"]
        op, hi, lo = ohlc["open"], ohlc["high"], ohlc["low"]

        fill_px = None
        if label == "MARKET":
            fill_px = op
        elif label == "LIMIT" and lo <= buy_px:
            fill_px = buy_px
        elif label == "STOP_BUY" and hi >= buy_px:
            fill_px = buy_px

        if fill_px is None:
            continue  # 未成交，直接丢弃

        # 用当前净值动态计算仓位
        nav_now   = state["cash"] + sum(
            current_price(p["ticker"], p["entry_price"]) * p["shares"]
            for p in state["positions"]
        )
        risk_amt  = nav_now * RISK_PER_TRADE
        stop_dist = sig["atr"] * ATR_MULT
        if stop_dist <= 0:
            continue

        shares = max(1, int(risk_amt / stop_dist))
        cost   = fill_px * shares

        # 资金不足
        if cost > state["cash"]:
            shares = max(1, int(state["cash"] * 0.95 / fill_px))
            cost   = fill_px * shares
            if cost > state["cash"]:
                continue

        state["cash"] -= cost
        position = {
            "ticker":           sig["ticker"],
            "signal_date":      sig["signal_date"],
            "entry_date":       today_str,
            "entry_price":      round(fill_px, 4),
            "shares":           shares,
            "stop_price":       round(fill_px - stop_dist, 4),
            "target1":          round(fill_px + stop_dist * RR1, 4),
            "target2":          round(fill_px + stop_dist * RR2, 4),
            "atr":              sig["atr"],
            "score":            sig["score"],
            "entry_label":      label,
            "days_held":        0,
            "breakeven_set":    False,
            "last_checked_date": None,
        }
        state["positions"].append(position)
        held_tickers.add(sig["ticker"])
        filled.append(position)

    state["pending_signals"] = remaining
    return filled


# ============================================================
# 获取今日信号并排队
# ============================================================

def get_and_queue_signals(state: dict, today_str: str) -> list[dict]:
    """运行扫描器，将通过评分的信号加入 pending_signals"""
    held_tickers    = {p["ticker"] for p in state["positions"]}
    pending_tickers = {s["ticker"] for s in state["pending_signals"]}

    # 获取 watchlist
    if getattr(cfg, "USE_FINVIZ_SCREENER", False):
        watchlist = fetch_finviz_watchlist()
        if not watchlist:
            watchlist = cfg.WATCHLIST
    else:
        watchlist = cfg.WATCHLIST

    queued = []
    for ticker in watchlist:
        data = fetch_stock_data(ticker)
        if not data:
            continue
        res = analyze(data)
        if not res["passed"] or res["trade"] is None:
            continue
        if ticker in held_tickers or ticker in pending_tickers:
            continue

        t = res["trade"]
        sig = {
            "ticker":       ticker,
            "signal_date":  today_str,
            "score":        res["score"],
            "buy_price":    t["buy_price"],
            "entry_label":  t["entry_label"],
            "atr":          res["metrics"]["atr"],
            "stop_dist":    t["stop_dist"],
            "win_rate_est": t.get("win_rate_est", 0.35),
            "confidence":   t.get("confidence", 50),
        }
        state["pending_signals"].append(sig)
        pending_tickers.add(ticker)
        queued.append(sig)

    return queued


# ============================================================
# 终端显示
# ============================================================

def render_dashboard(state: dict, filled: list, closed_today: list,
                     queued: list, nav: dict, today_str: str):
    # 头部
    initial = state["initial_capital"]
    pnl_color = "green" if nav["total_return"] >= 0 else "red"
    sign      = "+" if nav["total_return"] >= 0 else ""
    console.print()
    console.print(Panel(
        f"[bold cyan]模拟交易  —  净值追踪[/bold cyan]\n"
        f"[dim]{today_str}   |   "
        f"初始资金: [white]${initial:,.0f}[/white]   |   "
        f"当前净值: [white bold]${nav['nav']:,.2f}[/white bold]   |   "
        f"YTD 收益: [{pnl_color} bold]{sign}{nav['total_return']:.2f}%[/{pnl_color} bold][/dim]",
        box=box.DOUBLE_EDGE,
        expand=False,
    ))
    console.print()

    # 净值摘要
    summary_tbl = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    summary_tbl.add_column("key",  style="dim", width=14)
    summary_tbl.add_column("val",  justify="right", width=14)
    summary_tbl.add_column("key2", style="dim", width=14)
    summary_tbl.add_column("val2", justify="right", width=14)

    rp_c = "green" if nav["realized_pnl"] >= 0 else "red"
    up_c = "green" if nav["unrealized_pnl"] >= 0 else "red"
    summary_tbl.add_row(
        "可用现金",   f"${nav['cash']:,.2f}",
        "持仓市值",   f"${nav['open_value']:,.2f}",
    )
    summary_tbl.add_row(
        "已实现盈亏", f"[{rp_c}]{'+' if nav['realized_pnl']>=0 else ''}${nav['realized_pnl']:,.2f}[/]",
        "浮动盈亏",   f"[{up_c}]{'+' if nav['unrealized_pnl']>=0 else ''}${nav['unrealized_pnl']:,.2f}[/]",
    )
    summary_tbl.add_row(
        "当前持仓数", f"{nav['n_positions']}/{MAX_POSITIONS}",
        "总交易次数", f"{len(state['closed_trades'])}",
    )
    console.print(summary_tbl)
    console.print()

    # 今日入场
    if filled:
        console.print(Rule("[bold green]今日入场[/bold green]"))
        tbl = Table(box=box.SIMPLE_HEAD, header_style="bold green")
        tbl.add_column("代码",    width=7)
        tbl.add_column("评分",    justify="center", width=6)
        tbl.add_column("入场类型", justify="center", width=10)
        tbl.add_column("成交价",  justify="right",  width=10)
        tbl.add_column("止损",   justify="right",  width=10)
        tbl.add_column("目标①",  justify="right",  width=10)
        tbl.add_column("目标②",  justify="right",  width=10)
        tbl.add_column("股数",    justify="right",  width=8)
        tbl.add_column("仓位($)", justify="right",  width=10)
        for p in filled:
            tbl.add_row(
                f"[bold]{p['ticker']}[/bold]",
                str(p["score"]),
                p["entry_label"],
                f"${p['entry_price']:.2f}",
                f"[red]${p['stop_price']:.2f}[/red]",
                f"[green]${p['target1']:.2f}[/green]",
                f"[green]${p['target2']:.2f}[/green]",
                str(p["shares"]),
                f"${p['entry_price']*p['shares']:,.0f}",
            )
        console.print(tbl)
        console.print()

    # 今日出场
    if closed_today:
        console.print(Rule("[bold yellow]今日出场[/bold yellow]"))
        tbl = Table(box=box.SIMPLE_HEAD, header_style="bold yellow")
        tbl.add_column("代码",     width=7)
        tbl.add_column("入场价",   justify="right", width=10)
        tbl.add_column("出场价",   justify="right", width=10)
        tbl.add_column("盈亏($)",  justify="right", width=12)
        tbl.add_column("盈亏%",    justify="right", width=8)
        tbl.add_column("出场原因", width=16)
        tbl.add_column("持有天数", justify="center", width=8)
        for t in closed_today:
            pnl_c = "green" if t["pnl"] >= 0 else "red"
            sign  = "+" if t["pnl"] >= 0 else ""
            tbl.add_row(
                f"[bold]{t['ticker']}[/bold]",
                f"${t['entry_price']:.2f}",
                f"${t['exit_price']:.2f}",
                f"[{pnl_c}]{sign}${t['pnl']:,.2f}[/]",
                f"[{pnl_c}]{sign}{t['pnl_pct']:.1f}%[/]",
                t["exit_reason"],
                str(t.get("days_held", "—")),
            )
        console.print(tbl)
        console.print()

    # 当前持仓
    if state["positions"]:
        console.print(Rule("[bold cyan]当前持仓[/bold cyan]"))
        tbl = Table(box=box.SIMPLE_HEAD, header_style="bold cyan")
        tbl.add_column("代码",    width=7)
        tbl.add_column("入场价",  justify="right", width=10)
        tbl.add_column("现价",    justify="right", width=10)
        tbl.add_column("浮动盈亏", justify="right", width=12)
        tbl.add_column("止损",    justify="right", width=10)
        tbl.add_column("目标②",   justify="right", width=10)
        tbl.add_column("持有天",  justify="center", width=7)
        tbl.add_column("评分",    justify="center", width=6)
        for p in state["positions"]:
            cp    = current_price(p["ticker"], p["entry_price"])
            upnl  = (cp - p["entry_price"]) * p["shares"]
            upnl_c = "green" if upnl >= 0 else "red"
            sign   = "+" if upnl >= 0 else ""
            be_tag = "[dim](保本)[/dim]" if p.get("breakeven_set") else ""
            tbl.add_row(
                f"[bold]{p['ticker']}[/bold]",
                f"${p['entry_price']:.2f}",
                f"${cp:.2f}",
                f"[{upnl_c}]{sign}${upnl:,.2f}[/]",
                f"[red]${p['stop_price']:.2f}[/red]{be_tag}",
                f"[green]${p['target2']:.2f}[/green]",
                str(p.get("days_held", 0)),
                str(p["score"]),
            )
        console.print(tbl)
        console.print()

    # 待入场信号
    if state["pending_signals"]:
        console.print(Rule("[bold dim]明日待入场信号[/bold dim]"))
        tbl = Table(box=box.SIMPLE_HEAD, header_style="bold dim")
        tbl.add_column("代码",    width=7)
        tbl.add_column("评分",    justify="center", width=6)
        tbl.add_column("信号日",  width=12)
        tbl.add_column("挂单类型", justify="center", width=10)
        tbl.add_column("计划入场价", justify="right", width=12)
        tbl.add_column("胜率估计", justify="right", width=9)
        tbl.add_column("置信度",  justify="right", width=7)
        for s in state["pending_signals"]:
            tbl.add_row(
                s["ticker"],
                str(s["score"]),
                s["signal_date"],
                s["entry_label"],
                f"${s['buy_price']:.2f}",
                f"{s.get('win_rate_est', 0)*100:.1f}%",
                str(s.get("confidence", "—")),
            )
        console.print(tbl)
        console.print()

    # 今日新增信号（刚入队）
    if queued:
        console.print(f"[dim]今日新扫描到 {len(queued)} 个信号已加入明日队列[/dim]")
        console.print()

    # 净值历史（最近 10 天）
    hist = state["nav_history"]
    if len(hist) >= 2:
        console.print(Rule("[bold]净值历史（最近10天）[/bold]"))
        tbl = Table(box=box.SIMPLE_HEAD, header_style="bold")
        tbl.add_column("日期",        width=12)
        tbl.add_column("净值($)",     justify="right", width=12)
        tbl.add_column("日涨跌($)",   justify="right", width=12)
        tbl.add_column("YTD%",        justify="right", width=9)
        tbl.add_column("已实现盈亏",  justify="right", width=14)
        tbl.add_column("浮动盈亏",    justify="right", width=12)
        for h in hist[-10:]:
            ytd_c = "green" if h["total_return"] >= 0 else "red"
            sign  = "+" if h["total_return"] >= 0 else ""
            # 日涨跌
            idx = hist.index(h)
            if idx > 0:
                daily_pnl  = h["nav"] - hist[idx-1]["nav"]
                daily_c    = "green" if daily_pnl >= 0 else "red"
                daily_sign = "+" if daily_pnl >= 0 else ""
                daily_str  = f"[{daily_c}]{daily_sign}${daily_pnl:,.2f}[/]"
            else:
                daily_str = "—"
            rp_c = "green" if h["realized_pnl"] >= 0 else "red"
            up_c = "green" if h["unrealized_pnl"] >= 0 else "red"
            tbl.add_row(
                h["date"],
                f"${h['nav']:,.2f}",
                daily_str,
                f"[{ytd_c}]{sign}{h['total_return']:.2f}%[/]",
                f"[{rp_c}]{'+' if h['realized_pnl']>=0 else ''}${h['realized_pnl']:,.2f}[/]",
                f"[{up_c}]{'+' if h['unrealized_pnl']>=0 else ''}${h['unrealized_pnl']:,.2f}[/]",
            )
        console.print(tbl)
        console.print()


# ============================================================
# Excel 导出
# ============================================================

def export_excel(state: dict, today_str: str):
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    def fill(c): return PatternFill("solid", fgColor=c)
    def font(bold=False, color="000000", size=10):
        return Font(bold=bold, color=color, size=size, name="Arial")
    def ctr(): return Alignment(horizontal="center", vertical="center")
    def lft(): return Alignment(horizontal="left",   vertical="center", wrap_text=True)
    def bdr():
        s = Side(style="thin", color="BFBFBF")
        return Border(left=s, right=s, top=s, bottom=s)

    HDR_BG, HDR_FG = "1F3864", "FFFFFF"
    WIN_BG, WIN_FG = "E2EFDA", "375623"
    LOS_BG, LOS_FG = "FCE4D6", "833C00"
    NEU_BG, NEU_FG = "D9E1F2", "1F3864"
    ALT_BG          = "F5F5F5"

    wb = Workbook()

    # ── Sheet 1: 净值历史 ─────────────────────────────────────
    ws1 = wb.active
    ws1.title = "净值历史"

    title_cols = 8
    ws1.merge_cells(f"A1:{get_column_letter(title_cols)}1")
    ws1["A1"] = f"模拟交易净值追踪  —  初始资金 ${state['initial_capital']:,.0f}  |  更新: {today_str}"
    ws1["A1"].font      = font(bold=True, color=HDR_FG, size=13)
    ws1["A1"].fill      = fill(HDR_BG)
    ws1["A1"].alignment = ctr()
    ws1.row_dimensions[1].height = 26

    nav_headers = ["日期", "净值($)", "日涨跌($)", "YTD%", "已实现盈亏($)", "浮动盈亏($)", "持仓数", "可用现金($)"]
    nav_widths  = [13, 14, 13, 9, 16, 14, 9, 14]
    for c, (h, w) in enumerate(zip(nav_headers, nav_widths), 1):
        cell = ws1.cell(row=2, column=c, value=h)
        cell.font = font(bold=True, color=HDR_FG); cell.fill = fill(HDR_BG)
        cell.alignment = ctr(); cell.border = bdr()
        ws1.column_dimensions[get_column_letter(c)].width = w
    ws1.row_dimensions[2].height = 18
    ws1.freeze_panes = "A3"

    hist = state["nav_history"]
    for i, h in enumerate(hist):
        row_i = i + 3
        daily_pnl = (h["nav"] - hist[i-1]["nav"]) if i > 0 else 0
        ytd_c  = WIN_BG if h["total_return"] >= 0 else LOS_BG
        bg     = ytd_c if (i % 2 == 0) else ALT_BG

        vals = [
            h["date"],
            h["nav"],
            daily_pnl,
            h["total_return"] / 100,
            h["realized_pnl"],
            h["unrealized_pnl"],
            h["n_positions"],
            h["cash"],
        ]
        fmts = [None, '#,##0.00', '#,##0.00;[Red]-#,##0.00',
                '0.00%', '#,##0.00;[Red]-#,##0.00',
                '#,##0.00;[Red]-#,##0.00', '#,##0', '#,##0.00']
        for c, (v, f) in enumerate(zip(vals, fmts), 1):
            cell = ws1.cell(row=row_i, column=c, value=v)
            cell.fill = fill(bg); cell.border = bdr(); cell.alignment = ctr()
            if f: cell.number_format = f
            if c == 4:
                color = WIN_FG if (h["total_return"] >= 0) else LOS_FG
                cell.font = font(bold=True, color=color)
            else:
                cell.font = font()
        ws1.row_dimensions[row_i].height = 16

    # ── Sheet 2: 当前持仓 ─────────────────────────────────────
    ws2 = wb.create_sheet("当前持仓")
    ws2.merge_cells("A1:J1")
    ws2["A1"] = f"当前持仓  ({len(state['positions'])} 只)  |  {today_str}"
    ws2["A1"].font = font(bold=True, color=HDR_FG, size=12)
    ws2["A1"].fill = fill(HDR_BG); ws2["A1"].alignment = ctr()

    pos_headers = ["代码", "评分", "信号日", "入场日", "入场价($)", "现价($)", "浮动盈亏($)",
                   "止损($)", "目标②($)", "持有天数"]
    pos_widths  = [8, 7, 12, 12, 11, 11, 13, 11, 11, 10]
    for c, (h, w) in enumerate(zip(pos_headers, pos_widths), 1):
        cell = ws2.cell(row=2, column=c, value=h)
        cell.font = font(bold=True, color=HDR_FG); cell.fill = fill(HDR_BG)
        cell.alignment = ctr(); cell.border = bdr()
        ws2.column_dimensions[get_column_letter(c)].width = w
    ws2.row_dimensions[2].height = 18

    for i, p in enumerate(state["positions"]):
        row_i = i + 3
        cp    = current_price(p["ticker"], p["entry_price"])
        upnl  = (cp - p["entry_price"]) * p["shares"]
        bg    = WIN_BG if upnl >= 0 else LOS_BG
        vals  = [
            p["ticker"], p["score"], p.get("signal_date",""),
            p["entry_date"], p["entry_price"], cp, upnl,
            p["stop_price"], p["target2"], p.get("days_held", 0),
        ]
        fmts  = [None, None, None, None, '#,##0.00', '#,##0.00',
                 '#,##0.00;[Red]-#,##0.00', '#,##0.00', '#,##0.00', None]
        for c, (v, f) in enumerate(zip(vals, fmts), 1):
            cell = ws2.cell(row=row_i, column=c, value=v)
            cell.fill = fill(bg); cell.border = bdr(); cell.alignment = ctr()
            if f: cell.number_format = f
            cell.font = font(bold=(c == 1))
        ws2.row_dimensions[row_i].height = 16

    # ── Sheet 3: 交易记录 ─────────────────────────────────────
    ws3 = wb.create_sheet("交易记录")
    ws3.merge_cells("A1:L1")
    ws3["A1"] = f"交易记录  ({len(state['closed_trades'])} 笔)"
    ws3["A1"].font = font(bold=True, color=HDR_FG, size=12)
    ws3["A1"].fill = fill(HDR_BG); ws3["A1"].alignment = ctr()

    tr_headers = ["代码", "评分", "入场日", "出场日", "入场价($)", "出场价($)",
                  "盈亏($)", "盈亏%", "出场原因", "持有天数", "股数", "入场类型"]
    tr_widths  = [8, 7, 12, 12, 11, 11, 12, 9, 16, 10, 8, 11]
    for c, (h, w) in enumerate(zip(tr_headers, tr_widths), 1):
        cell = ws3.cell(row=2, column=c, value=h)
        cell.font = font(bold=True, color=HDR_FG); cell.fill = fill(HDR_BG)
        cell.alignment = ctr(); cell.border = bdr()
        ws3.column_dimensions[get_column_letter(c)].width = w
    ws3.row_dimensions[2].height = 18
    ws3.freeze_panes = "A3"

    wins   = sum(1 for t in state["closed_trades"] if t["pnl"] > 0)
    losses = len(state["closed_trades"]) - wins

    for i, t in enumerate(reversed(state["closed_trades"])):
        row_i = i + 3
        bg    = WIN_BG if t["pnl"] > 0 else LOS_BG
        vals  = [
            t["ticker"], t["score"], t.get("entry_date",""), t["exit_date"],
            t["entry_price"], t["exit_price"], t["pnl"], t["pnl_pct"] / 100,
            t["exit_reason"], t.get("days_held", "—"), t["shares"],
            t.get("entry_label", "MARKET"),
        ]
        fmts  = [None, None, None, None, '#,##0.00', '#,##0.00',
                 '#,##0.00;[Red]-#,##0.00', '0.00%;[Red]-0.00%',
                 None, None, None, None]
        for c, (v, f) in enumerate(zip(vals, fmts), 1):
            cell = ws3.cell(row=row_i, column=c, value=v)
            cell.fill = fill(bg); cell.border = bdr(); cell.alignment = ctr()
            if f: cell.number_format = f
            if c == 1: cell.font = font(bold=True)
            elif c == 7:
                color = WIN_FG if t["pnl"] > 0 else LOS_FG
                cell.font = font(bold=True, color=color)
            else:
                cell.font = font()
        ws3.row_dimensions[row_i].height = 16

    # 胜率统计行
    if state["closed_trades"]:
        stat_row = len(state["closed_trades"]) + 3
        ws3.merge_cells(f"A{stat_row}:F{stat_row}")
        total_pnl  = sum(t["pnl"] for t in state["closed_trades"])
        win_rate   = wins / len(state["closed_trades"]) * 100
        ws3[f"A{stat_row}"] = (
            f"共 {len(state['closed_trades'])} 笔  |  "
            f"胜 {wins} / 负 {losses}  |  "
            f"胜率 {win_rate:.1f}%  |  "
            f"总盈亏 ${total_pnl:+,.2f}"
        )
        ws3[f"A{stat_row}"].font = font(bold=True, color=HDR_FG)
        ws3[f"A{stat_row}"].fill = fill(HDR_BG)
        ws3[f"A{stat_row}"].alignment = lft()

    os.makedirs(os.path.dirname(EXCEL_FILE), exist_ok=True)
    wb.save(EXCEL_FILE)
    return EXCEL_FILE


# ============================================================
# 主流程
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="模拟交易系统")
    parser.add_argument("--init", action="store_true", help="初始化状态（首次运行）")
    parser.add_argument("--show", action="store_true", help="只显示当前状态")
    args = parser.parse_args()

    today_str = date.today().isoformat()

    if args.init:
        state = init_state()
        save_state(state)
        console.print(f"[green]✓ 状态已初始化：初始资金 ${INITIAL_CAPITAL:,.0f}[/green]")
        console.print(f"[dim]状态文件: {STATE_FILE}[/dim]")
        return

    state = load_state()

    if args.show:
        nav = calc_nav(state)
        render_dashboard(state, [], [], [], nav, today_str)
        return

    console.print(f"\n[dim cyan]── 模拟交易更新  {today_str} ──[/dim cyan]\n")

    # Step 1: 填入昨日信号（今日入场）
    console.print("[dim]Step 1/4  填入待入场信号...[/dim]")
    filled = fill_pending(state, today_str)

    # Step 2: 更新持仓（检查止损/目标/到期）
    console.print("[dim]Step 2/4  更新持仓价格...[/dim]")
    closed_today = update_positions(state, today_str)

    # Step 3: 扫描今日信号，排队明日入场
    console.print("[dim]Step 3/4  扫描今日信号...[/dim]")
    queued = get_and_queue_signals(state, today_str)

    # Step 4: 计算净值并记录
    console.print("[dim]Step 4/4  计算净值...[/dim]\n")
    nav = calc_nav(state)

    # 避免同一天重复写入历史
    if not state["nav_history"] or state["nav_history"][-1]["date"] != today_str:
        state["nav_history"].append({"date": today_str, **nav})

    # 显示 + 保存
    render_dashboard(state, filled, closed_today, queued, nav, today_str)
    save_state(state)

    path = export_excel(state, today_str)
    console.print(f"[bold green]✓ Excel 已更新:[/bold green] [cyan]{path}[/cyan]")


if __name__ == "__main__":
    main()
