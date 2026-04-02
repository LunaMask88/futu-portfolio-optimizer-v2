"""
S&P 500 — MA200 偏离度回测
━━━━━━━━━━━━━━━━━━━━━━━━━
计算标普500当日收盘价 vs 200日均线的偏离度（%），
统计过去约30年中，不同偏离水平下买入后持有 5/10/20/30/60/90 交易日的胜率和涨幅。

运行方式：
  python3 sp500_ma200_backtest.py
"""

from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf
from openpyxl import Workbook
from openpyxl.styles import (
    Alignment, Border, Font, PatternFill, Side,
)
from openpyxl.utils import get_column_letter

# ── 配置 ───────────────────────────────────────────────────────────────
TICKER      = "^GSPC"
START_DATE  = "1993-01-01"   # 30年数据 + MA200预热期缓冲
MA_WINDOW   = 200
HOLD_DAYS   = [5, 10, 20, 30, 60, 90]
MIN_SAMPLES = 15             # 样本低于此数时标注 ⚠
OUTPUT_FILE = Path(__file__).parent / "sp500_ma200_backtest.xlsx"

# 偏离度分桶（%）
BINS   = [-np.inf, -25, -20, -15, -10, -5, 0, 5, 10, 15, 20, 25, np.inf]
LABELS = [
    "< -25%", "-25~-20%", "-20~-15%", "-15~-10%", "-10~-5%",
    "-5~0%",
    "0~5%", "5~10%", "10~15%", "15~20%", "20~25%", "> 25%",
]


# ── 数据下载 ───────────────────────────────────────────────────────────

def download_data() -> pd.DataFrame:
    print(f"正在下载 {TICKER} 历史数据（{START_DATE} 至今）...")
    df = yf.Ticker(TICKER).history(start=START_DATE, interval="1d")
    df = df[["Close"]].copy()
    df.index = pd.to_datetime(df.index).tz_localize(None)
    print(f"  下载完成：{len(df)} 个交易日（"
          f"{df.index[0].strftime('%Y-%m-%d')} ~ "
          f"{df.index[-1].strftime('%Y-%m-%d')}）")
    return df


# ── 指标计算 ───────────────────────────────────────────────────────────

def calc_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df["MA200"]     = df["Close"].rolling(MA_WINDOW).mean()
    df["deviation"] = (df["Close"] - df["MA200"]) / df["MA200"] * 100
    df["bucket"]    = pd.cut(df["deviation"], bins=BINS, labels=LABELS)
    # 丢弃 MA200 预热期（前200行）
    return df.dropna(subset=["MA200"]).copy()


def calc_forward_returns(df: pd.DataFrame) -> pd.DataFrame:
    for h in HOLD_DAYS:
        df[f"fwd_{h}d"] = df["Close"].shift(-h) / df["Close"] - 1
    return df


# ── 统计 ───────────────────────────────────────────────────────────────

def build_stats(df: pd.DataFrame) -> dict:
    """返回 {bucket_label: {count, hold_days: {n, win, avg, med}}}"""
    stats = {}
    for label in LABELS:
        sub = df[df["bucket"] == label]
        row = {"count": len(sub)}
        for h in HOLD_DAYS:
            valid = sub[f"fwd_{h}d"].dropna()
            n     = len(valid)
            if n == 0:
                row[h] = {"n": 0, "win": None, "avg": None, "med": None}
            else:
                row[h] = {
                    "n":   n,
                    "win": (valid > 0).mean() * 100,
                    "avg": valid.mean()        * 100,
                    "med": valid.median()      * 100,
                }
        stats[label] = row
    return stats


# ── 终端输出 ───────────────────────────────────────────────────────────

