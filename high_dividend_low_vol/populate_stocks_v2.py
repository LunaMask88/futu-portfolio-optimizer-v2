#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
填入候选股数据（v2）— 含行业/金融/周期标签 + 银行专项指标
数据截至 2025 年末 / 2026 年初，需定期更新
"""
import os
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side

PATH      = os.path.join(os.path.dirname(os.path.abspath(__file__)), "高股息低波动模型.xlsx")
START_ROW = 3

def fill(c):  return PatternFill("solid", fgColor=c)
def fnt(size=10): return Font(size=size, name="微软雅黑")
def aln(h="center", wrap=False): return Alignment(horizontal=h, vertical="center", wrap_text=wrap)
def brd():
    s = Side(style="thin", color="BFBFBF")
    return Border(left=s, right=s, top=s, bottom=s)

# ─── 字段说明 ─────────────────────────────────────────────────────────────
# code, name, market,
# pre_yield, consec, cagr5, payout, fcf, vol3y, beta, roe3y, lev,
# growth_yrs, divcut, loss_st,
# remark,
# sector, is_fin, is_cyc,
# car,   npl,  nim,    update_date
#
# car  = 资本充足率(银行) / 偿付能力充足率/10(保险)，填 None 表示不适用
# npl  = 不良贷款率(%)，银行填，其余 None
# nim  = 净息差(%)，银行填，其余 None

STOCKS = [
    # ══ 港本地  预扣税 0% ════════════════════════════════════════════════════
    ("HK:0005","汇丰控股",     "港本地",
     7.2, 4,  2.0,  48, 1.50, 22, 0.80, 11,  73, 2,"N","N",
     "2020年曾被英国监管叫停分红，2021年复派；连续年数仅4年",
     "银行","Y","N",  16.1, 2.1, 1.7, "2026-03"),

    ("HK:0011","恒生银行",     "港本地",
     6.8,15,  0.5,  72, 1.30, 18, 0.70, 14,  78, 2,"N","N",
     "派息率72%偏高，盈利增速放缓；资本充足率≈18%",
     "银行","Y","N",  18.5, 1.8, 2.0, "2026-03"),

    ("HK:6823","香港电讯",     "港本地",
     8.5,11,  0.0,  88, 1.05, 14, 0.48, 22,  68, 1,"N","N",
     "股息率极高，Beta极低；派息率88%+FCF 1.05x覆盖偏薄",
     "电信","N","N",  None, None, None, "2026-03"),

    ("HK:0823","领展房产基金", "港本地",
     6.5,16,  4.0,  94, 1.08, 21, 0.68,  9,  32, 2,"N","N",
     "REIT高派息为法定要求；16年连续增长派息",
     "REITs","N","N", None, None, None, "2026-03"),

    ("HK:0006","电能实业",     "港本地",
     7.8,22,  2.5,  98, 1.02, 15, 0.44,  9,  22, 1,"N","N",
     "公用事业标杆；Beta 0.44极低；盈利增速放缓",
     "公用事业","N","N", None, None, None, "2026-03"),

    ("HK:0003","中华煤气",     "港本地",
     4.5,30,  4.0,  65, 0.98, 18, 0.50, 12,  40, 2,"N","N",
     "连续分红30年+；FCF 0.98略低于1x为主要风险点",
     "公用事业","N","N", None, None, None, "2026-03"),

    ("HK:1038","长江基建集团", "港本地",
     5.5,26,  4.5,  58, 1.35, 16, 0.48,  8,  26, 2,"N","N",
     "全球基建资产；FCF覆盖充裕；ROE偏低属资产重型行业",
     "基础设施","N","N", None, None, None, "2026-03"),

    ("HK:0778","置富产业信托", "港本地",
     7.5,13,  1.0,  94, 1.02, 22, 0.65,  7,  30, 1,"N","N",
     "社区商场REIT；ROE偏低为REIT特性",
     "REITs","N","N", None, None, None, "2026-03"),

    # ══ H股  预扣税 10% ══════════════════════════════════════════════════════
    ("HK:0941","中国移动",     "H股",
     7.5,20, 12.0,  68, 1.40, 18, 0.58, 12,  15, 3,"N","N",
     "净现金超4000亿；5G红利持续；派息率仍有提升空间",
     "电信","N","N", None, None, None, "2026-03"),

    ("HK:1398","工商银行H",    "H股",
     7.8,16,  5.5,  30, None, 20, 0.75, 12,  93, 1,"N","N",
     "银行：净息差收窄压力；FCF不适用",
     "银行","Y","N",  14.5, 1.4, 1.6, "2026-03"),

    ("HK:0939","建设银行H",    "H股",
     7.5,16,  5.5,  30, None, 20, 0.72, 12,  93, 1,"N","N",
     "银行：基建贷款优势；FCF不适用",
     "银行","Y","N",  15.0, 1.4, 1.6, "2026-03"),

    ("HK:3968","招商银行H",    "H股",
     5.5,16,  8.0,  33, None, 25, 0.85, 16,  91, 1,"N","N",
     "银行ROE最优；零售转型领先；波动相对偏高",
     "银行","Y","N",  16.0, 1.0, 2.0, "2026-03"),

    ("HK:1088","中国神华H",    "H股",
     9.5,16, 18.0,  65, 1.35, 26, 0.72, 18,  26, 2,"N","N",
     "煤炭周期高股息；波动率偏高；关注景气度下行",
     "煤炭能源","N","Y", None, None, None, "2026-03"),

    ("HK:0728","中国电信H",    "H股",
     5.5,15,  7.0,  58, 1.12, 20, 0.65,  8,  35, 3,"N","N",
     "三大运营商；云业务高增；ROE偏低",
     "电信","N","N", None, None, None, "2026-03"),

    ("HK:2328","中国财险",     "H股",
     5.8,15,  5.0,  35, None, 22, 0.72, 12,  75, 2,"N","N",
     "保险：偿付能力充足率≈233%；NPL不适用；NIM不适用",
     "保险","Y","N",  23.3, None, None, "2026-03"),
    # 注：中国财险偿付能力充足率233%÷10=23.3，以便套入≥15得5分的公式

    # ══ A股  预扣税 10%  沪深港通 ═══════════════════════════════════════════
    ("SH:600900","长江电力",   "A股",
     4.5,22,  7.0,  72, 1.12, 17, 0.48, 15,  55, 3,"N","N",
     "水电龙头；A股低波动标杆；税后仅4.05%接近利差门槛",
     "电力","N","N", None, None, None, "2026-03"),

    ("SH:601088","中国神华A",  "A股",
     8.8,16, 18.0,  65, 1.35, 26, 0.72, 18,  26, 2,"N","N",
     "与H股同标的；煤炭龙头；注意周期风险",
     "煤炭能源","N","Y", None, None, None, "2026-03"),

    ("SH:601225","陕西煤业",   "A股",
     8.5,11, 22.0,  60, 1.40, 28, 0.82, 25,  36, 2,"N","N",
     "ROE 25%突出；波动28%偏高；周期顶部股息率可能虚高",
     "煤炭能源","N","Y", None, None, None, "2026-03"),

    ("SH:600377","宁沪高速",   "A股",
     6.8,22,  4.0,  75, 1.15, 18, 0.52, 12,  30, 2,"N","N",
     "沪宁干线；低Beta防御；派息率75%偏高",
     "高速公路","N","N", None, None, None, "2026-03"),

    ("SH:601398","工商银行A",  "A股",
     6.5,16,  5.5,  30, None, 18, 0.72, 12,  93, 1,"N","N",
     "银行：净息差收窄；FCF不适用",
     "银行","Y","N",  14.5, 1.4, 1.6, "2026-03"),

    ("SH:601288","农业银行A",  "A股",
     6.2,16,  5.0,  30, None, 18, 0.70, 10,  93, 1,"N","N",
     "银行：三农定位；ROE 10%偏低；FCF不适用",
     "银行","Y","N",  14.0, 1.4, 1.6, "2026-03"),

    ("SH:601006","大秦铁路",   "A股",
     5.8,16,  3.0,  70, 1.10, 18, 0.55, 10,  45, 1,"N","N",
     "煤运专线；基础设施护城河高；盈利增速平稳",
     "交通运输","N","N", None, None, None, "2026-03"),

    ("SH:600011","华能国际A",  "A股",
     4.8,12,  3.0,  50, 1.02, 28, 0.88,  8,  68, 1,"N","N",
     "火电+新能源；高杠杆+高Beta；税后仅4.32%利差偏薄",
     "电力","N","N", None, None, None, "2026-03"),

    ("SH:600012","皖通高速",   "A股",
     6.5,16,  3.5,  70, 1.12, 20, 0.55, 10,  32, 2,"N","N",
     "区域高速；低波动；低负债率32%",
     "高速公路","N","N", None, None, None, "2026-03"),

    ("SH:600036","招商银行A",  "A股",
     5.2,16,  8.0,  33, None, 25, 0.85, 16,  91, 1,"N","N",
     "银行成长性最强；ROE 16%领先；波动偏高",
     "银行","Y","N",  16.0, 1.0, 2.0, "2026-03"),

    # ══ 美股  预扣税 30% ══════════════════════════════════════════════════════
    ("US:VZ",  "Verizon",       "美股",
     6.8,17,  2.0,  55, 1.22, 17, 0.38, 20,  65, 1,"N","N",
     "税后≈4.76%；Beta 0.38最低；17年增长；债务偏高",
     "电信","N","N", None, None, None, "2026-03"),

    ("US:MO",  "Altria Group",  "美股",
     8.5,15,  4.0,  80, 1.08, 22, 0.55,None,None,3,"N","N",
     "税后≈5.95%；负净资产；分红靠债务维持；高风险",
     "烟草消费","N","N", None, None, None, "2026-03"),

    ("US:O",   "Realty Income", "美股",
     5.8,25,  3.0,  74, 1.10, 20, 0.60,  5,  50, 3,"N","N",
     "税后≈4.06%；月度派息REIT；25年连续增长",
     "REITs","N","N", None, None, None, "2026-03"),

    ("US:T",   "AT&T",          "美股",
     5.5, 3, -5.0,  55, 1.12, 20, 0.45, 18,  65, 1,"Y","N",
     "2022年削减50%股息 → 触发黑名单；仅作参考",
     "电信","N","N", None, None, None, "2026-03"),

    ("US:PM",  "Philip Morris", "美股",
     5.5,15,  3.0, 100, 1.05, 20, 0.55,None,None,3,"N","N",
     "税后≈3.85%；负净资产；派息率100%；IQOS增长支撑",
     "烟草消费","N","N", None, None, None, "2026-03"),
]

# ─── 列索引映射 ───────────────────────────────────────────────────────────
from openpyxl.utils import column_index_from_string as ci
COL = {
    "code":2,"name":3,"market":4,
    "yield":5,"consec":8,"cagr":9,"payout":10,
    "fcf":11,"vol":12,"beta":13,"roe":14,"lev":15,
    "growth":16,"divcut":17,"loss":18,
    "remark":27,
    "sector":ci("AC"),"is_fin":ci("AD"),"is_cyc":ci("AE"),
    "car":ci("AF"),"npl":ci("AG"),"nim":ci("AH"),
    "upd":ci("AI"),
}
BG = dict(
    base="FFFFFF", alt="F9FAFB",
    inp="FFF2CC", lbl="E8EAF6", purp="EDE7F6",
    rmk="FCE4D6", gray="F5F5F5",
)

wb = openpyxl.load_workbook(PATH)
ws = wb["候选股评分"]

for idx, stk in enumerate(STOCKS):
    r = START_ROW + idx
    (code, name, market,
     pre_yield, consec, cagr5, payout, fcf,
     vol, beta, roe, lev, growth, divcut, loss,
     remark,
     sector, is_fin, is_cyc,
     car, npl, nim, upd_date) = stk

    row_bg = BG["alt"] if r % 2 == 0 else BG["base"]

    cells = [
        (COL["code"],   code,      "@",    "center", row_bg),
        (COL["name"],   name,      "@",    "left",   row_bg),
        (COL["market"], market,    "@",    "center", row_bg),
        (COL["yield"],  pre_yield, "0.00", "center", BG["inp"]),
        (COL["consec"], consec,    "0",    "center", BG["inp"]),
        (COL["cagr"],   cagr5,     "0.0",  "center", BG["inp"]),
        (COL["payout"], payout,    "0",    "center", BG["inp"]),
        (COL["fcf"],    fcf,       "0.00", "center", BG["inp"]),
        (COL["vol"],    vol,       "0.0",  "center", BG["inp"]),
        (COL["beta"],   beta,      "0.00", "center", BG["inp"]),
        (COL["roe"],    roe,       "0.0",  "center", BG["inp"]),
        (COL["lev"],    lev,       "0",    "center", BG["inp"]),
        (COL["growth"], growth,    "0",    "center", BG["inp"]),
        (COL["divcut"], divcut,    "@",    "center", BG["inp"]),
        (COL["loss"],   loss,      "@",    "center", BG["inp"]),
        (COL["remark"], remark,    "@",    "left",   BG["rmk"]),
        (COL["sector"], sector,    "@",    "center", BG["lbl"]),
        (COL["is_fin"], is_fin,    "@",    "center", BG["lbl"]),
        (COL["is_cyc"], is_cyc,    "@",    "center", BG["lbl"]),
        (COL["car"],    car,       "0.0",  "center", BG["purp"]),
        (COL["npl"],    npl,       "0.00", "center", BG["purp"]),
        (COL["nim"],    nim,       "0.00", "center", BG["purp"]),
        (COL["upd"],    upd_date,  "@",    "center", BG["gray"]),
    ]
    for col_idx, val, nf, ha, bg in cells:
        cell = ws.cell(r, col_idx)
        cell.value          = val
        cell.number_format  = nf
        cell.fill           = fill(bg)
        cell.font           = fnt()
        cell.alignment      = aln(h=ha, wrap=(ha=="left"))
        cell.border         = brd()

print(f"✅ 写入 {len(STOCKS)} 只候选股（含银行专项指标）")

wb.save(PATH)
print(f"✅ 已保存：{PATH}")

# ─── 终端概览 ────────────────────────────────────────────────────────────
rfr = 4.0   # 与参数设置默认值一致
print(f"\n候选股概览  (无风险利率参考: {rfr}%，超额利差门槛: 2%)")
print(f"{'代码':<14} {'名称':<12} {'市场':<4} {'税后%':>5} {'超额利差':>6} "
      f"{'波动%':>5} {'Beta':>5} {'金融':>4} {'周期':>4} {'预计状态'}")
print("─"*90)
RFR_RATE = {"港本地":1.0,"H股":0.9,"A股":0.9,"美股":0.7}
for s in STOCKS:
    code,name,mkt = s[0],s[1],s[2]
    pre_y = s[3]
    vol, beta = s[8], s[9]
    divcut, loss = s[13], s[14]
    is_fin, is_cyc = s[17], s[18]
    at_yield = pre_y * RFR_RATE.get(mkt, 1.0)
    spread   = at_yield - rfr
    # 预测黑名单
    excluded = (at_yield < 3 or spread < 2 or vol > 40 or divcut=="Y" or loss=="Y")
    status   = "❌ 排除" if excluded else "✅ 通过"
    reason   = ""
    if at_yield < 3:    reason = "股息<3%"
    elif spread < 2:    reason = f"利差{spread:.1f}%<2%"
    elif vol > 40:      reason = "波动>40%"
    elif divcut=="Y":   reason = "削减股息"
    print(f"  {code:<14} {name:<12} {mkt:<4} {at_yield:>5.2f} {spread:>+7.2f}  "
          f"{vol:>5.1f} {beta:>5.2f}  {is_fin:>2}   {is_cyc:>2}   {status} {reason}")
print("─"*90)
excl = sum(1 for s in STOCKS
           if (s[3]*RFR_RATE.get(s[2],1.0)<3
               or s[3]*RFR_RATE.get(s[2],1.0)-rfr<2
               or s[8]>40 or s[13]=="Y" or s[14]=="Y"))
print(f"  通过: {len(STOCKS)-excl}只  |  排除: {excl}只  |  总计: {len(STOCKS)}只")
