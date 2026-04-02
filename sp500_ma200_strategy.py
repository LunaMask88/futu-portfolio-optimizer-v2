"""
S&P 500 — MA200 偏离度三档入场策略回测
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
策略逻辑：
  A档 "深度价值"   偏离 -25% ~ -12%，且偏离度正在收窄（方向向上）
  B档 "MA200金叉" 偏离从负转正（价格站上200日均线）
  死亡地带         -12% ~ -4% 主动回避（陷阱区）

对比基准：买入持有（Buy & Hold）

运行：python3 sp500_ma200_strategy.py
"""

from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# ── 配置 ───────────────────────────────────────────────────────────────
TICKER      = "^GSPC"
START_DATE  = "1993-01-01"
MA_WINDOW   = 200
OUTPUT_FILE = Path(__file__).parent / "sp500_ma200_strategy.xlsx"

# 策略参数（可调整）
ZONE_A_LOW   = -25.0   # A档下限（偏离度 %）
ZONE_A_HIGH  = -12.0   # A档上限
ZONE_A_HOLD  = 30      # A档持有交易日数

DEAD_LOW     = -12.0   # 死亡地带下限（不入场）
DEAD_HIGH    = -4.0    # 死亡地带上限

ZONE_B_HOLD  = 60      # B档（MA200金叉）持有交易日数

# 方向过滤：偏离度比 N 日前更接近0才触发
DIR_WINDOW   = 3       # 比较窗口（交易日）


# ── 数据 ───────────────────────────────────────────────────────────────

def load_data() -> pd.DataFrame:
    print(f"下载 {TICKER} 数据（{START_DATE} 起）...")
    df = yf.Ticker(TICKER).history(start=START_DATE, interval="1d")
    df = df[["Close"]].copy()
    df.index = pd.to_datetime(df.index).tz_localize(None)
    df["MA200"]     = df["Close"].rolling(MA_WINDOW).mean()
    df["deviation"] = (df["Close"] - df["MA200"]) / df["MA200"] * 100
    df = df.dropna(subset=["MA200"]).copy()

    # 30年分析窗口
    cutoff = df.index[-1] - pd.DateOffset(years=30)
    df = df[df.index >= cutoff].copy()
    print(f"  分析区间：{df.index[0].date()} ~ {df.index[-1].date()}  {len(df)} 交易日")
    return df


# ── 信号生成 ───────────────────────────────────────────────────────────

def generate_signals(df: pd.DataFrame) -> pd.DataFrame:
    dev = df["deviation"]

    # 方向过滤：今日偏离绝对值 < N日前偏离绝对值（正在收窄）
    dev_abs       = dev.abs()
    dev_abs_past  = dev_abs.shift(DIR_WINDOW)
    narrowing     = dev_abs < dev_abs_past           # True = 偏离正在收窄

    # A档：深度价值区间 + 方向收窄
    in_zone_a     = (dev >= ZONE_A_LOW) & (dev < ZONE_A_HIGH)
    sig_a         = in_zone_a & narrowing

    # 死亡地带
    in_dead       = (dev >= DEAD_LOW) & (dev < DEAD_HIGH)

    # B档：MA200金叉（偏离从负转正，且不在死亡地带刚出来的状态）
    cross_above   = (dev >= 0) & (dev.shift(1) < 0)
    # 额外过滤：金叉前5日内没有在死亡地带（避免弱反弹）
    recent_dead   = in_dead.rolling(5).max().shift(1).fillna(0).astype(bool)
    sig_b         = cross_above & ~recent_dead

    df = df.copy()
    df["sig_a"]    = sig_a
    df["sig_b"]    = sig_b
    df["in_dead"]  = in_dead
    df["narrowing"] = narrowing
    return df


# ── 逐笔回测 ───────────────────────────────────────────────────────────

def backtest_signals(df: pd.DataFrame, signal_col: str, hold_days: int,
                     label: str) -> pd.DataFrame:
    """
    对每个信号日，记录持有 hold_days 后的收益。
    返回含 entry_date / entry_price / exit_price / return_pct / win 的 DataFrame。
    """
    closes     = df["Close"].values
    dates      = df.index.values
    signals    = df[signal_col].values
    deviations = df["deviation"].values

    records = []
    for i in range(len(df) - hold_days):
        if not signals[i]:
            continue
        entry_p = closes[i]
        exit_p  = closes[i + hold_days]
        ret     = (exit_p / entry_p - 1) * 100
        records.append({
            "signal":      label,
            "entry_date":  pd.Timestamp(dates[i]),
            "entry_dev":   round(deviations[i], 2),
            "entry_price": round(entry_p, 2),
            "exit_price":  round(exit_p, 2),
            "hold_days":   hold_days,
            "return_pct":  round(ret, 2),
            "win":         ret > 0,
        })
    return pd.DataFrame(records)


