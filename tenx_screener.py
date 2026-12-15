"""
十倍股雷达 v3 — 潜在 10-Bagger 周度筛选 → 推送 Cloudflare KV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
v3 新增：
  - 13个行业 profile（细分子行业，各有差异化阈值 & 委员会权重）
  - 周期位置检测（QoQ加速/底部反转/成熟/下滑），周期感知行业豁免YoY过滤
  - 机构买家信号（聪明钱识别 + 净加仓方向 + 持股%）
  - 行业差异化委员会 prompt（注入行业核心关注点 + 周期 + 机构信号）

筛选管道：
  Step1 — S&P 500 universe（Wikipedia / 备用名单）
  Step2 — 行业路由 → 匹配 industryKey 到13个 profile 之一
  Step3 — 定量预筛（按 profile 的差异化阈值：市值/营收增速/毛利率/MA200/PS）
  Step4 — 周期位置检测（cycle_aware 行业额外豁免）
  Step5 — 机构买家信号
  Step6 — Claude 四人委员会行业专项评审
  Step7 — 综合得分排序（基础分 + 周期奖励 + 机构奖励）→ Top 15 推送

运行：python3 tenx_screener.py
"""

import json, math, os, shutil, subprocess, sys, tempfile, time
from datetime import datetime
from pathlib import Path

import anthropic
import pandas as pd
import yfinance as yf

# ── KV 配置 ────────────────────────────────────────────────────────────────
_BASE     = Path(__file__).parent
_KV_NS_ID = "a19249b2148042b38f7830b98b6f58aa"
_NPX      = "/opt/homebrew/bin/npx"
_LOCAL_WRANGLER = _BASE / "node_modules" / ".bin" / "wrangler"
_WRANGLER: list = (
    ["wrangler"] if shutil.which("wrangler")
    else [str(_LOCAL_WRANGLER)] if _LOCAL_WRANGLER.is_file()
    else [_NPX, "--yes", "wrangler@4"]
)
_WRANGLER_ENV = {**os.environ,
                 "CLOUDFLARE_API_TOKEN": os.environ.get("CLOUDFLARE_API_TOKEN", "")}

# ── 参数配置 ───────────────────────────────────────────────────────────────
TOP_N    = 15       # KV 保留最大标的数
CLAUDE_N = 20       # 进入 Claude 委员会评审的最大标的数
SLEEP_YF = 0.25    # yfinance 请求间隔（秒）

MARKET_CAP_MIN =   500_000_000   # $500M
MARKET_CAP_MAX = 150_000_000_000 # $150B
PS_DEFAULT_MAX = 20.0
ANALYST_MAX    = 2.5

# ── 已知网络安全公司（辅助 profile 路由）────────────────────────────────────
KNOWN_CYBERSECURITY = {
    "CRWD","ZS","PANW","FTNT","OKTA","S","QLYS","CYBR","RPD","SAIL",
    "TENB","VRNS","NET","DDOG",  # DDOG/NET 有安全产品，边界处理
}
CYBERSEC_KEYWORDS = {
    "cybersecurity","cyber security","network security","endpoint security",
    "zero trust","firewall","threat detection","threat intelligence","siem",
    "cloud security","identity security",
}

