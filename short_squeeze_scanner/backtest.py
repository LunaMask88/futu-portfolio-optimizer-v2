#!/usr/bin/env python3
"""
Short Squeeze 回测引擎
─────────────────────
对 WATCHLIST 中每只股票，在历史数据上重放信号，模拟交易并统计绩效。

⚠ 注意：Short Float%、Days to Cover 使用当前值作为历史代理（近似假设）。
  技术信号（量比、MA、RSI、突破）使用真实历史数据。

用法：
    python backtest.py                  # 回测 config.py WATCHLIST，默认 1 年
    python backtest.py --years 2        # 回测 2 年
    python backtest.py GME NVAX MVIS    # 只回测指定股票
"""

import argparse
import contextlib
import io
import os
import sys
import warnings
from datetime import datetime, timedelta
from typing import Optional

import numpy as np
import pandas as pd
import yfinance as yf
from rich import box
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.rule import Rule
from rich.table import Table

import config as cfg

warnings.filterwarnings("ignore")
console = Console()

# ── 回测参数 ────────────────────────────────────────────────
MAX_HOLD_DAYS   = 10     # 最多持有天数，到期平仓
RR_EXIT1        = 2.0    # 第一目标：1:2
RR_EXIT2        = 3.0    # 第二目标：1:2 再出一半 → 1:3
PARTIAL_EXIT1   = 0.5    # 到达目标①时卖出仓位比例
MIN_TECH_SCORE  = 30     # 纯技术分门槛（不含 Short Interest）

# ── 可被 CLI 参数覆盖的运行时参数（勿直接修改） ─────────────
_ATR_STOP_MULT_OVERRIDE = None   # --atr-mult
_EXIT_MODE              = "split" # "split"=原策略(半仓目标①+半仓目标②) | "full1"=方案B(全仓目标①即出)


# ============================================================
# 数据获取
# ============================================================

def fetch_history(ticker: str, years: int) -> Optional[pd.DataFrame]:
    """下载足够长的历史日线数据"""
    try:
        stock = yf.Ticker(ticker)
        with contextlib.redirect_stderr(io.StringIO()):
            hist = stock.history(period=f"{years+1}y", auto_adjust=True)
        if hist.empty or len(hist) < 60:
            return None
        return hist
    except Exception:
        return None


def fetch_short_info(ticker: str) -> dict:
    """获取当前 Short Interest 数据（用作历史代理）"""
    try:
        stock = yf.Ticker(ticker)
        with contextlib.redirect_stderr(io.StringIO()):
            info = stock.info or {}
        short_float = float(info.get("shortPercentOfFloat") or 0) * 100
        days_cover  = float(info.get("shortRatio") or 0)
        float_shares = float(info.get("floatShares") or 0)
        return {"short_float": short_float,
                "days_cover":  days_cover,
                "float_m":     float_shares / 1e6 if float_shares > 0 else 0}
    except Exception:
        return {"short_float": 0, "days_cover": 0, "float_m": 0}


def fetch_spy_regime(years: int) -> Optional[pd.Series]:
    """
    下载 SPY 历史数据，返回按日期索引的布尔 Series：
    True = 当天收盘价在 MA20 之上（牛市环境）
    """
    try:
        spy = yf.Ticker("SPY")
        with contextlib.redirect_stderr(io.StringIO()):
            hist = spy.history(period=f"{years+1}y", auto_adjust=True)
        if hist.empty:
            return None
        close = hist["Close"]
        ma20  = close.rolling(20).mean()
        regime = close > ma20
        regime.index = regime.index.tz_localize(None) if regime.index.tzinfo else regime.index
        return regime
    except Exception:
        return None


# ============================================================
# 技术指标（向量化，对整段历史一次性计算）
# ============================================================

def build_indicators(hist: pd.DataFrame) -> pd.DataFrame:
    df = hist.copy()
    df["ma20"]     = df["Close"].rolling(20).mean()
    df["ma50"]     = df["Close"].rolling(50).mean()
    df["vol20"]    = df["Volume"].rolling(20).mean()
    df["vol_ratio"]= df["Volume"] / df["vol20"]
    df["high20"]   = df["High"].rolling(20).max().shift(1)  # 昨天的20日高点

    # ATR(14)
    hi, lo, cl = df["High"], df["Low"], df["Close"]
    tr = pd.concat([hi - lo,
                    (hi - cl.shift()).abs(),
                    (lo - cl.shift()).abs()], axis=1).max(axis=1)
    df["atr"] = tr.rolling(14).mean()

    # RSI(14)
    delta = df["Close"].diff()
    gain  = delta.clip(lower=0).rolling(14).mean()
    loss  = (-delta.clip(upper=0)).rolling(14).mean()
    df["rsi"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))

    return df


