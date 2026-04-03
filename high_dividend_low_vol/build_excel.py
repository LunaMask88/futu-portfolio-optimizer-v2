#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""高股息低波动组合模型 — Excel 生成脚本"""

import os
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles.differential import DifferentialStyle
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.series import DataPoint

OUTPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "高股息低波动模型.xlsx")
DATA_ROWS = 50   # 最多容纳 50 只候选股
START_ROW = 3    # 数据从第 3 行开始（第1行区块标题，第2行列标题）

# ─── 颜色定义 ────────────────────────────────────────────────────────────────
C_NAVY    = "1F3864"
C_WHITE   = "FFFFFF"
C_YELLOW  = "FFF2CC"   # 输入区
C_LBLUE   = "DDEEFF"   # 自动计算区
C_LGREEN  = "E2EFDA"   # 得分区
C_ORANGE  = "FCE4D6"   # 结果区
C_AMBER   = "ED7D31"   # 橙色区块标题
C_TEAL    = "2E75B6"   # 蓝色区块标题
C_DKGREEN = "375623"   # 深绿区块标题
C_DKGRAY  = "404040"   # 深灰区块标题
C_RED_BG  = "FF0000"
C_GREEN_FG= "00B050"

def fill(c):  return PatternFill("solid", fgColor=c)
def font(bold=False, color="000000", size=10):
    return Font(bold=bold, color=color, size=size, name="微软雅黑")
def align(h="center", v="center", wrap=False):
    return Alignment(horizontal=h, vertical=v, wrap_text=wrap)
def border():
    s = Side(style="thin", color="BFBFBF")
    return Border(left=s, right=s, top=s, bottom=s)

# ─── 工作簿 ──────────────────────────────────────────────────────────────────
wb = openpyxl.Workbook()

# ════════════════════════════════════════════════════════════════════════════
# Sheet 1 — 候选股评分
# ════════════════════════════════════════════════════════════════════════════
ws = wb.active
ws.title = "候选股评分"
ws.freeze_panes = "E3"
ws.sheet_view.showGridLines = False

# ─── 列宽 ───────────────────────────────────────────────────────────────────
col_widths = [
    ("A",5),("B",12),("C",16),("D",10),
    ("E",13),("F",10),("G",13),
    ("H",10),("I",11),("J",9),("K",12),
    ("L",13),("M",8),
    ("N",12),("O",12),("P",14),
    ("Q",14),("R",10),
    ("S",14),
    ("T",13),("U",13),("V",13),("W",13),("X",14),("Y",7),
    ("Z",12),("AA",22),
]
for col, w in col_widths:
    ws.column_dimensions[col].width = w

ws.row_dimensions[1].height = 22
ws.row_dimensions[2].height = 48

# ─── 区块标题行（第 1 行） ───────────────────────────────────────────────────
section_defs = [
    ("A","A","#", C_NAVY),
    ("B","D","标的信息", C_NAVY),
    ("E","G","税后股息率", C_TEAL),
    ("H","R","原始数据输入", C_AMBER),
    ("S","S","风控", "C00000"),
    ("T","X","评分系统（满100分）", C_DKGREEN),
    ("Y","Y","排名", C_DKGREEN),
    ("Z","AA","组合管理", C_DKGRAY),
]
for start_col, end_col, text, bg in section_defs:
    sc = openpyxl.utils.column_index_from_string(start_col)
    ec = openpyxl.utils.column_index_from_string(end_col)
    cell = ws.cell(row=1, column=sc, value=text)
    cell.fill = fill(bg)
    cell.font = font(bold=True, color=C_WHITE, size=10)
    cell.alignment = align()
    cell.border = border()
    if ec > sc:
        ws.merge_cells(start_row=1, start_column=sc, end_row=1, end_column=ec)

