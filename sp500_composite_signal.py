"""
S&P 500 — MA200偏离度 × VIX恐慌 × 方向过滤 综合入场信号
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
与主策略 regime 体系对齐：
  bull_lv  SPY > MA200 且 VIX < 25
  bull_hv  SPY > MA200 且 VIX ≥ 25
  bear_lv  SPY ≤ MA200 且 VIX < 30
  bear_hv  SPY ≤ MA200 且 VIX ≥ 30

综合评分 (0-12)：
  偏离度得分  (0-4)  甜蜜区/死亡地带/趋势区
  VIX 得分    (0-3)  恐慌程度
  方向得分    (0-3)  偏离度是否在收窄
  MA200斜率   (0-2)  MA200本身的趋势方向（区分结构性熊市 vs 恐慌崩盘）

信号等级：
  ★★★  极强  综合分 ≥ 9，仅在熊市（bear_lv / bear_hv）触发
  ★★   强    综合分 ≥ 6
  ★    中    综合分 ≥ 4，趋势延续区
  ✗    回避  偏离在死亡地带（-12% ~ -4%）

运行：python3 sp500_composite_signal.py
"""

from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# ── 配置（与主策略 config_v2.py 对齐）────────────────────────────────
MA_WINDOW        = 200
VIX_THRESH_BULL  = 25     # 牛市高低波动分界
VIX_THRESH_BEAR  = 30     # 熊市高低波动分界
VIX_EXTREME      = 40     # 极端恐慌（流动性危机，降权）
DIR_WINDOW       = 3      # 方向判断窗口（交易日）
SLOPE_WINDOW     = 20     # MA200斜率计算窗口（交易日）
HOLD_DAYS        = [10, 20, 30, 60]   # 回测持有天数
START_DATE       = "1993-01-01"
OUTPUT_FILE      = Path(__file__).parent / "sp500_composite_signal.xlsx"

# 偏离度区间定义
DEAD_LOW, DEAD_HIGH  = -12.0, -4.0    # 死亡地带（主动回避）
SWEET_LOW, SWEET_HIGH = -25.0, -12.0  # 甜蜜深度价值区
NEAR_LOW, NEAR_HIGH  = -4.0,  0.0     # 近均线观望区
TREND_LOW, TREND_HIGH = 0.0,  15.0    # 趋势延续区


# ── 数据下载 ───────────────────────────────────────────────────────────

def load_data() -> pd.DataFrame:
    print("下载 ^GSPC + ^VIX 数据...")
    sp  = yf.Ticker("^GSPC").history(start=START_DATE, interval="1d")[["Close"]]
    vix = yf.Ticker("^VIX" ).history(start=START_DATE, interval="1d")[["Close"]]

    sp.index  = pd.to_datetime(sp.index ).tz_localize(None)
    vix.index = pd.to_datetime(vix.index).tz_localize(None)

    sp  = sp.rename(columns={"Close": "sp_close"})
    vix = vix.rename(columns={"Close": "vix_close"})

    df = sp.join(vix, how="left")
    # VIX 用3日中位数（与主策略逻辑一致）
    df["vix"] = df["vix_close"].rolling(3, min_periods=1).median()
    df["MA200"]       = df["sp_close"].rolling(MA_WINDOW).mean()
    df["deviation"]   = (df["sp_close"] - df["MA200"]) / df["MA200"] * 100
    # MA200斜率：当前MA200 vs N日前MA200的变化幅度（%）
    df["ma200_slope"] = (df["MA200"] / df["MA200"].shift(SLOPE_WINDOW) - 1) * 100

    df = df.dropna(subset=["MA200"]).copy()
    # 30年分析窗口
    cutoff = df.index[-1] - pd.DateOffset(years=30)
    df = df[df.index >= cutoff].copy()
    print(f"  {df.index[0].date()} ~ {df.index[-1].date()}  {len(df)} 交易日")
    return df


# ── Regime 计算（与主策略对齐）─────────────────────────────────────────