def summarize(trades: pd.DataFrame, label: str) -> dict:
    if trades.empty:
        return {"label": label, "n": 0}
    ret = trades["return_pct"]
    return {
        "label":    label,
        "n":        len(trades),
        "win_rate": round((ret > 0).mean() * 100, 1),
        "avg_ret":  round(ret.mean(), 2),
        "med_ret":  round(ret.median(), 2),
        "max_ret":  round(ret.max(), 2),
        "max_dd":   round(ret.min(), 2),
        "sharpe":   round(ret.mean() / ret.std() * np.sqrt(252 / trades["hold_days"].iloc[0])
                          if ret.std() > 0 else 0, 2),
    }


# ── 打印结果 ────────────────────────────────────────────────────────────

def print_results(df: pd.DataFrame, summary_a: dict, summary_b: dict,
                  trades_a: pd.DataFrame, trades_b: pd.DataFrame):

    start = df.index[0].strftime("%Y-%m")
    end   = df.index[-1].strftime("%Y-%m")

    print(f"\n{'═'*72}")
    print(f"  MA200 偏离度三档入场策略  |  {start} ~ {end}")
    print(f"{'═'*72}")

    # 策略参数说明
    print(f"""
  【策略规则】
  ┌─ A档（深度价值）
  │   触发：偏离度在 {ZONE_A_LOW}% ~ {ZONE_A_HIGH}%，且比 {DIR_WINDOW} 日前更靠近0
  │   持有：{ZONE_A_HOLD} 交易日
  │
  ├─ B档（MA200金叉）
  │   触发：偏离度从负转正（价格站上200日均线）
  │         且前5日内未处于死亡地带
  │   持有：{ZONE_B_HOLD} 交易日
  │
  └─ 死亡地带（{DEAD_LOW}% ~ {DEAD_HIGH}%）：主动回避，不建仓
""")

    # 绩效汇总
    print(f"  {'信号':<14} {'触发次数':>6}  {'胜率':>7}  {'均涨幅':>7}  "
          f"{'中位涨幅':>8}  {'最大盈':>7}  {'最大亏':>7}  {'Sharpe':>7}")
    print(f"  {'─'*66}")

    for s in [summary_a, summary_b]:
        if s["n"] == 0:
            print(f"  {s['label']:<14} {'0':>6}  {'—':>7}  {'—':>7}  {'—':>8}  {'—':>7}  {'—':>7}  {'—':>7}")
        else:
            print(f"  {s['label']:<14} {s['n']:>6}  "
                  f"{s['win_rate']:>6.1f}%  "
                  f"{s['avg_ret']:>+6.2f}%  "
                  f"{s['med_ret']:>+7.2f}%  "
                  f"{s['max_ret']:>+6.2f}%  "
                  f"{s['max_dd']:>+6.2f}%  "
                  f"{s['sharpe']:>7.2f}")

    # 死亡地带提示
    dead_days = df["in_dead"].sum()
    print(f"\n  死亡地带（{DEAD_LOW}%~{DEAD_HIGH}%）共 {dead_days} 个交易日 → 策略主动跳过")

    # A档逐年分布
    if not trades_a.empty:
        print(f"\n  【A档触发历史（按年）】")
        yearly = (trades_a.groupby(trades_a["entry_date"].dt.year)
                  .agg(次数=("return_pct", "count"),
                       胜率=("win", lambda x: f"{x.mean()*100:.0f}%"),
                       均涨幅=("return_pct", lambda x: f"{x.mean():+.1f}%"))
                  .reset_index())
        for _, row in yearly.iterrows():
            print(f"    {int(row['entry_date']):4d}  触发{row['次数']:>2}次  "
                  f"胜率{row['胜率']:>4}  均涨{row['均涨幅']:>6}")

    # B档逐年
    if not trades_b.empty:
        print(f"\n  【B档触发历史（按年）】")
        yearly = (trades_b.groupby(trades_b["entry_date"].dt.year)
                  .agg(次数=("return_pct", "count"),
                       胜率=("win", lambda x: f"{x.mean()*100:.0f}%"),
                       均涨幅=("return_pct", lambda x: f"{x.mean():+.1f}%"))
                  .reset_index())
        for _, row in yearly.iterrows():
            print(f"    {int(row['entry_date']):4d}  触发{row['次数']:>2}次  "
                  f"胜率{row['胜率']:>4}  均涨{row['均涨幅']:>6}")

    print(f"\n{'═'*72}\n")


# ── Excel 输出 ─────────────────────────────────────────────────────────