# ─── 列标题行（第 2 行） ────────────────────────────────────────────────────
headers = [
    # col, text, bg_color, comment
    ("A","序号",          C_NAVY),
    ("B","股票代码",       C_NAVY),
    ("C","公司名称",       C_NAVY),
    ("D","市场类型\n(下拉选择)", C_NAVY),
    ("E","税前股息率\nTTM (%)", C_TEAL),
    ("F","预扣税率\n(自动)", C_LBLUE),
    ("G","税后股息率\n(自动, %)", C_LBLUE),
    ("H","连续\n分红年数", C_YELLOW),
    ("I","近5年\n股息CAGR(%)", C_YELLOW),
    ("J","派息率\n(%)", C_YELLOW),
    ("K","FCF\n覆盖率(x)", C_YELLOW),
    ("L","3年年化\n波动率(%)", C_YELLOW),
    ("M","Beta", C_YELLOW),
    ("N","ROE\n3年均值(%)", C_YELLOW),
    ("O","资产\n负债率(%)", C_YELLOW),
    ("P","净利润正增长\n年数(近3年,0-3)", C_YELLOW),
    ("Q","5年内有\n股息削减(Y/N)", C_YELLOW),
    ("R","亏损\n或ST(Y/N)", C_YELLOW),
    ("S","黑名单\n检查", "FF0000"),
    ("T","股息收益\n得分(满35)", C_LGREEN),
    ("U","股息稳定\n得分(满30)", C_LGREEN),
    ("V","波动率\n得分(满20)", C_LGREEN),
    ("W","质量\n得分(满15)", C_LGREEN),
    ("X","综合得分\n(满100)", C_DKGREEN),
    ("Y","排名", C_DKGREEN),
    ("Z","目标仓位\n(%)", C_DKGRAY),
    ("AA","备注", C_DKGRAY),
]
for col_letter, text, bg in headers:
    ci = openpyxl.utils.column_index_from_string(col_letter)
    cell = ws.cell(row=2, column=ci, value=text)
    cell.fill = fill(bg)
    cell.font = font(bold=True, color=C_WHITE, size=9)
    cell.alignment = align(wrap=True)
    cell.border = border()

# ─── 数据验证（下拉菜单） ────────────────────────────────────────────────────
r_range = f"3:{START_ROW + DATA_ROWS - 1}"

dv_market = DataValidation(
    type="list",
    formula1='"港本地,H股,A股,美股"',
    allow_blank=True,
    showErrorMessage=True,
    errorTitle="输入错误",
    error="请从下拉菜单中选择市场类型"
)
dv_market.sqref = f"D3:D{START_ROW+DATA_ROWS-1}"
ws.add_data_validation(dv_market)

dv_yn = DataValidation(
    type="list",
    formula1='"Y,N"',
    allow_blank=True,
    showErrorMessage=False
)
dv_yn.sqref = f"Q3:R{START_ROW+DATA_ROWS-1}"
ws.add_data_validation(dv_yn)

# ─── 数据行公式 ──────────────────────────────────────────────────────────────
last_data_row = START_ROW + DATA_ROWS - 1