# ── 13个行业 profile ────────────────────────────────────────────────────────
INDUSTRY_PROFILES = {

    "saas_cloud": {
        "industry_keys": ["software-application", "software-infrastructure",
                          "internet-content-information"],
        "sectors":   ["Technology"],
        "gm_min":    65.0, "growth_min": 20.0, "ps_max": 25.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.40, "tech": 0.25, "macro": 0.15, "risk": 0.20},
        "committee_focus": "ARR加速、净续费率NRR>110%、Rule-of-40（增速+FCF利润率>40）、产品护城河",
        "growth_hint": "ARR加速节奏、新品交叉销售能力、NRR走势",
        "tech_hint":   "产品差异化、API生态、切换成本",
        "macro_hint":  "IT预算周期、云迁移渗透率、竞争格局",
        "cn": "SaaS/云",
    },

    "cybersecurity": {
        "industry_keys": ["software-infrastructure"],   # 与saas_cloud共享，靠关键词二次路由
        "sectors":   ["Technology"],
        "gm_min":    60.0, "growth_min": 20.0, "ps_max": 30.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.35, "tech": 0.30, "macro": 0.15, "risk": 0.20},
        "committee_focus": "威胁格局演变速度、平台化整合优势、政府合规驱动、ARPU/ARR提升",
        "growth_hint": "新漏洞/威胁驱动的平台扩展速度、政府大单",
        "tech_hint":   "平台化护城河、AI检测精度领先性",
        "macro_hint":  "国家级网络战升级、数据隐私法规紧缩",
        "cn": "网络安全",
    },

    "semiconductors": {
        "industry_keys": ["semiconductors", "semiconductor-equipment-materials"],
        "sectors":   ["Technology"],
        "gm_min":    40.0, "growth_min": -30.0,   # 允许周期低谷（cycle_aware=True会豁免YoY过滤）
        "cycle_aware": True,
        "weights":   {"growth": 0.25, "tech": 0.35, "macro": 0.30, "risk": 0.10},
        "committee_focus": "AI/HBM/先进封装暴露度、制程节点领先性、库存周期QoQ加速信号、客户集中度",
        "growth_hint": "AI数据中心芯片需求、HBM/CoWoS容量扩张",
        "tech_hint":   "制程节点优势、IP壁垒、先进封装能力",
        "macro_hint":  "DRAM/NAND库存周期位置、数据中心资本开支、出口管制影响",
        "cn": "半导体",
    },

    "ai_infra": {
        "industry_keys": ["computer-hardware", "electronic-components",
                          "communication-equipment"],
        "sectors":   ["Technology"],
        "gm_min":    35.0, "growth_min": 25.0, "ps_max": 30.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.40, "tech": 0.30, "macro": 0.20, "risk": 0.10},
        "committee_focus": "AI算力需求增速、数据中心资本开支占比、供应链护城河、散热/电力基础设施",
        "growth_hint": "AI训练/推理需求、超大规模云厂商资本开支",
        "tech_hint":   "供应链壁垒、技术代际优势",
        "macro_hint":  "数据中心建设投资周期、电力供应约束",
        "cn": "AI基础设施",
    },

    "medtech_devices": {
        "industry_keys": ["medical-devices", "medical-instruments-supplies"],
        "sectors":   ["Healthcare"],
        "gm_min":    50.0, "growth_min": 15.0, "ps_max": 20.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.30, "tech": 0.20, "macro": 0.20, "risk": 0.30},
        "committee_focus": "手术量渗透率（vs总目标患者池）、装机量扩张速度、复发性耗材收入占比、FDA审批风险",
        "growth_hint": "手术渗透率提升空间、新适应症扩展",
        "tech_hint":   "技术壁垒、专利保护、临床数据优势",
        "macro_hint":  "医疗支出走势、保险覆盖扩大",
        "cn": "医疗器械",
    },

    "biopharma": {
        "industry_keys": ["drug-manufacturers-general",
                          "drug-manufacturers-specialty-generic", "biotechnology"],
        "sectors":   ["Healthcare"],
        "gm_min":    60.0, "growth_min": 15.0, "ps_max": 25.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.35, "tech": 0.15, "macro": 0.20, "risk": 0.30},
        "committee_focus": "专利悬崖时间表、新适应症/平台管线深度、定价权、竞争仿制药威胁",
        "growth_hint": "核心药物销售加速、适应症扩展路径",
        "tech_hint":   "作用机制护城河、平台可扩展性",
        "macro_hint":  "药价管制、医保覆盖政策",
        "cn": "生物制药",
    },

    "health_diagnostics": {
        "industry_keys": ["diagnostics-research", "health-information-services"],
        "sectors":   ["Healthcare"],
        "gm_min":    45.0, "growth_min": 15.0, "ps_max": 20.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.35, "tech": 0.20, "macro": 0.25, "risk": 0.20},
        "committee_focus": "检测量增速、保险覆盖扩大节奏、液体活检/早癌筛查新赛道、数据飞轮价值",
        "growth_hint": "检测量渗透率、新检测项目商业化",
        "tech_hint":   "检测精度壁垒、数据积累护城河",
        "macro_hint":  "预防医疗趋势、保险报销政策",
        "cn": "诊断/健康科技",
    },

    "defense_space": {
        "industry_keys": ["aerospace-defense"],
        "sectors":   ["Industrials"],
        "gm_min":    12.0, "growth_min": 10.0, "ps_max": 15.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.25, "tech": 0.30, "macro": 0.35, "risk": 0.10},
        "committee_focus": "国防预算增速（NATO/五眼）、订单积压/Revenue比值（>2x为优）、太空商业化机遇、地缘政治顺风",
        "growth_hint": "订单积压增速、新项目中标",
        "tech_hint":   "技术代差优势、单一货源认证壁垒",
        "macro_hint":  "国防预算周期、地缘政治紧张程度",
        "cn": "国防/航天",
    },

    "industrial_automation": {
        "industry_keys": ["specialty-industrial-machinery", "electrical-equipment-parts",
                          "tools-accessories"],
        "sectors":   ["Industrials"],
        "gm_min":    20.0, "growth_min": 12.0, "ps_max": 15.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.30, "tech": 0.25, "macro": 0.30, "risk": 0.15},
        "committee_focus": "制造业回流(reshoring)、AI/机器人自动化渗透率、电网现代化资本开支、订单积压健康度",
        "growth_hint": "订单积压增速、新自动化应用渗透",
        "tech_hint":   "AI集成能力、专有控制系统护城河",
        "macro_hint":  "基建支出法案(IRA/CHIPS)、制造业回流趋势",
        "cn": "工业自动化",
    },

    "energy_transition": {
        "industry_keys": ["oil-gas-e-p", "oil-gas-integrated", "oil-gas-midstream",
                          "solar", "utilities-renewable"],
        "sectors":   ["Energy"],
        "gm_min":    15.0, "growth_min": 10.0, "ps_max": 10.0,
        "cycle_aware": True,
        "weights":   {"growth": 0.25, "tech": 0.20, "macro": 0.40, "risk": 0.15},
        "committee_focus": "大宗商品价格周期位置、产量/产能增速、资本纪律（FCF yield）、能源转型机遇",
        "growth_hint": "产量增速、储量替换率",
        "tech_hint":   "低成本资源禀赋、技术采收率优势",
        "macro_hint":  "油气价格周期、OPEC+政策、清洁能源补贴",
        "cn": "能源",
    },

    "consumer_brand": {
        "industry_keys": ["specialty-retail", "restaurants", "apparel-retail",
                          "apparel-manufacturing", "footwear-accessories", "leisure"],
        "sectors":   ["Consumer Cyclical"],
        "gm_min":    20.0, "growth_min": 15.0, "ps_max": 10.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.35, "tech": 0.10, "macro": 0.30, "risk": 0.25},
        "committee_focus": "白空间（剩余潜在门店机会）、新店Unit Economics（AUV/四壁回报率）、品牌定价溢价、国际化渗透率",
        "growth_hint": "新店开张速度、AUV提升、国际扩张白空间",
        "tech_hint":   "品牌护城河、供应链差异化",
        "macro_hint":  "消费者信心、可支配收入趋势、竞争格局",
        "cn": "消费品牌",
    },

    "fintech": {
        "industry_keys": ["credit-services", "capital-markets",
                          "financial-data-stock-exchanges", "insurance-specialty"],
        "sectors":   ["Financial Services"],
        "gm_min":    40.0, "growth_min": 15.0, "ps_max": 20.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.35, "tech": 0.25, "macro": 0.25, "risk": 0.15},
        "committee_focus": "支付渗透率/Take Rate提升空间、跨境/新兴市场扩张机遇、网络效应壁垒、监管风险",
        "growth_hint": "TPV增速、Take Rate提升、新市场扩张",
        "tech_hint":   "网络效应、技术平台可扩展性",
        "macro_hint":  "利率环境、数字支付渗透率、加密/稳定币监管",
        "cn": "金融科技",
    },

    "comm_tech": {
        "industry_keys": ["internet-content-information", "advertising-agencies",
                          "entertainment"],
        "sectors":   ["Communication Services"],
        "gm_min":    35.0, "growth_min": 15.0, "ps_max": 20.0,
        "cycle_aware": False,
        "weights":   {"growth": 0.40, "tech": 0.25, "macro": 0.20, "risk": 0.15},
        "committee_focus": "AI货币化能力（广告/搜索/推荐）、广告定价权、用户时长增长、平台监管反垄断风险",
        "growth_hint": "AI赋能广告ARPU提升、新用户增长",
        "tech_hint":   "AI模型能力、内容推荐算法护城河",
        "macro_hint":  "广告市场周期、数字广告vs线下迁移",
        "cn": "互联网/传媒科技",
    },
}

