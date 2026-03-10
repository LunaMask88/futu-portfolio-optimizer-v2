#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 高股息低波动模型框架说明 v2.docx"""

import os
from docx import Document
from docx.shared import Pt, Cm, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
import copy

def _set_ea_font(element, font_name="微软雅黑"):
    """安全设置东亚（中文）字体，自动创建缺失的 rPr/rFonts 元素"""
    rPr = element.get_or_add_rPr()
    rFonts = rPr.get_or_add_rFonts()
    rFonts.set(qn("w:eastAsia"), font_name)

_HERE = os.path.dirname(os.path.abspath(__file__))
OUT   = os.path.join(_HERE, "高股息低波动模型框架说明_v3.docx")

# ── 颜色常量 ──────────────────────────────────────────────────────────────
NAVY    = RGBColor(0x1F, 0x38, 0x64)
TEAL    = RGBColor(0x17, 0x62, 0x96)
DKGREEN = RGBColor(0x37, 0x56, 0x23)
AMBER   = RGBColor(0xC5, 0x5A, 0x11)
RED     = RGBColor(0xC0, 0x00, 0x00)
PURPLE  = RGBColor(0x70, 0x30, 0xA0)
DKBLUE  = RGBColor(0x24, 0x3F, 0x60)
GRAY    = RGBColor(0x40, 0x40, 0x40)
WHITE   = RGBColor(0xFF, 0xFF, 0xFF)
BLACK   = RGBColor(0x00, 0x00, 0x00)
LGRAY   = RGBColor(0xF2, 0xF2, 0xF2)
LGREEN  = RGBColor(0xE2, 0xEF, 0xDA)
LYELLOW = RGBColor(0xFF, 0xF2, 0xCC)
LBLUE   = RGBColor(0xDD, 0xEE, 0xFF)
LORANGE = RGBColor(0xFC, 0xE4, 0xD6)
LPURPLE = RGBColor(0xED, 0xE7, 0xF6)

doc = Document()

# ── 页面设置 ──────────────────────────────────────────────────────────────
sec = doc.sections[0]
sec.page_width  = Cm(21.0)
sec.page_height = Cm(29.7)
sec.left_margin = sec.right_margin = Cm(2.5)
sec.top_margin  = sec.bottom_margin = Cm(2.2)

# ── 全局默认字体 ──────────────────────────────────────────────────────────
style = doc.styles["Normal"]
style.font.name = "Arial"
style.font.size = Pt(10.5)
_set_ea_font(style.element)

# ─── 辅助函数 ─────────────────────────────────────────────────────────────
def set_cell_bg(cell, rgb: RGBColor):
    tc   = cell._tc
    tcPr = tc.get_or_add_tcPr()
    shd  = OxmlElement("w:shd")
    shd.set(qn("w:val"),   "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"),  f"{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}")
    tcPr.append(shd)

def set_cell_border(cell, top=True, bottom=True, left=True, right=True,
                    color="BFBFBF", size="6"):
    tc   = cell._tc
    tcPr = tc.get_or_add_tcPr()
    tcBorders = OxmlElement("w:tcBorders")
    for side, enabled in [("top",top),("bottom",bottom),
                          ("left",left),("right",right)]:
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"),   "single" if enabled else "none")
        el.set(qn("w:sz"),    size)
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)
        tcBorders.append(el)
    tcPr.append(tcBorders)

def para(text="", bold=False, italic=False, size=10.5, color=BLACK,
         align=WD_ALIGN_PARAGRAPH.LEFT, space_before=0, space_after=4,
         left_indent=0):
    p = doc.add_paragraph()
    p.paragraph_format.alignment    = align
    p.paragraph_format.space_before = Pt(space_before)
    p.paragraph_format.space_after  = Pt(space_after)
    p.paragraph_format.left_indent  = Cm(left_indent)
    if text:
        run = p.add_run(text)
        run.bold   = bold
        run.italic = italic
        run.font.size  = Pt(size)
        run.font.color.rgb = color
        run.font.name  = "Arial"
        _set_ea_font(run.font.element)
    return p

def heading(text, level=1):
    """自定义标题样式"""
    size_map   = {1:18, 2:14, 3:12, 4:11}
    color_map  = {1:NAVY, 2:TEAL, 3:DKGREEN, 4:AMBER}
    before_map = {1:18, 2:14, 3:10, 4:8}
    after_map  = {1:6,  2:5,  3:4,  4:3}
    p = para(text, bold=True, size=size_map[level], color=color_map[level],
             space_before=before_map[level], space_after=after_map[level])
    if level == 1:
        # 加下划线装饰
        p.runs[0].underline = False
        # 加粗下横线段落边框
        pPr = p._p.get_or_add_pPr()
        pBdr = OxmlElement("w:pBdr")
        bot = OxmlElement("w:bottom")
        bot.set(qn("w:val"),   "single")
        bot.set(qn("w:sz"),    "6")
        bot.set(qn("w:color"), f"{NAVY[0]:02X}{NAVY[1]:02X}{NAVY[2]:02X}")
        pBdr.append(bot)
        pPr.append(pBdr)
    return p

def bullet(text, bold_prefix="", level=0):
    indent = 0.5 + level * 0.5
    p = doc.add_paragraph()
    p.paragraph_format.left_indent  = Cm(indent)
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after  = Pt(2)
    # 手动加圆点
    run0 = p.add_run("•  ")
    run0.font.color.rgb = TEAL
    run0.font.size = Pt(10.5)
    if bold_prefix:
        rb = p.add_run(bold_prefix)
        rb.bold = True; rb.font.size = Pt(10.5)
        rb.font.color.rgb = BLACK
        _set_ea_font(rb.font.element)
    if text:
        rt = p.add_run(text)
        rt.font.size = Pt(10.5)
        rt.font.color.rgb = BLACK
        _set_ea_font(rt.font.element)
    return p