def print_results(stats: dict, df: pd.DataFrame):
    start_ym = df.index[0].strftime("%Y-%m")
    end_ym   = df.index[-1].strftime("%Y-%m")
    total_days = len(df)

    hold_labels = [f"{h}日" for h in HOLD_DAYS]
    BW = 12   # bucket 列宽
    CW = 10   # 数据列宽

    sep = "═" * (BW + 8 + len(HOLD_DAYS) * (CW + 2))

    print(f"\n{sep}")
    print(f"  S&P 500  MA{MA_WINDOW} 偏离度回测")
    print(f"  样本区间：{start_ym} ~ {end_ym}  共 {total_days} 个交易日")
    print(sep)

    def _header():
        return (f"  {'偏离区间':<{BW}} {'样本':>5}  "
                + "  ".join(f"{l:>{CW}}" for l in hold_labels))

    def _divider(hdr):
        return "  " + "─" * (len(hdr) - 2)

    # ── 胜率 ──
    print("\n  ▌ 胜率（持有N交易日后收盘价 > 买入价的概率）\n")
    hdr = _header()
    print(hdr)
    print(_divider(hdr))
    for label in LABELS:
        row  = stats[label]
        cnt  = row["count"]
        cols = []
        for h in HOLD_DAYS:
            d = row[h]
            if d["win"] is None:
                cols.append(f"{'—':>{CW}}")
            else:
                flag = " ⚠" if d["n"] < MIN_SAMPLES else "  "
                cols.append(f"{d['win']:>{CW-2}.1f}%{flag}")
        print(f"  {label:<{BW}} {cnt:>5}  " + "  ".join(cols))

    # ── 平均涨幅 ──
    print(f"\n  ▌ 平均涨幅（持有N交易日的算术平均收益）\n")
    print(hdr)
    print(_divider(hdr))
    for label in LABELS:
        row  = stats[label]
        cnt  = row["count"]
        cols = []
        for h in HOLD_DAYS:
            d = row[h]
            if d["avg"] is None:
                cols.append(f"{'—':>{CW}}")
            else:
                flag = " ⚠" if d["n"] < MIN_SAMPLES else "  "
                cols.append(f"{d['avg']:>+{CW-2}.2f}%{flag}")
        print(f"  {label:<{BW}} {cnt:>5}  " + "  ".join(cols))

    # ── 中位涨幅 ──
    print(f"\n  ▌ 中位涨幅（去除极端值后更稳健的收益估计）\n")
    print(hdr)
    print(_divider(hdr))
    for label in LABELS:
        row  = stats[label]
        cnt  = row["count"]
        cols = []
        for h in HOLD_DAYS:
            d = row[h]
            if d["med"] is None:
                cols.append(f"{'—':>{CW}}")
            else:
                flag = " ⚠" if d["n"] < MIN_SAMPLES else "  "
                cols.append(f"{d['med']:>+{CW-2}.2f}%{flag}")
        print(f"  {label:<{BW}} {cnt:>5}  " + "  ".join(cols))

    print(f"\n  ⚠ = 样本数 < {MIN_SAMPLES}，统计意义有限")
    print(f"{sep}\n")


# ── Excel 输出 ─────────────────────────────────────────────────────────

# 色阶颜色（绿色系）
_GREENS = ["EBF5EB", "A9DFBF", "52BE80", "1E8449", "145A32"]
# 色阶颜色（红色系）
_REDS   = ["FDEDEC", "F1948A", "E74C3C", "C0392B", "922B21"]
# 中性
_GRAY   = "F2F3F4"


def _win_fill(val: float) -> PatternFill:
    if val >= 70: c = _GREENS[4]
    elif val >= 62: c = _GREENS[3]
    elif val >= 55: c = _GREENS[2]
    elif val >= 50: c = _GREENS[1]
    elif val >= 45: c = _REDS[1]
    elif val >= 38: c = _REDS[2]
    else:           c = _REDS[3]
    return PatternFill(start_color=c, end_color=c, fill_type="solid")


def _ret_fill(val: float) -> PatternFill:
    if val >= 6:   c = _GREENS[4]
    elif val >= 3: c = _GREENS[3]
    elif val >= 1: c = _GREENS[2]
    elif val >= 0: c = _GREENS[1]
    elif val >= -1: c = _REDS[1]
    elif val >= -3: c = _REDS[2]
    else:           c = _REDS[3]
    return PatternFill(start_color=c, end_color=c, fill_type="solid")


def save_excel(stats: dict, df: pd.DataFrame):
    wb = Workbook()
    start_ym = df.index[0].strftime("%Y-%m")
    end_ym   = df.index[-1].strftime("%Y-%m")
    meta     = f"{start_ym} ~ {end_ym}，共 {len(df)} 交易日"

    _write_sheet(wb.active,          "胜率 (%)",    stats, "win",  _win_fill, meta)
    _write_sheet(wb.create_sheet(),  "平均涨幅 (%)", stats, "avg",  _ret_fill, meta)
    _write_sheet(wb.create_sheet(),  "中位涨幅 (%)", stats, "med",  _ret_fill, meta)

    wb.save(OUTPUT_FILE)
    print(f"Excel 已保存至: {OUTPUT_FILE}")