# 构建反向索引：(sector, industryKey) → profile_name
_IK_TO_PROFILE: dict[tuple, str] = {}
for _pname, _p in INDUSTRY_PROFILES.items():
    for _sec in _p["sectors"]:
        for _ik in _p["industry_keys"]:
            _key = (_sec, _ik)
            # saas_cloud 先注册，cybersecurity 后注册（后者会覆盖，靠关键词二次判断）
            if _key not in _IK_TO_PROFILE:
                _IK_TO_PROFILE[_key] = _pname


# ── 工具函数 ───────────────────────────────────────────────────────────────

def _is_valid(v) -> bool:
    if v is None:
        return False
    try:
        f = float(v)
        return not math.isnan(f) and not math.isinf(f)
    except Exception:
        return False


def route_to_profile(ticker: str, info: dict) -> tuple[str, dict] | tuple[None, None]:
    """
    用 (sector, industryKey) 路由到 profile。
    对 software-infrastructure：优先检查是否为网络安全公司。
    """
    ik     = info.get("industryKey", "")
    sector = info.get("sector", "")
    pname  = _IK_TO_PROFILE.get((sector, ik))
    if pname is None:
        return None, None

    # cybersecurity vs saas_cloud 二次判断
    if ik == "software-infrastructure" and sector == "Technology":
        if ticker.upper() in KNOWN_CYBERSECURITY:
            pname = "cybersecurity"
        else:
            text = (info.get("shortName", "") + " " +
                    info.get("longBusinessSummary", "")[:300]).lower()
            if any(kw in text for kw in CYBERSEC_KEYWORDS):
                pname = "cybersecurity"
            else:
                pname = "saas_cloud"

    return pname, INDUSTRY_PROFILES[pname]


