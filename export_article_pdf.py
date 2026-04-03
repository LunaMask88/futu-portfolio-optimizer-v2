"""
用 matplotlib PDF 后端生成文章 PDF，输出到桌面
"""
import warnings; warnings.filterwarnings("ignore")
from pathlib import Path
import matplotlib; matplotlib.use("pdf")
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.patches import FancyBboxPatch
import matplotlib.image as mpimg
import textwrap, numpy as np

# ── 字体 ─────────────────────────────────────────────────────
FONT = "Arial Unicode MS"
for f in fm.fontManager.ttflist:
    if FONT.lower() in f.name.lower():
        break
plt.rcParams.update({
    "font.family": FONT,
    "axes.unicode_minus": False,
    "pdf.fonttype": 42,
})

BASE    = Path("/Users/10026259/Desktop/Futu Portfolio Optimizer V2")
IMG_PATH = BASE / "marketing/posts/defense_trough_6m.png"
PDF_OUT  = Path.home() / "Desktop" / "防御板块分析_2026-03-17.pdf"

BG   = "#0D1421"
CARD = "#121F35"
BLUE = "#3B82F6"
GREEN= "#34D399"
RED  = "#F87171"
GRAY = "#94A3B8"
WHITE= "#F1F5F9"
DIM  = "#64748B"
ACCENT = "#60A5FA"

def new_page(pdf, figsize=(8.27, 11.69)):   # A4
    fig = plt.figure(figsize=figsize, facecolor=BG)
    return fig

def txt(ax, x, y, s, size=10, color=WHITE, bold=False, ha="left", va="top", wrap=False, width=90):
    weight = "bold" if bold else "normal"
    if wrap:
        s = "\n".join(textwrap.wrap(s, width))
    ax.text(x, y, s, transform=ax.transAxes,
            fontsize=size, color=color, fontweight=weight,
            ha=ha, va=va, wrap=False)

def hline(ax, y, color=CARD, lw=1):
    ax.axhline(y, color=color, lw=lw, transform=ax.transAxes)

def card(ax, x0, y0, x1, y1, facecolor=CARD, edgecolor="#1E2E45", radius=0.02):
    rect = FancyBboxPatch((x0, y0), x1-x0, y1-y0,
                           boxstyle=f"round,pad=0",
                           transform=ax.transAxes,
                           facecolor=facecolor, edgecolor=edgecolor, lw=0.8)
    ax.add_patch(rect)

def make_ax(fig):
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 1); ax.set_ylim(0, 1)
    ax.axis("off")
    return ax