for r in range(START_ROW, START_ROW + DATA_ROWS):
    # 序号
    ws.cell(r, 1, value=r - START_ROW + 1)

    # F: 预扣税率
    ws.cell(r, 6).value = (
        f'=IF(D{r}="","",IF(D{r}="港本地",0,'
        f'IF(OR(D{r}="H股",D{r}="A股"),10,'
        f'IF(D{r}="美股",30,""))))'
    )

    # G: 税后股息率
    ws.cell(r, 7).value = (
        f'=IF(OR(E{r}="",F{r}=""),"",ROUND(E{r}*(1-F{r}/100),2))'
    )

    # S: 黑名单检查
    ws.cell(r, 19).value = (
        f'=IF(B{r}="","",IF(OR('
        f'G{r}="",G{r}<3,'
        f'L{r}>40,'
        f'AND(K{r}<>"",K{r}<0.8),'
        f'Q{r}="Y",'
        f'R{r}="Y"'
        f'),"❌ 排除","✅ 通过"))'
    )

    # T: 股息收益率得分 (满35)
    ws.cell(r, 20).value = (
        f'=IF(OR(B{r}="",G{r}=""),"",'
        f'IF(G{r}<3,0,'
        f'IF(G{r}>=7,35,'
        f'IF(G{r}>=6,30,'
        f'IF(G{r}>=5,25,'
        f'IF(G{r}>=4,18,10))))))'
    )

    # U: 股息稳定性得分 (满30) — 4个子项求和
    consecutive = (
        f'IF(H{r}="",0,IF(H{r}>=10,10,IF(H{r}>=5,7,IF(H{r}>=3,4,0))))'
    )
    cagr = (
        f'IF(I{r}="",0,IF(I{r}>=5,8,IF(I{r}>=0,5,0)))'
    )
    payout = (
        f'IF(J{r}="",0,IF(AND(J{r}>=30,J{r}<=70),7,IF(AND(J{r}>70,J{r}<=85),4,1)))'
    )
    fcf = (
        f'IF(K{r}="",0,IF(K{r}>=1.2,5,IF(K{r}>=1,3,0)))'
    )
    ws.cell(r, 21).value = f'=IF(B{r}="","",{consecutive}+{cagr}+{payout}+{fcf})'

    # V: 波动率得分 (满20) — 2个子项求和
    vol = (
        f'IF(L{r}="",0,IF(L{r}>40,0,IF(L{r}<15,12,IF(L{r}<20,9,IF(L{r}<30,5,0)))))'
    )
    beta = (
        f'IF(M{r}="",0,IF(M{r}<0.6,8,IF(M{r}<0.8,6,IF(M{r}<1,3,0))))'
    )
    ws.cell(r, 22).value = f'=IF(B{r}="","",{vol}+{beta})'

    # W: 基本面质量得分 (满15) — 3个子项求和
    roe = (
        f'IF(N{r}="",0,IF(N{r}>=15,5,IF(N{r}>=10,3,IF(N{r}>=5,1,0))))'
    )
    leverage = (
        f'IF(O{r}="",0,IF(O{r}<40,5,IF(O{r}<60,3,IF(O{r}<75,1,0))))'
    )
    growth = (
        f'IF(P{r}="",0,IF(P{r}>=3,5,IF(P{r}>=2,3,IF(P{r}>=1,1,0))))'
    )
    ws.cell(r, 23).value = f'=IF(B{r}="","",{roe}+{leverage}+{growth})'

    # X: 综合得分
    ws.cell(r, 24).value = (
        f'=IF(OR(B{r}="",T{r}=""),"",T{r}+U{r}+V{r}+W{r})'
    )

    # Y: 排名 (只在有数据时显示)
    ws.cell(r, 25).value = (
        f'=IF(X{r}="","",RANK(X{r},$X$3:$X${last_data_row},0))'
    )

    # 单元格格式
    row_bg_base = "F9FAFB" if r % 2 == 0 else C_WHITE
    col_configs = [
        # (col_idx, fill_color, num_format, h_align)
        (1,  row_bg_base, "0",        "center"),  # 序号
        (2,  row_bg_base, "@",        "center"),  # 代码
        (3,  row_bg_base, "@",        "left"),    # 名称
        (4,  row_bg_base, "@",        "center"),  # 市场
        (5,  C_YELLOW,   "0.00",     "center"),  # 税前股息率
        (6,  C_LBLUE,    "0",        "center"),  # 预扣税率
        (7,  C_LBLUE,    "0.00",     "center"),  # 税后股息率
        (8,  C_YELLOW,   "0",        "center"),  # 连续分红年数
        (9,  C_YELLOW,   "0.0",      "center"),  # CAGR
        (10, C_YELLOW,   "0",        "center"),  # 派息率
        (11, C_YELLOW,   "0.00",     "center"),  # FCF
        (12, C_YELLOW,   "0.0",      "center"),  # 波动率
        (13, C_YELLOW,   "0.00",     "center"),  # Beta
        (14, C_YELLOW,   "0.0",      "center"),  # ROE
        (15, C_YELLOW,   "0",        "center"),  # 资产负债率
        (16, C_YELLOW,   "0",        "center"),  # 净利润稳定年数
        (17, C_YELLOW,   "@",        "center"),  # 股息削减
        (18, C_YELLOW,   "@",        "center"),  # 亏损ST
        (19, "FFE0E0",   "@",        "center"),  # 黑名单
        (20, C_LGREEN,   "0",        "center"),  # T
        (21, C_LGREEN,   "0",        "center"),  # U
        (22, C_LGREEN,   "0",        "center"),  # V
        (23, C_LGREEN,   "0",        "center"),  # W
        (24, "D9EAD3",   "0.0",      "center"),  # X 综合得分
        (25, "D9EAD3",   "0",        "center"),  # Y 排名
        (26, C_ORANGE,   "0.0",      "center"),  # Z 目标仓位
        (27, C_ORANGE,   "@",        "left"),    # AA 备注
    ]
    for ci, bg, nf, ha in col_configs:
        cell = ws.cell(r, ci)
        cell.fill = fill(bg)
        cell.font = font(size=10)
        cell.alignment = align(h=ha)
        cell.border = border()
        cell.number_format = nf