# ============================================================
# 单日信号评分（技术部分）
# ============================================================

def tech_score(row: pd.Series, si: dict) -> int:
    """计算某一天的综合评分（技术 + 静态 Short Interest）"""
    score = 0
    price     = row["Close"]
    vol_ratio = row["vol_ratio"]
    rsi       = row["rsi"]
    ma20      = row["ma20"]
    ma50      = row["ma50"]
    high20    = row["high20"]
    breakout  = price > high20 if pd.notna(high20) else False

    sf  = si["short_float"]
    dtc = si["days_cover"]
    fm  = si["float_m"]

    # Short Float (0-30)
    if sf >= 30:   score += 30
    elif sf >= 20: score += 20
    elif sf >= 15: score += 12
    elif sf >= 10: score += 6

    # Days to Cover (0-25)
    if dtc >= 10:  score += 25
    elif dtc >= 5: score += 18
    elif dtc >= 3: score += 10
    elif dtc >= 2: score += 5

    # 量比 (0-20)
    if vol_ratio >= 4:   score += 20
    elif vol_ratio >= 2.5: score += 15
    elif vol_ratio >= 1.5: score += 8
    elif vol_ratio >= cfg.MIN_VOL_RATIO: score += 3

    # 价格动量 (0-15)
    if pd.notna(ma20) and price > ma20: score += 5
    if pd.notna(ma50) and price > ma50: score += 5
    if pd.notna(rsi) and 45 <= rsi <= 70: score += 5

    # Float 规模 (0-10)
    if fm > 0:
        if fm < 10:   score += 10
        elif fm < 30: score += 7
        elif fm < 100: score += 3

    # 突破 (0-10)
    if breakout and vol_ratio >= 1.5: score += 10
    elif breakout: score += 5

    return min(score, 100)


# ============================================================
# 单只股票回测
# ============================================================

def count_strong_signals(row: pd.Series, si: dict) -> int:
    """统计 4 个强信号维度命中数量（用于多维共振过滤器）"""
    vol_ratio = row["vol_ratio"]
    price     = row["Close"]
    high20    = row["high20"]
    breakout  = (price > high20) if pd.notna(high20) else False
    return sum([
        si["short_float"]  >= 20,
        si["days_cover"]   >= 5,
        vol_ratio          >= 2.5,
        breakout and vol_ratio >= 1.5,
    ])


