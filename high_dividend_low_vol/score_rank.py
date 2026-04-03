#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
读取候选股数据，计算评分并排序输出
同时将排序结果写回 Excel 的新 Sheet「评分排名」
"""
import os
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "高股息低波动模型.xlsx")
RFR  = 4.0    # 无风险利率（与参数设置默认值一致）
SPREAD_MIN = 2.0

# ─── 候选股原始数据（与 populate_stocks_v2.py 完全一致）────────────────────
TAX = {"港本地":0.0,"H股":10.0,"A股":10.0,"美股":30.0}
STOCKS = [
    ("HK:0005","汇丰控股",     "港本地", 7.2,  4,  2.0,  48, 1.50, 22,0.80, 11,  73, 2,"N","N","银行","Y","N", 16.1, 2.1,1.7),
    ("HK:0011","恒生银行",     "港本地", 6.8, 15,  0.5,  72, 1.30, 18,0.70, 14,  78, 2,"N","N","银行","Y","N", 18.5, 1.8,2.0),
    ("HK:6823","香港电讯",     "港本地", 8.5, 11,  0.0,  88, 1.05, 14,0.48, 22,  68, 1,"N","N","电信","N","N", None,None,None),
    ("HK:0823","领展房产基金", "港本地", 6.5, 16,  4.0,  94, 1.08, 21,0.68,  9,  32, 2,"N","N","REITs","N","N",None,None,None),
    ("HK:0006","电能实业",     "港本地", 7.8, 22,  2.5,  98, 1.02, 15,0.44,  9,  22, 1,"N","N","公用事业","N","N",None,None,None),
    ("HK:0003","中华煤气",     "港本地", 4.5, 30,  4.0,  65, 0.98, 18,0.50, 12,  40, 2,"N","N","公用事业","N","N",None,None,None),
    ("HK:1038","长江基建集团", "港本地", 5.5, 26,  4.5,  58, 1.35, 16,0.48,  8,  26, 2,"N","N","基础设施","N","N",None,None,None),
    ("HK:0778","置富产业信托", "港本地", 7.5, 13,  1.0,  94, 1.02, 22,0.65,  7,  30, 1,"N","N","REITs","N","N",None,None,None),
    ("HK:0941","中国移动",     "H股",   7.5, 20, 12.0,  68, 1.40, 18,0.58, 12,  15, 3,"N","N","电信","N","N",None,None,None),
    ("HK:1398","工商银行H",    "H股",   7.8, 16,  5.5,  30, None, 20,0.75, 12,  93, 1,"N","N","银行","Y","N", 14.5, 1.4,1.6),
    ("HK:0939","建设银行H",    "H股",   7.5, 16,  5.5,  30, None, 20,0.72, 12,  93, 1,"N","N","银行","Y","N", 15.0, 1.4,1.6),
    ("HK:3968","招商银行H",    "H股",   5.5, 16,  8.0,  33, None, 25,0.85, 16,  91, 1,"N","N","银行","Y","N", 16.0, 1.0,2.0),
    ("HK:1088","中国神华H",    "H股",   9.5, 16, 18.0,  65, 1.35, 26,0.72, 18,  26, 2,"N","N","煤炭能源","N","Y",None,None,None),
    ("HK:0728","中国电信H",    "H股",   5.5, 15,  7.0,  58, 1.12, 20,0.65,  8,  35, 3,"N","N","电信","N","N",None,None,None),
    ("HK:2328","中国财险",     "H股",   5.8, 15,  5.0,  35, None, 22,0.72, 12,  75, 2,"N","N","保险","Y","N", 23.3,None,None),
    ("SH:600900","长江电力",   "A股",   4.5, 22,  7.0,  72, 1.12, 17,0.48, 15,  55, 3,"N","N","电力","N","N",None,None,None),
    ("SH:601088","中国神华A",  "A股",   8.8, 16, 18.0,  65, 1.35, 26,0.72, 18,  26, 2,"N","N","煤炭能源","N","Y",None,None,None),
    ("SH:601225","陕西煤业",   "A股",   8.5, 11, 22.0,  60, 1.40, 28,0.82, 25,  36, 2,"N","N","煤炭能源","N","Y",None,None,None),
    ("SH:600377","宁沪高速",   "A股",   6.8, 22,  4.0,  75, 1.15, 18,0.52, 12,  30, 2,"N","N","高速公路","N","N",None,None,None),
    ("SH:601398","工商银行A",  "A股",   6.5, 16,  5.5,  30, None, 18,0.72, 12,  93, 1,"N","N","银行","Y","N", 14.5, 1.4,1.6),
    ("SH:601288","农业银行A",  "A股",   6.2, 16,  5.0,  30, None, 18,0.70, 10,  93, 1,"N","N","银行","Y","N", 14.0, 1.4,1.6),
    ("SH:601006","大秦铁路",   "A股",   5.8, 16,  3.0,  70, 1.10, 18,0.55, 10,  45, 1,"N","N","交通运输","N","N",None,None,None),
    ("SH:600011","华能国际A",  "A股",   4.8, 12,  3.0,  50, 1.02, 28,0.88,  8,  68, 1,"N","N","电力","N","N",None,None,None),
    ("SH:600012","皖通高速",   "A股",   6.5, 16,  3.5,  70, 1.12, 20,0.55, 10,  32, 2,"N","N","高速公路","N","N",None,None,None),
    ("SH:600036","招商银行A",  "A股",   5.2, 16,  8.0,  33, None, 25,0.85, 16,  91, 1,"N","N","银行","Y","N", 16.0, 1.0,2.0),
    ("US:VZ",  "Verizon",       "美股",  6.8, 17,  2.0,  55, 1.22, 17,0.38, 20,  65, 1,"N","N","电信","N","N",None,None,None),
    ("US:MO",  "Altria Group",  "美股",  8.5, 15,  4.0,  80, 1.08, 22,0.55,None,None,3,"N","N","烟草消费","N","N",None,None,None),
    ("US:O",   "Realty Income", "美股",  5.8, 25,  3.0,  74, 1.10, 20,0.60,  5,  50, 3,"N","N","REITs","N","N",None,None,None),
    ("US:T",   "AT&T",          "美股",  5.5,  3, -5.0,  55, 1.12, 20,0.45, 18,  65, 1,"Y","N","电信","N","N",None,None,None),
    ("US:PM",  "Philip Morris", "美股",  5.5, 15,  3.0, 100, 1.05, 20,0.55,None,None,3,"N","N","烟草消费","N","N",None,None,None),
]

# ─── 评分函数 ─────────────────────────────────────────────────────────────
def score_yield(at_yield):
    if at_yield is None or at_yield < 3: return 0
    if at_yield >= 7:  return 35
    if at_yield >= 6:  return 30
    if at_yield >= 5:  return 25
    if at_yield >= 4:  return 18
    return 10

def score_stability(consec, cagr, payout, fcf):
    s = 0
    if consec is not None:
        s += 10 if consec>=10 else 7 if consec>=5 else 4 if consec>=3 else 0
    if cagr is not None:
        s += 8 if cagr>=5 else 5 if cagr>=0 else 0
    if payout is not None:
        s += 7 if 30<=payout<=70 else 4 if payout<=85 else 1
    if fcf is not None:
        s += 5 if fcf>=1.2 else 3 if fcf>=1.0 else 0
    return s

def score_volatility(vol, beta):
    sv = 0
    if vol is not None:
        sv += 12 if vol<15 else 9 if vol<20 else 5 if vol<30 else 0
    sb = 0
    if beta is not None:
        sb += 8 if beta<0.6 else 6 if beta<0.8 else 3 if beta<1.0 else 0
    return sv + sb

def score_quality(roe, lev, growth, is_fin, car, npl):
    s_roe = 0
    if roe is not None:
        s_roe = 5 if roe>=15 else 3 if roe>=10 else 1 if roe>=5 else 0
    if is_fin == "Y":
        s_lev = (5 if car>=15 else 3 if car>=12 else 1 if car>=10 else 0) if car else 0
        s_grow = (5 if npl<=0.8 else 3 if npl<=1.5 else 1 if npl<=2.5 else 0) if npl else 0
    else:
        s_lev  = (5 if lev<40 else 3 if lev<60 else 1 if lev<75 else 0) if lev is not None else 0
        s_grow = (5 if growth>=3 else 3 if growth>=2 else 1 if growth>=1 else 0) if growth is not None else 0
    return s_roe + s_lev + s_grow

def blacklist(at_yield, vol, fcf, divcut, loss):
    if at_yield < 3:               return "税后股息率<3%"
    if at_yield - RFR < SPREAD_MIN: return f"超额利差{at_yield-RFR:+.2f}%"
    if vol > 40:                    return "波动率>40%"
    if fcf is not None and fcf<0.8: return "FCF<0.8x"
    if divcut == "Y":               return "股息削减记录"
    if loss == "Y":                 return "亏损/ST"
    return None   # 通过

# ─── 计算所有股票得分 ─────────────────────────────────────────────────────
results = []
for s in STOCKS:
    code,name,mkt = s[0],s[1],s[2]
    pre_y,consec,cagr5,payout,fcf = s[3],s[4],s[5],s[6],s[7]
    vol,beta,roe,lev,growth        = s[8],s[9],s[10],s[11],s[12]
    divcut,loss                    = s[13],s[14]
    sector,is_fin,is_cyc           = s[15],s[16],s[17]
    car,npl,nim                    = s[18],s[19],s[20]

    at_yield = round(pre_y * (1 - TAX[mkt]/100), 2)
    spread   = round(at_yield - RFR, 2)

    bl_reason = blacklist(at_yield, vol, fcf, divcut, loss)
    passed    = bl_reason is None

    sy = score_yield(at_yield)
    ss = score_stability(consec, cagr5, payout, fcf)
    sv = score_volatility(vol, beta)
    sq = score_quality(roe, lev, growth, is_fin, car, npl)
    total = sy + ss + sv + sq

    results.append(dict(
        code=code, name=name, mkt=mkt, sector=sector,
        is_fin=is_fin, is_cyc=is_cyc,
        pre_y=pre_y, at_yield=at_yield, spread=spread,
        vol=vol, beta=beta,
        sy=sy, ss=ss, sv=sv, sq=sq, total=total,
        passed=passed, bl_reason=bl_reason,
        car=car, npl=npl, nim=nim,
    ))

passed_list = sorted([r for r in results if r["passed"]],     key=lambda x:-x["total"])
failed_list = sorted([r for r in results if not r["passed"]], key=lambda x:-x["total"])
all_ranked  = passed_list + failed_list

# ─── 终端输出 ─────────────────────────────────────────────────────────────
def bar(v, mx=100, w=20):
    n = round(v/mx*w)
    return "█"*n + "░"*(w-n)

print("\n" + "═"*100)
print("  高股息低波动候选股 评分排名（无风险利率 4.0%，超额利差门槛 2.0%）")
print("═"*100)
print(f"  {'排'} {'代码':<14} {'名称':<12} {'市场':<4} {'行业':<6} "
      f"{'税后%':>5} {'利差':>5} "
      f"{'收益(35)':>8} {'稳定(30)':>8} {'波动(20)':>8} {'质量(15)':>8} "
      f"{'合计':>6}  {'状态'}")
print("─"*100)

rank = 1
for i, r in enumerate(all_ranked):
    tag  = f"{rank:2d}" if r["passed"] else "  "
    flag = ""
    if r["is_cyc"]=="Y": flag += "⚡周期"
    if r["is_fin"]=="Y": flag += "🏦银行"
    status = "✅" if r["passed"] else f"❌ {r['bl_reason']}"
    print(f"  {tag} {r['code']:<14} {r['name']:<12} {r['mkt']:<4} {r['sector']:<6} "
          f"{r['at_yield']:>5.2f} {r['spread']:>+5.2f} "
          f"{r['sy']:>8} {r['ss']:>8} {r['sv']:>8} {r['sq']:>8} "
          f"{r['total']:>6.1f}  {status} {flag}")
    if r["passed"]:
        rank += 1

print("─"*100)
print(f"\n  通过: {len(passed_list)}只  |  排除: {len(failed_list)}只\n")

# ─── 子项详细拆解（通过的股票）────────────────────────────────────────────
print("═"*100)
print("  通过股票 — 子项得分拆解")
print("═"*100)
SUB_HEADERS = ["连续(10)","CAGR(8)","派息率(7)","FCF(5)","波动率(12)","Beta(8)","ROE(5)","杠杆/CAR(5)","增速/NPL(5)"]
print(f"  {'排'} {'代码':<14} {'名称':<12} | "
      f"{'连续':>5} {'CAGR':>5} {'派息率':>5} {'FCF':>5} | "
      f"{'波动率':>5} {'Beta':>5} | "
      f"{'ROE':>5} {'杠杆/CAR':>6} {'增速/NPL':>6}")
print("─"*100)
for i, r in enumerate(passed_list):
    code,name,mkt = r["code"],r["name"],r["mkt"]
    s   = next(x for x in STOCKS if x[0]==code)
    pre_y,consec,cagr5,payout,fcf = s[3],s[4],s[5],s[6],s[7]
    vol,beta,roe,lev,growth        = s[8],s[9],s[10],s[11],s[12]
    is_fin,car,npl                 = s[16],s[18],s[19]

    at = round(pre_y*(1-TAX[mkt]/100),2)
    # 子项
    sc = 10 if consec>=10 else 7 if consec>=5 else 4 if consec>=3 else 0
    sg = 8 if cagr5>=5 else 5 if cagr5>=0 else 0
    sp = 7 if 30<=payout<=70 else 4 if payout<=85 else 1
    sf = (5 if fcf>=1.2 else 3 if fcf>=1.0 else 0) if fcf else 0
    sv = 12 if vol<15 else 9 if vol<20 else 5 if vol<30 else 0
    sb = 8 if beta<0.6 else 6 if beta<0.8 else 3 if beta<1.0 else 0
    sr = (5 if roe>=15 else 3 if roe>=10 else 1 if roe>=5 else 0) if roe else 0
    if is_fin=="Y":
        sl = (5 if car>=15 else 3 if car>=12 else 1 if car>=10 else 0) if car else 0
        sn = (5 if npl<=0.8 else 3 if npl<=1.5 else 1 if npl<=2.5 else 0) if npl else 0
    else:
        sl = (5 if lev<40 else 3 if lev<60 else 1 if lev<75 else 0) if lev else 0
        sn = (5 if growth>=3 else 3 if growth>=2 else 1 if growth>=1 else 0) if growth else 0

    print(f"  {i+1:2d} {code:<14} {name:<12} | "
          f"{sc:>5} {sg:>5} {sp:>5} {sf:>5} | "
          f"{sv:>5} {sb:>5} | "
          f"{sr:>5} {sl:>6} {sn:>6}")

# ─── 写入 Excel 新 Sheet ──────────────────────────────────────────────────
def fill(c):  return PatternFill("solid", fgColor=c)
def fnt(bold=False, color="000000", size=10):
    return Font(bold=bold, color=color, size=size, name="微软雅黑")
def aln(h="center", v="center", wrap=False):
    return Alignment(horizontal=h, vertical=v, wrap_text=wrap)
def brd():
    s = Side(style="thin", color="BFBFBF")
    return Border(left=s, right=s, top=s, bottom=s)

wb = openpyxl.load_workbook(PATH)
# 删除旧版排名 sheet（若有）
if "评分排名" in wb.sheetnames:
    del wb["评分排名"]
ws = wb.create_sheet("评分排名")
ws.sheet_view.showGridLines = False

COL_W = [5,14,14,7,10,8,8,8,9,9,9,9,9,12,30]
for i,w in enumerate(COL_W,1):
    ws.column_dimensions[ws.cell(1,i).column_letter].width = w

# 标题行
ws.merge_cells("A1:O1")
c = ws["A1"]
c.value = f"评分排名  ─  无风险利率 {RFR}%，超额利差门槛 {SPREAD_MIN}%（数据截至 2026-03）"
c.fill = fill("1F3864")
c.font = Font(bold=True, color="FFFFFF", size=13, name="微软雅黑")
c.alignment = aln()
c.border = brd()
ws.row_dimensions[1].height = 26

# 列标题
HDRS = ["排名","代码","名称","市场","行业","税后%","超额利差",
        "收益(35)","稳定(30)","波动(20)","质量(15)","合计(100)",
        "金融","周期","排除原因/备注"]
HDR_COLORS = ["1F3864"]*7 + ["375623"]*5 + ["2E75B6","ED7D31","C00000"]
for j,(h,bg) in enumerate(zip(HDRS,HDR_COLORS),1):
    c = ws.cell(2,j,h)
    c.fill = fill(bg); c.font = fnt(True,"FFFFFF",9)
    c.alignment = aln(wrap=True); c.border = brd()
ws.row_dimensions[2].height = 36

# 数据行
PASS_BG = ["E8F5E9","F1F8E9"]   # 通过：交替绿
FAIL_BG = ["FFF3E0","FBE9E7"]   # 排除：交替橙/红

pass_idx = 0
fail_idx = 0
for row_i, r in enumerate(all_ranked, 3):
    ws.row_dimensions[row_i].height = 18
    if r["passed"]:
        bg = PASS_BG[pass_idx % 2]; pass_idx += 1
        rank_disp = pass_idx
        status_txt = ""
    else:
        bg = FAIL_BG[fail_idx % 2]; fail_idx += 1
        rank_disp = ""
        status_txt = r["bl_reason"]

    # 综合得分色
    score_bg = bg
    if r["passed"]:
        score_bg = "43A047" if r["total"]>=75 else "66BB6A" if r["total"]>=60 else "A5D6A7"

    row_data = [
        (rank_disp,  "0",    "center", bg),
        (r["code"],  "@",    "center", bg),
        (r["name"],  "@",    "left",   bg),
        (r["mkt"],   "@",    "center", bg),
        (r["sector"],"@",    "center", bg),
        (r["at_yield"],"0.00","center",bg),
        (r["spread"], "+0.00","center",bg),
        (r["sy"],    "0",    "center", bg),
        (r["ss"],    "0",    "center", bg),
        (r["sv"],    "0",    "center", bg),
        (r["sq"],    "0",    "center", bg),
        (r["total"], "0.0",  "center", score_bg),
        (r["is_fin"],"@",    "center", bg),
        (r["is_cyc"],"@",    "center", bg),
        (status_txt, "@",    "left",   bg),
    ]
    for j,(v,nf,ha,cbg) in enumerate(row_data,1):
        cell = ws.cell(row_i, j, v)
        cell.fill = fill(cbg)
        cell.font = fnt(bold=(j==12 and r["passed"]),
                        color="FFFFFF" if j==12 and r["total"]>=75 and r["passed"] else "000000")
        cell.alignment = aln(h=ha)
        cell.border = brd()
        cell.number_format = nf

    # 超额利差颜色
    spread_cell = ws.cell(row_i, 7)
    if r["passed"]:
        spread_cell.font = fnt(color="006100" if r["spread"]>=3 else "1565C0")

# 分隔线：排除区
sep_row = 3 + len(passed_list)
ws.merge_cells(start_row=sep_row, start_column=1, end_row=sep_row, end_column=15)
c = ws.cell(sep_row, 1, f"─── 以下 {len(failed_list)} 只因黑名单被排除（仅供参考） ───")
c.fill = fill("EEEEEE")
c.font = fnt(bold=True, color="757575", size=10)
c.alignment = aln()
c.border = brd()
ws.row_dimensions[sep_row].height = 18

wb.save(PATH)
print(f"\n✅ 排名已写入 Excel Sheet「评分排名」：{PATH}")