def calc_regime(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    is_bull = df["sp_close"] > df["MA200"]

    conditions = [
        is_bull  & (df["vix"] <  VIX_THRESH_BULL),   # bull_lv
        is_bull  & (df["vix"] >= VIX_THRESH_BULL),   # bull_hv
        ~is_bull & (df["vix"] <  VIX_THRESH_BEAR),   # bear_lv
        ~is_bull & (df["vix"] >= VIX_THRESH_BEAR),   # bear_hv
    ]
    choices = ["bull_lv", "bull_hv", "bear_lv", "bear_hv"]
    df["regime"] = np.select(conditions, choices, default="bull_lv")
    return df


# ── 综合评分 ───────────────────────────────────────────────────────────

def score_deviation(dev: float) -> int:
    """偏离度得分 0-4。死亡地带返回 -99（触发回避 veto）。"""
    if DEAD_LOW <= dev < DEAD_HIGH:
        return -99                   # 死亡地带 veto
    if SWEET_LOW <= dev < SWEET_HIGH:
        return 4                     # 甜蜜深度价值区
    if dev < SWEET_LOW:
        return 2                     # 极端深度（<-25%），需要更长时间
    if NEAR_LOW <= dev < NEAR_HIGH:
        return 2                     # 近均线观望
    if TREND_LOW <= dev < TREND_HIGH:
        return 3                     # 趋势延续区
    if dev >= TREND_HIGH:
        return 1                     # 过度超买，降权
    return 0


def score_vix(vix_val: float, regime: str) -> int:
    """
    VIX 得分 0-3。
    逻辑：适度恐慌加分，极端恐慌（>40）降权（流动性危机时反弹不可信）。
    """
    if np.isnan(vix_val):
        return 1
    if vix_val >= VIX_EXTREME:      # >40：流动性危机，不确定性太高
        return 1
    if regime in ("bear_hv",):
        return 3                    # 熊市高波动：最强加分
    if regime in ("bull_hv", "bear_lv"):
        return 2                    # 转折信号
    return 0                        # bull_lv：趋势市，VIX 不加分


def score_direction(dev_today: float, dev_past: float) -> int:
    """
    方向得分 0-3：偏离度朝0方向收窄。
    dev_past = DIR_WINDOW 日前的偏离度。
    """
    if np.isnan(dev_past):
        return 1
    narrowing_pct = abs(dev_past) - abs(dev_today)   # 正值 = 收窄
    if narrowing_pct > 2.0:
        return 3   # 快速收窄（>2ppt）
    if narrowing_pct > 0.5:
        return 2   # 温和收窄
    if narrowing_pct > 0:
        return 1   # 轻微收窄
    return 0       # 仍在扩大


def score_ma200_slope(slope: float) -> int:
    """
    MA200斜率得分 0-2。
    区分恐慌崩盘（MA200仍向上）vs 结构性熊市（MA200已持续下行）。
      slope = (MA200_today / MA200_N日前 - 1) * 100
    """
    if np.isnan(slope):
        return 1
    if slope > 0.3:
        return 2   # MA200仍上行：长期趋势完好，恐慌崩盘特征
    if slope > -0.5:
        return 1   # MA200横盘：观望
    return 0       # MA200明显下行（< -0.5%/20日）：结构性熊市特征


def calc_scores(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    dev      = df["deviation"].values
    vix      = df["vix"].values
    regime   = df["regime"].values
    dev_past = df["deviation"].shift(DIR_WINDOW).values
    slopes   = df["ma200_slope"].values

    scores      = np.zeros(len(df), dtype=int)
    dev_scores  = np.zeros(len(df), dtype=int)
    vix_scores  = np.zeros(len(df), dtype=int)
    dir_scores  = np.zeros(len(df), dtype=int)
    slp_scores  = np.zeros(len(df), dtype=int)
    is_veto     = np.zeros(len(df), dtype=bool)

    for i in range(len(df)):
        ds = score_deviation(dev[i])
        if ds == -99:
            is_veto[i]    = True
            scores[i]     = 0
            dev_scores[i] = 0
            continue
        vs   = score_vix(vix[i], regime[i])
        dirs = score_direction(dev[i], dev_past[i])
        slps = score_ma200_slope(slopes[i])
        dev_scores[i] = ds
        vix_scores[i] = vs
        dir_scores[i] = dirs
        slp_scores[i] = slps
        scores[i]     = ds + vs + dirs + slps  # 满分 4+3+3+2 = 12

    df["score"]     = scores
    df["dev_score"] = dev_scores
    df["vix_score"] = vix_scores
    df["dir_score"] = dir_scores
    df["slp_score"] = slp_scores
    df["is_veto"]   = is_veto

    # 信号等级（★★★ 阈值提至9，过滤掉结构性熊市的低斜率场景）
    def _level(row):
        if row["is_veto"]:
            return "✗ 回避"
        s = row["score"]
        r = row["regime"]
        if s >= 9 and r in ("bear_lv", "bear_hv"):
            return "★★★ 极强"
        if s >= 6:
            return "★★  强"
        if s >= 4:
            return "★   中"
        return "—   观望"

    df["signal_level"] = df.apply(_level, axis=1)
    return df


# ── 回测 ───────────────────────────────────────────────────────────────

def backtest(df: pd.DataFrame, level_filter: str, hold: int) -> pd.DataFrame:
    mask    = df["signal_level"].str.startswith(level_filter)
    closes  = df["sp_close"].values
    dates   = df.index.values
    devs    = df["deviation"].values
    vixxs   = df["vix"].values
    regs    = df["regime"].values
    scs     = df["score"].values
    slopes  = df["ma200_slope"].values

    records = []
    for i in range(len(df) - hold):
        if not mask.iloc[i]:
            continue
        entry_p = closes[i]
        exit_p  = closes[i + hold]
        ret     = (exit_p / entry_p - 1) * 100
        records.append({
            "level":        level_filter.strip(),
            "entry_date":   pd.Timestamp(dates[i]),
            "entry_dev":    round(devs[i], 2),
            "vix":          round(vixxs[i], 1),
            "ma200_slope":  round(slopes[i], 2),
            "regime":       regs[i],
            "score":        int(scs[i]),
            "hold_days":    hold,
            "entry_price":  round(entry_p, 2),
            "exit_price":   round(exit_p, 2),
            "return_pct":   round(ret, 2),
            "win":          ret > 0,
        })
    return pd.DataFrame(records)


def summarize(trades: pd.DataFrame) -> dict | None:
    if trades.empty:
        return None
    r = trades["return_pct"]
    return {
        "n":       len(trades),
        "win":     round((r > 0).mean() * 100, 1),
        "avg":     round(r.mean(),   2),
        "med":     round(r.median(), 2),
        "best":    round(r.max(),    2),
        "worst":   round(r.min(),    2),
        "sharpe":  round(r.mean() / r.std() * np.sqrt(252 / trades["hold_days"].iloc[0])
                         if r.std() > 0 else 0, 2),
    }


# ── 打印结果 ────────────────────────────────────────────────────────────

def print_results(df: pd.DataFrame, all_results: dict):
    start = df.index[0].strftime("%Y-%m")
    end   = df.index[-1].strftime("%Y-%m")

    print(f"\n{'═'*78}")
    print(f"  MA200偏离度 × VIX × 方向  综合入场信号  |  {start} ~ {end}")
    print(f"{'═'*78}")

    # 评分体系说明
    print("""
  【评分体系】
  偏离度(0-4)  甜蜜区[-25%,-12%]=4  极端(<-25%)=2  趋势[0%,+15%]=3  过买=1
               死亡地带[-12%,-4%]=VETO（强制回避）
  VIX(0-3)     bear_hv(VIX≥30)=3  bull_hv/bear_lv=2  bull_lv=0  极端(>40)=1
  方向(0-3)    3日收窄>2ppt=3  >0.5ppt=2  轻微=1  扩大=0
  MA200斜率(0-2) 20日斜率>+0.3%=2（趋势完好）  -0.5%~+0.3%=1  <-0.5%=0（结构熊市）

  信号等级：★★★极强(≥9分,bear) │ ★★强(≥6分) │ ★中(≥4分) │ —观望 │ ✗回避
  满分：偏离4 + VIX3 + 方向3 + MA200斜率2 = 12分
""")

    LEVELS = ["★★★", "★★ ", "★  "]
    level_labels = {"★★★": "★★★  极强 (bear专属)", "★★ ": "★★   强", "★  ": "★    中"}

    for lv in LEVELS:
        label = level_labels[lv]
        print(f"\n  ▌ {label}")
        hdr = (f"  {'持有':>4}  {'次数':>4}  {'胜率':>7}  {'均涨幅':>7}  "
               f"{'中位涨幅':>8}  {'最大盈':>7}  {'最大亏':>7}  {'Sharpe':>7}")
        print(hdr)
        print(f"  {'─'*72}")
        for h in HOLD_DAYS:
            key = (lv.strip(), h)
            s = all_results.get(key)
            if s is None:
                print(f"  {h:>3}日  {'0':>4}  {'—':>7}  {'—':>7}  {'—':>8}  {'—':>7}  {'—':>7}  {'—':>7}")
            else:
                print(f"  {h:>3}日  {s['n']:>4}  "
                      f"{s['win']:>6.1f}%  "
                      f"{s['avg']:>+6.2f}%  "
                      f"{s['med']:>+7.2f}%  "
                      f"{s['best']:>+6.2f}%  "
                      f"{s['worst']:>+6.2f}%  "
                      f"{s['sharpe']:>7.2f}")

    # 分年分析（★★★，30日）
    key30 = ("★★★", 30)
    trades_top = all_results.get(("★★★", 30, "trades"))
    if trades_top is not None and not trades_top.empty:
        print(f"\n  【★★★ 极强信号逐年触发（30日持有）】")
        print(f"  {'年份':>4}  {'次数':>4}  {'胜率':>7}  {'均涨幅':>7}  "
              f"{'偏离区间':>16}  {'VIX均':>6}  {'MA200斜率均':>10}  {'Regime'}")
        print(f"  {'─'*80}")
        for yr, grp in trades_top.groupby(trades_top["entry_date"].dt.year):
            ret   = grp["return_pct"]
            devs  = f"{grp['entry_dev'].min():.1f}%~{grp['entry_dev'].max():.1f}%"
            regs  = grp["regime"].value_counts().index[0]
            slp   = grp["ma200_slope"].mean() if "ma200_slope" in grp.columns else float("nan")
            print(f"  {int(yr):>4}  {len(grp):>4}  "
                  f"{(ret>0).mean()*100:>6.0f}%  "
                  f"{ret.mean():>+6.1f}%  "
                  f"{devs:>16}  "
                  f"{grp['vix'].mean():>5.1f}  "
                  f"{slp:>+9.2f}%  "
                  f"{regs}")

    # 死亡地带统计
    veto_days = df["is_veto"].sum()
    total     = len(df)
    print(f"\n  死亡地带 [{DEAD_LOW}%,{DEAD_HIGH}%)：{veto_days}天 "
          f"({veto_days/total*100:.1f}% 时间)  → 全部回避")

    # Regime 分布
    print(f"\n  【Regime 分布（30年）】")
    for r, cnt in df["regime"].value_counts().items():
        print(f"    {r:<10} {cnt:>5}天  ({cnt/total*100:.1f}%)")

    print(f"\n{'═'*78}\n")


# ── Excel 输出 ─────────────────────────────────────────────────────────

def save_excel(df: pd.DataFrame, all_results: dict):
    wb   = Workbook()
    thin = Side(style="thin", color="D5D8DC")
    bdr  = Border(left=thin, right=thin, top=thin, bottom=thin)

    def fill(c):
        return PatternFill(start_color=c, end_color=c, fill_type="solid")

    H_DARK  = fill("0D1B2A"); H_MID  = fill("1B4F72")
    G5 = fill("145A32"); G4 = fill("1E8449"); G3 = fill("52BE80")
    G2 = fill("A9DFBF"); G1 = fill("D5F5E3")
    R3 = fill("C0392B"); R2 = fill("E74C3C"); R1 = fill("F1948A")
    GRAY = fill("F2F3F4"); GOLD = fill("F9E79F"); SKY = fill("D6EAF8")

    def cell_style(c, v, *, bold=False, color="1B2631", bg=None, center=True):
        c.value     = v
        c.font      = Font(bold=bold, size=10, color=color, name="Calibri")
        c.alignment = Alignment(horizontal="center" if center else "left",
                                vertical="center")
        c.border    = bdr
        if bg: c.fill = bg

    def win_fill(v):
        if v >= 75: return G5
        if v >= 65: return G4
        if v >= 55: return G3
        if v >= 50: return G2
        if v >= 45: return R1
        return R2

    def ret_fill(v):
        if v >= 6:  return G5
        if v >= 3:  return G4
        if v >= 1:  return G3
        if v >= 0:  return G2
        if v >= -2: return R1
        return R2

    # ── Sheet 1：汇总表 ─────────────────────────────────────────────
    ws = wb.active
    ws.title = "综合信号汇总"

    ws["A1"] = (f"S&P 500 综合入场信号  |  "
                f"{df.index[0].strftime('%Y-%m')} ~ {df.index[-1].strftime('%Y-%m')}")
    ws["A1"].font = Font(bold=True, size=13, name="Calibri")
    ws.merge_cells("A1:J1")
    ws.row_dimensions[1].height = 22

    LEVELS = [("★★★", "极强 (≥9分, bear)"), ("★★ ", "强 (≥6分)"), ("★  ", "中 (≥4分)")]
    row = 3
    for lv, lv_label in LEVELS:
        # 信号标题
        ws.cell(row=row, column=1, value=f"{lv_label}").fill = H_DARK
        ws.cell(row=row, column=1).font = Font(bold=True, color="FFFFFF",
                                               size=11, name="Calibri")
        ws.merge_cells(f"A{row}:J{row}")
        ws.row_dimensions[row].height = 18
        row += 1

        # 表头
        headers = ["持有天数", "触发次数", "胜率%", "均涨幅%",
                   "中位涨幅%", "最大盈%", "最大亏%", "Sharpe"]
        for c, h in enumerate(headers, 1):
            cell_style(ws.cell(row=row, column=c, value=h),
                       h, bold=True, color="FFFFFF", bg=H_MID)
        ws.row_dimensions[row].height = 16
        row += 1

        for h in HOLD_DAYS:
            s = all_results.get((lv.strip(), h))
            if s is None:
                for c in range(1, 9):
                    ws.cell(row=row, column=c, value="—").border = bdr
            else:
                vals = [f"{h}日", s["n"],
                        s["win"], s["avg"],
                        s["med"], s["best"], s["worst"], s["sharpe"]]
                bgs  = [GRAY, GRAY,
                        win_fill(s["win"]), ret_fill(s["avg"]),
                        ret_fill(s["med"]), G3, R2, GRAY]
                for c, (v, bg) in enumerate(zip(vals, bgs), 1):
                    cell_style(ws.cell(row=row, column=c), v, bg=bg)
            ws.row_dimensions[row].height = 15
            row += 1
        row += 1

    for i, w in enumerate([12,8,9,9,10,9,9,9], 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    # ── Sheet 2：★★★ 明细 ──────────────────────────────────────────
    trades_top = all_results.get(("★★★", 30, "trades"))
    if trades_top is not None and not trades_top.empty:
        ws2 = wb.create_sheet("极强信号明细")
        hdrs = ["入场日期","偏离度%","VIX","Regime","综合分",
                "持有日","入场价","出场价","收益%","盈亏"]
        cols = ["entry_date","entry_dev","vix","regime","score",
                "hold_days","entry_price","exit_price","return_pct","win"]
        for c, h in enumerate(hdrs, 1):
            cell_style(ws2.cell(row=1, column=c), h,
                       bold=True, color="FFFFFF", bg=H_DARK)
        for r, (_, row_d) in enumerate(trades_top.iterrows(), 2):
            bg = G3 if row_d["win"] else R1
            for c, col in enumerate(cols, 1):
                v = row_d[col]
                if col == "entry_date": v = v.strftime("%Y-%m-%d")
                if col == "win": v = "✓" if v else "✗"
                cell_style(ws2.cell(row=r, column=c), v,
                           bg=(bg if col in ("return_pct","win") else None))
        for i, w in enumerate([13,9,7,10,8,8,9,9,9,7], 1):
            ws2.column_dimensions[get_column_letter(i)].width = w

    # ── Sheet 3：逐日评分（供绘图）────────────────────────────────
    ws3 = wb.create_sheet("逐日评分")
    ws3.append(["日期","收盘","MA200","偏离%","VIX",
                "Regime","总分","偏离分","VIX分","方向分","信号等级"])
    for _, row_d in df.iterrows():
        ws3.append([
            row_d.name.strftime("%Y-%m-%d"),
            round(row_d["sp_close"], 2),
            round(row_d["MA200"], 2),
            round(row_d["deviation"], 2),
            round(row_d["vix"], 1) if not np.isnan(row_d["vix"]) else "",
            row_d["regime"],
            int(row_d["score"]),
            int(row_d["dev_score"]),
            int(row_d["vix_score"]),
            int(row_d["dir_score"]),
            row_d["signal_level"],
        ])
    for i, w in enumerate([13,9,9,9,7,10,6,7,6,7,14], 1):
        ws3.column_dimensions[get_column_letter(i)].width = w

    wb.save(OUTPUT_FILE)
    print(f"Excel 已保存：{OUTPUT_FILE}")


# ── 入口 ───────────────────────────────────────────────────────────────

def main():
    df = load_data()
    df = calc_regime(df)
    df = calc_scores(df)

    all_results = {}
    LEVELS = ["★★★", "★★ ", "★  "]
    for lv in LEVELS:
        for h in HOLD_DAYS:
            trades = backtest(df, lv, h)
            s = summarize(trades)
            key = (lv.strip(), h)
            all_results[key] = s
            # 保存 ★★★ 30日明细供 Excel 和逐年分析
            if lv == "★★★" and h == 30:
                all_results[("★★★", 30, "trades")] = trades

    print_results(df, all_results)
    save_excel(df, all_results)
    node_done()


def node_done():
    import subprocess
    subprocess.run(
        ["node", "/Users/10026259/claude-manager/cli.js",
         "done", "task_1775126232839_c5x2", "综合信号回测完成"],
        capture_output=True
    )


if __name__ == "__main__":
    main()