def note_box(text, color=LYELLOW, text_color=RGBColor(0x7F,0x60,0x00)):
    """着色提示框（单列单行表格模拟）"""
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.LEFT
    cell = tbl.cell(0,0)
    set_cell_bg(cell, color)
    set_cell_border(cell, color="BFBFBF")
    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after  = Pt(3)
    p.paragraph_format.left_indent  = Cm(0.3)
    run = p.add_run(text)
    run.font.size = Pt(10); run.font.color.rgb = text_color
    _set_ea_font(run.font.element)
    doc.add_paragraph()

def simple_table(headers, rows, col_widths=None, header_bg=NAVY,
                 stripe_bg=LGRAY, bold_first_col=False):
    n_cols = len(headers)
    tbl = doc.add_table(rows=1 + len(rows), cols=n_cols)
    tbl.alignment = WD_TABLE_ALIGNMENT.LEFT
    tbl.style = "Table Grid"

    # 列宽
    if col_widths:
        for i, w in enumerate(col_widths):
            for cell in tbl.columns[i].cells:
                cell.width = Cm(w)

    # 表头行
    for j, hdr in enumerate(headers):
        cell = tbl.cell(0, j)
        set_cell_bg(cell, header_bg)
        set_cell_border(cell)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(3)
        p.paragraph_format.space_after  = Pt(3)
        run = p.add_run(hdr)
        run.bold = True; run.font.size = Pt(9.5)
        run.font.color.rgb = WHITE
        _set_ea_font(run.font.element)

    # 数据行
    for i, row in enumerate(rows):
        bg = stripe_bg if i % 2 == 0 else RGBColor(0xFF,0xFF,0xFF)
        for j, val in enumerate(row):
            cell = tbl.cell(i+1, j)
            set_cell_bg(cell, bg)
            set_cell_border(cell)
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT if j == 0 else WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after  = Pt(2)
            run = p.add_run(str(val))
            run.bold = bold_first_col and j == 0
            run.font.size = Pt(10)
            run.font.color.rgb = (RED if str(val).startswith("❌") else
                                  DKGREEN if str(val).startswith("✅") else BLACK)
            _set_ea_font(run.font.element)

    doc.add_paragraph()
    return tbl

# ════════════════════════════════════════════════════════════════════════════
# 封面
# ════════════════════════════════════════════════════════════════════════════
para()
p = para("高股息低波动投资组合", bold=True, size=26, color=NAVY,
         align=WD_ALIGN_PARAGRAPH.CENTER, space_before=40, space_after=4)
p = para("模型框架说明书  v3.0", bold=True, size=16, color=TEAL,
         align=WD_ALIGN_PARAGRAPH.CENTER, space_after=8)

# 封面信息表
cov = doc.add_table(rows=5, cols=2)
cov.alignment = WD_TABLE_ALIGNMENT.CENTER
cov_items = [
    ("税务身份", "香港居民（HK Tax Resident）"),
    ("选股池",   "港股（本地 + H股）/ A股（沪深港通）/ 美股"),
    ("版本",     "v3.0  —  含每日复查系统 + 评分加权仓位 + 融资打新建议"),
    ("更新日期", "2026年3月"),
    ("数据来源", "yfinance 历史价格与股息 / 公司公告"),
]
for i,(k,v) in enumerate(cov_items):
    c0,c1 = cov.cell(i,0), cov.cell(i,1)
    set_cell_bg(c0, NAVY);   set_cell_bg(c1, LGRAY)
    set_cell_border(c0); set_cell_border(c1)
    c0.width = Cm(4); c1.width = Cm(10)
    for cell, txt, bold, fc in [(c0,k,True,WHITE),(c1,v,False,BLACK)]:
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(4)
        p.paragraph_format.space_after  = Pt(4)
        run = p.add_run(txt); run.bold = bold
        run.font.size = Pt(10.5); run.font.color.rgb = fc
        _set_ea_font(run.font.element)

doc.add_page_break()

# ════════════════════════════════════════════════════════════════════════════
# 第一章  策略概述
# ════════════════════════════════════════════════════════════════════════════
heading("一、策略概述", 1)
para("本策略以控制波动风险为前提，最大化香港居民的税后实际现金股息回报，同时通过基本面质量筛选确保股息的可持续性。v2 版本在原有四维评分模型基础上，针对以下三大核心风险进行了针对性改进：",
     space_after=6)

simple_table(
    ["改进项", "v1 做法", "v2 改进", "解决的风险"],
    [
        ["超额利差过滤",   "仅设绝对股息率门槛（≥3%）",
         "税后股息率须超过无风险利率≥2%（动态门槛）",
         "利率环境变化时自动收紧入选标准"],
        ["银行专项评分",   "资产负债率统一评分，银行得0分",
         "金融股改用资本充足率+NPL替代",
         "银行股不再因高负债率被错误惩罚"],
        ["周期股上限",     "无行业集中度控制",
         "煤炭/能源类总仓位硬性上限15%",
         "防止周期顶部高股息诱导过度集中"],
    ],
    col_widths=[3.0, 4.0, 5.0, 4.0], header_bg=NAVY,
)

heading("四大支柱", 2)
simple_table(
    ["支柱", "权重", "核心目标"],
    [
        ["税后股息收益率",  "35%", "最大化实际到手现金回报；动态无风险利率利差过滤"],
        ["股息稳定性",      "30%", "规避股息削减风险；FCF可持续性验证"],
        ["价格波动率",      "20%", "控制组合波动，提升夏普比率"],
        ["基本面质量",      "15%", "确保股息有财务支撑；金融股专项评分"],
    ],
    col_widths=[4.0, 2.5, 9.5], header_bg=TEAL,
)

# ════════════════════════════════════════════════════════════════════════════
# 第二章  税务处理
# ════════════════════════════════════════════════════════════════════════════
heading("二、税务处理（香港居民）", 1)
para("香港本地无股息税、无资本利得税。税负全部来自来源国预扣税（Withholding Tax）。", space_after=6)