def backtest_ticker(ticker: str, hist: pd.DataFrame, si: dict,
                    years: int, spy_regime: Optional[pd.Series] = None) -> list[dict]:
    """
    对一只股票跑回测，返回交易记录列表。
    入场：信号日收盘次日开盘价
    出场：止损 / 目标① / 目标② / 到期平仓
    spy_regime: 按日期索引的布尔 Series，True = 牛市环境
    """
    df = build_indicators(hist)

    # 只回测最近 N 年
    cutoff = df.index[-1] - pd.Timedelta(days=years * 365)
    df = df[df.index >= cutoff].copy()

    # 统一 spy_regime 的时区
    if spy_regime is not None:
        spy_regime.index = (
            spy_regime.index.tz_localize(None)
            if spy_regime.index.tzinfo else spy_regime.index
        )
    df.index = df.index.tz_localize(None) if df.index.tzinfo else df.index

    trades  = []
    i       = 55   # 跳过前55行保证指标有足够数据

    while i < len(df) - 1:
        row = df.iloc[i]

        # 跳过指标缺失行
        if pd.isna(row["atr"]) or pd.isna(row["rsi"]) or row["atr"] <= 0:
            i += 1
            continue

        score = tech_score(row, si)

        # 过滤：同时满足 Short Interest 硬性条件
        if si["short_float"] < cfg.MIN_SHORT_FLOAT:
            break   # 整只股票不符合，跳过
        if si["days_cover"] < cfg.MIN_DAYS_COVER:
            break

        if score < cfg.MIN_SCORE:
            i += 1
            continue

        # ── 市场环境过滤器 ─────────────────────────────────
        if getattr(cfg, "MARKET_REGIME_FILTER", False) and spy_regime is not None:
            signal_date = df.index[i]
            # 找最近的 SPY 环境数据
            spy_dates = spy_regime.index[spy_regime.index <= signal_date]
            if len(spy_dates) > 0:
                is_bull = bool(spy_regime[spy_dates[-1]])
                if not is_bull:
                    i += 1
                    continue

        # ── 多维共振过滤器 ────────────────────────────────
        if getattr(cfg, "REQUIRE_MULTI_SIGNAL", False):
            min_strong = getattr(cfg, "MIN_STRONG_SIGNALS", 2)
            if count_strong_signals(row, si) < min_strong:
                i += 1
                continue

        # ── 入场 ─────────────────────────────────────────
        entry_bar  = df.iloc[i + 1]          # 次日
        entry_px   = float(entry_bar["Open"])
        if entry_px <= 0:
            i += 1; continue

        atr        = float(row["atr"])
        atr_mult   = _ATR_STOP_MULT_OVERRIDE if _ATR_STOP_MULT_OVERRIDE else cfg.ATR_STOP_MULT
        stop_dist  = atr * atr_mult
        stop_px    = entry_px - stop_dist
        target1    = entry_px + stop_dist * RR_EXIT1
        target2    = entry_px + stop_dist * RR_EXIT2

        risk_amt   = cfg.TOTAL_CAPITAL * cfg.RISK_PER_TRADE
        shares     = max(1, int(risk_amt / stop_dist))

        entry_date = entry_bar.name
        exit_px    = None
        exit_date  = None
        exit_reason= None
        partial_done = False

        # ── 持仓模拟 ────────────────────────────────────
        for j in range(i + 2, min(i + 2 + MAX_HOLD_DAYS, len(df))):
            bar = df.iloc[j]
            lo  = float(bar["Low"])
            hi  = float(bar["High"])
            cls = float(bar["Close"])

            # 止损先判（用当日最低价）
            if lo <= stop_px:
                exit_px     = stop_px
                exit_date   = bar.name
                exit_reason = "止损"
                break

            if _EXIT_MODE == "full1":
                # 方案B：目标①全仓出场
                if hi >= target1:
                    exit_px     = target1
                    exit_date   = bar.name
                    exit_reason = "目标①(1:2)全出"
                    break
            else:
                # 原策略：目标②全仓出场
                if hi >= target2:
                    exit_px     = target2
                    exit_date   = bar.name
                    exit_reason = "目标②(1:3)"
                    break

                # 目标①：部分获利，移止损到保本
                if not partial_done and hi >= target1:
                    partial_done = True
                    stop_px = entry_px   # 移止损到保本

        # 到期未出，收盘平仓
        if exit_px is None:
            last_bar    = df.iloc[min(i + 2 + MAX_HOLD_DAYS - 1, len(df) - 1)]
            exit_px     = float(last_bar["Close"])
            exit_date   = last_bar.name
            exit_reason = f"到期平仓({MAX_HOLD_DAYS}天)"

        pnl_per_share = exit_px - entry_px
        pnl_total     = pnl_per_share * shares
        pnl_pct       = pnl_per_share / entry_px * 100
        hold_days     = (exit_date - entry_date).days

        trades.append({
            "ticker":       ticker,
            "score":        score,
            "entry_date":   entry_date.date(),
            "exit_date":    exit_date.date(),
            "hold_days":    hold_days,
            "entry_px":     entry_px,
            "exit_px":      exit_px,
            "stop_px":      entry_px - stop_dist,
            "target1":      target1,
            "target2":      target2,
            "shares":       shares,
            "pnl_total":    pnl_total,
            "pnl_pct":      pnl_pct,
            "risk_amt":     risk_amt,
            "exit_reason":  exit_reason,
            "win":          pnl_total > 0,
        })

        # 跳过持仓期，避免重叠
        i += hold_days // 1 + 2
        continue

        i += 1

    return trades


# ============================================================
# 统计摘要
# ============================================================