def detect_cycle_position(tkr) -> dict:
    """
    用最近5个季度 Total Revenue 计算 QoQ 环比趋势。
    stage: acceleration | bottom_recovery | mature | deceleration | unknown
    cycle_bonus: +1.0 / +0.5 / 0 / -0.5
    recovering: bool → 用于 cycle_aware 行业豁免 YoY 过滤
    """
    try:
        qi = tkr.quarterly_income_stmt
        rev_vals = []
        for col in list(qi.columns)[:5]:
            for row in qi.index:
                if "Total Revenue" in str(row):
                    v = qi.at[row, col]
                    if _is_valid(v):
                        rev_vals.append(float(v))
                    break

        if len(rev_vals) < 3:
            return {"stage": "unknown", "recovering": False,
                    "cycle_bonus": 0.0, "qoq_rates": []}

        qoq = []
        for i in range(len(rev_vals) - 1):
            if rev_vals[i + 1] > 0:
                qoq.append((rev_vals[i] - rev_vals[i + 1]) / rev_vals[i + 1] * 100)

        if len(qoq) < 2:
            return {"stage": "unknown", "recovering": False,
                    "cycle_bonus": 0.0, "qoq_rates": qoq}

        q0, q1 = qoq[0], qoq[1]   # 最新季度QoQ, 前一季度QoQ
        if q0 > 0 and q1 <= 0:
            stage, bonus = "bottom_recovery", 0.5    # 从负转正 → 底部反转
        elif q0 > q1 > 0:
            stage, bonus = "acceleration",   1.0     # 连续加速 → 最优阶段
        elif q0 > 0 and q0 <= q1:
            stage, bonus = "mature",         0.0     # 放缓但仍正增长
        else:
            stage, bonus = "deceleration",  -0.5     # 连续下滑

        return {
            "stage":       stage,
            "recovering":  stage in ("bottom_recovery", "acceleration"),
            "cycle_bonus": bonus,
            "qoq_rates":   [round(q, 1) for q in qoq[:3]],
        }
    except Exception:
        return {"stage": "unknown", "recovering": False,
                "cycle_bonus": 0.0, "qoq_rates": []}


SMART_MONEY_FUNDS = {
    "Baillie Gifford", "T. Rowe Price", "Coatue", "Tiger Global",
    "D1 Capital", "Viking Global", "Lone Pine", "Citadel",
    "Point72", "ARK Investment", "Whale Rock", "Alkeon",
    "Dragoneer", "Altimeter", "Andreessen", "Sequoia",
    "GQG Partners", "Polen Capital", "Sands Capital",
}