simple_table(
    ["市场", "股票类型", "预扣税率", "税后换算", "备注"],
    [
        ["港股", "本地注册（汇丰、领展等）",   "0%",  "税前 × 100%", "税效率最高"],
        ["港股", "H股（内地注册在港上市）",     "10%", "税前 × 90%",  ""],
        ["A股",  "沪深港通个人投资者",           "10%", "税前 × 90%",  "人民币计价，存在汇率风险"],
        ["美股", "所有普通股及 REIT",            "30%", "税前 × 70%",  "港美无税收协定，不可抵扣"],
    ],
    col_widths=[2.0, 5.0, 2.5, 3.5, 3.0], header_bg=TEAL,
)

note_box("⚠ 关键推论：相同税前股息率下，税后到手金额排序为：港本地股 > H股 ≈ A股 >> 美股。"
         "美股必须税前超过 7% 以上，税后才接近港股 5% 水平。",
         color=LYELLOW, text_color=RGBColor(0x7F,0x60,0x00))

heading("无风险利率动态门槛（v2 新增）", 2)
para("v2 版本引入超额利差概念。设无风险利率为 r（默认取港元短期国债收益率或活期利率），要求：", space_after=4)
note_box("税后股息率 − 无风险利率 r ≥ 2%\n\n"
         "即：当 r = 4%，最低税后股息率门槛自动升至 6%。\n"
         "当 r 下降至 2%，门槛降至 4%。\n"
         "此规则内置于 Excel 黑名单公式，修改「参数设置」Sheet 中的 r 值后即时生效。",
         color=LPURPLE, text_color=RGBColor(0x4A,0x14,0x8C))

# ════════════════════════════════════════════════════════════════════════════
# 第三章  评分模型
# ════════════════════════════════════════════════════════════════════════════
heading("三、评分模型（满分 100 分）", 1)
para("每只候选股从以下四个维度独立打分，加权求和得出综合得分。", space_after=6)

heading("3.1  维度一：税后股息收益率（满 35 分）", 2)
simple_table(
    ["税后股息率区间", "得分", "含义"],
    [
        ["≥ 7%",   "35", "出色的税后现金回报"],
        ["6% – 7%","30", "高质量股息收益"],
        ["5% – 6%","25", "良好回报"],
        ["4% – 5%","18", "尚可，需其他维度弥补"],
        ["3% – 4%","10", "偏低，谨慎配置"],
        ["< 3%",    "0", "❌ 触发黑名单，直接排除"],
    ],
    col_widths=[4.0, 2.5, 9.5], header_bg=TEAL,
)

heading("3.2  维度二：股息稳定性（满 30 分，4 子项）", 2)
simple_table(
    ["子项", "满分", "评分规则"],
    [
        ["连续分红年数",       "10", "≥10年=10 / 5–9年=7 / 3–4年=4 / <3年=0"],
        ["近5年股息 CAGR",    " 8", "≥5%=8 / 0–5%=5 / 负增长=0"],
        ["派息率",             " 7", "30–70%=7（可持续区间）/ 70–85%=4 / 其余=1"],
        ["FCF 覆盖率",         " 5", "≥1.2x=5 / 1.0–1.2x=3 / <1.0x=0\n<0.8x 额外触发黑名单排除"],
    ],
    col_widths=[4.0, 2.0, 10.0], header_bg=AMBER,
)

heading("3.3  维度三：价格波动率（满 20 分，2 子项）", 2)
simple_table(
    ["子项", "满分", "评分规则"],
    [
        ["3年年化波动率",  "12", "<15%=12 / 15–20%=9 / 20–30%=5 / >30%=0\n>40% 触发黑名单排除"],
        ["Beta（市场Beta）"," 8", "<0.6=8 / 0.6–0.8=6 / 0.8–1.0=3 / ≥1.0=0\n基准：A股对沪深300 / 港股对恒指 / 美股对S&P500"],
    ],
    col_widths=[4.0, 2.0, 10.0], header_bg=DKBLUE,
)

heading("3.4  维度四：基本面质量（满 15 分）— v2 金融股专项", 2)
para("v2 版本根据「是否金融股」标记分两套子项：", space_after=4)

simple_table(
    ["子项", "满分", "非金融股规则", "金融股替代规则"],
    [
        ["盈利质量（ROE）",   "5",
         "≥15%=5 / 10–15%=3 / 5–10%=1 / <5%=0",
         "相同规则（两类均适用）"],
        ["杠杆/资本充足率",   "5",
         "资产负债率：<40%=5 / 40–60%=3 / 60–75%=1 / ≥75%=0",
         "资本充足率：≥15%=5 / 12–15%=3 / 10–12%=1 / <10%=0\n保险：偿付能力充足率÷10后套用同一公式"],
        ["成长稳定/资产质量", "5",
         "近3年净利润正增长年数：3年=5 / 2年=3 / 1年=1 / 0年=0",
         "不良贷款率（NPL）：≤0.8%=5 / 0.8–1.5%=3 / 1.5–2.5%=1 / >2.5%=0"],
    ],
    col_widths=[3.5, 1.5, 5.5, 5.5], header_bg=DKGREEN,
)

note_box("设计原理：银行/保险的资产负债率天然超过90%，若用统一公式会得0分，导致对金融股的评估严重失真。\n"
         "v2 改用「资本充足率」衡量安全边际，用「NPL」衡量资产质量，两者才是银行股息可持续性的核心指标。",
         color=LGREEN, text_color=DKGREEN)

# ════════════════════════════════════════════════════════════════════════════
# 第四章  黑名单规则
# ════════════════════════════════════════════════════════════════════════════
heading("四、黑名单硬性排除规则", 1)
para("以下任一条件触发，无论综合评分多高，该标的直接排除：", space_after=6)

