#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
回测 v2：策略组合 vs 恒生指数 Benchmark
三场景：① 不复投  ② 税后分红复投  ③ 恒生指数 (^HSI 价格 + 2800.HK 全收益)
"""
import warnings; warnings.filterwarnings("ignore")
import yfinance as yf
import pandas as pd
import datetime
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.utils import get_column_letter

PATH     = "/Users/10026259/Desktop/High Dividend Low Volatility Model/高股息低波动模型.xlsx"
END_DATE = datetime.date(2026, 3, 7)
PERIODS  = {"1年":1, "3年":3, "5年":5, "10年":10}

PORTFOLIO = [
    ("中国移动",     "0941.HK",   "H股",    10, 8.5),
    ("中国神华H",    "1088.HK",   "H股",    10, 5.0),
    ("中国神华A",    "601088.SS", "A股",    10, 5.0),
    ("陕西煤业",     "601225.SS", "A股",    10, 5.0),
    ("香港电讯",     "6823.HK",   "港本地",  0, 8.5),
    ("工商银行H",    "1398.HK",   "H股",    10, 8.5),
    ("宁沪高速",     "600377.SS", "A股",    10, 8.5),
    ("恒生银行",     "0011.HK",   "港本地",  0, 8.5),
    ("电能实业",     "0006.HK",   "港本地",  0, 8.5),
    ("建设银行H",    "0939.HK",   "H股",    10, 8.5),
    ("汇丰控股",     "0005.HK",   "港本地",  0, 8.5),
    ("置富产业信托", "0778.HK",   "港本地",  0, 8.5),
    ("领展房产基金", "0823.HK",   "港本地",  0, 8.5),
]

# ─── 数据获取 ──────────────────────────────────────────────────────────────
def fetch(ticker, start, end):
    """拉取历史数据，返回 DataFrame 或 None"""
    try:
        df = yf.Ticker(ticker).history(
            start=start.strftime("%Y-%m-%d"),
            end=(end + datetime.timedelta(days=5)).strftime("%Y-%m-%d"),
            actions=True, auto_adjust=False,
        )
        if df is None or df.empty: return None
        df.index = pd.to_datetime(df.index).tz_localize(None)
        df = df[(df.index >= pd.Timestamp(start)) &
                (df.index <= pd.Timestamp(end))].copy()
        return df if len(df) >= 5 else None
    except:
        return None

# ─── 场景 ① 不复投 ────────────────────────────────────────────────────────
def calc_no_dri(df, wht):
    P0, Pt = df["Close"].iloc[0], df["Close"].iloc[-1]
    if P0 <= 0: return None, None, None
    price_ret = (Pt - P0) / P0 * 100
    gross_div = df["Dividends"][df["Dividends"] > 0].sum() if "Dividends" in df else 0
    div_ret   = gross_div / P0 * 100 * (1 - wht/100)
    return round(price_ret,2), round(div_ret,2), round(price_ret+div_ret,2)

# ─── 场景 ② 分红复投 ──────────────────────────────────────────────────────
def calc_dri(df, wht):
    """税后分红复投：每次除息按当日收盘价买入额外份额"""
    P0 = df["Close"].iloc[0]
    if P0 <= 0: return None
    units = 1.0
    for _, row in df.iterrows():
        div = row.get("Dividends", 0)
        if div > 0 and not pd.isna(div):
            net_div  = div * (1 - wht/100)
            px       = row["Close"]
            if px > 0 and not pd.isna(px):
                units += units * net_div / px
    Pt      = df["Close"].iloc[-1]
    total   = (units * Pt - P0) / P0 * 100
    # 分离"复投额外收益" = DRI总收益 - 不复投总收益
    _, div_ret_nodri, nodri_total = calc_no_dri(df, wht)
    price_ret = (Pt - P0) / P0 * 100
    dri_extra = total - (nodri_total or 0)
    return round(total, 2), round(dri_extra, 2)

# ─── Benchmark ────────────────────────────────────────────────────────────
def calc_benchmark(ticker, start, end, wht=0):
    df = fetch(ticker, start, end)
    if df is None: return None, None, None
    P0, Pt = df["Close"].iloc[0], df["Close"].iloc[-1]
    price_ret = (Pt - P0) / P0 * 100
    gross_div = df["Dividends"][df["Dividends"] > 0].sum() if "Dividends" in df else 0
    div_ret   = gross_div / P0 * 100 * (1 - wht/100)
    return round(price_ret,2), round(div_ret,2), round(price_ret+div_ret,2)

# ─── 主逻辑 ───────────────────────────────────────────────────────────────
all_results = {}

for label, years in PERIODS.items():
    start = datetime.date(END_DATE.year-years, END_DATE.month, END_DATE.day)
    print(f"\n{'═'*72}")
    print(f"  [{label}]  {start} → {END_DATE}")
    print(f"{'═'*72}")

    stocks_data = {}
    w_nodri_price = w_nodri_div = w_dri_total = w_dri_extra = valid_w = 0.0

    for name, ticker, mkt, wht, weight in PORTFOLIO:
        df = fetch(ticker, start, END_DATE)
        if df is None:
            print(f"  ⚠ {name:<12} ({ticker:<12}) → 数据不足，跳过")
            stocks_data[name] = None
            continue

        pr, dr, nd_tot = calc_no_dri(df, wht)
        dri_tot, dri_ex = calc_dri(df, wht)

        tag = "⚡" if ticker in ("1088.HK","601088.SS","601225.SS") else "  "
        print(f"  {tag} {name:<12} | "
              f"不复投: 价格{pr:+6.1f}% 股息{dr:+5.1f}% 合计{nd_tot:+6.1f}%  |  "
              f"复投合计: {dri_tot:+6.1f}%  (+{dri_ex:.1f}%)")

        stocks_data[name] = dict(pr=pr, dr=dr, nd_tot=nd_tot,
                                 dri_tot=dri_tot, dri_ex=dri_ex, w=weight)
        w_nodri_price += pr    * weight/100
        w_nodri_div   += dr    * weight/100
        w_dri_total   += dri_tot * weight/100
        w_dri_extra   += dri_ex  * weight/100
        valid_w       += weight

    # 归一化（处理缺失股票）
    if valid_w > 0 and valid_w < 100:
        scale = 100 / valid_w
        w_nodri_price *= scale; w_nodri_div *= scale
        w_dri_total   *= scale; w_dri_extra *= scale

    # Benchmark: ^HSI (价格) + 2800.HK (全收益，0%预扣税对HK投资者)
    hsi_pr, _, _ = calc_benchmark("^HSI", start, END_DATE, wht=0)
    trk_pr, trk_dr, trk_tot = calc_benchmark("2800.HK", start, END_DATE, wht=0)

    nd_tot_port = w_nodri_price + w_nodri_div

    print(f"  {'─'*68}")
    print(f"  组合不复投:  价格{w_nodri_price:+6.2f}%  股息{w_nodri_div:+5.2f}%  合计{nd_tot_port:+6.2f}%")
    print(f"  组合复投:    合计{w_dri_total:+6.2f}%  (复投额外+{w_dri_extra:.2f}%)")
    print(f"  HSI 价格:    {hsi_pr:+6.2f}%" if hsi_pr else "  HSI 价格: N/A")
    print(f"  HSI盈富基金: 价格{trk_pr:+6.2f}%  股息{trk_dr:+5.2f}%  全收益{trk_tot:+6.2f}%"
          if trk_tot else "  盈富基金: N/A")

    all_results[label] = dict(
        nd_price = round(w_nodri_price, 2),
        nd_div   = round(w_nodri_div,   2),
        nd_total = round(nd_tot_port,   2),
        dri_total= round(w_dri_total,   2),
        dri_extra= round(w_dri_extra,   2),
        hsi_price= round(hsi_pr,2) if hsi_pr else None,
        trk_price= round(trk_pr,2) if trk_pr else None,
        trk_div  = round(trk_dr,2) if trk_dr else None,
        trk_total= round(trk_tot,2) if trk_tot else None,
        valid_w  = round(valid_w,1),
        stocks   = stocks_data,
    )

# ─── Excel 输出 ────────────────────────────────────────────────────────────
def fill(c):  return PatternFill("solid", fgColor=c)
def fnt(bold=False, color="000000", size=10):
    return Font(bold=bold, color=color, size=size, name="微软雅黑")
def aln(h="center", v="center", wrap=False):
    return Alignment(horizontal=h, vertical=v, wrap_text=wrap)
def brd():
    s = Side(style="thin", color="BFBFBF")
    return Border(left=s, right=s, top=s, bottom=s)
def pct_cell(ws, row, col, val, bg="FFFFFF", bold=False):
    c = ws.cell(row, col, None if val is None else val/100)
    c.fill = fill(bg); c.font = fnt(bold=bold, size=10,
        color=("006100" if (val or 0)>0 else "C00000" if (val or 0)<0 else "000000"))
    c.alignment = aln(); c.border = brd()
    c.number_format = "+0.0%;-0.0%" if val is not None else "@"
    if val is None: c.value = "N/A"

wb = openpyxl.load_workbook(PATH)
if "回测分析" in wb.sheetnames: del wb["回测分析"]
ws = wb.create_sheet("回测分析")
ws.sheet_view.showGridLines = False

for col, w in [("A",16),("B",11),("C",11),("D",11),("E",11),("F",11),
               ("G",11),("H",11),("I",11),("J",11),("K",11),("L",11),
               ("M",11),("N",11),("O",16)]:
    ws.column_dimensions[col].width = w

# ── 主标题 ──────────────────────────────────────────────────────────────
ws.merge_cells("A1:O1")
c = ws["A1"]
c.value = "回测分析 v2 — 策略组合 vs 恒生指数 Benchmark（不复投 / 税后复投对比）"
c.fill = fill("1F3864"); c.font = Font(bold=True,color="FFFFFF",size=13,name="微软雅黑")
c.alignment = aln(); c.border = brd()
ws.row_dimensions[1].height = 26

ws.merge_cells("A2:O2")
c = ws["A2"]
c.value = ("权重：周期股各5%，其余各8.5% ｜ 场景①不复投：税后股息存现金 ｜ "
           "场景②复投：税后股息按当日收盘价买入额外份额 ｜ "
           "Benchmark：^HSI价格指数 & 2800.HK盈富基金（全收益） ｜ "
           f"A股以人民币计，未做汇率调整 ｜ 截至 {END_DATE}")
c.fill = fill("FFF9C4"); c.font = fnt(size=9, color="5D4037")
c.alignment = aln(h="left"); c.border = brd()
ws.row_dimensions[2].height = 18

# ══════════════════════════════════════════════════════════════════════════
# 汇总对比表
# ══════════════════════════════════════════════════════════════════════════
r = 4
# 区块标题
ws.merge_cells(f"A{r}:O{r}")
c = ws.cell(r, 1, "组合 vs Benchmark 汇总对比")
c.fill = fill("1F3864"); c.font = fnt(True,"FFFFFF",11)
c.alignment = aln(); c.border = brd()
ws.row_dimensions[r].height = 22; r += 1

# 双行表头
P_LABELS = list(PERIODS.keys())  # ["1年","3年","5年","10年"]

# 行1：大分组
merge_hdr = [
    (1,1,"指标"),
    (2,4,"策略组合 — 不复投"),
    (6,8,"策略组合 — 税后复投"),
    (9,11,"Benchmark: ^HSI"),
    (12,15,"Benchmark: 2800.HK 盈富基金"),
]
BG_GROUPS = ["1F3864","2E4057","1B5E20","1A237E","4A148C"]
for sc,ec,text,bg in [(s,e,t,b) for (s,e,t),b in zip([(x[0],x[1],x[2]) for x in merge_hdr],BG_GROUPS)]:
    if ec > sc:
        ws.merge_cells(start_row=r,start_column=sc,end_row=r,end_column=ec)
    c = ws.cell(r,sc,text)
    c.fill=fill(bg); c.font=fnt(True,"FFFFFF",9); c.alignment=aln(); c.border=brd()
ws.row_dimensions[r].height = 20; r += 1

# 行2：子列名
sub_hdrs = ["区间"]
# 策略不复投：4列
sub_hdrs += ["价格收益","税后股息","合计","年化"]
# 策略复投：3列
sub_hdrs += ["合计","年化","复投额外"]
# HSI价格：3列
sub_hdrs += ["价格收益","年化","超/落后①"]
# 2800.HK：4列
sub_hdrs += ["价格","股息","合计","超/落后①"]
sub_bgs = ["37474F"] + ["0D47A1","1B5E20","2E4057","37474F"] * 1 + \
          ["0D47A1","2E4057","37474F"] + \
          ["1A237E","37474F","C62828"] + \
          ["4A148C","4A148C","4A148C","C62828"]
# just use uniform bg per group
sub_bgs = (["37474F"] +
           ["0D47A1","1B5E20","2E4057","37474F"] +
           ["1B5E20","37474F","E65100"] +
           ["1A237E","37474F","B71C1C"] +
           ["4A148C","4A148C","4A148C","B71C1C"])
for j,(h,bg) in enumerate(zip(sub_hdrs,sub_bgs),1):
    c = ws.cell(r,j,h); c.fill=fill(bg); c.font=fnt(True,"FFFFFF",9)
    c.alignment=aln(wrap=True); c.border=brd()
ws.row_dimensions[r].height = 36; r += 1

hdr_row = r  # 数据从这里开始

def ann(cum_pct, years):
    """年化收益率"""
    if cum_pct is None: return None
    return round(((1 + cum_pct/100)**(1/years) - 1)*100, 2)

for p_label, years in PERIODS.items():
    d = all_results[p_label]
    bg = "E8F5E9" if years % 2 == 0 else "FFFFFF"

    # 超/落后 = 策略不复投合计 - 基准合计
    beat_hsi  = (round(d["nd_total"] - d["hsi_price"],  2)
                 if d["hsi_price"]  is not None else None)
    beat_trk  = (round(d["nd_total"] - d["trk_total"],  2)
                 if d["trk_total"]  is not None else None)

    cells = [
        (1,  p_label,              "@",   "center", "37474F", True, "FFFFFF"),
        # 策略不复投
        (2,  d["nd_price"]/100,    "+0.0%;-0.0%", "center", bg, False, "000000"),
        (3,  d["nd_div"]/100,      "+0.0%;-0.0%", "center", bg, False, "000000"),
        (4,  d["nd_total"]/100,    "+0.0%;-0.0%", "center", "D4EDDA", True, "000000"),
        (5,  ann(d["nd_total"],years)/100 if ann(d["nd_total"],years) else None,
             "+0.0%;-0.0%","center",bg,False,"000000"),
        # 策略复投
        (6,  d["dri_total"]/100,   "+0.0%;-0.0%", "center", "C8E6C9", True,  "000000"),
        (7,  ann(d["dri_total"],years)/100 if ann(d["dri_total"],years) else None,
             "+0.0%;-0.0%","center",bg,False,"000000"),
        (8,  d["dri_extra"]/100,   "+0.0%;-0.0%", "center", "FFF9C4",False,"000000"),
        # HSI价格
        (9,  d["hsi_price"]/100 if d["hsi_price"] else None,
             "+0.0%;-0.0%","center",bg,False,"000000"),
        (10, ann(d["hsi_price"],years)/100 if d["hsi_price"] else None,
             "+0.0%;-0.0%","center",bg,False,"000000"),
        (11, beat_hsi/100 if beat_hsi is not None else None,
             "+0.0%;-0.0%","center",
             "FFCDD2" if (beat_hsi or 0)<0 else "C8E6C9",True,"000000"),
        # 2800.HK
        (12, d["trk_price"]/100 if d["trk_price"] else None,
             "+0.0%;-0.0%","center",bg,False,"000000"),
        (13, d["trk_div"]/100 if d["trk_div"] else None,
             "+0.0%;-0.0%","center",bg,False,"000000"),
        (14, d["trk_total"]/100 if d["trk_total"] else None,
             "+0.0%;-0.0%","center","EDE7F6",True,"000000"),
        (15, beat_trk/100 if beat_trk is not None else None,
             "+0.0%;-0.0%","center",
             "FFCDD2" if (beat_trk or 0)<0 else "C8E6C9",True,"000000"),
    ]
    for col,val,nf,ha,bg_c,bold,fg in cells:
        c = ws.cell(r,col,val)
        c.fill=fill(bg_c); c.number_format=nf
        c.font=fnt(bold=bold,size=10,
                   color=("006100" if isinstance(val,float) and val>0 and bold else
                          "C00000" if isinstance(val,float) and val<0 else fg))
        c.alignment=aln(h=ha); c.border=brd()
        if val is None: c.value="N/A"; c.number_format="@"
    ws.row_dimensions[r].height = 22; r += 1

# ══════════════════════════════════════════════════════════════════════════
# 逐股明细（含复投对比）
# ══════════════════════════════════════════════════════════════════════════
r += 1
ws.merge_cells(f"A{r}:O{r}")
c = ws.cell(r,1,"逐股明细：不复投 vs 税后复投 各区间")
c.fill=fill("374151"); c.font=fnt(True,"FFFFFF",11)
c.alignment=aln(); c.border=brd(); ws.row_dimensions[r].height=20; r+=1

# 明细列头
det_hdr = ["名称","权重%"]
for p in P_LABELS:
    det_hdr += [f"{p}不复投", f"{p}复投", f"{p}复投额外"]
det_bgs_h = ["1F3864","1F3864"]
for _ in P_LABELS: det_bgs_h += ["2E75B6","375623","E65100"]
for j,(h,bg) in enumerate(zip(det_hdr,det_bgs_h),1):
    c = ws.cell(r,j,h); c.fill=fill(bg); c.font=fnt(True,"FFFFFF",9)
    c.alignment=aln(wrap=True); c.border=brd()
ws.row_dimensions[r].height=36; r+=1

for si,(name,ticker,mkt,wht,weight) in enumerate(PORTFOLIO):
    is_cyc = ticker in ("1088.HK","601088.SS","601225.SS")
    rbg = "FFF3E0" if is_cyc else ("F9FAFB" if si%2==0 else "FFFFFF")
    ws.cell(r,1,name).fill=fill(rbg); ws.cell(r,1).font=fnt(size=10)
    ws.cell(r,1).alignment=aln(h="left"); ws.cell(r,1).border=brd()
    ws.cell(r,2,weight).fill=fill(rbg); ws.cell(r,2).font=fnt(size=10)
    ws.cell(r,2).alignment=aln(); ws.cell(r,2).border=brd()
    ws.cell(r,2).number_format="0.0"
    for pi,p_label in enumerate(P_LABELS):
        d = all_results[p_label]["stocks"].get(name)
        col_base = 3 + pi*3
        if d:
            for k,(key,bg_v) in enumerate([("nd_tot","DDEEFF"),("dri_tot","E2EFDA"),("dri_ex","FFF9C4")]):
                val = d.get(key)
                c = ws.cell(r,col_base+k,val/100 if val else None)
                c.fill=fill(bg_v if val else "F5F5F5")
                c.font=fnt(size=10,
                    color="006100" if (val or 0)>0 and k<2 else
                          "C00000" if (val or 0)<0 else
                          "E65100" if k==2 else "000000")
                c.alignment=aln(); c.border=brd()
                c.number_format="+0.0%;-0.0%" if val else "@"
                if val is None: c.value="N/A"
        else:
            for k in range(3):
                c=ws.cell(r,col_base+k,"—"); c.fill=fill("EEEEEE")
                c.font=fnt(size=9,color="999999"); c.alignment=aln(); c.border=brd()
    ws.row_dimensions[r].height=18; r+=1

# ══════════════════════════════════════════════════════════════════════════
# 图表数据区
# ══════════════════════════════════════════════════════════════════════════
r += 2
chart_start = r
ws.merge_cells(f"A{r}:H{r}")
ws.cell(r,1,"图表数据（供图表引用）").fill=fill("ECEFF1")
ws.cell(r,1).font=fnt(True,"546E7A",10); ws.cell(r,1).alignment=aln()
ws.cell(r,1).border=brd(); r+=1

# 表头
chart_hdrs = ["区间","不复投:价格%","不复投:股息%","不复投:合计%",
              "复投:合计%","复投额外%","HSI价格%","HSI盈富全收益%"]
chart_bgs  = ["37474F","2E75B6","375623","2E4057","1B5E20","E65100","1A237E","4A148C"]
for j,(h,bg) in enumerate(zip(chart_hdrs,chart_bgs),1):
    c=ws.cell(r,j,h); c.fill=fill(bg); c.font=fnt(True,"FFFFFF",9)
    c.alignment=aln(wrap=True); c.border=brd()
ws.row_dimensions[r].height=36; r+=1

chart_data_start = r
for p_label, years in PERIODS.items():
    d = all_results[p_label]
    row_vals = [p_label,
                d["nd_price"]/100, d["nd_div"]/100, d["nd_total"]/100,
                d["dri_total"]/100, d["dri_extra"]/100,
                d["hsi_price"]/100 if d["hsi_price"] else None,
                d["trk_total"]/100 if d["trk_total"] else None]
    bg = "F5F5F5" if years%2==0 else "FFFFFF"
    for j,val in enumerate(row_vals,1):
        c=ws.cell(r,j,val); c.fill=fill(bg); c.font=fnt(size=10)
        c.alignment=aln(); c.border=brd()
        if j>1 and val is not None: c.number_format="+0.0%;-0.0%"
        if val is None: c.value="N/A"
    r+=1
chart_data_end = r-1

# ══════════════════════════════════════════════════════════════════════════
# 图表 1：堆叠柱 — 不复投分解 + 复投合计 + 两个Benchmark
# ══════════════════════════════════════════════════════════════════════════
cats = Reference(ws, min_col=1, min_row=chart_data_start, max_row=chart_data_end)

chart1 = BarChart()
chart1.type     = "col"
chart1.grouping = "clustered"
chart1.title    = "累计收益对比：策略 vs 恒生指数 Benchmark"
chart1.y_axis.title = "累计收益率"
chart1.x_axis.title = "回测区间"
chart1.width = 24; chart1.height = 15
chart1.y_axis.numFmt = "0%"
chart1.y_axis.crosses = "min"

# 各 series
series_defs = [
    (3, "不复投合计",    "2E75B6"),
    (5, "税后复投合计",  "43A047"),
    (7, "HSI价格",      "9E9E9E"),
    (8, "盈富基金全收益","7B1FA2"),
]
for col, title, color in series_defs:
    data = Reference(ws, min_col=col, min_row=chart_data_start-1, max_row=chart_data_end)
    chart1.add_data(data, titles_from_data=True)
    idx = len(chart1.series)-1
    chart1.series[idx].graphicalProperties.solidFill = color
    chart1.series[idx].graphicalProperties.line.solidFill = color
chart1.set_categories(cats)
ws.add_chart(chart1, f"A{chart_data_end+2}")

# ══════════════════════════════════════════════════════════════════════════
# 图表 2：堆叠柱 — 不复投(价格+股息+复投额外) 拆分对比 HSI
# ══════════════════════════════════════════════════════════════════════════
chart2 = BarChart()
chart2.type     = "col"
chart2.grouping = "stacked"
chart2.title    = "收益来源分解：价格 + 股息 + 复投额外 收益"
chart2.y_axis.title = "累计收益率"
chart2.x_axis.title = "回测区间"
chart2.width = 24; chart2.height = 15
chart2.y_axis.numFmt = "0%"
chart2.y_axis.crosses = "min"

stack_defs = [
    (2, "价格收益",  "2196F3"),
    (3, "税后股息",  "4CAF50"),
    (6, "复投额外",  "FF9800"),
]
for col, title, color in stack_defs:
    data = Reference(ws, min_col=col, min_row=chart_data_start-1, max_row=chart_data_end)
    chart2.add_data(data, titles_from_data=True)
    idx = len(chart2.series)-1
    chart2.series[idx].graphicalProperties.solidFill = color
    chart2.series[idx].graphicalProperties.line.solidFill = color
chart2.set_categories(cats)
ws.add_chart(chart2, f"M{chart_data_end+2}")

wb.save(PATH)
print(f"\n✅ 回测分析已写入 Excel  →  {PATH}")
print("\n" + "═"*72)
print("  汇总结论")
print("═"*72)
for p_label, years in PERIODS.items():
    d = all_results[p_label]
    beat = (round(d["nd_total"]-(d["trk_total"] or 0),1)
            if d["trk_total"] else None)
    extra = d["dri_total"] - d["nd_total"]
    print(f"  {p_label:<5} 不复投{d['nd_total']:+6.1f}%  "
          f"复投{d['dri_total']:+6.1f}% (复投多{extra:+.1f}%)  "
          f"HSI价格{d['hsi_price']:+6.1f}%  "
          f"盈富{(d['trk_total'] or 0):+6.1f}%  "
          f"超/落后盈富: {beat:+.1f}%" if beat is not None
          else f"  {p_label:<5} 不复投{d['nd_total']:+6.1f}%  复投{d['dri_total']:+6.1f}%")