def get_institutional_signal(tkr) -> dict:
    """
    机构持股信号：
      inst_pct      机构持股%（major_holders）
      net_buying    前10大机构平均 pctChange（正=加仓）
      smart_money   命中的知名机构名称（前3）
      inst_bonus    综合奖励分（最多1.0）
    """
    try:
        holders = tkr.institutional_holders   # DataFrame: Holder, Shares, pctChange, ...
        major   = tkr.major_holders           # DataFrame: 0(label), 1(value)

        # 机构持股%
        mask = major.iloc[:, 0] == "institutionsPercentHeld"
        inst_pct = float(major[mask].iloc[0, 1]) * 100 if mask.any() else 0.0

        # 前10大机构净加仓方向
        net_buying = 0.0
        if "pctChange" in holders.columns and not holders["pctChange"].isna().all():
            net_buying = float(holders["pctChange"].head(10).mean())

        # 知名机构识别
        top_names = holders["Holder"].head(10).tolist() if "Holder" in holders.columns else []
        smart = [h for h in top_names
                 if any(sf.lower() in h.lower() for sf in SMART_MONEY_FUNDS)]

        # 奖励计算
        bonus = 0.0
        if smart:              bonus += 0.5   # 知名机构在前10
        if net_buying > 0.05:  bonus += 0.3   # 前10普遍加仓
        if inst_pct > 60:      bonus += 0.2   # 机构持股>60%（共识强）

        return {
            "inst_pct":     round(inst_pct, 1),
            "net_buying":   round(net_buying, 3),
            "smart_money":  smart[:3],
            "inst_bonus":   round(min(bonus, 1.0), 1),
        }
    except Exception:
        return {"inst_pct": 0.0, "net_buying": 0.0, "smart_money": [], "inst_bonus": 0.0}


# ── S&P 500 标的列表 ────────────────────────────────────────────────────────
def get_sp500_tickers() -> list[str]:
    try:
        tables = pd.read_html(
            "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")
        sp500 = tables[0]["Symbol"].tolist()
        sp500 = [t.replace(".", "-") for t in sp500]
        print(f"  S&P500: 获取到 {len(sp500)} 只")
        return sp500
    except Exception as e:
        print(f"  S&P500 获取失败: {e}，使用备用名单")
        return FALLBACK_TICKERS


FALLBACK_TICKERS = [
    "NVDA","TSLA","META","AMZN","GOOG","MSFT","AAPL","AMD","AVGO","PLTR",
    "ORCL","CRM","NOW","SNPS","CDNS","ANET","FTNT","PANW","CRWD","ZS",
    "DDOG","MDB","SNOW","TTD","UBER","COIN","MELI","SE",
    "LLY","NVO","ABBV","MRNA","ISRG","DXCM","PODD","IDXX","ALGN","CELH",
    "XOM","CVX","SLB","HAL","MPC","VLO","OXY","COP","EOG","AR",
    "TSCO","DECK","ONON","LULU","NKE","CROX","BOOT","WING","BROS",
    "GE","ETN","PWR","EMR","ROK","CARR","GNRC","VRT","AXON","RKLB",
    "KTOS","HEI","TDG",
]