simple_table(
    ["排除条件", "v1/v2", "触发逻辑", "针对的风险"],
    [
        ["税后股息率 < 3%",             "v1",   "绝对值门槛，始终有效",                        "不符合高股息定义"],
        ["超额利差 < 2%",               "v2新增","税后股息率 − 无风险利率 < 2%",               "利率环境下无实质超额回报"],
        ["3年年化波动率 > 40%",         "v1",   "波动率极端，不符合低波动定义",                "策略定位冲突"],
        ["FCF 覆盖率 < 0.8x",           "v1",   "自由现金流不足以支撑股息（银行股豁免）",      "股息不可持续"],
        ["5年内有股息削减记录",         "v1",   "历史上主动减少派息",                          "股息可靠性存疑"],
        ["近12个月净亏损 / ST股",       "v1",   "基本面或合规存在实质性问题",                  "基本面恶化"],
    ],
    col_widths=[4.0, 2.0, 5.0, 5.0], header_bg=RED,
)

note_box("实际效果（无风险利率 4%，利差门槛 2%）：30只候选股中，17只被排除，仅13只通过。\n"
         "最显著的效果：全部5只美股被排除——30%预扣税后，没有一只能达到6%的税后股息率门槛。",
         color=LORANGE, text_color=RGBColor(0xC0,0x50,0x00))

# ════════════════════════════════════════════════════════════════════════════
# 第五章  组合构建与风险控制
# ════════════════════════════════════════════════════════════════════════════
heading("五、组合构建与风险控制", 1)

heading("5.1  市场配置建议", 2)
simple_table(
    ["市场", "建议权重", "理由"],
    [
        ["港股（本地注册）", "40–50%", "税效率最高（0%预扣税），推荐作为核心仓位"],
        ["港股（H股）",     "15–20%", "估值低，税率同A股，优质央企高分红"],
        ["A股",            "20–30%", "高股息银行、煤炭、电力、高速公路"],
        ["美股",           "0–15%",  "税负极重，仅配置税前股息率极高且质量卓越的标的"],
    ],
    col_widths=[4.0, 3.0, 9.0], header_bg=TEAL,
)

heading("5.2  风险控制规则（v2 新增）", 2)
simple_table(
    ["规则", "阈值", "检查位置", "说明"],
    [
        ["周期股仓位上限",    "合计 ≤ 15%", "组合统计 Sheet → 风险检查区", "煤炭/能源等 AE 列标记为 Y 的标的合计权重"],
        ["单只银行/保险上限", "≤ 8%",       "人工控制",                   "防止单一金融股信用风险集中"],
        ["单只个股上限",      "≤ 8%",       "人工控制",                   "通用持仓分散原则"],
        ["持仓数量",          "15–25 只",   "人工控制",                   "过少集中风险高，过多管理难度大"],
    ],
    col_widths=[4.0, 2.5, 4.0, 5.5], header_bg=DKBLUE,
)

heading("5.3  参数设置说明（Excel 参数设置 Sheet）", 2)
simple_table(
    ["参数", "默认值", "用途"],
    [
        ["无风险利率参考（港元）", "4.0%",  "动态利差门槛基准；修改后黑名单公式自动联动"],
        ["周期股仓位上限",         "15%",   "组合统计 Sheet 实时校验，超限显示警告"],
        ["银行/保险单股上限",      "8%",    "参考提示，人工控制"],
        ["超额利差最低要求",        "2.0%",  "已内置于黑名单公式，与无风险利率参数联动"],
    ],
    col_widths=[4.5, 2.5, 9.0], header_bg=PURPLE,
)

# ════════════════════════════════════════════════════════════════════════════
# 第六章  再平衡规则
# ════════════════════════════════════════════════════════════════════════════
heading("六、再平衡规则", 1)
simple_table(
    ["触发条件", "频率", "操作"],
    [
        ["年度定期再平衡",          "每年1月",     "重新跑模型评分，替换低分标的，更新无风险利率参数"],
        ["股息被削减",              "事件驱动",    "立即评估，Q列标记Y，下次评分自动排除"],
        ["银行 NPL > 2.5%",        "季报后检查",  "降低持仓权重，列入观察名单"],
        ["银行 NIM 持续压缩",       "半年报检查",  "评估股息可持续性，考虑减仓"],
        ["周期股仓位超 15%",        "实时监控",    "Excel 组合统计 Sheet 会自动提醒"],
        ["个股权重偏离目标 ±3%",    "月度检查",    "触发再平衡操作"],
        ["无风险利率变化 > 1%",     "政策变化后",  "更新参数设置!B2，自动重算超额利差过滤结果"],
    ],
    col_widths=[4.5, 3.0, 8.5], header_bg=DKGREEN,
)

heading("季度固定复查项（Excel 组合统计 Sheet 提醒）", 2)
for item in [
    "更新所有银行 NPL 不良贷款率（季报发布后）",
    "更新所有银行 NIM 净息差（半年报/年报发布后）",
    "更新煤炭/周期股最新派息率与 FCF 覆盖率",
    "重新计算各标的 3 年年化波动率与 Beta",
    "检查无风险利率参数是否需要调整",
    "复核超额利差列（AB列）是否仍满足 ≥2% 要求",
]:
    bullet(item)

# ════════════════════════════════════════════════════════════════════════════
# 第七章  历史回测
# ════════════════════════════════════════════════════════════════════════════
heading("七、历史回测（真实历史数据，yfinance）", 1)
note_box("⚠  重要声明：以下回测结果存在前视偏差（Look-ahead Bias）——所用13只股票是基于2026年3月模型筛选出来的当前通过股票，\n"
         "回头审视其历史表现会高估策略实际可实现收益。真实无偏回测需在每个历史时点重新运行当时的筛选模型。",
         color=LORANGE, text_color=RGBColor(0xC0,0x50,0x00))