# ─── 条件格式 ────────────────────────────────────────────────────────────────
score_range = f"X{START_ROW}:X{last_data_row}"
# 综合得分色阶：红→黄→绿
from openpyxl.formatting.rule import ColorScaleRule
ws.conditional_formatting.add(score_range, ColorScaleRule(
    start_type="num", start_value=0,   start_color="FF6B6B",
    mid_type="num",   mid_value=50,    mid_color="FFEB84",
    end_type="num",   end_value=100,   end_color="63BE7B"
))

# 黑名单：排除→红底，通过→绿底
blacklist_range = f"S{START_ROW}:S{last_data_row}"
ws.conditional_formatting.add(blacklist_range, FormulaRule(
    formula=[f'S{START_ROW}="❌ 排除"'],
    fill=fill("FFCCCC"),
    font=Font(color="C00000", bold=True, name="微软雅黑", size=10)
))
ws.conditional_formatting.add(blacklist_range, FormulaRule(
    formula=[f'S{START_ROW}="✅ 通过"'],
    fill=fill("CCFFCC"),
    font=Font(color="006100", bold=True, name="微软雅黑", size=10)
))

# 税后股息率：< 3% 红色警告
yield_range = f"G{START_ROW}:G{last_data_row}"
ws.conditional_formatting.add(yield_range, CellIsRule(
    operator="lessThan", formula=["3"],
    fill=fill("FFCCCC"), font=Font(color="C00000", name="微软雅黑", size=10)
))
ws.conditional_formatting.add(yield_range, CellIsRule(
    operator="greaterThanOrEqual", formula=["5"],
    fill=fill("CCFFCC"), font=Font(color="006100", name="微软雅黑", size=10)
))

# 波动率 > 40% 红色警告
vol_range = f"L{START_ROW}:L{last_data_row}"
ws.conditional_formatting.add(vol_range, CellIsRule(
    operator="greaterThan", formula=["40"],
    fill=fill("FFCCCC"), font=Font(color="C00000", name="微软雅黑", size=10)
))

# FCF 覆盖率 < 1.0 黄色警告，< 0.8 红色警告
fcf_range = f"K{START_ROW}:K{last_data_row}"
ws.conditional_formatting.add(fcf_range, CellIsRule(
    operator="lessThan", formula=["0.8"],
    fill=fill("FFCCCC"), font=Font(color="C00000", name="微软雅黑", size=10)
))
ws.conditional_formatting.add(fcf_range, CellIsRule(
    operator="between", formula=["0.8", "1.0"],
    fill=fill("FFEB9C"), font=Font(color="9C6500", name="微软雅黑", size=10)
))

# ════════════════════════════════════════════════════════════════════════════
# Sheet 2 — 组合统计
# ════════════════════════════════════════════════════════════════════════════
ws2 = wb.create_sheet("组合统计")
ws2.sheet_view.showGridLines = False
ws2.column_dimensions["A"].width = 28
ws2.column_dimensions["B"].width = 18
ws2.column_dimensions["C"].width = 18
ws2.column_dimensions["D"].width = 28
ws2.column_dimensions["E"].width = 14

def w2_hdr(row, col, text, bg=C_NAVY, fg=C_WHITE, span=1):
    cell = ws2.cell(row=row, column=col, value=text)
    cell.fill = fill(bg)
    cell.font = font(bold=True, color=fg, size=11)
    cell.alignment = align()
    cell.border = border()
    if span > 1:
        ws2.merge_cells(start_row=row, start_column=col,
                        end_row=row, end_column=col+span-1)

def w2_cell(row, col, value=None, formula=None, fmt="General",
            bg=C_WHITE, bold=False, h="center"):
    cell = ws2.cell(row=row, column=col, value=value if formula is None else formula)
    cell.fill = fill(bg)
    cell.font = font(bold=bold, size=11)
    cell.alignment = align(h=h)
    cell.border = border()
    cell.number_format = fmt
    return cell

ws2.row_dimensions[1].height = 30

# 标题
ws2.merge_cells("A1:E1")
cell = ws2.cell(row=1, column=1, value="高股息低波动组合 — 统计仪表盘")
cell.fill = fill(C_NAVY)
cell.font = Font(bold=True, color=C_WHITE, size=14, name="微软雅黑")
cell.alignment = align()
cell.border = border()