# ── Step 2-5：定量预筛 + 周期 + 机构信号 ────────────────────────────────────
def screen_universe(tickers: list[str]) -> list[dict]:
    candidates = []
    print(f"  开始筛选 {len(tickers)} 只股票...")

    for i, ticker in enumerate(tickers):
        try:
            tkr  = yf.Ticker(ticker)
            info = tkr.info
            if not info or info.get("quoteType") != "EQUITY":
                continue

            # ── 行业路由 ──────────────────────────────────────────────────
            pname, profile = route_to_profile(ticker, info)
            if profile is None:
                continue   # 不在任何 profile → 跳过

            # ── 市值 ──────────────────────────────────────────────────────
            market_cap = info.get("marketCap") or 0
            if not (MARKET_CAP_MIN <= market_cap <= MARKET_CAP_MAX):
                continue

            # ── 营收增速（YoY TTM） ─────────────────────────────────────
            rev_growth = (info.get("revenueGrowth") or 0) * 100
            yoy_ok = rev_growth >= profile["growth_min"]

            # ── 周期位置（cycle_aware行业额外检测）──────────────────────
            cycle = {"stage": "unknown", "recovering": False,
                     "cycle_bonus": 0.0, "qoq_rates": []}
            if profile["cycle_aware"]:
                cycle = detect_cycle_position(tkr)
                # 周期感知行业：QoQ加速/底部反转时豁免 YoY 营收过滤
                if not yoy_ok and cycle["recovering"]:
                    yoy_ok = True   # 豁免

            if not yoy_ok:
                continue

            # ── 毛利率（行业差异化阈值） ───────────────────────────────
            gross_margin = (info.get("grossMargins") or 0) * 100
            if gross_margin < profile["gm_min"]:
                continue

            # ── 价格 > MA200 ─────────────────────────────────────────────
            current_price = info.get("currentPrice") or info.get("regularMarketPrice") or 0
            ma200 = info.get("twoHundredDayAverage") or 0
            if ma200 > 0 and current_price < ma200:
                continue

            # ── 市销率（PS） ─────────────────────────────────────────────
            ps_ratio  = info.get("priceToSalesTrailing12Months") or 0
            ps_max    = profile.get("ps_max", PS_DEFAULT_MAX)
            if ps_ratio > ps_max and ps_ratio > 0:
                continue

            # ── 分析师评级 ────────────────────────────────────────────────
            analyst_mean = info.get("recommendationMean") or 0
            if analyst_mean > ANALYST_MAX and analyst_mean > 0:
                continue

            # ── 通过所有过滤！获取机构信号 ──────────────────────────────
            inst = get_institutional_signal(tkr)

            sector    = info.get("sector", "")
            ps_disp   = round(ps_ratio, 1) if ps_ratio else None

            candidates.append({
                "ticker":           ticker,
                "name":             info.get("shortName") or ticker,
                "sector":           sector,
                "industry_profile": pname,
                "industry_cn":      profile["cn"],
                "market_cap":       market_cap,
                "revenue_growth":   round(rev_growth, 1),
                "gross_margin":     round(gross_margin, 1),
                "current_price":    round(current_price, 2),
                "ma200":            round(ma200, 2),
                "ps_ratio":         ps_disp,
                "analyst_mean":     round(analyst_mean, 2) if analyst_mean else None,
                # 周期信号
                "cycle_stage":      cycle["stage"],
                "cycle_qoq":        cycle["qoq_rates"],
                "cycle_bonus":      cycle["cycle_bonus"],
                # 机构信号
                "inst_pct":         inst["inst_pct"],
                "net_buying":       inst["net_buying"],
                "smart_money":      inst["smart_money"],
                "inst_bonus":       inst["inst_bonus"],
                # 存放 profile 引用供后续评审使用
                "_profile":         profile,
            })
            print(f"    ✓ {ticker:8s}  [{profile['cn']:8s}]  "
                  f"成长{rev_growth:+.0f}%  毛利{gross_margin:.0f}%  "
                  f"周期:{cycle['stage']:15s}  机构:{inst['inst_pct']:.0f}%  "
                  f"智钱:{','.join(inst['smart_money'][:1]) or '—'}")

        except Exception:
            pass   # 单只失败不影响整体

        time.sleep(SLEEP_YF)
        if (i + 1) % 50 == 0:
            print(f"  进度: {i+1}/{len(tickers)}，已筛出 {len(candidates)} 只")

    print(f"\n  定量筛选完成：{len(candidates)} 只通过")
    return candidates


# ── Step 6：Claude 委员会行业专项评审 ─────────────────────────────────────
COMMITTEE_PROMPT_TEMPLATE = """\
你是一个4人投资委员会，正在评估 {ticker}（{name}）是否具备成为十倍股的潜力。
该公司属于 {industry_cn} 行业。

【本行业十倍股核心关注点】
{committee_focus}

【当前数据快照】
{financials}

【周期位置】{cycle_stage}
  最近季度营收环比趋势：{qoq_str}

【机构持股】
  机构持股：{inst_pct}%  |  前10大净增仓：{net_buying_str}
  知名机构：{smart_money}

请4位委员按各自权重严格打分（0-10分整数），基于以上信息综合判断：

1. 成长分析师（{w_growth:.0%}）
   重点：{growth_hint}

2. 技术/产品分析师（{w_tech:.0%}）
   重点：{tech_hint}

3. 宏观分析师（{w_macro:.0%}）
   重点：{macro_hint}

4. 风险官（{w_risk:.0%}）
   重点：识别估值泡沫、竞争威胁、财务风险（风险低=高分）

严格以如下JSON格式输出，不要加任何markdown：
{{"growth_score": 8, "tech_score": 7, "macro_score": 8, "risk_score": 6, "buy_reason": "一句话买入理由（中文，≤30字）", "key_risks": "一句话主要风险（中文，≤30字）"}}
"""