heading("7.1  三场景定义", 2)
simple_table(
    ["场景", "说明"],
    [
        ["场景① 不复投",          "税后股息以现金持有，不买入额外份额。收益 = 价格涨跌 + 现金股息累计"],
        ["场景② 税后分红复投",    "税后股息在除息日按当日收盘价买入额外份额，滚动复利。收益 > 场景①"],
        ["Benchmark: ^HSI",       "恒生指数价格指数（不含股息），反映港股整体价格变动"],
        ["Benchmark: 2800.HK",    "盈富基金全收益（价格+股息），追踪恒生指数，0%预扣税，更公平的对比基准"],
    ],
    col_widths=[4.5, 11.5], header_bg=DKBLUE,
)

heading("7.2  累计收益对比", 2)
simple_table(
    ["区间", "策略不复投", "策略税后复投", "复投额外收益", "HSI价格", "盈富全收益", "超出盈富"],
    [
        ["1年（2025–2026）",  "+25.7%", "+26.6%", "+0.9%",  "+6.3%",  "+8.9%",  "+16.8%"],
        ["3年（2023–2026）",  "+58.8%", "+68.5%", "+9.6%",  "+25.4%", "+35.7%", "+23.2%"],
        ["5年（2021–2026）",  "+82.7%", "+106.7%","+23.9%", "-9.8%",  "+2.4%",  "+80.3%"],
        ["10年（2016–2026）", "+140.3%","+206.8%","+66.6%", "+27.8%", "+65.1%", "+75.2%"],
    ],
    col_widths=[4.0, 2.8, 3.0, 2.8, 2.5, 2.8, 2.5], header_bg=DKGREEN,
)

heading("7.3  年化收益率", 2)
simple_table(
    ["区间", "策略不复投（年化）", "策略税后复投（年化）", "盈富基金（年化）"],
    [
        ["1年",  "25.7%", "26.6%", "8.9%"],
        ["3年",  "16.7%", "19.0%", "10.7%"],
        ["5年",  "12.9%", "15.6%", "0.5%"],
        ["10年", " 9.2%", "11.7%", "5.1%"],
    ],
    col_widths=[3.5, 5.0, 5.0, 5.0], header_bg=DKBLUE,
)

heading("7.4  关键发现", 2)
bullet("", bold_prefix="10年后股息收益（+71.5%）超过价格收益（+68.7%）：",
       level=0)
para("   高股息策略的本质得到验证——持续稳定的现金流在长期构建相当可观的绝对回报，即便股价停滞不前。", space_after=4, left_indent=0.8)

bullet("", bold_prefix="分红复投的复利效应随时间急剧放大：", level=0)
para("   1年仅多+0.9%，但10年复利后额外多+66.6%。高股息率（6–9%）意味着每年可再投入的现金量大，雪球效应显著。", space_after=4, left_indent=0.8)

bullet("", bold_prefix="5年维度策略 vs 恒生最悬殊（+80个百分点）：", level=0)
para("   2021–2026年港股跌跌不休（监管打压、地产危机、美元加息），HSI全收益仅+2.4%。策略依靠煤炭股（+180–293%）和汇丰强劲反弹撑起+82.7%。", space_after=4, left_indent=0.8)

# ════════════════════════════════════════════════════════════════════════════
# 第八章  主要风险提示
# ════════════════════════════════════════════════════════════════════════════
heading("八、主要风险提示", 1)

heading("8.1  结构性风险", 2)
simple_table(
    ["风险类型", "具体描述", "v2 应对措施"],
    [
        ["股息陷阱",     "高股息率可能来自股价大跌而非优质分红。股价跌50%，股息率自动翻倍，模型评分反而更高。",
         "超额利差过滤 + FCF 覆盖率黑名单"],
        ["低波动陷阱",   "历史低波动率可能是景气顶部假象。煤炭股在高煤价期间波动率低，一旦周期反转急剧放大。",
         "周期股上限15% + 季度复查波动率"],
        ["利率敏感性",   "高股息股本质是「债券替代品」，利率上行时估值收缩；高负债的公用事业/REIT融资成本同步上升。",
         "动态无风险利率门槛；门槛自动随利率升高"],
        ["滞胀双杀",     "利率上行（估值收缩）+ 经济下行（股息不可持续）同时发生，是策略历史上表现最差的环境。",
         "无有效对冲，需依靠充足的超额利差作安全垫"],
    ],
    col_widths=[3.0, 6.5, 6.5], header_bg=RED,
)

heading("8.2  模型设计缺陷", 2)
simple_table(
    ["缺陷", "说明", "建议处理"],
    [
        ["历史数据后视偏差",     "所有评分基于过去数据，历史表现无法直接预测未来。",
         "加入前瞻性指标（分析师预测股息、行业景气指数）"],
        ["行业隐性集中",         "30只候选股中，银行占30%、煤炭13%、电信10%，看似分散实为高度集中于「低增长+强监管」行业。",
         "单一行业硬性上限30%；周期股15%上限"],
        ["汇率未调整",           "A股以人民币计价，回测数据未做港元换算，可能低估/高估A股真实收益。",
         "长期持有时关注人民币/港元汇率趋势"],
        ["银行FCF指标缺失",      "9只银行股FCF留空，可持续性核心指标不完整。",
         "改用资本充足率+NPL+NIM三指标组合替代"],
    ],
    col_widths=[3.5, 6.0, 6.5], header_bg=AMBER,
)

# ════════════════════════════════════════════════════════════════════════════
# 第九章  候选股池与评分结果
# ════════════════════════════════════════════════════════════════════════════
heading("九、候选股池与当前评分（2026年3月）", 1)
note_box("以下评分基于 v2 模型（无风险利率 4%，超额利差门槛 2%），即最低税后股息率门槛为 6%。",
         color=LBLUE, text_color=DKBLUE)