def _write_sheet(ws, title: str, stats: dict, key: str, color_fn, meta: str):
    ws.title = title

    thin   = Side(style="thin",   color="D5D8DC")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    head_fill = PatternFill(start_color="1B2631", end_color="1B2631", fill_type="solid")
    head_font = Font(bold=True, color="FFFFFF", size=10, name="Calibri")
    sub_fill  = PatternFill(start_color="2E4057", end_color="2E4057", fill_type="solid")

    # 大标题
    ws["A1"] = f"S&P 500 — MA{MA_WINDOW} 偏离度回测  ▸  {title}"
    ws["A1"].font = Font(bold=True, size=13, color="1B2631", name="Calibri")
    ws["B1"] = meta
    ws["B1"].font = Font(size=10, color="717D7E", name="Calibri")
    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 6   # 空行

    # 列头行（第3行）
    headers = ["偏离度区间", "样本数"] + [f"持有 {h} 日" for h in HOLD_DAYS]
    for col_i, h in enumerate(headers, 1):
        c = ws.cell(row=3, column=col_i, value=h)
        c.fill      = head_fill
        c.font      = head_font
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border    = border
    ws.row_dimensions[3].height = 18

    # 数据行（第4行起）
    alt_fill = PatternFill(start_color="F8F9FA", end_color="F8F9FA", fill_type="solid")
    wht_fill = PatternFill(start_color="FFFFFF",  end_color="FFFFFF",  fill_type="solid")

    for r, label in enumerate(LABELS, 4):
        row_data = stats[label]
        bg = alt_fill if r % 2 == 0 else wht_fill

        # 偏离度区间
        c = ws.cell(row=r, column=1, value=label)
        c.font      = Font(bold=True, size=10, name="Calibri")
        c.alignment = Alignment(horizontal="left", vertical="center")
        c.fill      = bg
        c.border    = border

        # 样本数
        c = ws.cell(row=r, column=2, value=row_data["count"])
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.fill      = bg
        c.border    = border

        # 各持有期数据
        for col_i, h in enumerate(HOLD_DAYS, 3):
            d   = row_data[h]
            val = d[key]
            c   = ws.cell(row=r, column=col_i)
            c.alignment = Alignment(horizontal="center", vertical="center")
            c.border    = border

            if val is None or d["n"] == 0:
                c.value = "—"
                c.fill  = bg
            else:
                c.value         = round(val, 2)
                c.number_format = '0.00"%"' if key == "win" else '+0.00"%"'
                c.fill          = color_fn(val)
                c.font          = Font(
                    size=10, name="Calibri",
                    bold=(d["n"] >= MIN_SAMPLES),
                    color="1B2631" if val >= 0 else "7B241C",
                )
                if d["n"] < MIN_SAMPLES:
                    from openpyxl.comments import Comment
                    c.comment = Comment(f"⚠ 样本仅 {d['n']} 条", "回测系统")

    # ── 注释行 ──
    note_row = len(LABELS) + 4
    ws.cell(row=note_row, column=1,
            value=f"⚠ 样本数 < {MIN_SAMPLES} 的单元格统计意义有限"
            ).font = Font(size=9, color="717D7E", italic=True)

    # ── 列宽 ──
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 8
    for i in range(len(HOLD_DAYS)):
        ws.column_dimensions[get_column_letter(i + 3)].width = 13

    # ── 冻结首列+表头 ──
    ws.freeze_panes = "C4"


# ── 入口 ───────────────────────────────────────────────────────────────

def main():
    df = download_data()
    df = calc_indicators(df)
    df = calc_forward_returns(df)

    # 过去30年（精确截取）
    cutoff = df.index[-1] - pd.DateOffset(years=30)
    df_30y = df[df.index >= cutoff].copy()

    print(f"\n用于分析的区间：{df_30y.index[0].strftime('%Y-%m-%d')} ~ "
          f"{df_30y.index[-1].strftime('%Y-%m-%d')}  "
          f"（{len(df_30y)} 交易日）")

    stats = build_stats(df_30y)
    print_results(stats, df_30y)
    save_excel(stats, df_30y)


if __name__ == "__main__":
    main()