def evaluate_with_claude(client: anthropic.Anthropic, stock: dict) -> dict | None:
    profile = stock["_profile"]
    w = profile["weights"]

    financials = (
        f"市值: ${stock['market_cap']/1e9:.1f}B | "
        f"营收增速(TTM): {stock['revenue_growth']:+.1f}% | "
        f"毛利率: {stock['gross_margin']:.1f}% | "
        f"当前价: ${stock['current_price']} | "
        f"MA200: ${stock['ma200']} | "
        f"市销率: {stock['ps_ratio']}x | "
        f"分析师评级: {stock['analyst_mean']}"
    )

    qoq = stock.get("cycle_qoq", [])
    qoq_str = ("  →  ".join(f"{q:+.1f}%" for q in qoq)
               if qoq else "数据不足")

    smart = stock.get("smart_money", [])
    smart_str = "、".join(smart) if smart else "暂无知名机构"
    net_buying_str = f"{stock['net_buying']:+.1%}" if stock.get("net_buying") else "N/A"

    prompt = COMMITTEE_PROMPT_TEMPLATE.format(
        ticker=stock["ticker"],
        name=stock["name"],
        industry_cn=profile["cn"],
        committee_focus=profile["committee_focus"],
        financials=financials,
        cycle_stage=stock.get("cycle_stage", "unknown"),
        qoq_str=qoq_str,
        inst_pct=stock.get("inst_pct", 0),
        net_buying_str=net_buying_str,
        smart_money=smart_str,
        w_growth=w["growth"], w_tech=w["tech"],
        w_macro=w["macro"],   w_risk=w["risk"],
        growth_hint=profile["growth_hint"],
        tech_hint=profile["tech_hint"],
        macro_hint=profile["macro_hint"],
    )

    try:
        msg = client.messages.create(
            model="claude-opus-4-6",
            max_tokens=400,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = msg.content[0].text.strip()
        start = raw.find("{")
        end   = raw.rfind("}") + 1
        if start < 0 or end <= start:
            raise ValueError("无法解析 JSON")
        scores = json.loads(raw[start:end])

        g = float(scores.get("growth_score", 5))
        t = float(scores.get("tech_score",   5))
        m = float(scores.get("macro_score",  5))
        r = float(scores.get("risk_score",   5))

        base    = g * w["growth"] + t * w["tech"] + m * w["macro"] + r * w["risk"]
        overall = base + stock.get("cycle_bonus", 0) + stock.get("inst_bonus", 0)

        return {
            "growth_score":  round(g, 1),
            "tech_score":    round(t, 1),
            "macro_score":   round(m, 1),
            "risk_score":    round(r, 1),
            "overall_score": round(overall, 2),
            "buy_reason":    scores.get("buy_reason", ""),
            "key_risks":     scores.get("key_risks",  ""),
        }
    except Exception as e:
        print(f"      Claude 评审 {stock['ticker']} 失败: {e}")
        return None


# ── KV 推送 ───────────────────────────────────────────────────────────────
def _clean_json(obj):
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: _clean_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_json(v) for v in obj]
    return obj


def push_kv(key: str, data: dict, ttl: int = 691200):
    value = json.dumps(_clean_json(data), ensure_ascii=False)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json",
                                     encoding="utf-8", delete=False) as tf:
        tf.write(value)
        tmp = tf.name
    try:
        r = subprocess.run(
            [*_WRANGLER, "kv", "key", "put", "--remote",
             f"--namespace-id={_KV_NS_ID}",
             f"--expiration-ttl={ttl}",
             "--path", tmp, key],
            capture_output=True, text=True, timeout=120,
            cwd=str(_BASE), env=_WRANGLER_ENV,
        )
        os.unlink(tmp)
        if r.returncode == 0:
            print(f"  [KV] ✓ {key}")
        else:
            print(f"  [KV] ⚠ {key} 失败: {r.stderr.strip()[:200]}")
    except Exception as e:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        print(f"  [KV] ⚠ 异常: {e}")