heading("通过黑名单的 13 只股票（按综合得分排序）", 2)
simple_table(
    ["排名", "代码", "名称", "市场", "税后股息%", "超额利差", "综合得分", "标注"],
    [
        ["1",  "0941.HK",   "中国移动",     "H股",    "6.75%", "+2.75%", "90/100", "均衡最优"],
        ["2",  "1088.HK",   "中国神华H",    "H股",    "8.55%", "+4.55%", "89/100", "⚡周期股"],
        ["3",  "601088.SS", "中国神华A",    "A股",    "7.92%", "+3.92%", "89/100", "⚡周期股"],
        ["4",  "601225.SS", "陕西煤业",     "A股",    "7.65%", "+3.65%", "86/100", "⚡周期股"],
        ["5",  "6823.HK",   "香港电讯",     "港本地", "8.50%", "+4.50%", "81/100", "波动最低"],
        ["6",  "1398.HK",   "工商银行H",    "H股",    "7.02%", "+3.02%", "80/100", "🏦银行"],
        ["7",  "600377.SS", "宁沪高速",     "A股",    "6.12%", "+2.12%", "80/100", ""],
        ["8",  "0011.HK",   "恒生银行",     "港本地", "6.80%", "+2.80%", "78/100", "🏦银行"],
        ["9",  "0006.HK",   "电能实业",     "港本地", "7.80%", "+3.80%", "78/100", ""],
        ["10", "0939.HK",   "建设银行H",    "H股",    "6.75%", "+2.75%", "77/100", "🏦银行"],
        ["11", "0005.HK",   "汇丰控股",     "港本地", "7.20%", "+3.20%", "73/100", "🏦银行"],
        ["12", "0778.HK",   "置富产业信托", "港本地", "7.50%", "+3.50%", "72/100", "REIT"],
        ["13", "0823.HK",   "领展房产基金", "港本地", "6.50%", "+2.50%", "69/100", "REIT"],
    ],
    col_widths=[1.5, 3.0, 4.0, 2.5, 2.5, 2.5, 2.5, 2.5], header_bg=DKGREEN,
)

note_box("周期股控制：排名2–4均为煤炭股，按周期股仓位上限规则，三者合计不超过15%（各约5%）。\n"
         "若不加上限，煤炭股评分高可能导致集中度过高，遭遇煤价下行周期时损失惨重。",
         color=LYELLOW, text_color=RGBColor(0x7F,0x60,0x00))

# ════════════════════════════════════════════════════════════════════════════
# 第十章  每日复查系统（daily_review.py）
# ════════════════════════════════════════════════════════════════════════════
heading("十、每日复查系统（daily_review.py）", 1)
para("v3 版本新增 daily_review.py，每日运行后自动从 yfinance 抓取最新市场数据，"
     "在终端打印彩色报告并同步写入 Excel「每日复查」和「最新持仓」Sheet，"
     "实现仓位状态监控、股息/财报提醒和调仓建议一体化。", space_after=6)

heading("10.1  四大功能模块", 2)
simple_table(
    ["模块", "功能说明", "数据来源"],
    [
        ["市场概况",   "^HSI / ^HSCE / ^SPX 当日涨跌幅；^TNX 10年期美债收益率；\nTNX > RFR+0.5% 时触发利率警报",
         "yfinance fast_info"],
        ["仓位监控",   "13只持仓实时价格 vs 上期快照；计算当前实际权重；\n偏离评分建议权重 >±3% 时标记⚖再平衡信号",
         "yfinance fast_info + Excel上期快照"],
        ["股息/财报提醒", "扫描未来30天内的除息日（历史分红间隔推算）；\n财报公告日（yfinance calendar）；最近两次分红增减对比",
         "yfinance dividends + calendar"],
        ["调仓建议",   "❌ 税后股息率跌破 RFR+2% 或黑名单触发 → 建议剔除\n⬆ 股息率上升≥0.5% → 建议关注\n⚖ 仓位偏离>3% → 建议再平衡\n⚠ RFR变化 → 提醒重算利差",
         "本地计算"],
    ],
    col_widths=[2.8, 6.8, 6.4], header_bg=TEAL,
)

heading("10.2  评分加权仓位算法（v3 新增）", 2)
para("v3 版本放弃固定目标权重，改用综合评分比例动态分配仓位建议，并叠加行业集中度上限约束。", space_after=4)
note_box("算法流程：\n"
         "① 黑名单标的：评分置0，建议权重=0%\n"
         "② 初始分配：建议权重 = 该股评分 / 所有合格股评分之和 × 100%\n"
         "③ 迭代封顶（最多5轮）：\n"
         "   • 单只周期股（煤炭/能源）≤ 5%，合计 ≤ 15%\n"
         "   • 单只金融股（银行/保险）≤ 8%\n"
         "   超出部分按比例重新分配给未达上限的标的\n"
         "④ 归一化至合计100%",
         color=LBLUE, text_color=DKBLUE)

simple_table(
    ["行业类型", "单只上限", "合计上限", "适用标的"],
    [
        ["周期股（煤炭/能源）", "5%",  "15%", "中国神华H/A、陕西煤业"],
        ["金融股（银行/保险）", "8%",  "无",  "工行H、恒生、建行H、汇丰"],
        ["其他标的",           "无封顶", "—",  "电信、REIT、公用事业、高速公路"],
    ],
    col_widths=[4.0, 3.0, 3.0, 6.0], header_bg=DKBLUE,
)

heading("10.3  触发条件与建议操作对照", 2)
simple_table(
    ["触发条件", "优先级", "建议操作", "判断逻辑"],
    [
        ["税后股息率 < RFR+2%\n或黑名单条件触发",  "最高 ❌", "建议剔除",       "超额利差不足，持有无实质性回报溢价"],
        ["股息率较上期上升 ≥ 0.5%",               "高   ⬆", "建议增持/关注",   "股息改善，性价比提升，可能值得加仓"],
        ["仓位偏离评分建议 > ±3%",                "中   ⚖", "建议再平衡",       "因股价变动导致权重偏离优化配置"],
        ["RFR 参数较上期变化 > 0.5%",             "低   ⚠", "重算超额利差摘要", "利率环境改变，需复核黑名单状态"],
    ],
    col_widths=[4.0, 2.5, 3.0, 6.5], header_bg=DKGREEN,
)