def calc_stats(trades: list[dict]) -> dict:
    if not trades:
        return {}
    df = pd.DataFrame(trades)
    wins   = df[df["win"]]
    losses = df[~df["win"]]

    total_pnl   = df["pnl_total"].sum()
    win_rate    = len(wins) / len(df) * 100
    avg_win     = wins["pnl_total"].mean()   if len(wins)   else 0
    avg_loss    = losses["pnl_total"].mean() if len(losses) else 0
    profit_factor = (wins["pnl_total"].sum() / abs(losses["pnl_total"].sum())
                     if len(losses) and losses["pnl_total"].sum() != 0 else float("inf"))

    # 最大回撤（基于累计盈亏曲线）
    equity = df["pnl_total"].cumsum()
    roll_max = equity.cummax()
    drawdown = (equity - roll_max)
    max_dd   = drawdown.min()

    # 期望值
    expectancy = (win_rate / 100 * avg_win +
                  (1 - win_rate / 100) * avg_loss)

    return {
        "trades":         len(df),
        "wins":           len(wins),
        "losses":         len(losses),
        "win_rate":       win_rate,
        "total_pnl":      total_pnl,
        "avg_win":        avg_win,
        "avg_loss":       avg_loss,
        "profit_factor":  profit_factor,
        "max_drawdown":   max_dd,
        "expectancy":     expectancy,
        "avg_hold_days":  df["hold_days"].mean(),
    }


# ============================================================
# 终端输出
# ============================================================

def render_summary(all_trades: list, years: int):
    stats = calc_stats(all_trades)
    if not stats:
        console.print("[yellow]无任何交易记录[/yellow]")
        return

    atr_label  = f"ATR×{_ATR_STOP_MULT_OVERRIDE}" if _ATR_STOP_MULT_OVERRIDE else f"ATR×{cfg.ATR_STOP_MULT}"
    exit_label = "全仓目标①(1:2)" if _EXIT_MODE == "full1" else "半仓①+半仓②"
    console.print()
    console.print(Rule(
        f"[bold cyan]回测统计摘要  ({years} 年)  "
        f"[dim]止损:{atr_label}  出场:{exit_label}[/dim][/bold cyan]"
    ))

    # 总览
    stat_tbl = Table(box=box.ROUNDED, header_style="bold cyan", show_header=True)
    stat_tbl.add_column("指标",    width=18)
    stat_tbl.add_column("数值",    justify="right", width=14)
    stat_tbl.add_column("指标",    width=18)
    stat_tbl.add_column("数值",    justify="right", width=14)

    wc = "green"  if stats["win_rate"] >= 50 else "red"
    pc = "green"  if stats["total_pnl"] >= 0  else "red"
    fc = "green"  if stats["profit_factor"] >= 1.5 else "yellow"

    stat_tbl.add_row(
        "总交易次数",   str(stats["trades"]),
        "胜率",         f"[{wc}]{stats['win_rate']:.1f}%[/{wc}]",
    )
    stat_tbl.add_row(
        "盈利次数",     f"[green]{stats['wins']}[/green]",
        "亏损次数",     f"[red]{stats['losses']}[/red]",
    )
    stat_tbl.add_row(
        "总盈亏($)",    f"[{pc}]{stats['total_pnl']:+,.2f}[/{pc}]",
        "期望值($/笔)", f"[{pc}]{stats['expectancy']:+,.2f}[/{pc}]",
    )
    stat_tbl.add_row(
        "平均盈利($)",  f"[green]{stats['avg_win']:+,.2f}[/green]",
        "平均亏损($)",  f"[red]{stats['avg_loss']:+,.2f}[/red]",
    )
    stat_tbl.add_row(
        "盈亏比",       f"[{fc}]{stats['profit_factor']:.2f}[/{fc}]",
        "最大回撤($)",  f"[red]{stats['max_drawdown']:,.2f}[/red]",
    )
    stat_tbl.add_row(
        "平均持仓(天)", f"{stats['avg_hold_days']:.1f}",
        "总资金",       f"${cfg.TOTAL_CAPITAL:,.0f}",
    )
    console.print(stat_tbl)

    # 逐笔交易
    console.print()
    console.print(Rule("[bold]全部交易记录[/bold]"))
    trade_tbl = Table(box=box.SIMPLE_HEAD, header_style="bold cyan",
                      show_lines=False)
    trade_tbl.add_column("代码",    width=7)
    trade_tbl.add_column("评分",    width=6,  justify="center")
    trade_tbl.add_column("入场日",  width=12)
    trade_tbl.add_column("出场日",  width=12)
    trade_tbl.add_column("持仓天",  width=7,  justify="right")
    trade_tbl.add_column("入场价",  width=9,  justify="right")
    trade_tbl.add_column("出场价",  width=9,  justify="right")
    trade_tbl.add_column("盈亏%",   width=8,  justify="right")
    trade_tbl.add_column("盈亏($)", width=10, justify="right")
    trade_tbl.add_column("出场原因",width=16)

    for t in sorted(all_trades, key=lambda x: x["entry_date"]):
        color = "green" if t["win"] else "red"
        trade_tbl.add_row(
            f"[bold]{t['ticker']}[/bold]",
            str(t["score"]),
            str(t["entry_date"]),
            str(t["exit_date"]),
            str(t["hold_days"]),
            f"${t['entry_px']:.2f}",
            f"${t['exit_px']:.2f}",
            f"[{color}]{t['pnl_pct']:+.2f}%[/{color}]",
            f"[{color}]{t['pnl_total']:+,.2f}[/{color}]",
            f"[dim]{t['exit_reason']}[/dim]",
        )
    console.print(trade_tbl)


