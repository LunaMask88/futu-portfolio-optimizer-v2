#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
高股息低波动模型 v2 — 含风险改进
新增：无风险利率利差过滤 / 银行专项评分 / 周期股上限 / 参数设置表
"""

import os
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter, column_index_from_string
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.formatting.rule import CellIsRule, FormulaRule, ColorScaleRule

OUTPUT   = os.path.join(os.path.dirname(os.path.abspath(__file__)), "高股息低波动模型.xlsx")
START_ROW = 3
DATA_ROWS = 50

# ── 颜色 ─────────────────────────────────────────────────────────────────────
C = dict(
    NAVY="1F3864", WHITE="FFFFFF",
    YELLOW="FFF2CC", LBLUE="DDEEFF", LGREEN="E2EFDA", ORANGE="FCE4D6",
    TEAL="2E75B6",  AMBER="ED7D31", DKGREEN="375623", DKGRAY="404040",
    RED="C00000",   PINK="FFE0E0",  ALTROW="F9FAFB",
    PURPLE="7030A0",  # 新增：参数/银行专项区块色
    DKBLUE="243F60", # 新增：周期股区块
)

def fill(c):   return PatternFill("solid", fgColor=c)
def font(bold=False, color="000000", size=10):
    return Font(bold=bold, color=color, size=size, name="微软雅黑")
def align(h="center", v="center", wrap=False):
    return Alignment(horizontal=h, vertical=v, wrap_text=wrap)
def brd():
    s = Side(style="thin", color="BFBFBF")
    return Border(left=s, right=s, top=s, bottom=s)
def ci(letter):   return column_index_from_string(letter)
def cl(n):        return get_column_letter(n)

wb = openpyxl.Workbook()

# ════════════════════════════════════════════════════════════════════════════
# Sheet 0: 参数设置  （必须先建，供其他 sheet 引用）
# ════════════════════════════════════════════════════════════════════════════
wsp = wb.active
wsp.title = "参数设置"
wsp.sheet_view.showGridLines = False
for col, w in [("A",28),("B",16),("C",40)]:
    wsp.column_dimensions[col].width = w

# 标题
wsp.merge_cells("A1:C1")
c = wsp["A1"]
c.value = "模型参数设置  ─  修改黄色单元格"
c.fill, c.font, c.alignment, c.border = fill(C["NAVY"]), font(True,C["WHITE"],13), align(), brd()
wsp.row_dimensions[1].height = 26

params = [
    # (label, default_value, unit, description)
    ("无风险利率参考（港元）",  4.0, "%",
     "港元活期 / 短期国债收益率。低于此利率+2% 的标的将触发黑名单"),
    ("周期股仓位上限",         15.0, "%",
     "煤炭/能源等周期股合计目标仓位不得超过此值"),
    ("单只银行/保险仓位上限",   8.0, "%",
     "单只金融股目标仓位上限"),
    ("超额利差最低要求",        2.0, "%",
     "税后股息率须超过无风险利率的最小幅度（已内置于黑名单公式）"),
]
for i, (label, val, unit, desc) in enumerate(params):
    r = i + 2
    wsp.row_dimensions[r].height = 22
    for col, v, bg, ha in [
        (1, label,  "F2F2F2", "left"),
        (2, val,    C["YELLOW"], "center"),
        (3, f"({unit}) {desc}", "FAFAFA", "left"),
    ]:
        cell = wsp.cell(r, col, v)
        cell.fill, cell.font, cell.alignment, cell.border = (
            fill(bg), font(size=10), align(h=ha), brd())
    wsp.cell(r, 2).number_format = "0.0"

# ════════════════════════════════════════════════════════════════════════════
# Sheet 1: 候选股评分
# ════════════════════════════════════════════════════════════════════════════
ws = wb.create_sheet("候选股评分")
ws.freeze_panes = "E3"
ws.sheet_view.showGridLines = False

LAST = START_ROW + DATA_ROWS - 1  # 最后数据行

# ── 列宽 ──────────────────────────────────────────────────────────────────
col_widths = {
    "A":5,"B":12,"C":16,"D":10,"E":13,"F":10,"G":13,
    "H":10,"I":11,"J":9,"K":12,"L":13,"M":8,
    "N":12,"O":12,"P":14,"Q":14,"R":10,
    "S":14,"T":13,"U":13,"V":13,"W":13,"X":14,"Y":7,
    "Z":12,"AA":22,
    # 新增列
    "AB":12,  # 超额利差
    "AC":12,  # 行业分类
    "AD":10,  # 是否金融股
    "AE":10,  # 是否周期股
    "AF":13,  # 资本充足率/偿付能力
    "AG":12,  # 不良贷款率
    "AH":10,  # 净息差NIM
    "AI":13,  # 数据更新日期
}
for col, w in col_widths.items():
    ws.column_dimensions[col].width = w
ws.row_dimensions[1].height = 22
ws.row_dimensions[2].height = 48

# ── 区块标题行（第 1 行）────────────────────────────────────────────────────
sections = [
    ("A","A",  "#",              C["NAVY"]),
    ("B","D",  "标的信息",        C["NAVY"]),
    ("E","G",  "税后股息率",       C["TEAL"]),
    ("H","R",  "原始数据输入",     C["AMBER"]),
    ("S","S",  "风控",            C["RED"]),
    ("T","X",  "评分（满100分）", C["DKGREEN"]),
    ("Y","Y",  "排名",            C["DKGREEN"]),
    ("Z","AA", "组合管理",        C["DKGRAY"]),
    ("AB","AB","利差",            C["PURPLE"]),   # 新
    ("AC","AE","分类标签",        C["DKBLUE"]),   # 新
    ("AF","AH","银行/保险专项",   C["PURPLE"]),   # 新
    ("AI","AI","更新日期",        C["DKGRAY"]),   # 新
]
for sc, ec, text, bg in sections:
    sc_i, ec_i = ci(sc), ci(ec)
    cell = ws.cell(1, sc_i, text)
    cell.fill = fill(bg)
    cell.font = font(True, C["WHITE"], 9)
    cell.alignment = align()
    cell.border = brd()
    if ec_i > sc_i:
        ws.merge_cells(start_row=1,start_column=sc_i,end_row=1,end_column=ec_i)

# ── 列标题行（第 2 行）────────────────────────────────────────────────────
headers = [
    ("A","序号",            C["NAVY"]),
    ("B","股票代码",         C["NAVY"]),
    ("C","公司名称",         C["NAVY"]),
    ("D","市场类型",         C["NAVY"]),
    ("E","税前股息率\nTTM(%)", C["TEAL"]),
    ("F","预扣税率\n(自动)",  C["LBLUE"]),
    ("G","税后股息率\n(自动,%)", C["LBLUE"]),
    ("H","连续\n分红年数",   C["YELLOW"]),
    ("I","近5年\n股息CAGR(%)", C["YELLOW"]),
    ("J","派息率\n(%)",      C["YELLOW"]),
    ("K","FCF\n覆盖率(x)",   C["YELLOW"]),
    ("L","3年年化\n波动率(%)", C["YELLOW"]),
    ("M","Beta",             C["YELLOW"]),
    ("N","ROE\n3年均值(%)",  C["YELLOW"]),
    ("O","资产负债率\n非金融(%)", C["YELLOW"]),
    ("P","净利润\n正增长年数", C["YELLOW"]),
    ("Q","5年内\n股息削减(Y/N)", C["YELLOW"]),
    ("R","亏损\n/ST(Y/N)",   C["YELLOW"]),
    ("S","黑名单\n检查",      C["RED"]),
    ("T","股息收益\n得分(35)", C["LGREEN"]),
    ("U","股息稳定\n得分(30)", C["LGREEN"]),
    ("V","波动率\n得分(20)",  C["LGREEN"]),
    ("W","质量\n得分(15)",    C["LGREEN"]),
    ("X","综合得分\n(100)",   C["DKGREEN"]),
    ("Y","排名",              C["DKGREEN"]),
    ("Z","目标仓位\n(%)",     C["DKGRAY"]),
    ("AA","备注",             C["DKGRAY"]),
    ("AB","超额利差\n(自动,%)", C["PURPLE"]),
    ("AC","行业分类",         C["DKBLUE"]),
    ("AD","是否\n金融股(Y/N)", C["DKBLUE"]),
    ("AE","是否\n周期股(Y/N)", C["DKBLUE"]),
    ("AF","资本充足率\n/偿付能力(%)", C["PURPLE"]),
    ("AG","不良\n贷款率(%)",  C["PURPLE"]),
    ("AH","净息差\nNIM(%)",   C["PURPLE"]),
    ("AI","数据\n更新日期",   C["DKGRAY"]),
]
for col_l, text, bg in headers:
    cell = ws.cell(2, ci(col_l), text)
    cell.fill = fill(bg)
    cell.font = font(True, C["WHITE"], 9)
    cell.alignment = align(wrap=True)
    cell.border = brd()

# ── 数据验证 ──────────────────────────────────────────────────────────────
def add_dv(formula, sqref, **kw):
    dv = DataValidation(type="list", formula1=formula, allow_blank=True, **kw)
    dv.sqref = sqref
    ws.add_data_validation(dv)

r_range = f"3:{LAST}"
add_dv('"港本地,H股,A股,美股"',       f"D3:D{LAST}")
add_dv('"Y,N"',                       f"Q3:Q{LAST}")
add_dv('"Y,N"',                       f"R3:R{LAST}")
add_dv('"Y,N"',                       f"AD3:AD{LAST}")
add_dv('"Y,N"',                       f"AE3:AE{LAST}")
add_dv('"银行,保险,电信,公用事业,REITs,高速公路,交通运输,煤炭能源,电力,烟草消费,基础设施,其他"',
       f"AC3:AC{LAST}")

# ── 数据行公式 ────────────────────────────────────────────────────────────
RFR = "参数设置!$B$2"   # 无风险利率参考单元格

for r in range(START_ROW, START_ROW + DATA_ROWS):
    ws.cell(r, ci("A"), r - START_ROW + 1)  # 序号

    # F 预扣税率
    ws.cell(r, ci("F")).value = (
        f'=IF(D{r}="","",IF(D{r}="港本地",0,'
        f'IF(OR(D{r}="H股",D{r}="A股"),10,'
        f'IF(D{r}="美股",30,""))))'
    )

    # G 税后股息率
    ws.cell(r, ci("G")).value = (
        f'=IF(OR(E{r}="",F{r}=""),"",ROUND(E{r}*(1-F{r}/100),2))'
    )

    # AB 超额利差（税后股息率 - 无风险利率）
    ws.cell(r, ci("AB")).value = (
        f'=IF(OR(G{r}="",{RFR}=""),"",ROUND(G{r}-{RFR},2))'
    )

    # ── S 黑名单（新增超额利差 < 2% 过滤）────────────────────────────────
    ws.cell(r, ci("S")).value = (
        f'=IF(B{r}="","",IF(OR('
        f'G{r}="",G{r}<3,'
        # 新增：利差过滤（仅当参数设置里有值时生效）
        f'AND({RFR}<>"",G{r}<>"",G{r}-{RFR}<2),'
        f'L{r}>40,'
        f'AND(K{r}<>"",K{r}<0.8),'
        f'Q{r}="Y",'
        f'R{r}="Y"'
        f'),"❌ 排除","✅ 通过"))'
    )

    # ── T 股息收益率得分 (满35) ───────────────────────────────────────────
    ws.cell(r, ci("T")).value = (
        f'=IF(OR(B{r}="",G{r}=""),"",'
        f'IF(G{r}<3,0,IF(G{r}>=7,35,IF(G{r}>=6,30,'
        f'IF(G{r}>=5,25,IF(G{r}>=4,18,10))))))'
    )

    # ── U 股息稳定性得分 (满30) ───────────────────────────────────────────
    s_consec  = f'IF(H{r}="",0,IF(H{r}>=10,10,IF(H{r}>=5,7,IF(H{r}>=3,4,0))))'
    s_cagr    = f'IF(I{r}="",0,IF(I{r}>=5,8,IF(I{r}>=0,5,0)))'
    s_payout  = f'IF(J{r}="",0,IF(AND(J{r}>=30,J{r}<=70),7,IF(AND(J{r}>70,J{r}<=85),4,1)))'
    s_fcf     = f'IF(K{r}="",0,IF(K{r}>=1.2,5,IF(K{r}>=1,3,0)))'
    ws.cell(r, ci("U")).value = (
        f'=IF(B{r}="","",{s_consec}+{s_cagr}+{s_payout}+{s_fcf})'
    )

    # ── V 波动率得分 (满20) ───────────────────────────────────────────────
    s_vol  = f'IF(L{r}="",0,IF(L{r}>40,0,IF(L{r}<15,12,IF(L{r}<20,9,IF(L{r}<30,5,0)))))'
    s_beta = f'IF(M{r}="",0,IF(M{r}<0.6,8,IF(M{r}<0.8,6,IF(M{r}<1,3,0))))'
    ws.cell(r, ci("V")).value = f'=IF(B{r}="","",{s_vol}+{s_beta})'

    # ── W 质量得分 (满15) — 金融股 vs 非金融股分支 ────────────────────────
    # 非金融股三个子项
    s_roe       = f'IF(N{r}="",0,IF(N{r}>=15,5,IF(N{r}>=10,3,IF(N{r}>=5,1,0))))'
    s_lev_norm  = f'IF(O{r}="",0,IF(O{r}<40,5,IF(O{r}<60,3,IF(O{r}<75,1,0))))'
    s_growth    = f'IF(P{r}="",0,IF(P{r}>=3,5,IF(P{r}>=2,3,IF(P{r}>=1,1,0))))'
    # 金融股替代子项（资本充足率 替换 资产负债率；不良贷款率 替换 净利润增速）
    s_car    = f'IF(AF{r}="",0,IF(AF{r}>=15,5,IF(AF{r}>=12,3,IF(AF{r}>=10,1,0))))'
    s_npl    = f'IF(AG{r}="",0,IF(AG{r}<=0.8,5,IF(AG{r}<=1.5,3,IF(AG{r}<=2.5,1,0))))'

    ws.cell(r, ci("W")).value = (
        f'=IF(B{r}="","",{s_roe}+'
        f'IF(AD{r}="Y",{s_car},{s_lev_norm})+'
        f'IF(AD{r}="Y",{s_npl},{s_growth}))'
    )

    # ── X 综合得分 ────────────────────────────────────────────────────────
    ws.cell(r, ci("X")).value = (
        f'=IF(OR(B{r}="",T{r}=""),"",T{r}+U{r}+V{r}+W{r})'
    )

    # ── Y 排名 ────────────────────────────────────────────────────────────
    ws.cell(r, ci("Y")).value = (
        f'=IF(X{r}="","",RANK(X{r},$X$3:$X${LAST},0))'
    )

    # ── 单元格格式 ────────────────────────────────────────────────────────
    row_bg = C["ALTROW"] if r % 2 == 0 else C["WHITE"]
    cell_styles = [
        # (col_letter, bg,           num_fmt, h_align)
        ("A",  row_bg,       "0",    "center"),
        ("B",  row_bg,       "@",    "center"),
        ("C",  row_bg,       "@",    "left"),
        ("D",  row_bg,       "@",    "center"),
        ("E",  C["YELLOW"],  "0.00", "center"),
        ("F",  C["LBLUE"],   "0",    "center"),
        ("G",  C["LBLUE"],   "0.00", "center"),
        ("H",  C["YELLOW"],  "0",    "center"),
        ("I",  C["YELLOW"],  "0.0",  "center"),
        ("J",  C["YELLOW"],  "0",    "center"),
        ("K",  C["YELLOW"],  "0.00", "center"),
        ("L",  C["YELLOW"],  "0.0",  "center"),
        ("M",  C["YELLOW"],  "0.00", "center"),
        ("N",  C["YELLOW"],  "0.0",  "center"),
        ("O",  C["YELLOW"],  "0",    "center"),
        ("P",  C["YELLOW"],  "0",    "center"),
        ("Q",  C["YELLOW"],  "@",    "center"),
        ("R",  C["YELLOW"],  "@",    "center"),
        ("S",  C["PINK"],    "@",    "center"),
        ("T",  C["LGREEN"],  "0",    "center"),
        ("U",  C["LGREEN"],  "0",    "center"),
        ("V",  C["LGREEN"],  "0",    "center"),
        ("W",  C["LGREEN"],  "0",    "center"),
        ("X",  "D9EAD3",     "0.0",  "center"),
        ("Y",  "D9EAD3",     "0",    "center"),
        ("Z",  C["ORANGE"],  "0.0",  "center"),
        ("AA", C["ORANGE"],  "@",    "left"),
        ("AB", "EDE7F6",     "0.00", "center"),   # 超额利差 - 浅紫
        ("AC", "E8EAF6",     "@",    "center"),   # 行业
        ("AD", "E8EAF6",     "@",    "center"),   # 金融股
        ("AE", "E8EAF6",     "@",    "center"),   # 周期股
        ("AF", "EDE7F6",     "0.0",  "center"),   # 资本充足率
        ("AG", "EDE7F6",     "0.00", "center"),   # NPL
        ("AH", "EDE7F6",     "0.00", "center"),   # NIM
        ("AI", "F5F5F5",     "@",    "center"),   # 更新日期
    ]
    for col_l, bg, nf, ha in cell_styles:
        cell = ws.cell(r, ci(col_l))
        cell.fill = fill(bg)
        cell.font = font(size=10)
        cell.alignment = align(h=ha, wrap=(ha=="left"))
        cell.border = brd()
        cell.number_format = nf

# ── 条件格式 ──────────────────────────────────────────────────────────────
# 综合得分色阶
ws.conditional_formatting.add(
    f"X{START_ROW}:X{LAST}",
    ColorScaleRule(
        start_type="num", start_value=0,  start_color="FF6B6B",
        mid_type="num",   mid_value=50,   mid_color="FFEB84",
        end_type="num",   end_value=100,  end_color="63BE7B"))

# 超额利差色阶（红=低，绿=高）
ws.conditional_formatting.add(
    f"AB{START_ROW}:AB{LAST}",
    ColorScaleRule(
        start_type="num", start_value=0,  start_color="FF6B6B",
        mid_type="num",   mid_value=3,    mid_color="FFEB84",
        end_type="num",   end_value=6,    end_color="63BE7B"))

# 超额利差 < 2% 警告
ws.conditional_formatting.add(
    f"AB{START_ROW}:AB{LAST}",
    CellIsRule(operator="lessThan", formula=["2"],
               fill=fill("FFCCCC"), font=Font(color="C00000", name="微软雅黑", size=10)))

# 黑名单
BL = f"S{START_ROW}:S{LAST}"
ws.conditional_formatting.add(BL, FormulaRule(
    formula=[f'S{START_ROW}="❌ 排除"'],
    fill=fill("FFCCCC"), font=Font(color="C00000", bold=True, name="微软雅黑", size=10)))
ws.conditional_formatting.add(BL, FormulaRule(
    formula=[f'S{START_ROW}="✅ 通过"'],
    fill=fill("CCFFCC"), font=Font(color="006100", bold=True, name="微软雅黑", size=10)))

# 税后股息率 红绿
GR = f"G{START_ROW}:G{LAST}"
ws.conditional_formatting.add(GR, CellIsRule(
    operator="lessThan", formula=["3"],
    fill=fill("FFCCCC"), font=Font(color="C00000", name="微软雅黑", size=10)))
ws.conditional_formatting.add(GR, CellIsRule(
    operator="greaterThanOrEqual", formula=["5"],
    fill=fill("CCFFCC"), font=Font(color="006100", name="微软雅黑", size=10)))

# 波动率 > 40% 红色
ws.conditional_formatting.add(f"L{START_ROW}:L{LAST}", CellIsRule(
    operator="greaterThan", formula=["40"],
    fill=fill("FFCCCC"), font=Font(color="C00000", name="微软雅黑", size=10)))

# FCF 警告
ws.conditional_formatting.add(f"K{START_ROW}:K{LAST}", CellIsRule(
    operator="lessThan", formula=["0.8"],
    fill=fill("FFCCCC"), font=Font(color="C00000", name="微软雅黑", size=10)))
ws.conditional_formatting.add(f"K{START_ROW}:K{LAST}", CellIsRule(
    operator="between", formula=["0.8","1.0"],
    fill=fill("FFEB9C"), font=Font(color="9C6500", name="微软雅黑", size=10)))

# 周期股标记（AE列 = Y → 橙色背景）
ws.conditional_formatting.add(f"AE{START_ROW}:AE{LAST}", FormulaRule(
    formula=[f'AE{START_ROW}="Y"'],
    fill=fill("FFE0B2")))

# NPL > 2.5% 红色警告
ws.conditional_formatting.add(f"AG{START_ROW}:AG{LAST}", CellIsRule(
    operator="greaterThan", formula=["2.5"],
    fill=fill("FFCCCC"), font=Font(color="C00000", name="微软雅黑", size=10)))
ws.conditional_formatting.add(f"AG{START_ROW}:AG{LAST}", CellIsRule(
    operator="between", formula=["1.5","2.5"],
    fill=fill("FFEB9C"), font=Font(color="9C6500", name="微软雅黑", size=10)))

# ════════════════════════════════════════════════════════════════════════════
# Sheet 2: 组合统计
# ════════════════════════════════════════════════════════════════════════════
ws2 = wb.create_sheet("组合统计")
ws2.sheet_view.showGridLines = False
for col, w in [("A",28),("B",16),("C",16),("D",28),("E",14)]:
    ws2.column_dimensions[col].width = w

def w2h(r, c, text, bg=C["NAVY"], span=2):
    ws2.merge_cells(start_row=r, start_column=c, end_row=r, end_column=c+span-1)
    cell = ws2.cell(r, c, text)
    cell.fill  = fill(bg)
    cell.font  = font(True, C["WHITE"], 11)
    cell.alignment = align()
    cell.border = brd()
    ws2.row_dimensions[r].height = 22

def w2r(r, c, label, formula=None, val=None, fmt="General",
        bg_l="F2F2F2", bg_v=C["LGREEN"]):
    ws2.row_dimensions[r].height = 20
    lc = ws2.cell(r, c, label)
    lc.fill = fill(bg_l); lc.font = font(size=10)
    lc.alignment = align(h="left"); lc.border = brd()
    vc = ws2.cell(r, c+1, formula if formula else val)
    vc.fill = fill(bg_v); vc.font = font(bold=True, size=10)
    vc.alignment = align(); vc.border = brd()
    vc.number_format = fmt

# 主标题
ws2.merge_cells("A1:E1")
c = ws2["A1"]
c.value = "高股息低波动组合 — 统计仪表盘  (v2)"
c.fill, c.font, c.alignment, c.border = (
    fill(C["NAVY"]), Font(bold=True, color=C["WHITE"], size=14, name="微软雅黑"),
    align(), brd())
ws2.row_dimensions[1].height = 28

r = 3
# ── 候选池统计 ──────────────────────────────────────────────────────────
w2h(r,1,"候选池统计")
r+=1
stats = [
    ("候选股总数",
     f'=COUNTA(候选股评分!B{START_ROW}:B{LAST})', "0"),
    ("通过黑名单筛选数",
     f'=COUNTIF(候选股评分!S{START_ROW}:S{LAST},"✅ 通过")', "0"),
    ("税后股息率均值(通过者,%)",
     f'=IFERROR(AVERAGEIF(候选股评分!S{START_ROW}:S{LAST},'
     f'"✅ 通过",候选股评分!G{START_ROW}:G{LAST}),"")', "0.00"),
    ("超额利差均值(通过者,%)",
     f'=IFERROR(AVERAGEIF(候选股评分!S{START_ROW}:S{LAST},'
     f'"✅ 通过",候选股评分!AB{START_ROW}:AB{LAST}),"")', "0.00"),
    ("综合得分均值",
     f'=IFERROR(AVERAGE(候选股评分!X{START_ROW}:X{LAST}),"")', "0.0"),
    ("综合得分最高",
     f'=IFERROR(MAX(候选股评分!X{START_ROW}:X{LAST}),"")', "0.0"),
]
for label, formula, fmt in stats:
    w2r(r, 1, label, formula=formula, fmt=fmt)
    r += 1

# ── 风险检查（新增） ────────────────────────────────────────────────────
r += 1
w2h(r, 1, "风险集中度检查", bg=C["RED"])
r += 1
risk_checks = [
    ("周期股合计仓位(%)",
     f'=IFERROR(SUMPRODUCT((候选股评分!AE{START_ROW}:AE{LAST}="Y")*'
     f'IF(ISNUMBER(候选股评分!Z{START_ROW}:Z{LAST}),候选股评分!Z{START_ROW}:Z{LAST},0)),0)',
     "0.0"),
    ("周期股上限(%)",
     f'=参数设置!$B$3', "0.0"),
    ("周期股超限?",
     f'=IF(IFERROR(SUMPRODUCT((候选股评分!AE{START_ROW}:AE{LAST}="Y")*'
     f'IF(ISNUMBER(候选股评分!Z{START_ROW}:Z{LAST}),候选股评分!Z{START_ROW}:Z{LAST},0)),0)'
     f'>参数设置!$B$3,"⚠️ 超限，需减仓","✅ 正常")', "@"),
    ("金融股合计仓位(%)",
     f'=IFERROR(SUMPRODUCT((候选股评分!AD{START_ROW}:AD{LAST}="Y")*'
     f'IF(ISNUMBER(候选股评分!Z{START_ROW}:Z{LAST}),候选股评分!Z{START_ROW}:Z{LAST},0)),0)',
     "0.0"),
    ("目标仓位合计(%)",
     f'=IFERROR(SUM(候选股评分!Z{START_ROW}:Z{LAST}),0)', "0.0"),
    ("是否满仓",
     f'=IF(IFERROR(SUM(候选股评分!Z{START_ROW}:Z{LAST}),0)=100,"✅ 满仓","⚠️ 未满仓")',
     "@"),
]
for label, formula, fmt in risk_checks:
    bg_v = "FFCCCC" if "超限" in label or "满仓" in label else C["LGREEN"]
    w2r(r, 1, label, formula=formula, fmt=fmt, bg_v=C["ORANGE"])
    r += 1

# ── 市场分布 ────────────────────────────────────────────────────────────
r += 1
w2h(r, 1, "市场分布（通过黑名单者）")
r += 1
for mkt, tax in [("港本地","0%"),("H股","10%"),("A股","10%"),("美股","30%")]:
    formula = (
        f'=COUNTIFS(候选股评分!D{START_ROW}:D{LAST},"{mkt}",'
        f'候选股评分!S{START_ROW}:S{LAST},"✅ 通过")'
    )
    w2r(r, 1, f"{mkt}（预扣税 {tax}）", formula=formula, fmt="0", bg_v=C["LBLUE"])
    r += 1

# ── 季度复查提醒（新增） ────────────────────────────────────────────────
r += 1
w2h(r, 1, "季度复查清单", bg=C["AMBER"])
r += 1
reminders = [
    "① 更新所有银行 NPL 不良贷款率（季报后）",
    "② 更新所有银行 NIM 净息差（半年报/年报后）",
    "③ 更新煤炭/周期股最新派息率与FCF（季报后）",
    "④ 重新计算3年年化波动率与Beta（每季）",
    "⑤ 检查无风险利率参数是否需要调整（参数设置!B2）",
    "⑥ 复核超额利差列（AB）是否仍满足 ≥2% 要求",
]
for note in reminders:
    ws2.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
    cell = ws2.cell(r, 1, note)
    cell.fill, cell.font = fill(C["YELLOW"]), font(size=10)
    cell.alignment = align(h="left")
    cell.border = brd()
    ws2.row_dimensions[r].height = 18
    r += 1

# ── 无风险利率说明 ──────────────────────────────────────────────────────
r += 1
w2h(r, 1, "无风险利率参数", bg=C["PURPLE"])
r += 1
rfr_notes = [
    (f"当前设定值 (%)",           f"=参数设置!$B$2",   "0.0", C["YELLOW"]),
    ("超额利差门槛 (%)",          f"=参数设置!$B$4",   "0.0", C["YELLOW"]),
    ("最低税后股息率要求 (%)",
     f"=参数设置!$B$2+参数设置!$B$4", "0.0", "EDE7F6"),
]
for label, formula, fmt, bg_v in rfr_notes:
    w2r(r, 1, label, formula=formula, fmt=fmt, bg_v=bg_v)
    r += 1

# ════════════════════════════════════════════════════════════════════════════
# Sheet 3: 评分规则说明（保持简洁）
# ════════════════════════════════════════════════════════════════════════════
ws3 = wb.create_sheet("评分规则说明")
ws3.sheet_view.showGridLines = False
ws3.column_dimensions["A"].width = 32
ws3.column_dimensions["B"].width = 45
ws3.column_dimensions["C"].width = 32
ws3.column_dimensions["D"].width = 45

def w3h(r, c, text, bg=C["NAVY"], span=2):
    ws3.merge_cells(start_row=r, start_column=c, end_row=r, end_column=c+span-1)
    cell = ws3.cell(r, c, text)
    cell.fill  = fill(bg)
    cell.font  = font(True, C["WHITE"], 11)
    cell.alignment = align()
    cell.border = brd()
    ws3.row_dimensions[r].height = 22

def w3r(r, c, k, v, bgs=("F2F2F2", C["WHITE"])):
    for j, (txt, bg) in enumerate(zip([k,v], bgs)):
        cell = ws3.cell(r, c+j, txt)
        cell.fill  = fill(bg)
        cell.font  = font(size=10)
        cell.alignment = align(h="left", wrap=True)
        cell.border = brd()
    ws3.row_dimensions[r].height = 20

ws3.merge_cells("A1:D1")
c = ws3["A1"]
c.value = "评分规则 + 风险改进说明（v2）"
c.fill, c.font, c.alignment, c.border = (
    fill(C["NAVY"]), Font(bold=True, color=C["WHITE"], size=14, name="微软雅黑"),
    align(), brd())
ws3.row_dimensions[1].height = 28

r = 3
# 左列：原有规则
w3h(r,1,"① 税后股息率（35分）+ 超额利差（新增黑名单项）", C["TEAL"])
r+=1
for k,v in [
    ("≥7% → 35分","<3% → 0分直接排除"),
    ("6–7% → 30分","✦ 新增：税后股息率 – 无风险利率 < 2% 也触发排除"),
    ("5–6% → 25分","无风险利率在参数设置!B2 中设定（默认4%）"),
    ("4–5% → 18分","实际最低入选标准 = 无风险利率 + 2%（动态变化）"),
    ("3–4% → 10分","利率上行时此门槛自动抬高，防止买入无吸引力标的"),
]:
    w3r(r,1,k,v); r+=1

r+=1
w3h(r,1,"② 股息稳定性（30分，4子项）", C["AMBER"])
r+=1
for k,v in [
    ("连续分红年数（10分）","≥10年=10 / 5–9年=7 / 3–4年=4 / <3年=0"),
    ("近5年股息CAGR（8分）","≥5%=8 / 0–5%=5 / 负增长=0"),
    ("派息率（7分）",       "30–70%=7 / 70–85%=4 / 其他=1"),
    ("FCF覆盖率（5分）",    "≥1.2x=5 / 1.0–1.2x=3 / <1.0x=0\n<0.8x 触发黑名单排除"),
]:
    w3r(r,1,k,v); r+=1

# 右列：新规则
r = 3
w3h(r,3,"③ 波动率（20分，2子项）", C["TEAL"])
r+=1
for k,v in [
    ("3年年化波动率（12分）","<15%=12 / 15–20%=9 / 20–30%=5 / >30%=0\n>40% 触发黑名单排除"),
    ("Beta（8分）",         "<0.6=8 / 0.6–0.8=6 / 0.8–1.0=3 / ≥1.0=0"),
]:
    w3r(r,3,k,v); r+=1

r+=1
w3h(r,3,"④ 质量得分（15分）— 金融 vs 非金融 ✦ 更新", C["DKGREEN"])
r+=1
for k,v in [
    ("ROE 3年均值（5分）— 共用","≥15%=5 / 10–15%=3 / 5–10%=1 / <5%=0"),
    ("非金融股：资产负债率（5分）","<40%=5 / 40–60%=3 / 60–75%=1 / ≥75%=0"),
    ("非金融股：净利润增速年数（5分）","近3年全正=5 / 2年=3 / 1年=1 / 0年=0"),
    ("✦ 金融股替代：资本充足率（5分）","≥15%=5 / 12–15%=3 / 10–12%=1 / <10%=0\n保险填偿付能力充足率（需÷10换算）"),
    ("✦ 金融股替代：不良贷款率（5分）","≤0.8%=5 / 0.8–1.5%=3 / 1.5–2.5%=1 / >2.5%=0"),
]:
    w3r(r,3,k,v); r+=1

r+=1
w3h(r,3,"⑤ 新增黑名单规则（全部触发 → 排除）", C["RED"])
r+=1
for k,v in [
    ("超额利差 < 2%","税后股息率不足以覆盖无风险利率+2%溢价"),
    ("税后股息率 < 3%","绝对值门槛，始终有效"),
    ("3年波动率 > 40%","不符合低波动定义"),
    ("FCF覆盖率 < 0.8x","股息不可持续"),
    ("5年内股息削减","历史可靠性存疑"),
    ("亏损 / ST","基本面或合规问题"),
]:
    w3r(r,3,k,v); r+=1

r+=1
w3h(r,3,"⑥ 周期股仓位上限（新增）", C["DKBLUE"])
r+=1
for k,v in [
    ("AE列标记为Y的股票","组合总仓位不超过参数设置!B3（默认15%）"),
    ("煤炭/能源适用","周期顶部可能虚高股息率，须防止过度集中"),
    ("超限检查在组合统计","实时计算，超限显示橙色警告"),
]:
    w3r(r,3,k,v); r+=1

wb.save(OUTPUT)
print(f"✅ v2 框架已生成：{OUTPUT}")