heading("10.4  Excel 输出 Sheet 结构", 2)
simple_table(
    ["Sheet", "列结构", "存储逻辑"],
    [
        ["每日复查\n（11列）",
         "A运行时间 / B RFR% / C价格快照JSON / D股息率快照JSON\n"
         "E漂移摘要 / F事件数 / G ^HSI涨跌% / H ^TNX收益率%\n"
         "I建议数 / J建议摘要 / K数据完整性",
         "每次运行追加一行；保留最近30行；\nJSON快照供下次运行对比"],
        ["最新持仓\n（17列）",
         "序号/名称/代码/市场/行业/标签/最新价格\n"
         "原固定目标%/评分建议%/当前实际%/与建议差额%\n"
         "税后股息率%/超额利差%/综合评分/黑名单状态/建议操作/近期事件",
         "每次运行全量覆盖写入；\n提供一目了然的持仓快照"],
    ],
    col_widths=[2.5, 7.5, 6.0], header_bg=NAVY,
)

note_box("yfinance 数据可靠性说明：HK股票的 trailingAnnualDividendYield 因 USD/HKD 汇率问题常出现严重低估。\n"
         "daily_review.py 内置合理性校验：若 yfinance 返回值低于硬编码参考值的 40%，自动回退至硬编码值。",
         color=LYELLOW, text_color=RGBColor(0x7F,0x60,0x00))

# ════════════════════════════════════════════════════════════════════════════
# 第十一章  融资打新建议
# ════════════════════════════════════════════════════════════════════════════
heading("十一、融资打新建议（港股 IPO 申购融资）", 1)
para("香港证券行普遍提供「融资打新」服务：以持仓股票作抵押，向券商借取认购资金，在 IPO 上市首日平仓还款。"
     "本节分析本策略持仓组合在该场景下的抵押价值与使用注意事项。", space_after=6)

heading("11.1  LTV（抵押成数）基本概念", 2)
para("LTV（Loan-to-Value Ratio，抵押融资比例）是券商愿意按持仓市值提供贷款的比例。"
     "例如 LTV=60% 意味着市值100万的持仓可借60万认购资金。LTV 越高，"
     "同等持仓可撬动的打新额度越大。LTV 主要由以下因素决定：", space_after=4)
bullet("流动性与日均成交量（成交越活跃，LTV 越高）")
bullet("价格波动率（波动越低，LTV 越高；这是本策略持仓的天然优势）")
bullet("信用评级与财务健康度")
bullet("行业性质（监管行业、周期行业通常有折扣）")
bullet("交易所上市地（港交所 > 沪深通 A 股，A 股通常 LTV=0%）")
para("", space_after=2)

heading("11.2  本组合各持仓 LTV 参考", 2)
note_box("以下 LTV 为典型香港券商（如富途、盈透、中信、招商）的参考区间，\n"
         "实际以各券商最新公告为准，LTV 会随市场波动动态调整。",
         color=LYELLOW, text_color=RGBColor(0x7F,0x60,0x00))
simple_table(
    ["代码", "名称", "类型", "参考LTV", "说明"],
    [
        ["0005.HK",   "汇丰控股",     "港本地蓝筹",   "65–75%", "恒指成分股，流动性极佳，LTV最高"],
        ["0011.HK",   "恒生银行",     "港本地蓝筹",   "60–70%", "恒指成分股，稳定性高"],
        ["0006.HK",   "电能实业",     "港本地蓝筹",   "55–65%", "公用事业，低波动优势"],
        ["6823.HK",   "香港电讯",     "港本地蓝筹",   "55–65%", "低波动，稳定现金流"],
        ["0778.HK",   "置富产业信托", "港本地REIT",   "50–60%", "REIT流动性略低于蓝筹"],
        ["0823.HK",   "领展房产基金", "港本地REIT",   "55–65%", "恒指成分股REIT，流动性较好"],
        ["0941.HK",   "中国移动",     "H股蓝筹",      "55–65%", "恒指成分股，H股中LTV最高档"],
        ["1088.HK",   "中国神华H",    "H股周期股",    "45–55%", "煤炭周期属性，有折扣"],
        ["1398.HK",   "工商银行H",    "H股银行",      "55–65%", "恒指成分股，流动性好"],
        ["0939.HK",   "建设银行H",    "H股银行",      "55–65%", "恒指成分股，流动性好"],
        ["601088.SS", "中国神华A",    "A股（沪股通）","0–20%",  "⚠ 大多数港券商不接受A股抵押"],
        ["601225.SS", "陕西煤业",     "A股（沪股通）","0–20%",  "⚠ 大多数港券商不接受A股抵押"],
        ["600377.SS", "宁沪高速",     "A股（沪股通）","0–20%",  "⚠ 大多数港券商不接受A股抵押"],
    ],
    col_widths=[2.8, 3.0, 3.2, 2.5, 4.5], header_bg=DKBLUE,
)

heading("11.3  A 股持仓是「融资死重」", 2)
para("本组合中，中国神华A、陕西煤业、宁沪高速三只 A 股合计约占 15% 仓位。"
     "在港股账户体系下，这部分持仓的融资抵押价值极为有限：", space_after=4)
bullet("", bold_prefix="主流港券商（富途、盈透）通常不接受沪深股通 A 股作为抵押品，",
       level=0)
para("   即 LTV=0%，持有100万A股，融资额度=0。", space_after=3, left_indent=0.8)
bullet("", bold_prefix="部分内资港券商（中信、招商）可能接受，但折扣极大（LTV约10–20%），",
       level=0)
para("   远低于港股的60–70%。", space_after=3, left_indent=0.8)
bullet("", bold_prefix="实际可融资组合价值 = 总市值 × 加权平均LTV。",
       level=0)