# ── 主流程 ─────────────────────────────────────────────────────────────────
def main():
    print("=" * 68)
    print("十倍股雷达 v3  " + datetime.now().strftime("%Y-%m-%d %H:%M"))
    print(f"行业 profile：{len(INDUSTRY_PROFILES)} 个  |  "
          f"目标市值：${MARKET_CAP_MIN/1e9:.1f}B – ${MARKET_CAP_MAX/1e9:.0f}B")
    print("=" * 68)

    # Step 1：获取 universe
    tickers    = get_sp500_tickers()

    # Step 2-5：定量预筛 + 周期 + 机构
    candidates = screen_universe(tickers)

    if not candidates:
        print("  无候选标的，退出")
        return

    # Step 6：Claude 委员会评审（按营收增速优先）
    candidates.sort(key=lambda x: x["revenue_growth"], reverse=True)
    to_review = candidates[:CLAUDE_N]

    print(f"\n  Claude 委员会评审 {len(to_review)} 只（上限 {CLAUDE_N}）...")
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not anthropic_key:
        print("  ⚠ 未设置 ANTHROPIC_API_KEY，跳过 Claude 评审，用定量得分估算")
        results = []
        for s in to_review:
            g = min(10, s["revenue_growth"] / 10)
            base = g * 0.35 + 6.0 * 0.65
            overall = base + s.get("cycle_bonus", 0) + s.get("inst_bonus", 0)
            results.append({**s,
                "growth_score": round(g, 1), "tech_score": 6.0,
                "macro_score": 6.0, "risk_score": 6.0,
                "overall_score": round(overall, 2),
                "buy_reason": f"高成长+{s['revenue_growth']}% | 毛利{s['gross_margin']}% | 周期:{s['cycle_stage']}",
                "key_risks":  "Claude委员会未评审",
            })
    else:
        client  = anthropic.Anthropic(api_key=anthropic_key)
        results = []
        for i, stock in enumerate(to_review):
            print(f"  [{i+1}/{len(to_review)}] {stock['ticker']:8s} [{stock['industry_cn']}]...",
                  end=" ", flush=True)
            scores = evaluate_with_claude(client, stock)
            if scores:
                results.append({**stock, **scores})
                print(f"综合{scores['overall_score']:.1f}  周期奖:{stock['cycle_bonus']:+.1f}"
                      f"  智钱奖:{stock['inst_bonus']:.1f}  {scores['buy_reason'][:28]}")
            else:
                g = min(10, stock["revenue_growth"] / 10)
                base = g * 0.35 + 6.0 * 0.65
                overall = base + stock.get("cycle_bonus", 0) + stock.get("inst_bonus", 0)
                fallback = {
                    "growth_score": round(g, 1), "tech_score": 6.0,
                    "macro_score": 6.0, "risk_score": 6.0,
                    "overall_score": round(overall, 2),
                    "buy_reason": f"高成长+{stock['revenue_growth']}% | 毛利{stock['gross_margin']}%",
                    "key_risks":  "委员会评审暂时不可用",
                }
                results.append({**stock, **fallback})
                print("（降级评分）")
            time.sleep(1.0)

    # Step 7：排序 + 推送
    results.sort(key=lambda x: x["overall_score"], reverse=True)
    top15 = results[:TOP_N]

    # 移除内部 _profile 引用（不序列化）
    for s in top15:
        s.pop("_profile", None)

    payload = {
        "date":            datetime.now().strftime("%Y-%m-%d"),
        "version":         "v3",
        "total_screened":  len(tickers),
        "total_qualified": len(candidates),
        "total_reviewed":  len(results),
        "profiles_hit":    list({s["industry_profile"] for s in top15}),
        "results":         top15,
    }

    push_kv("tracker:tenx:latest", payload, ttl=691200)

    print(f"\n  完成！Top {len(top15)} 十倍股候选：")
    for i, s in enumerate(top15[:8], 1):
        smart_tag = f"[{s['smart_money'][0][:12]}]" if s.get("smart_money") else ""
        print(f"  #{i} {s['ticker']:8s} [{s['industry_cn']:8s}]  "
              f"综合{s['overall_score']:.1f}  "
              f"周期:{s['cycle_stage'][:12]:12s}  "
              f"{smart_tag}  {s['buy_reason'][:30]}")


if __name__ == "__main__":
    main()