# ── 候选池统计 ────────────────────────────────────────────────────────────
r = 3
w2_hdr(r, 1, "候选池统计", span=2)
ws2.row_dimensions[r].height = 22
r += 1
stats = [
    ("候选股总数",
     f'=COUNTA(候选股评分!B{START_ROW}:B{last_data_row})'),
    ("通过黑名单筛选数",
     f'=COUNTIF(候选股评分!S{START_ROW}:S{last_data_row},"✅ 通过")'),
    ("税后股息率均值(%)",
     f'=IFERROR(AVERAGEIF(候选股评分!S{START_ROW}:S{last_data_row},'
     f'"✅ 通过",候选股评分!G{START_ROW}:G{last_data_row}),"")'),
    ("综合得分均值",
     f'=IFERROR(AVERAGE(候选股评分!X{START_ROW}:X{last_data_row}),"")'),
    ("综合得分最高",
     f'=IFERROR(MAX(候选股评分!X{START_ROW}:X{last_data_row}),"")'),
    ("综合得分最低（有效）",
     f'=IFERROR(MINIFS(候选股评分!X{START_ROW}:X{last_data_row},'
     f'候选股评分!B{START_ROW}:B{last_data_row},"<>"),"")'),
]
for label, formula in stats:
    w2_cell(r, 1, value=label, bg="F2F2F2", h="left")
    w2_cell(r, 2, formula=formula, bg=C_LGREEN, fmt="0.00")
    r += 1

# ── 市场分布 ──────────────────────────────────────────────────────────────
r += 1
w2_hdr(r, 1, "市场分布（入选股）", span=2)
ws2.row_dimensions[r].height = 22
r += 1
markets = [
    ("港本地（0% 预扣税）",
     f'=COUNTIFS(候选股评分!D{START_ROW}:D{last_data_row},"港本地",'
     f'候选股评分!S{START_ROW}:S{last_data_row},"✅ 通过")'),
    ("H股（10% 预扣税）",
     f'=COUNTIFS(候选股评分!D{START_ROW}:D{last_data_row},"H股",'
     f'候选股评分!S{START_ROW}:S{last_data_row},"✅ 通过")'),
    ("A股（10% 预扣税）",
     f'=COUNTIFS(候选股评分!D{START_ROW}:D{last_data_row},"A股",'
     f'候选股评分!S{START_ROW}:S{last_data_row},"✅ 通过")'),
    ("美股（30% 预扣税）",
     f'=COUNTIFS(候选股评分!D{START_ROW}:D{last_data_row},"美股",'
     f'候选股评分!S{START_ROW}:S{last_data_row},"✅ 通过")'),
]
for label, formula in markets:
    w2_cell(r, 1, value=label, bg="F2F2F2", h="left")
    w2_cell(r, 2, formula=formula, bg=C_LBLUE, fmt="0")
    r += 1

# ── 组合权重检查 ───────────────────────────────────────────────────────────
r += 1
w2_hdr(r, 1, "组合权重检查", span=2)
ws2.row_dimensions[r].height = 22
r += 1
w2_cell(r, 1, value="目标仓位合计(%)", bg="F2F2F2", h="left")
w2_cell(r, 2,
    formula=f'=IFERROR(SUM(候选股评分!Z{START_ROW}:Z{last_data_row}),"")',
    bg=C_ORANGE, fmt="0.0")
r += 1
w2_cell(r, 1, value="是否满仓（合计=100%）", bg="F2F2F2", h="left")
w2_cell(r, 2,
    formula=f'=IF(IFERROR(SUM(候选股评分!Z{START_ROW}:Z{last_data_row}),0)=100,"✅ 满仓","⚠️ 未满仓")',
    bg=C_ORANGE)

# ── 税效率分析 ───────────────────────────────────────────────────────────
r += 2
w2_hdr(r, 1, "税效率提示", bg=C_AMBER, span=2)
ws2.row_dimensions[r].height = 22
r += 1
notes = [
    "港本地股：预扣税 0%，税效率最高，建议配置 40–50%",
    "H股 & A股：预扣税 10%，税后收益率 = 税前 × 90%",
    "美股：预扣税 30%，税后收益率 = 税前 × 70%",
    "建议美股仅配置税前股息率 > 5% 且质量极高的标的",
    "港美两地无双重税收协定，美股预扣税不可在港抵扣",
]
for note in notes:
    ws2.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
    cell = ws2.cell(r, 1, value=note)
    cell.fill = fill("FFF2CC")
    cell.font = Font(size=10, name="微软雅黑")
    cell.alignment = align(h="left")
    cell.border = border()
    r += 1