para("   当前组合中A股占15%，如LTV=0%，等效于组合整体可融比例被拉低约10个百分点。",
     space_after=6, left_indent=0.8)

simple_table(
    ["优化方向", "建议操作", "效果"],
    [
        ["替换A股为H股等价物",
         "将中国神华A（601088.SS）替换为\n中国神华H（1088.HK）",
         "LTV从~0%提升至55%；\n股息率相近（税率同为10%）"],
        ["替换A股为港本地股",
         "将宁沪高速替换为港本地公用事业或\nREIT（如港铁、电能实业等）",
         "LTV从~0%提升至55–65%；\n同时提升税效率"],
        ["维持A股不变",
         "如在内地券商账户操作，\nA股LTV正常（60–70%）",
         "适用于内地账户打新，\n不适用于港股IPO融资"],
    ],
    col_widths=[3.5, 5.5, 7.0], header_bg=DKGREEN,
)

heading("11.4  低波动策略的融资天然优势", 2)
para("本策略专注于筛选低波动率股票（3年年化波动率<15%为最高分），这一特性对融资打新有额外好处：", space_after=4)
bullet("", bold_prefix="LTV更高：",
       level=0)
para("   券商对低波动股票给予更高的抵押成数，因为抵押品被强制平仓（Margin Call）的概率更低。",
     space_after=3, left_indent=0.8)
bullet("", bold_prefix="保证金追缴风险更低：",
       level=0)
para("   融资期间若抵押品股价下跌过多，券商会触发追缴保证金。低波动持仓大幅降低此风险，"
     "让资金在 IPO 认购期内安全停留。",
     space_after=3, left_indent=0.8)
bullet("", bold_prefix="持仓稳定，无需被迫减仓：",
       level=0)
para("   高波动股票作抵押时，股价短期波动可能触发Margin Call，迫使低价平仓。"
     "低波动持仓让投资者可以安心等待 IPO 上市日。",
     space_after=6, left_indent=0.8)

heading("11.5  融资打新风险提示", 2)
simple_table(
    ["风险", "说明", "应对建议"],
    [
        ["IPO破发",        "若新股上市跌破发行价，卖出后本金亏损，\n利息照付，净亏损 = 破发幅度 + 融资利息（年化5–8%）",
         "只申购有质量保障的超购热门IPO；\n避免参与有盈利质疑或赛道过时的新股"],
        ["抵押品大幅下跌", "认购期间持仓股价大跌，触发Margin Call，\n需追加保证金或被强制平仓",
         "低波动组合天然防御；\n控制融资比例（建议≤70% LTV）"],
        ["融资利率成本",   "港元融资年利率约5–8%，认购期约3–5天，\n实际成本≈0.05–0.11%/次",
         "确保预期收益率 > 融资成本；\n超额认购率>100倍的热门股值得融资"],
        ["汇率风险",       "A股以人民币计价，打新资金为港元，\nA股价值因汇率波动影响实际LTV",
         "以港股/美股持仓为主要抵押品；\nA股仅作补充"],
    ],
    col_widths=[3.0, 6.0, 7.0], header_bg=RED,
)

note_box("综合建议：\n"
         "① 优先以港本地蓝筹（汇丰、恒生、电能、领展）作为融资抵押品，LTV最高、风险最低。\n"
         "② 若主账户在港券商，考虑将3只A股替换为H股等价物，可提升组合整体可融比例约8–12%。\n"
         "③ 单次打新融资比例建议不超过持仓市值的50%，为抵押品价格波动预留安全缓冲。\n"
         "④ 每次IPO认购前，用 daily_review.py 确认持仓无调仓需求，确保抵押品稳定。",
         color=LGREEN, text_color=DKGREEN)

# ════════════════════════════════════════════════════════════════════════════
# 附录  Excel 文件说明
# ════════════════════════════════════════════════════════════════════════════
heading("附录：Excel 模型文件说明", 1)
simple_table(
    ["Sheet 名称", "内容", "主要操作"],
    [
        ["参数设置",    "无风险利率、周期股上限等核心参数",                    "修改黄色单元格即可，公式自动联动"],
        ["候选股评分",  "30只候选股完整评分，含v2新增列（AB–AI）",             "填入/更新原始数据，评分自动计算"],
        ["组合统计",    "通过数量、市场分布、风险检查、复查清单",               "查看组合统计与风险预警"],
        ["评分排名",    "13只通过股票按得分排序，含子项拆解",                   "每次更新数据后重新运行 score_rank.py"],
        ["回测分析",    "1/3/5/10年三场景收益 + Benchmark对比图表",            "重新运行 backtest.py 更新"],
        ["评分规则说明","v2评分规则、黑名单、税务对照全文参考",                  "只读参考"],
        ["最新持仓",    "13只持仓实时价格/评分建议权重/当前实际权重/\n近期事件（17列，每日覆盖写入）",
         "每日运行 daily_review.py 自动更新"],
        ["每日复查",    "每次运行的历史记录快照，含价格/股息率/\n建议摘要（11列，保留最近30条）",
         "每日运行 daily_review.py 自动追加"],
    ],
    col_widths=[3.0, 7.0, 6.0], header_bg=NAVY,
)

para()
para("—— 文档结束 ——", align=WD_ALIGN_PARAGRAPH.CENTER,
     color=GRAY, size=9, space_before=20)
para("高股息低波动投资组合模型框架说明书  v3.0  |  生成日期：2026年3月",
     align=WD_ALIGN_PARAGRAPH.CENTER, color=GRAY, size=9)

doc.save(OUT)
print(f"✅ Word 文档已生成：{OUT}")

try:
    import sys as _sys, os as _os
    _sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
    from tier_delivery import deliver_hk_word
    deliver_hk_word()
except Exception as _e:
    print(f"[tier_delivery] 分发失败（{_e}）")