# ============================================================
# Excel 输出
# ============================================================

def export_backtest_excel(all_trades: list, per_ticker: dict,
                          years: int, run_time: datetime) -> str:
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.chart import LineChart, Reference

    def fill(c): return PatternFill("solid", fgColor=c)
    def font(bold=False, color="000000", size=10):
        return Font(bold=bold, color=color, size=size, name="Arial")
    def center(): return Alignment(horizontal="center", vertical="center")
    def bdr():
        s = Side(style="thin", color="BFBFBF")
        return Border(left=s, right=s, top=s, bottom=s)
    def hdr(cell, bg="1F3864"):
        cell.font      = font(bold=True, color="FFFFFF", size=9)
        cell.fill      = fill(bg)
        cell.alignment = center()
        cell.border    = bdr()

    wb = Workbook()

    # ── Sheet 1: 统计摘要 ────────────────────────────────────
    ws1 = wb.active
    ws1.title = "统计摘要"

    ws1.merge_cells("A1:H1")
    ws1["A1"] = f"Short Squeeze 回测报告  |  {years} 年  |  {run_time.strftime('%Y-%m-%d')}"
    ws1["A1"].font      = font(bold=True, color="FFFFFF", size=13)
    ws1["A1"].fill      = fill("1F3864")
    ws1["A1"].alignment = center()
    ws1.row_dimensions[1].height = 26

    ws1["A3"] = "⚠ 注：Short Float%、Days to Cover 使用当前值作为历史代理，仅供参考"
    ws1["A3"].font = font(color="C00000", size=9)
    ws1.merge_cells("A3:H3")

    # 整体统计
    overall = calc_stats(all_trades)
    stat_labels = [
        ("总交易次数", overall.get("trades", 0)),
        ("胜率",       f"{overall.get('win_rate', 0):.1f}%"),
        ("总盈亏($)",  f"{overall.get('total_pnl', 0):+,.2f}"),
        ("期望值($/笔)", f"{overall.get('expectancy', 0):+,.2f}"),
        ("平均盈利($)", f"{overall.get('avg_win', 0):+,.2f}"),
        ("平均亏损($)", f"{overall.get('avg_loss', 0):+,.2f}"),
        ("盈亏比",     f"{overall.get('profit_factor', 0):.2f}"),
        ("最大回撤($)", f"{overall.get('max_drawdown', 0):,.2f}"),
        ("平均持仓(天)", f"{overall.get('avg_hold_days', 0):.1f}"),
        ("盈利次数",   overall.get("wins", 0)),
        ("亏损次数",   overall.get("losses", 0)),
    ]
    for ri, (label, val) in enumerate(stat_labels, start=5):
        lc = ws1.cell(ri, 1, label)
        vc = ws1.cell(ri, 2, val)
        lc.font = font(bold=True, size=10)
        lc.fill = fill("D9E1F2")
        lc.border = bdr()
        vc.font = font(size=10)
        vc.alignment = center()
        vc.border = bdr()
    ws1.column_dimensions["A"].width = 18
    ws1.column_dimensions["B"].width = 16

    # 逐 ticker 统计
    ws1["D5"] = "按标的统计"
    ws1["D5"].font = font(bold=True, size=11)
    ticker_hdrs = ["代码", "交易次数", "胜率", "总盈亏($)", "盈亏比", "最大回撤($)"]
    for col, h in enumerate(ticker_hdrs, start=4):
        hdr(ws1.cell(6, col, h))
        ws1.column_dimensions[get_column_letter(col)].width = 13

    for ri, (tkr, trades) in enumerate(per_ticker.items(), start=7):
        s = calc_stats(trades)
        if not s:
            continue
        row_vals = [
            tkr, s["trades"],
            f"{s['win_rate']:.1f}%",
            f"{s['total_pnl']:+,.2f}",
            f"{s['profit_factor']:.2f}",
            f"{s['max_drawdown']:,.2f}",
        ]
        bg = "E2EFDA" if s["total_pnl"] >= 0 else "FCE4D6"
        for col, v in enumerate(row_vals, start=4):
            c = ws1.cell(ri, col, v)
            c.fill = fill(bg)
            c.font = font(size=9)
            c.alignment = center()
            c.border = bdr()

    # ── Sheet 2: 交易记录 ────────────────────────────────────
    ws2 = wb.create_sheet("交易记录")
    trade_hdrs = [
        "代码", "评分", "入场日期", "出场日期", "持仓天数",
        "入场价($)", "止损价($)", "目标①($)", "目标②($)", "出场价($)",
        "股数", "盈亏($)", "盈亏%", "风险金额($)", "出场原因", "结果",
    ]
    col_ws = [8, 7, 12, 12, 9, 10, 10, 10, 10, 10, 8, 10, 9, 12, 14, 8]
    for col, (h, w) in enumerate(zip(trade_hdrs, col_ws), start=1):
        hdr(ws2.cell(1, col, h))
        ws2.column_dimensions[get_column_letter(col)].width = w
    ws2.freeze_panes = "A2"

    FMT_P = '#,##0.00'
    FMT_PCT = '0.00%'
    for ri, t in enumerate(sorted(all_trades, key=lambda x: x["entry_date"]), start=2):
        bg = "E2EFDA" if t["win"] else "FCE4D6"
        row_vals = [
            t["ticker"], t["score"],
            t["entry_date"], t["exit_date"], t["hold_days"],
            t["entry_px"], t["stop_px"], t["target1"], t["target2"], t["exit_px"],
            t["shares"], t["pnl_total"], t["pnl_pct"] / 100,
            t["risk_amt"], t["exit_reason"],
            "盈利" if t["win"] else "亏损",
        ]
        fmts = [None, None, None, None, None,
                FMT_P, FMT_P, FMT_P, FMT_P, FMT_P,
                '#,##0', FMT_P, FMT_PCT, FMT_P, None, None]
        for col, (v, f) in enumerate(zip(row_vals, fmts), start=1):
            c = ws2.cell(ri, col, v)
            c.fill = fill(bg)
            c.font = font(size=9)
            c.alignment = center()
            c.border = bdr()
            if f: c.number_format = f

    # ── Sheet 3: 权益曲线 ────────────────────────────────────
    ws3 = wb.create_sheet("权益曲线")
    ws3["A1"] = "交易序号"
    ws3["B1"] = "累计盈亏($)"
    ws3["C1"] = "单笔盈亏($)"
    for col in ("A", "B", "C"):
        hdr(ws3[f"{col}1"])
        ws3.column_dimensions[col].width = 14

    sorted_trades = sorted(all_trades, key=lambda x: x["entry_date"])
    cumulative = 0
    for ri, t in enumerate(sorted_trades, start=2):
        cumulative += t["pnl_total"]
        ws3.cell(ri, 1, ri - 1)
        c2 = ws3.cell(ri, 2, round(cumulative, 2))
        c3 = ws3.cell(ri, 3, round(t["pnl_total"], 2))
        c2.number_format = '#,##0.00'
        c3.number_format = '#,##0.00'
        c3.fill = fill("E2EFDA" if t["pnl_total"] >= 0 else "FCE4D6")

    if len(sorted_trades) >= 2:
        chart = LineChart()
        chart.title  = "累计盈亏曲线"
        chart.y_axis.title = "盈亏 ($)"
        chart.x_axis.title = "交易次数"
        chart.style  = 10
        chart.height = 12
        chart.width  = 22
        data = Reference(ws3, min_col=2, min_row=1, max_row=len(sorted_trades) + 1)
        chart.add_data(data, titles_from_data=True)
        ws3.add_chart(chart, "E2")

    out_dir  = os.path.join(os.path.dirname(__file__), "output")
    os.makedirs(out_dir, exist_ok=True)
    filename = f"backtest_{years}y_{run_time.strftime('%Y%m%d_%H%M%S')}.xlsx"
    filepath = os.path.join(out_dir, filename)
    wb.save(filepath)
    return filepath