# ════════════════════════════════════════════════════════════════════════════
# Sheet 3 — 评分规则说明
# ════════════════════════════════════════════════════════════════════════════
ws3 = wb.create_sheet("评分规则说明")
ws3.sheet_view.showGridLines = False
ws3.column_dimensions["A"].width = 30
ws3.column_dimensions["B"].width = 40
ws3.column_dimensions["C"].width = 10
ws3.column_dimensions["D"].width = 30
ws3.column_dimensions["E"].width = 40
ws3.column_dimensions["F"].width = 10

def w3_hdr(row, col, text, bg=C_NAVY, span=3):
    ws3.merge_cells(start_row=row, start_column=col, end_row=row, end_column=col+span-1)
    cell = ws3.cell(row=row, column=col, value=text)
    cell.fill = fill(bg)
    cell.font = font(bold=True, color=C_WHITE, size=11)
    cell.alignment = align()
    cell.border = border()
    ws3.row_dimensions[row].height = 22

def w3_row(row, col, label, desc, score, bg1="F2F2F2", bg2=C_WHITE):
    c1 = ws3.cell(row, col, label)
    c1.fill = fill(bg1); c1.font = font(size=10); c1.alignment = align(h="left"); c1.border = border()
    c2 = ws3.cell(row, col+1, desc)
    c2.fill = fill(bg2); c2.font = font(size=10); c2.alignment = align(h="left", wrap=True); c2.border = border()
    c3 = ws3.cell(row, col+2, score)
    c3.fill = fill(C_LGREEN); c3.font = font(bold=True, size=10); c3.alignment = align(); c3.border = border()

# 标题
ws3.merge_cells("A1:F1")
cell = ws3.cell(1, 1, "评分规则详细说明（香港税务身份）")
cell.fill = fill(C_NAVY)
cell.font = Font(bold=True, color=C_WHITE, size=14, name="微软雅黑")
cell.alignment = align()
cell.border = border()
ws3.row_dimensions[1].height = 30

# 左侧：股息收益率 + 稳定性
r = 3
w3_hdr(r, 1, "① 税后股息收益率  权重 35%", C_TEAL)
r += 1
rules_yield = [
    ("≥ 7%",        "出色的税后现金回报",          "35分"),
    ("6% – 7%",     "高质量股息收益",               "30分"),
    ("5% – 6%",     "良好税后回报",                 "25分"),
    ("4% – 5%",     "尚可，需其他维度弥补",         "18分"),
    ("3% – 4%",     "偏低，谨慎配置",               "10分"),
    ("< 3%",        "❌ 直接排除（不符合高股息定义）","0分"),
]
for l, d, s in rules_yield:
    ws3.row_dimensions[r].height = 18
    w3_row(r, 1, l, d, s)
    r += 1

r += 1
w3_hdr(r, 1, "② 股息稳定性  权重 30%（共4子项，满30分）", C_AMBER)
r += 1
rules_stab = [
    ("连续分红年数（满10分）", "≥10年=10 / 5–9年=7 / 3–4年=4 / <3年=0", ""),
    ("近5年股息CAGR（满8分）", "≥5%=8 / 0–5%=5 / 负增长=0", ""),
    ("派息率（满7分）",        "30–70%=7 / 70–85%=4 / 其他=1", ""),
    ("FCF覆盖率（满5分）",     "≥1.2x=5 / 1.0–1.2x=3 / <1.0x=0", ""),
]
for l, d, s in rules_stab:
    ws3.row_dimensions[r].height = 20
    w3_row(r, 1, l, d, "→", bg1="FFF2CC", bg2="FFFBF0")
    r += 1

# 右侧：波动率 + 质量
r2 = 3
w3_hdr(r2, 4, "③ 价格波动率  权重 20%（共2子项，满20分）", "2E75B6")
r2 += 1
rules_vol = [
    ("3年波动率（满12分）",  "< 15%=12 / 15–20%=9 / 20–30%=5 / >30%=0\n⚠️ >40% 触发硬性排除", ""),
    ("Beta（满8分）",       "< 0.6=8 / 0.6–0.8=6 / 0.8–1.0=3 / ≥1.0=0\n基准：A股对沪深300 / 港股对恒指 / 美股对S&P500", ""),
]
for l, d, s in rules_vol:
    ws3.row_dimensions[r2].height = 32
    w3_row(r2, 4, l, d, "→", bg1=C_LBLUE, bg2="EEF6FF")
    r2 += 1