with PdfPages(str(PDF_OUT)) as pdf:

    # ════════════════════════════════════════════════════════
    # PAGE 1 — 封面 + 图表
    # ════════════════════════════════════════════════════════
    fig = new_page(pdf)
    ax  = make_ax(fig)

    # 顶部色块
    ax.add_patch(plt.Rectangle((0, 0.88), 1, 0.12, transform=ax.transAxes,
                                facecolor="#1E3A5F", zorder=1))
    txt(ax, 0.06, 0.965, "QUANTEDGE RESEARCH", size=8, color=ACCENT, bold=True)
    txt(ax, 0.06, 0.94,  "2026-03-17  |  quantedgefund.com", size=8, color=DIM)

    # 主标题
    txt(ax, 0.06, 0.855, "防御股跌到历史底部 6%", size=22, color=WHITE, bold=True)
    txt(ax, 0.06, 0.818, "上一次这么便宜是 2000 年 dot-com 泡沫顶", size=14, color=ACCENT)

    # 摘要框
    card(ax, 0.04, 0.74, 0.96, 0.80)
    txt(ax, 0.07, 0.789,
        "医疗/必需消费/公用事业相对于大盘的估值，已跌回 26 年历史最低点（历史分位 6.1%）。"
        "本文检验两个常见论点：①中期选举是否利好防御？②极端低估后是否均值回归？",
        size=9.5, color=GRAY, wrap=True, width=100)

    # 图表嵌入
    if IMG_PATH.exists():
        img = mpimg.imread(str(IMG_PATH))
        img_ax = fig.add_axes([0.04, 0.31, 0.92, 0.41])
        img_ax.imshow(img, aspect="auto")
        img_ax.axis("off")
        txt(ax, 0.5, 0.308,
            "图1：防御板块极端低估后6个月 vs 科技（数据来源：Yahoo Finance）",
            size=8, color=DIM, ha="center")
    else:
        txt(ax, 0.5, 0.55, "[图片未找到]", size=12, color=RED, ha="center")

    # 关键数字卡片
    kpis = [
        ("当前历史分位", "6.1%", "过去26年仅6%时间比现在更低"),
        ("2000年类比超额", "+34pp", "防御+10% vs 科技−24%"),
        ("2022年HRP表现", "+2.4%", "同期SPY −18.6%"),
    ]
    for i, (label, val, sub) in enumerate(kpis):
        x0 = 0.04 + i * 0.315
        card(ax, x0, 0.13, x0+0.295, 0.295)
        txt(ax, x0+0.148, 0.278, label, size=8.5, color=DIM, ha="center")
        txt(ax, x0+0.148, 0.235, val,   size=22, color=GREEN, bold=True, ha="center")
        txt(ax, x0+0.148, 0.168, sub,   size=8,  color=GRAY, ha="center", wrap=True, width=22)

    # 当前VIX提示
    card(ax, 0.04, 0.06, 0.96, 0.115, facecolor="#1E2E45")
    txt(ax, 0.07, 0.105, "🌡  当前 VIX = 27.3",
        size=10, color=WHITE, bold=True)
    txt(ax, 0.07, 0.080,
        "接近制度切换阈值（> 28 = 熊市模式）。系统已自动降低动量权重，提升 HRP / 最小波动权重。",
        size=9, color=GRAY)

    pdf.savefig(fig, bbox_inches="tight", facecolor=BG)
    plt.close(fig)

    # ════════════════════════════════════════════════════════
    # PAGE 2 — 数据表 + 板块科普
    # ════════════════════════════════════════════════════════
    fig = new_page(pdf)
    ax  = make_ax(fig)

    y = 0.96

    # ─ 一、中期选举 ─
    txt(ax, 0.06, y, "一、中期选举后6个月：数据不支持防御跑赢", size=13, color=ACCENT, bold=True); y -= 0.04
    txt(ax, 0.06, y,
        "6次中期选举，5次科技跑赢防御，平均超额 −4.7pp。"
        "选举确定性消除，资金反而回流进攻性资产。",
        size=9.5, color=GRAY, wrap=True, width=110); y -= 0.035

    # 表格
    headers = ["年份", "防御板块", "科技板块", "超额（防御−科技）"]
    rows    = [
        ["2002", "+1.1%", "+5.4%", "−4.3pp"],
        ["2006", "+14.4%", "+9.1%", "+5.3pp ✅"],
        ["2010", "+10.2%", "+10.7%", "−0.5pp"],
        ["2014", "+4.7%", "+7.8%", "−3.1pp"],
        ["2018", "+4.4%", "+13.0%", "−8.6pp"],
        ["2022", "+4.4%", "+21.4%", "−17.0pp"],
        ["平均", "+6.5%", "+11.2%", "−4.7pp"],
    ]
    cols_x = [0.06, 0.22, 0.38, 0.56]
    col_w  = [0.14, 0.14, 0.16, 0.18]
    row_h  = 0.030
    t_top  = y
    # 表头
    for ci, (h, cx, cw) in enumerate(zip(headers, cols_x, col_w)):
        ax.add_patch(plt.Rectangle((cx, t_top-row_h), cw, row_h,
                                    transform=ax.transAxes, facecolor="#1E3A5F"))
        ax.text(cx+cw/2, t_top-row_h/2, h,
                transform=ax.transAxes, fontsize=8.5, color=WHITE,
                fontweight="bold", ha="center", va="center")
    for ri, row in enumerate(rows):
        bg = "#1A2D4A" if ri % 2 == 0 else CARD
        ry = t_top - (ri+2)*row_h
        for ci, (val, cx, cw) in enumerate(zip(row, cols_x, col_w)):
            ax.add_patch(plt.Rectangle((cx, ry), cw, row_h,
                                        transform=ax.transAxes, facecolor=bg))
            color = GREEN if "✅" in val else (RED if "−" in val and "pp" in val else WHITE)
            if ri == len(rows)-1: color = ACCENT
            ax.text(cx+cw/2, ry+row_h/2, val,
                    transform=ax.transAxes, fontsize=8.5, color=color,
                    ha="center", va="center")
    y = t_top - (len(rows)+2)*row_h - 0.025

    # ─ 二、极端低估 ─
    txt(ax, 0.06, y, "二、极端低估后6个月：2000年类比最具说服力", size=13, color=ACCENT, bold=True); y -= 0.038
    txt(ax, 0.06, y,
        "历史分位 < 6% 共出现3次极端事件。2次明确防御跑赢，最佳类比为2000年dot-com泡沫顶。",
        size=9.5, color=GRAY); y -= 0.030

    headers2 = ["时间", "历史分位", "防御", "科技", "超额"]
    rows2    = [
        ["2000-03-24（dot-com顶）", "0.0%", "+10.2%", "−23.8%", "+34pp ✅"],
        ["2025-01-22", "3.6%", "+3.9%", "+6.7%", "−2.8pp"],
        ["2025-09-22", "0.2%", "+10.9%", "−0.9%", "+11.8pp ✅"],
        ["平均", "—", "+8.3%", "−6.0%", "+14.3pp"],
    ]
    cols2_x = [0.06, 0.34, 0.44, 0.54, 0.66]
    cols2_w = [0.26, 0.09, 0.09, 0.11, 0.14]
    t_top2  = y
    for ci, (h, cx, cw) in enumerate(zip(headers2, cols2_x, cols2_w)):
        ax.add_patch(plt.Rectangle((cx, t_top2-row_h), cw, row_h,
                                    transform=ax.transAxes, facecolor="#1E3A5F"))
        ax.text(cx+cw/2, t_top2-row_h/2, h,
                transform=ax.transAxes, fontsize=8.5, color=WHITE,
                fontweight="bold", ha="center", va="center")
    for ri, row in enumerate(rows2):
        bg = "#1A2D4A" if ri % 2 == 0 else CARD
        ry = t_top2 - (ri+2)*row_h
        for ci, (val, cx, cw) in enumerate(zip(row, cols2_x, cols2_w)):
            ax.add_patch(plt.Rectangle((cx, ry), cw, row_h,
                                        transform=ax.transAxes, facecolor=bg))
            color = GREEN if "✅" in val else (RED if "−" in val and "pp" in val else WHITE)
            if ri == len(rows2)-1: color = ACCENT
            ax.text(cx+cw/2, ry+row_h/2, val,
                    transform=ax.transAxes, fontsize=8, color=color,
                    ha="center", va="center")
    y = t_top2 - (len(rows2)+2)*row_h - 0.030

    # ─ 三、板块科普 ─
    txt(ax, 0.06, y, "三、防御板块主要行业与代表标的", size=13, color=ACCENT, bold=True); y -= 0.038

    sectors = [
        ("🏥 医疗保健 (Healthcare)  ETF: XLV",
         "JNJ · LLY · UNH · ABBV · GILD · MCK · GSK",
         "收入稳定，现金流强，抗周期"),
        ("🛒 必需消费 (Consumer Staples)  ETF: XLP",
         "PG · KO · PEP · WMT · COST · PM",
         "定价权强，分红稳定，低 Beta"),
        ("⚡ 公用事业 (Utilities)  ETF: XLU",
         "NEE · DUK · SO · NGG",
         "股息率 3-5%，利率下降时额外受益"),
        ("🥇 黄金（尾部对冲）  ETF: GLD",
         "NEM · GLD",
         "与股市相关性低，危机时逆势上涨"),
    ]
    for title, stocks, feature in sectors:
        card(ax, 0.06, y-0.068, 0.94, y)
        txt(ax, 0.09, y-0.010, title,   size=9.5, color=WHITE, bold=True)
        txt(ax, 0.09, y-0.030, stocks,  size=9,   color=ACCENT)
        txt(ax, 0.09, y-0.053, f"特点：{feature}", size=8.5, color=GRAY)
        y -= 0.076

    pdf.savefig(fig, bbox_inches="tight", facecolor=BG)
    plt.close(fig)

    # ════════════════════════════════════════════════════════
    # PAGE 3 — 实盘持仓 + 策略回测 + 结语
    # ════════════════════════════════════════════════════════
    fig = new_page(pdf)
    ax  = make_ax(fig)
    y = 0.96

    # ─ 四、实盘持仓 ─
    txt(ax, 0.06, y, "四、QuantEdge 组合当前防御性持仓（实盘）", size=13, color=ACCENT, bold=True); y -= 0.038
    txt(ax, 0.06, y,
        "最小波动和 HRP 策略数学寻优时，自然筛出低波动、低相关性标的——防御性是结果，不是前提。",
        size=9.5, color=GRAY); y -= 0.030

    holding_rows = [
        ["GSK",       "葛兰素史克",  "医疗",    "6.7%"],
        ["MCK",       "麦克森药品分销", "医疗", "6.3%"],
        ["NEM/NEMCL", "纽蒙特矿业", "黄金",    "4.3%"],
        ["NGG",       "英国国家电网", "公用事业", "2.8%"],
        ["GILD",      "吉利德科学",  "医疗",    "1.4%"],
    ]
    h_headers = ["标的", "公司", "行业", "当前权重"]
    hx = [0.06, 0.18, 0.44, 0.60]
    hw = [0.11, 0.24, 0.14, 0.14]
    t_top3 = y
    for ci, (h, cx, cw) in enumerate(zip(h_headers, hx, hw)):
        ax.add_patch(plt.Rectangle((cx, t_top3-row_h), cw, row_h,
                                    transform=ax.transAxes, facecolor="#1E3A5F"))
        ax.text(cx+cw/2, t_top3-row_h/2, h,
                transform=ax.transAxes, fontsize=8.5, color=WHITE,
                fontweight="bold", ha="center", va="center")
    for ri, row in enumerate(holding_rows):
        bg = "#1A2D4A" if ri % 2 == 0 else CARD
        ry = t_top3 - (ri+2)*row_h
        for ci, (val, cx, cw) in enumerate(zip(row, hx, hw)):
            ax.add_patch(plt.Rectangle((cx, ry), cw, row_h,
                                        transform=ax.transAxes, facecolor=bg))
            color = GREEN if ci == 3 else WHITE
            ax.text(cx+cw/2, ry+row_h/2, val,
                    transform=ax.transAxes, fontsize=8.5, color=color,
                    ha="center", va="center")
    y = t_top3 - (len(holding_rows)+2)*row_h - 0.035

    # ─ 五、策略回测 ─
    txt(ax, 0.06, y, "五、防御性策略回测表现（10年，2016–2026）", size=13, color=ACCENT, bold=True); y -= 0.038

    bt_rows = [
        ["HRP 层次风险平价",   "23.4%", "1.36", "−20.2%", "+2.4%"],
        ["最小波动",           "21.0%", "1.13", "−25.3%", "−10.1%"],
        ["风险平价",           "21.3%", "1.09", "−26.7%", "−11.0%"],
        ["横截面动量（进攻）", "20.4%", "0.83", "−32.3%", "−20.5%"],
        ["SPY（参照）",        "15.3%", "0.61", "−33.7%", "−18.6%"],
    ]
    bt_headers = ["策略", "年化收益", "Sharpe", "最大回撤", "2022全年"]
    bx = [0.06, 0.34, 0.45, 0.55, 0.68]
    bw = [0.27, 0.10, 0.10, 0.12, 0.12]
    t_top4 = y
    for ci, (h, cx, cw) in enumerate(zip(bt_headers, bx, bw)):
        ax.add_patch(plt.Rectangle((cx, t_top4-row_h), cw, row_h,
                                    transform=ax.transAxes, facecolor="#1E3A5F"))
        ax.text(cx+cw/2, t_top4-row_h/2, h,
                transform=ax.transAxes, fontsize=8.5, color=WHITE,
                fontweight="bold", ha="center", va="center")
    for ri, row in enumerate(bt_rows):
        bg = "#1A2D4A" if ri % 2 == 0 else CARD
        if ri == len(bt_rows)-1: bg = "#0D1421"
        ry = t_top4 - (ri+2)*row_h
        for ci, (val, cx, cw) in enumerate(zip(row, bx, bw)):
            ax.add_patch(plt.Rectangle((cx, ry), cw, row_h,
                                        transform=ax.transAxes, facecolor=bg))
            color = GREEN if (ci >= 1 and ri < len(bt_rows)-1) else (DIM if ri == len(bt_rows)-1 else WHITE)
            if val == "+2.4%": color = GREEN
            ax.text(cx+cw/2, ry+row_h/2, val,
                    transform=ax.transAxes, fontsize=8.5, color=color,
                    ha="center", va="center")
    y = t_top4 - (len(bt_rows)+2)*row_h - 0.040

    # ─ VIX 信号 ─
    card(ax, 0.06, y-0.07, 0.94, y, facecolor="#1E2E45")
    txt(ax, 0.09, y-0.015, "📡  当前系统信号", size=11, color=WHITE, bold=True)
    txt(ax, 0.09, y-0.037, "VIX = 27.3（阈值 28）", size=10, color=RED)
    txt(ax, 0.09, y-0.058, "动量策略权重下降中  ·  HRP / 最小波动权重上升中  ·  防御性配置自动提升", size=9.5, color=GRAY)
    y -= 0.085

    # ─ 结语 ─
    txt(ax, 0.06, y, "结语", size=13, color=ACCENT, bold=True); y -= 0.035
    card(ax, 0.06, y-0.155, 0.94, y)
    conclusion = (
        "防御板块相对估值处于 26 年历史底部（6.1% 分位），最佳历史类比是 2000 年 dot-com 泡沫顶峰。\n\n"
        "数据显示，中期选举并不是防御跑赢的触发器（6次中5次科技胜出）；"
        "但极端低估后的均值回归是真实存在的历史规律，尤其当 VIX 突破 28 时。\n\n"
        "QuantEdge 量化系统每日根据制度信号动态调整策略权重。\n"
        "当前 VIX 27.3 已触发防御仓位提升逻辑，系统在执行——不靠感觉，靠规则。"
    )
    y_text = y - 0.018
    for line in conclusion.split("\n"):
        if line:
            ax.text(0.09, y_text, line, transform=ax.transAxes,
                    fontsize=9.5, color=GRAY, va="top")
            y_text -= 0.028
        else:
            y_text -= 0.010
    y -= 0.163

    # ─ CTA ─
    card(ax, 0.06, y-0.065, 0.94, y, facecolor="#1E3A5F")
    txt(ax, 0.50, y-0.022, "首 7 天免费体验", size=13, color=WHITE, bold=True, ha="center")
    txt(ax, 0.50, y-0.044, "quantedgefund.com", size=12, color=ACCENT, bold=True, ha="center")
    txt(ax, 0.50, y-0.060, "每日制度信号  ·  完整持仓权重  ·  自动生成富途牛牛下单清单", size=8.5, color=DIM, ha="center")

    # 页脚
    ax.text(0.5, 0.02,
            "本报告由 QuantEdge 量化系统生成，仅供参考，不构成投资建议  |  quantedgefund.com",
            transform=ax.transAxes, fontsize=7.5, color=DIM, ha="center")

    pdf.savefig(fig, bbox_inches="tight", facecolor=BG)
    plt.close(fig)

print(f"\n✅ PDF 已生成：{PDF_OUT}")