# ============================================================
# 主流程
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="Short Squeeze 回测")
    parser.add_argument("tickers",   nargs="*", help="指定股票（默认用 config.WATCHLIST）")
    parser.add_argument("--years",   type=int,   default=1,      help="回测年数（默认 1）")
    parser.add_argument("--atr-mult",type=float, default=None,   help="覆盖 ATR 止损倍数（如 1.0）")
    parser.add_argument("--exit",    choices=["split","full1"],
                        default="split",
                        help="出场模式: split=原策略半仓①+②, full1=方案B全仓在目标①出场")
    args = parser.parse_args()

    # 写入运行时全局覆盖
    global _ATR_STOP_MULT_OVERRIDE, _EXIT_MODE
    _ATR_STOP_MULT_OVERRIDE = args.atr_mult
    _EXIT_MODE              = args.exit

    watchlist = [t.upper() for t in args.tickers] if args.tickers else cfg.WATCHLIST
    years     = args.years
    run_time  = datetime.now()

    console.print()
    console.print(
        f"[bold cyan]Short Squeeze 回测引擎[/bold cyan]  "
        f"[dim]标的: {len(watchlist)} 只  |  回测: {years} 年  |  "
        f"总资金: ${cfg.TOTAL_CAPITAL:,.0f}  |  每笔风险: {cfg.RISK_PER_TRADE*100:.1f}%[/dim]"
    )

    # 过滤器状态提示
    filters = []
    if getattr(cfg, "MARKET_REGIME_FILTER", False):
        filters.append(f"市场环境过滤(SPY MA20)")
    if getattr(cfg, "REQUIRE_MULTI_SIGNAL", False):
        min_s = getattr(cfg, "MIN_STRONG_SIGNALS", 2)
        filters.append(f"多维共振≥{min_s}个强信号")
    if filters:
        console.print(f"[dim green]✓ 胜率优化过滤器已开启: {' | '.join(filters)}[/dim green]")

    console.print(
        "[dim red]⚠ Short Float%/Days to Cover 使用当前值作为历史代理[/dim red]\n"
    )

    # 提前下载 SPY 市场环境数据
    spy_regime = None
    if getattr(cfg, "MARKET_REGIME_FILTER", False):
        console.print("[dim]正在下载 SPY 市场环境数据...[/dim]")
        spy_regime = fetch_spy_regime(years)
        if spy_regime is not None:
            bull_days  = spy_regime.sum()
            total_days = len(spy_regime)
            console.print(
                f"[dim]SPY MA20 过滤：{total_days} 个交易日中 "
                f"{bull_days} 天为牛市环境 ({bull_days/total_days*100:.0f}%)[/dim]\n"
            )
        else:
            console.print("[yellow]SPY 数据获取失败，市场环境过滤已跳过[/yellow]\n")

    all_trades  = []
    per_ticker  = {}
    errors      = []

    with Progress(SpinnerColumn(), TextColumn("{task.description}"),
                  console=console, transient=True) as prog:
        task = prog.add_task(f"[cyan]回测 {len(watchlist)} 只...", total=len(watchlist))
        for ticker in watchlist:
            prog.update(task, description=f"[cyan]回测 {ticker} ...")
            hist = fetch_history(ticker, years)
            if hist is None:
                errors.append(ticker); prog.advance(task); continue
            si     = fetch_short_info(ticker)
            trades = backtest_ticker(ticker, hist, si, years, spy_regime=spy_regime)
            if trades:
                all_trades.extend(trades)
                per_ticker[ticker] = trades
            prog.advance(task)

    console.print(
        f"[dim]完成  ·  标的: {len(watchlist)} 只  ·  "
        f"产生交易: {len(all_trades)} 笔  ·  "
        f"数据失败: {len(errors)} 只[/dim]"
    )

    if not all_trades:
        console.print("[yellow]回测期间内未产生任何交易信号[/yellow]")
        return

    render_summary(all_trades, years)

    try:
        path = export_backtest_excel(all_trades, per_ticker, years, run_time)
        console.print(f"\n[bold green]✓ 回测 Excel:[/bold green] [cyan]{path}[/cyan]")
        import subprocess
        subprocess.Popen(["open", path])
    except Exception as e:
        console.print(f"[red]Excel 导出失败: {e}[/red]")

    if errors:
        console.print(f"[dim red]数据获取失败: {', '.join(errors)}[/dim red]")


if __name__ == "__main__":
    main()