r2 += 1
w3_hdr(r2, 4, "④ 基本面质量  权重 15%（共3子项，满15分）", C_DKGREEN)
r2 += 1
rules_qual = [
    ("ROE 3年均值（满5分）",   "≥15%=5 / 10–15%=3 / 5–10%=1 / <5%=0\n金融股用资本充足率替代负债率指标", ""),
    ("资产负债率（满5分）",    "< 40%=5 / 40–60%=3 / 60–75%=1 / ≥75%=0\n（银行/保险替换为资本/偿付能力充足率）", ""),
    ("净利润正增长年数（满5分）","近3年全正增长=5 / 2年=3 / 1年=1 / 0年=0", ""),
]
for l, d, s in rules_qual:
    ws3.row_dimensions[r2].height = 32
    w3_row(r2, 4, l, d, "→", bg1=C_LGREEN, bg2="F0FFF0")
    r2 += 1

# 黑名单说明
max_r = max(r, r2) + 2
w3_hdr(max_r, 1, "黑名单硬性排除条件（任一触发 → 无论得分多高均排除）", "C00000", span=6)
max_r += 1
blacklist_rules = [
    ("税后股息率 < 3%",          "不符合高股息策略定义"),
    ("3年年化波动率 > 40%",       "不符合低波动策略定义"),
    ("FCF覆盖率 < 0.8x",          "股息缺乏自由现金流支撑，靠融资分红"),
    ("5年内有股息削减记录",       "历史上主动减少股息，可靠性存疑"),
    ("近12个月净亏损 / ST股",     "基本面或合规存在实质性问题"),
]
for i, (cond, reason) in enumerate(blacklist_rules):
    bg = "FFE0E0" if i % 2 == 0 else "FFF0F0"
    ws3.merge_cells(start_row=max_r, start_column=1, end_row=max_r, end_column=2)
    c1 = ws3.cell(max_r, 1, cond)
    c1.fill = fill(bg); c1.font = font(bold=True, size=10, color="C00000"); c1.alignment = align(h="left"); c1.border = border()
    ws3.merge_cells(start_row=max_r, start_column=3, end_row=max_r, end_column=6)
    c2 = ws3.cell(max_r, 3, reason)
    c2.fill = fill(bg); c2.font = font(size=10); c2.alignment = align(h="left"); c2.border = border()
    ws3.row_dimensions[max_r].height = 18
    max_r += 1

# 税务说明
max_r += 1
w3_hdr(max_r, 1, "税务对照表（香港居民）", C_TEAL, span=6)
max_r += 1
tax_rows = [
    ("市场",          "股票类型",                "预扣税率",  "税后换算",         "香港本地税"),
    ("港股",          "本地注册公司（汇丰/领展等）","0%",      "税前 × 100%",     "无"),
    ("港股",          "H股（内地注册在港上市）",   "10%",     "税前 × 90%",      "无"),
    ("A股",          "沪深港通个人投资者",         "10%",     "税前 × 90%",      "无"),
    ("美股",          "所有普通股及REIT",          "30%",     "税前 × 70%",      "无"),
]
for i, (m, t, r_tax, calc, local) in enumerate(tax_rows):
    bg = C_NAVY if i == 0 else ("E8F4FD" if i % 2 == 0 else C_WHITE)
    fg = C_WHITE if i == 0 else "000000"
    for j, val in enumerate([m, t, r_tax, calc, local]):
        c = ws3.cell(max_r, j+1, val)
        c.fill = fill(bg); c.font = font(bold=(i==0), color=fg, size=10)
        c.alignment = align(h="center" if j != 1 else "left")
        c.border = border()
    ws3.row_dimensions[max_r].height = 20
    max_r += 1

# ─── 保存 ───────────────────────────────────────────────────────────────────
# 调整 sheet 顺序
wb.active = ws  # 打开时默认显示评分表

wb.save(OUTPUT)
print(f"✅ Excel 文件已生成：{OUTPUT}")