def save_excel(df: pd.DataFrame, trades_a: pd.DataFrame, trades_b: pd.DataFrame,
               summary_a: dict, summary_b: dict):

    wb  = Workbook()
    thin   = Side(style="thin",   color="D5D8DC")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def hfill(c): return PatternFill(start_color=c, end_color=c, fill_type="solid")
    HEAD  = hfill("1B2631"); SUBH = hfill("2E4057")
    GREEN = hfill("A9DFBF"); RED  = hfill("F1948A"); GRAY = hfill("F2F3F4")

    # ── Sheet 1：策略汇总 ────────────────────────────────────────────
    ws = wb.active
    ws.title = "策略汇总"

    titles = ["信号", "触发次数", "胜率(%)", "均涨幅(%)", "中位涨幅(%)",
              "最大盈(%)", "最大亏(%)", "Sharpe"]
    for c, t in enumerate(titles, 1):
        cell = ws.cell(row=2, column=c, value=t)
        cell.fill = HEAD; cell.font = Font(bold=True, color="FFFFFF", size=10)
        cell.alignment = Alignment(horizontal="center"); cell.border = border

    for r, s in enumerate([summary_a, summary_b], 3):
        vals = [s["label"], s.get("n", 0), s.get("win_rate"), s.get("avg_ret"),
                s.get("med_ret"), s.get("max_ret"), s.get("max_dd"), s.get("sharpe")]
        for c, v in enumerate(vals, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.alignment = Alignment(horizontal="center"); cell.border = border
            if c == 3 and v:  # 胜率色阶
                cell.fill = GREEN if v >= 60 else (RED if v < 50 else GRAY)
            elif c in (4, 5) and v:  # 涨幅色阶
                cell.fill = GREEN if v > 1 else (RED if v < 0 else GRAY)

    ws["A1"] = (f"MA200偏离度策略  |  "
                f"{df.index[0].strftime('%Y-%m')} ~ {df.index[-1].strftime('%Y-%m')}")
    ws["A1"].font = Font(bold=True, size=13)
    ws.column_dimensions["A"].width = 20
    for i in range(2, 9): ws.column_dimensions[get_column_letter(i)].width = 14

    # ── Sheet 2 & 3：逐笔明细 ───────────────────────────────────────
    for trades, sheet_name in [(trades_a, "A档明细"), (trades_b, "B档明细")]:
        ws2 = wb.create_sheet(sheet_name)
        if trades.empty:
            ws2["A1"] = "无触发记录"
            continue
        cols = ["entry_date", "entry_dev", "entry_price", "exit_price",
                "hold_days", "return_pct", "win"]
        labels = ["入场日期", "入场偏离%", "入场价", "出场价", "持有日", "收益%", "盈利"]
        for c, lbl in enumerate(labels, 1):
            cell = ws2.cell(row=1, column=c, value=lbl)
            cell.fill = HEAD; cell.font = Font(bold=True, color="FFFFFF", size=10)
            cell.alignment = Alignment(horizontal="center"); cell.border = border
        for r, (_, row) in enumerate(trades.iterrows(), 2):
            bg = GREEN if row["win"] else RED
            for c, col in enumerate(cols, 1):
                val = row[col]
                if col == "entry_date": val = val.strftime("%Y-%m-%d")
                if col == "win": val = "✓" if val else "✗"
                cell = ws2.cell(row=r, column=c, value=val)
                cell.border = border
                cell.alignment = Alignment(horizontal="center")
                if col in ("return_pct", "win"):
                    cell.fill = bg
        for i, col in enumerate(cols, 1):
            ws2.column_dimensions[get_column_letter(i)].width = 14

    # ── Sheet 4：逐日偏离度（供 Excel 作图）─────────────────────────
    ws3 = wb.create_sheet("偏离度走势")
    ws3.append(["日期", "收盘价", "MA200", "偏离度%", "A档信号", "B档信号"])
    for r, (idx, row) in enumerate(df.iterrows(), 2):
        ws3.cell(row=r, column=1, value=idx.strftime("%Y-%m-%d"))
        ws3.cell(row=r, column=2, value=round(row["Close"], 2))
        ws3.cell(row=r, column=3, value=round(row["MA200"], 2))
        ws3.cell(row=r, column=4, value=round(row["deviation"], 2))
        ws3.cell(row=r, column=5, value=1 if row.get("sig_a") else None)
        ws3.cell(row=r, column=6, value=1 if row.get("sig_b") else None)
    ws3.column_dimensions["A"].width = 14
    for i in range(2, 7): ws3.column_dimensions[get_column_letter(i)].width = 12

    wb.save(OUTPUT_FILE)
    print(f"Excel 已保存：{OUTPUT_FILE}")


# ── 入口 ───────────────────────────────────────────────────────────────

def main():
    df       = load_data()
    df       = generate_signals(df)

    trades_a = backtest_signals(df, "sig_a", ZONE_A_HOLD, f"A档 深度价值({ZONE_A_HOLD}日)")
    trades_b = backtest_signals(df, "sig_b", ZONE_B_HOLD, f"B档 MA200金叉({ZONE_B_HOLD}日)")

    summary_a = summarize(trades_a, f"A档 深度价值({ZONE_A_HOLD}日)")
    summary_b = summarize(trades_b, f"B档 MA200金叉({ZONE_B_HOLD}日)")

    print_results(df, summary_a, summary_b, trades_a, trades_b)
    save_excel(df, trades_a, trades_b, summary_a, summary_b)


if __name__ == "__main__":
    main()
