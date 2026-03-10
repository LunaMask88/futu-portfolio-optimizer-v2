#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
daily_review.py — 高股息低波动组合每日审查
功能：仓位监控 / 股息财报提醒 / 市场概况 / 调仓建议 / Excel存档

数据来源：
  STOCKS    — 内联自 score_rank.py（如更新请同步）
  PORTFOLIO — 内联自 backtest.py（如更新请同步）
运行方式：python3 daily_review.py
"""
import warnings; warnings.filterwarnings("ignore")
import sys, os, datetime, time, json
import yfinance as yf
import pandas as pd
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter

# ══════════════════════════════════════════════════════════════════════════════
# 常量
# ══════════════════════════════════════════════════════════════════════════════
EXCEL_PATH   = "/Users/10026259/Desktop/High Dividend Low Volatility Model/高股息低波动模型.xlsx"
DRIFT_WARN   = 3.0    # 仓位漂移警告阈值（%）
API_DELAY    = 0.3    # yfinance 请求间隔（秒）
MAX_RECORDS  = 30     # 每日复查 sheet 保留最大行数
HORIZON_DAYS = 30     # 股息/财报提醒窗口（天）

# ── ANSI 终端颜色 ──────────────────────────────────────────────────────────
RST  = "\033[0m"
BOLD = "\033[1m"
DIM  = "\033[2m"
RED  = "\033[91m"
GRN  = "\033[92m"
YLW  = "\033[93m"
CYN  = "\033[96m"
WHT  = "\033[97m"

def _c(text, code): return f"{code}{text}{RST}"

# ══════════════════════════════════════════════════════════════════════════════
# 内联数据（来源：score_rank.py — 如更新请同步）
# ══════════════════════════════════════════════════════════════════════════════
TAX        = {"港本地": 0.0, "H股": 10.0, "A股": 10.0, "美股": 30.0}
RFR_DEFAULT = 4.0
SPREAD_MIN  = 2.0

# 字段映射（21项）：
# [0]code [1]name [2]mkt [3]pre_yield [4]consec [5]cagr5 [6]payout
# [7]fcf  [8]vol  [9]beta [10]roe [11]lev [12]growth [13]divcut [14]loss
# [15]sector [16]is_fin [17]is_cyc [18]car [19]npl [20]nim
STOCKS = [
    ("HK:0005","汇丰控股",     "港本地", 7.2,  4,  2.0,  48, 1.50, 22,0.80, 11,  73, 2,"N","N","银行","Y","N", 16.1, 2.1,1.7),
    ("HK:0011","恒生银行",     "港本地", 6.8, 15,  0.5,  72, 1.30, 18,0.70, 14,  78, 2,"N","N","银行","Y","N", 18.5, 1.8,2.0),
    ("HK:6823","香港电讯",     "港本地", 8.5, 11,  0.0,  88, 1.05, 14,0.48, 22,  68, 1,"N","N","电信","N","N",None,None,None),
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
    ("US:VZ",  "Verizon",      "美股",  6.8, 17,  2.0,  55, 1.22, 17,0.38, 20,  65, 1,"N","N","电信","N","N",None,None,None),
    ("US:MO",  "Altria Group", "美股",  8.5, 15,  4.0,  80, 1.08, 22,0.55,None,None,3,"N","N","烟草消费","N","N",None,None,None),
    ("US:O",   "Realty Income","美股",  5.8, 25,  3.0,  74, 1.10, 20,0.60,  5,  50, 3,"N","N","REITs","N","N",None,None,None),
    ("US:T",   "AT&T",         "美股",  5.5,  3, -5.0,  55, 1.12, 20,0.45, 18,  65, 1,"Y","N","电信","N","N",None,None,None),
    ("US:PM",  "Philip Morris","美股",  5.5, 15,  3.0, 100, 1.05, 20,0.55,None,None,3,"N","N","烟草消费","N","N",None,None,None),
]

# 内联数据（来源：backtest.py — 如更新请同步）
# (name, ticker, market, wht%, weight%)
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

# ══════════════════════════════════════════════════════════════════════════════
# 内联评分函数（来源：score_rank.py — 与原版逻辑完全一致）
# ══════════════════════════════════════════════════════════════════════════════
def score_yield(at_yield):
    if at_yield is None or at_yield < 3: return 0
    if at_yield >= 7: return 35
    if at_yield >= 6: return 30
    if at_yield >= 5: return 25
    if at_yield >= 4: return 18
    return 10

def score_stability(consec, cagr, payout, fcf):
    s = 0
    if consec is not None:
        s += 10 if consec >= 10 else 7 if consec >= 5 else 4 if consec >= 3 else 0
    if cagr is not None:
        s += 8 if cagr >= 5 else 5 if cagr >= 0 else 0
    if payout is not None:
        s += 7 if 30 <= payout <= 70 else 4 if payout <= 85 else 1
    if fcf is not None:
        s += 5 if fcf >= 1.2 else 3 if fcf >= 1.0 else 0
    return s

def score_volatility(vol, beta):
    sv = (12 if vol < 15 else 9 if vol < 20 else 5 if vol < 30 else 0) if vol is not None else 0
    sb = (8 if beta < 0.6 else 6 if beta < 0.8 else 3 if beta < 1.0 else 0) if beta is not None else 0
    return sv + sb

def score_quality(roe, lev, growth, is_fin, car, npl):
    s_roe = (5 if roe >= 15 else 3 if roe >= 10 else 1 if roe >= 5 else 0) if roe is not None else 0
    if is_fin == "Y":
        s_lev  = (5 if car >= 15 else 3 if car >= 12 else 1 if car >= 10 else 0) if car else 0
        s_grow = (5 if npl <= 0.8 else 3 if npl <= 1.5 else 1 if npl <= 2.5 else 0) if npl else 0
    else:
        s_lev  = (5 if lev < 40 else 3 if lev < 60 else 1 if lev < 75 else 0) if lev is not None else 0
        s_grow = (5 if growth >= 3 else 3 if growth >= 2 else 1 if growth >= 1 else 0) if growth is not None else 0
    return s_roe + s_lev + s_grow

def blacklist(at_yield, rfr, vol, fcf, divcut, loss):
    """返回排除原因字符串，或 None（通过）"""
    if at_yield is None or at_yield < 3:    return "税后股息率<3%"
    if at_yield - rfr < SPREAD_MIN:         return f"超额利差{at_yield-rfr:+.2f}%<{SPREAD_MIN:.0f}%"
    if vol is not None and vol > 40:        return "波动率>40%"
    if fcf is not None and fcf < 0.8:       return "FCF<0.8x"
    if divcut == "Y":                        return "股息削减记录"
    if loss == "Y":                          return "亏损/ST"
    return None

# ══════════════════════════════════════════════════════════════════════════════
# Section 0  工具函数
# ══════════════════════════════════════════════════════════════════════════════
def read_rfr_from_excel() -> float:
    """从 参数设置!B2 读取无风险利率，失败时返回默认值"""
    try:
        wb = openpyxl.load_workbook(EXCEL_PATH, read_only=True, data_only=True)
        val = wb["参数设置"]["B2"].value
        wb.close()
        return float(val) if val is not None else RFR_DEFAULT
    except Exception:
        return RFR_DEFAULT


def read_last_run_data() -> dict:
    """
    从「每日复查」sheet 读取上次运行的快照（最后一行数据）。
    返回 dict: {prices, at_yields, rfr, run_time}
    """
    result = {"prices": {}, "at_yields": {}, "rfr": RFR_DEFAULT, "run_time": None}
    try:
        wb = openpyxl.load_workbook(EXCEL_PATH, read_only=True, data_only=True)
        if "每日复查" not in wb.sheetnames:
            wb.close()
            return result
        ws = wb["每日复查"]
        last_row = None
        for row in ws.iter_rows(min_row=3, values_only=True):
            if row[0] is not None:
                last_row = row
        if last_row:
            result["run_time"] = last_row[0]
            result["rfr"]      = float(last_row[1]) if last_row[1] else RFR_DEFAULT
            if last_row[2]:
                result["prices"]    = json.loads(last_row[2])
            if last_row[3]:
                result["at_yields"] = json.loads(last_row[3])
        wb.close()
    except Exception:
        pass
    return result


def safe_get_price(ticker: str) -> tuple:
    """返回 (last_price, prev_close)，失败返回 (None, None)"""
    try:
        fi = yf.Ticker(ticker).fast_info
        p  = fi.get("lastPrice")
        pc = fi.get("previousClose")
        return (float(p) if p else None, float(pc) if pc else None)
    except Exception:
        return (None, None)


def safe_get_ttm_yield(ticker: str) -> float:
    """
    获取 TTM 税前股息率（%）。
    优先用 trailingAnnualDividendYield（稳定的小数格式），
    失败时手动计算（最近N次分红之和 / 当前价格）。
    """
    try:
        t    = yf.Ticker(ticker)
        info = t.info
        tady = info.get("trailingAnnualDividendYield")
        if tady and tady > 0:
            return round(tady * 100, 2)
        # Fallback：手动计算
        divs  = t.dividends
        price = info.get("currentPrice") or info.get("regularMarketPrice")
        if divs is not None and len(divs) > 0 and price and price > 0:
            freq  = _infer_div_frequency(divs)
            total = float(divs.tail(freq).sum())
            return round(total / price * 100, 2)
    except Exception:
        pass
    return None


def safe_get_calendar(ticker: str) -> dict:
    """返回 {ex_div_date, earnings_dates}，失败返回空字典"""
    try:
        cal = yf.Ticker(ticker).calendar
        if not cal:
            return {}
        ed_raw = cal.get("Ex-Dividend Date")
        # earnings_dates 可能是 list of dates/Timestamps
        ed_list = cal.get("Earnings Date") or []
        parsed = []
        for d in ed_list:
            if hasattr(d, "date"):
                parsed.append(d.date())
            elif isinstance(d, datetime.date):
                parsed.append(d)
        return {
            "ex_div_date":    ed_raw.date() if hasattr(ed_raw, "date") else ed_raw,
            "earnings_dates": parsed,
        }
    except Exception:
        return {}


def safe_get_dividends(ticker: str) -> pd.Series:
    """获取历史分红 Series（统一转 UTC），失败返回 None"""
    try:
        divs = yf.Ticker(ticker).dividends
        if divs is None or len(divs) == 0:
            return None
        if divs.index.tz is None:
            divs.index = divs.index.tz_localize("UTC")
        else:
            divs.index = divs.index.tz_convert("UTC")
        return divs[divs > 0]
    except Exception:
        return None


def _infer_div_frequency(divs: pd.Series) -> int:
    """
    从历史分红间隔推断年度分红次数。
    返回 12 / 4 / 2 / 1。
    """
    if len(divs) < 2:
        return 1
    dates = list(divs.index[-6:])
    gaps  = [(dates[i+1] - dates[i]).days for i in range(len(dates)-1)]
    median = sorted(gaps)[len(gaps) // 2]
    if median < 45:  return 12
    if median < 120: return 4
    if median < 240: return 2
    return 1


def _estimate_next_exdiv(divs: pd.Series, freq: int) -> datetime.date:
    """
    用最后一次除息日 + 平均间隔推算下次除息日，
    若推算日已过则继续往后推一个周期。
    """
    try:
        last = divs.index[-1]
        last_date = last.date() if hasattr(last, "date") else last
        interval  = int(365 / freq)
        nxt = last_date + datetime.timedelta(days=interval)
        today = datetime.date.today()
        while nxt < today:
            nxt += datetime.timedelta(days=interval)
        return nxt
    except Exception:
        return None


def _find_stock_data(ticker: str) -> dict:
    """
    将 PORTFOLIO ticker 格式转换为 STOCKS code 格式并查找原始字段。
    例: 0941.HK → HK:0941，601088.SS → SH:601088，VZ → US:VZ
    """
    if ticker.endswith(".HK"):
        code = "HK:" + ticker[:-3]
    elif ticker.endswith(".SS"):
        code = "SH:" + ticker[:-3]
    elif ticker.endswith(".SZ"):
        code = "SZ:" + ticker[:-3]
    else:
        code = "US:" + ticker
    for s in STOCKS:
        if s[0] == code:
            return {
                "pre_yield": s[3],
                "consec": s[4], "cagr5": s[5], "payout": s[6],
                "fcf": s[7],    "vol":   s[8],  "beta":  s[9],
                "roe": s[10],   "lev":   s[11], "growth":s[12],
                "divcut": s[13],"loss":  s[14],
                "sector": s[15],"is_fin":s[16], "is_cyc":s[17],
                "car": s[18],   "npl":   s[19], "nim":   s[20],
                "mkt": s[2],
            }
    return None


# ══════════════════════════════════════════════════════════════════════════════
# Section 1  仓位 Review
# ══════════════════════════════════════════════════════════════════════════════
def review_positions(prices_now: dict, prices_prev: dict) -> list:
    """
    计算每只持仓的当前权重和漂移幅度。
    用"目标权重 × 价格变化比"估算当前市值分布。
    """
    values = []
    for name, ticker, mkt, wht, target_w in PORTFOLIO:
        p_now  = prices_now.get(ticker)
        p_prev = prices_prev.get(ticker)
        ratio  = (p_now / p_prev) if (p_now and p_prev and p_prev > 0) else 1.0
        values.append(target_w * ratio)

    total = sum(v for v in values) or 100.0
    rows  = []
    for i, (name, ticker, mkt, wht, target_w) in enumerate(PORTFOLIO):
        p_now  = prices_now.get(ticker)
        p_prev = prices_prev.get(ticker)
        cur_w  = round(values[i] / total * 100, 2)
        drift  = round(cur_w - target_w, 2)

        if abs(drift) > DRIFT_WARN:
            flag = "⚖ 超配" if drift > 0 else "⚖ 低配"
        else:
            flag = "✅"

        price_chg = None
        if p_now and p_prev and p_prev > 0:
            price_chg = round((p_now - p_prev) / p_prev * 100, 2)

        rows.append({
            "name":      name,
            "ticker":    ticker,
            "mkt":       mkt,
            "target_w":  target_w,
            "current_w": cur_w,
            "drift":     drift,
            "flag":      flag,
            "price_now": p_now,
            "price_prev":p_prev,
            "price_chg": price_chg,
        })
    return rows


# ══════════════════════════════════════════════════════════════════════════════
# Section 2  股息 & 财报 Review
# ══════════════════════════════════════════════════════════════════════════════
def review_dividends_earnings() -> list:
    """
    扫描所有持仓，返回未来 HORIZON_DAYS 天内的除息/财报事件。
    除息日通过历史分红频率推算（标注"估算"）；
    财报日来自 yfinance calendar（H股/A股常为空）。
    """
    today      = datetime.date.today()
    window_end = today + datetime.timedelta(days=HORIZON_DAYS)
    events     = []

    for name, ticker, mkt, wht, weight in PORTFOLIO:
        time.sleep(API_DELAY)
        cal  = safe_get_calendar(ticker)
        divs = safe_get_dividends(ticker)

        # ── 财报事件 ──
        for ed in cal.get("earnings_dates", []):
            if ed and today <= ed <= window_end:
                events.append({
                    "name": name, "ticker": ticker,
                    "event_type": "earnings",
                    "event_date": ed,
                    "note": "业绩公告",
                    "est_amount": None,
                    "div_change": "N/A",
                })

        # ── 除息事件（推算） ──
        if divs is not None and len(divs) >= 1:
            freq     = _infer_div_frequency(divs)
            next_exd = _estimate_next_exdiv(divs, freq)

            # 分红变化判断
            if len(divs) >= 2:
                d1, d2 = float(divs.iloc[-2]), float(divs.iloc[-1])
                if d1 > 0:
                    chg_pct = (d2 - d1) / d1 * 100
                    div_change = "增息 ⬆" if chg_pct > 2 else ("减息 ⬇" if chg_pct < -2 else "持平")
                else:
                    div_change = "未知"
                est_amount = d2
            else:
                d2 = float(divs.iloc[-1])
                div_change = "未知"
                est_amount = d2

            if next_exd and today <= next_exd <= window_end:
                events.append({
                    "name":       name,
                    "ticker":     ticker,
                    "event_type": "ex_div",
                    "event_date": next_exd,
                    "note":       f"预计除息（{freq}次/年，估算）",
                    "est_amount": round(est_amount, 4),
                    "div_change": div_change,
                })

    events.sort(key=lambda x: (x["event_date"] or datetime.date.max))
    return events


# ══════════════════════════════════════════════════════════════════════════════
# Section 3  市场 Review
# ══════════════════════════════════════════════════════════════════════════════
INDEX_LIST = [
    ("^HSI",  "恒生指数"),
    ("^HSCE", "恒生国企"),
    ("^SPX",  "标普 500"),
    ("^TNX",  "美债10年"),
]

def review_market(rfr: float) -> dict:
    """
    获取市场指数涨跌幅和利率水平。
    ^TNX 直接返回收益率（%），其余返回涨跌幅（%）。
    """
    result = {}
    for ticker, name in INDEX_LIST:
        time.sleep(API_DELAY)
        try:
            fi    = yf.Ticker(ticker).fast_info
            price = fi.get("lastPrice")
            prev  = fi.get("previousClose")
            if price is None:
                result[ticker] = {"name": name, "price": None, "chg": None, "alert": False}
                continue
            if ticker == "^TNX":
                chg   = round(price - prev, 3) if prev else None
                alert = price > rfr + 0.5
                result[ticker] = {
                    "name": name, "price": round(price, 2),
                    "chg": chg, "is_rate": True,
                    "alert": alert, "rfr": rfr,
                }
            else:
                chg = round((price - prev) / prev * 100, 2) if prev and prev > 0 else None
                result[ticker] = {"name": name, "price": round(price, 2), "chg": chg, "alert": False}
        except Exception:
            result[ticker] = {"name": name, "price": None, "chg": None, "alert": False}
    return result


# ══════════════════════════════════════════════════════════════════════════════
# Section 3b  评分加权仓位计算
# ══════════════════════════════════════════════════════════════════════════════
MAX_CYC_SINGLE = 5.0    # 单只周期股上限（%）
MAX_CYC_TOTAL  = 15.0   # 周期股合计上限（%）
MAX_FIN_SINGLE = 8.0    # 单只金融股上限（%）


def calc_score_weights(at_yields_now: dict, rfr: float) -> dict:
    """
    按综合评分比例为持仓股票分配建议仓位权重。

    算法：
    1. 对每只持仓用最新税后股息率重算四维评分
    2. 触发黑名单的股票评分归零（建议仓位 = 0）
    3. 按评分比例初次分配权重
    4. 施加约束上限（周期股单只≤5%/合计≤15%，金融股≤8%）
    5. 将超额权重按评分比例重新分配给未触及上限的股票
    6. 归一化至总仓位100%

    返回 {ticker: suggested_weight%}
    """
    raw_scores = {}
    meta       = {}

    for name, ticker, mkt, wht, _ in PORTFOLIO:
        sd = _find_stock_data(ticker)
        if sd is None:
            raw_scores[ticker] = 0
            meta[ticker] = {}
            continue

        at_yield = at_yields_now.get(ticker)
        if at_yield is None:
            at_yield = round(sd["pre_yield"] * (1 - TAX.get(mkt, 0) / 100), 2)

        # 黑名单重跑（评分归零）
        bl = blacklist(at_yield, rfr, sd["vol"], sd["fcf"], sd["divcut"], sd["loss"])
        if bl:
            raw_scores[ticker] = 0
            meta[ticker] = {"bl": bl, "is_cyc": sd["is_cyc"], "is_fin": sd["is_fin"]}
            continue

        sy = score_yield(at_yield)
        ss = score_stability(sd["consec"], sd["cagr5"], sd["payout"], sd["fcf"])
        sv = score_volatility(sd["vol"], sd["beta"])
        sq = score_quality(sd["roe"], sd["lev"], sd["growth"], sd["is_fin"], sd["car"], sd["npl"])
        raw_scores[ticker] = sy + ss + sv + sq
        meta[ticker] = {"bl": None, "is_cyc": sd["is_cyc"], "is_fin": sd["is_fin"],
                        "score": sy + ss + sv + sq}

    total_score = sum(raw_scores.values())
    if total_score == 0:
        return {ticker: 0.0 for _, ticker, *_ in PORTFOLIO}

    # 按评分比例初次分配
    weights = {t: raw_scores[t] / total_score * 100 for t in raw_scores}

    # 逐轮施加上限（最多 5 轮迭代确保收敛）
    for _ in range(5):
        excess = 0.0
        capped = set()

        # 周期股合计上限
        cyc_total = sum(weights[t] for t in weights if meta.get(t, {}).get("is_cyc") == "Y")
        if cyc_total > MAX_CYC_TOTAL:
            scale = MAX_CYC_TOTAL / cyc_total
            for t in weights:
                if meta.get(t, {}).get("is_cyc") == "Y":
                    excess += weights[t] * (1 - scale)
                    weights[t] = round(weights[t] * scale, 4)
                    capped.add(t)

        # 单只周期股上限
        for t in list(weights):
            if meta.get(t, {}).get("is_cyc") == "Y" and weights[t] > MAX_CYC_SINGLE:
                excess += weights[t] - MAX_CYC_SINGLE
                weights[t] = MAX_CYC_SINGLE
                capped.add(t)

        # 单只金融股上限
        for t in list(weights):
            if meta.get(t, {}).get("is_fin") == "Y" and weights[t] > MAX_FIN_SINGLE:
                excess += weights[t] - MAX_FIN_SINGLE
                weights[t] = MAX_FIN_SINGLE
                capped.add(t)

        if excess < 0.01:
            break

        # 将超额按评分比例重新分配给未触及上限的股票
        free = {t: raw_scores[t] for t in weights if t not in capped and raw_scores.get(t, 0) > 0}
        free_total = sum(free.values())
        if free_total > 0:
            for t in free:
                weights[t] += excess * free[t] / free_total
        else:
            break  # 无可分配目标，提前退出

    # 归一化至 100%（消除浮点误差）
    wsum = sum(weights.values())
    if wsum > 0:
        weights = {t: round(v / wsum * 100, 1) for t, v in weights.items()}

    return weights


# ══════════════════════════════════════════════════════════════════════════════
# Section 4  评分重算 & 调仓建议
# ══════════════════════════════════════════════════════════════════════════════
def review_rebalance(
    positions: list,
    at_yields_now: dict,
    at_yields_prev: dict,
    rfr: float,
    rfr_prev: float,
    score_weights: dict,
) -> list:
    """
    生成调仓建议列表（带 ANSI 颜色字符串）。
    仓位偏差以「评分建议仓位」为基准计算（替代原固定目标权重）。

    触发条件（优先级从高到低）：
      ❌ 黑名单触发 → 建议剔除（建议仓位=0）
      ⚖ 当前仓位 vs 评分建议仓位偏差>3% → 建议再平衡
      ⬆ 股息率上升≥0.5% → 建议关注
      ⚠ RFR变化 → 重算超额利差提示
    """
    suggestions = []

    # RFR 变化提示
    if abs(rfr - rfr_prev) > 0.01:
        suggestions.append(
            _c(f"⚠  RFR 参数变化：{rfr_prev:.1f}% → {rfr:.1f}%，已按新 RFR 重算超额利差", YLW)
        )

    for pos in positions:
        name    = pos["name"]
        ticker  = pos["ticker"]
        cur_w   = pos["current_w"]
        sug_w   = score_weights.get(ticker, 0.0)
        gap     = round(cur_w - sug_w, 2)   # 正：超配，负：低配

        sd = _find_stock_data(ticker)
        if sd is None:
            continue

        at_now  = at_yields_now.get(ticker)
        at_prev = at_yields_prev.get(ticker)

        # ── 黑名单重跑（用最新税后股息率） ──
        if at_now is not None:
            spread = at_now - rfr
            bl = blacklist(at_now, rfr, sd["vol"], sd["fcf"], sd["divcut"], sd["loss"])
            if bl:
                suggestions.append(
                    _c(f"❌ 建议剔除：{name} ({ticker})", RED)
                    + f" — {bl}，税后 {at_now:.2f}%，利差 {spread:+.2f}%，建议仓位→0%"
                )
                continue

        # ── 仓位偏差（vs 评分建议仓位） ──
        if abs(gap) > DRIFT_WARN:
            dir_str = "超配" if gap > 0 else "低配"
            action  = "减仓" if gap > 0 else "增仓"
            suggestions.append(
                _c(f"⚖  建议{action}：{name} ({ticker})", YLW)
                + f" — 当前 {cur_w:.1f}%，评分建议 {sug_w:.1f}%，{dir_str} {gap:+.1f}%"
            )

        # ── 股息率显著上升 ──
        if at_now and at_prev and (at_now - at_prev) >= 0.5:
            delta = at_now - at_prev
            suggestions.append(
                _c(f"⬆  建议关注：{name} ({ticker})", GRN)
                + f" — 税后股息率升至 {at_now:.2f}%（+{delta:.2f}%），已反映至评分建议仓位"
            )

    if not suggestions:
        suggestions.append(_c("✅ 无需调仓（当前仓位与评分建议仓位偏差均在±3%以内）", GRN))

    return suggestions


# ══════════════════════════════════════════════════════════════════════════════
# Section 5  Excel 输出
# ══════════════════════════════════════════════════════════════════════════════
def _xl_fill(hex6):   return PatternFill("solid", fgColor=hex6)
def _xl_font(**kw):   return Font(name="微软雅黑", **kw)
def _xl_aln(h="center"):
    return Alignment(horizontal=h, vertical="center", wrap_text=True)
def _xl_brd():
    s = Side(style="thin", color="BFBFBF")
    return Border(left=s, right=s, top=s, bottom=s)


def _init_daily_sheet(ws):
    """初始化「每日复查」sheet 的标题行和列头行"""
    ws.sheet_view.showGridLines = False
    col_widths = {
        "A": 20, "B": 7,  "C": 36, "D": 36,
        "E": 28, "F": 8,  "G": 11, "H": 11,
        "I": 8,  "J": 35, "K": 16,
    }
    for col, w in col_widths.items():
        ws.column_dimensions[col].width = w

    # 行1：大标题
    ws.merge_cells("A1:K1")
    c = ws["A1"]
    c.value     = "每日复查历史记录  ─  最近 30 条"
    c.fill      = _xl_fill("1F3864")
    c.font      = _xl_font(bold=True, color="FFFFFF", size=12)
    c.alignment = _xl_aln()
    c.border    = _xl_brd()
    ws.row_dimensions[1].height = 26

    # 行2：列头
    headers = [
        "运行时间", "RFR(%)", "价格快照(JSON)", "股息率快照(JSON)",
        "漂移摘要", "事件数", "^HSI 涨跌%", "^TNX 收益率%",
        "建议数", "建议摘要", "数据完整性",
    ]
    for j, h in enumerate(headers, 1):
        cell        = ws.cell(2, j, h)
        cell.fill   = _xl_fill("2E75B6")
        cell.font   = _xl_font(bold=True, color="FFFFFF", size=9)
        cell.alignment = _xl_aln()
        cell.border = _xl_brd()
    ws.row_dimensions[2].height = 28


def _style_data_row(ws, row_num):
    bg = "F2F2F2" if row_num % 2 == 0 else "FFFFFF"
    for j in range(1, 12):
        cell = ws.cell(row_num, j)
        cell.fill      = _xl_fill(bg)
        cell.font      = _xl_font(size=9)
        cell.alignment = _xl_aln("left") if j in (3, 4, 5, 10) else _xl_aln("center")
        cell.border    = _xl_brd()
    # 运行时间格式
    ws.cell(row_num, 1).number_format = "YYYY-MM-DD HH:MM:SS"


def _compute_holding_score(ticker: str) -> tuple:
    """
    用内联评分函数计算该持仓的综合评分和黑名单状态。
    返回 (total_score, bl_reason_or_None, spread)
    """
    sd = _find_stock_data(ticker)
    if sd is None:
        return (None, None, None)
    mkt     = sd["mkt"]
    wht     = TAX.get(mkt, 0)
    at_y    = round(sd["pre_yield"] * (1 - wht / 100), 2)
    spread  = round(at_y - RFR_DEFAULT, 2)
    bl      = blacklist(at_y, RFR_DEFAULT, sd["vol"], sd["fcf"], sd["divcut"], sd["loss"])
    sy      = score_yield(at_y)
    ss      = score_stability(sd["consec"], sd["cagr5"], sd["payout"], sd["fcf"])
    sv      = score_volatility(sd["vol"], sd["beta"])
    sq      = score_quality(sd["roe"], sd["lev"], sd["growth"], sd["is_fin"], sd["car"], sd["npl"])
    return (sy + ss + sv + sq, bl, spread)


def _holding_action(cur_w: float, sug_w: float, bl_reason) -> tuple:
    """
    根据黑名单状态及当前仓位与评分建议仓位的差额生成操作建议。
    返回 (action_text, action_color_hex)
    """
    if bl_reason:
        return ("考虑剔除 ❌", "FFC7CE")      # 淡红
    gap = cur_w - sug_w
    if gap > DRIFT_WARN:
        return ("建议减仓 ⬇",  "FCE4D6")      # 淡橙
    if gap < -DRIFT_WARN:
        return ("建议增仓 ⬆",  "DDEBF7")      # 淡蓝
    if sug_w == 0 and cur_w > 0:
        return ("建议清仓 ❌", "FFC7CE")       # 评分建议=0 但还有仓位
    return ("持有 ✅", "FFFFFF")


def _init_holdings_sheet(ws):
    """初始化「最新持仓」sheet 的标题行和列头行（17列）"""
    ws.sheet_view.showGridLines = False
    # A-Q = 17列
    col_widths = {
        "A": 5,  "B": 12, "C": 12, "D": 8,  "E": 10,
        "F": 8,  "G": 10, "H": 8,  "I": 10, "J": 10,
        "K": 10, "L": 10, "M": 10, "N": 8,  "O": 20,
        "P": 16, "Q": 20,
    }
    for col, w in col_widths.items():
        ws.column_dimensions[col].width = w

    # 列头：原固定目标% | 评分建议% | 当前实际% | 与建议差额%
    headers = [
        "序号", "名称", "代码", "市场", "行业",
        "标签", "最新价格", "原固定目标%", "评分建议%", "当前实际%",
        "与建议差额%", "税后股息率%", "超额利差%", "综合评分", "黑名单状态",
        "建议操作", "近期事件（30天）",
    ]

    # 行1：大标题
    ws.merge_cells("A1:Q1")
    ws["A1"].fill      = _xl_fill("1F3864")
    ws["A1"].font      = _xl_font(bold=True, color="FFFFFF", size=12)
    ws["A1"].alignment = _xl_aln()
    ws["A1"].border    = _xl_brd()
    ws.row_dimensions[1].height = 26

    # 行2：列头（评分建议%列用深绿背景突出）
    for j, h in enumerate(headers, 1):
        cell = ws.cell(2, j, h)
        cell.fill   = _xl_fill("375623" if j == 9 else "2E75B6")   # 评分建议%列深绿
        cell.font   = _xl_font(bold=True, color="FFFFFF", size=9)
        cell.alignment = _xl_aln()
        cell.border = _xl_brd()
    ws.row_dimensions[2].height = 30


def write_holdings_sheet(wb, summary: dict):
    """
    写入/覆盖「最新持仓」sheet。
    每次运行完全刷新（非追加），始终反映最新快照。
    """
    import re
    def strip_ansi(s):
        return re.sub(r'\033\[[0-9;]*m', '', s) if s else ''

    # 创建或清空 sheet
    if "最新持仓" in wb.sheetnames:
        del wb["最新持仓"]
    # 插入在「每日复查」之前（或末尾）
    idx = wb.sheetnames.index("每日复查") if "每日复查" in wb.sheetnames else len(wb.sheetnames)
    ws  = wb.create_sheet("最新持仓", idx)
    _init_holdings_sheet(ws)

    run_time      = summary["run_time"]
    rfr           = summary["rfr"]
    positions     = summary.get("positions", [])
    at_yields_now = summary.get("at_yields_now", {})
    div_events    = summary.get("div_events", [])
    score_weights = summary.get("score_weights", {})

    # 标题行更新时间戳、RFR、建议仓位说明
    ws["A1"].value = (
        f"最新持仓快照  ─  {run_time.strftime('%Y-%m-%d %H:%M')} 更新"
        f"   RFR={rfr:.1f}%  利差门槛≥{SPREAD_MIN:.0f}%  "
        f"「评分建议%」= 按综合评分比例分配（周期≤5%/只，金融≤8%/只）"
    )

    # 构建事件索引：{ticker: [描述1, 描述2]}
    event_index = {}
    for evt in div_events:
        tk  = evt["ticker"]
        dt  = evt["event_date"].strftime("%m/%d") if evt["event_date"] else "?"
        if evt["event_type"] == "ex_div":
            desc = f"{dt}除息"
            if evt.get("est_amount"):
                desc += f"({evt['est_amount']})"
        else:
            desc = f"{dt}业绩"
        event_index.setdefault(tk, []).append(desc)

    # 写入数据行（第3行起，共13行 + 1合计行）
    pos_map = {p["ticker"]: p for p in positions}

    for i, (name, ticker, mkt, wht, target_w) in enumerate(PORTFOLIO, 1):
        pos      = pos_map.get(ticker, {})
        at_yield = at_yields_now.get(ticker)
        score, bl_reason_base, spread_base = _compute_holding_score(ticker)

        # 用实时股息率重算黑名单和利差
        bl_reason = bl_reason_base
        spread    = spread_base
        if at_yield:
            sd = _find_stock_data(ticker)
            if sd:
                bl_reason = blacklist(at_yield, rfr, sd["vol"], sd["fcf"], sd["divcut"], sd["loss"])
            spread = round(at_yield - rfr, 2)

        sug_w   = score_weights.get(ticker, 0.0)
        cur_w   = pos.get("current_w", target_w)
        gap     = round(cur_w - sug_w, 2)         # 正：超配，负：低配
        action, action_bg = _holding_action(cur_w, sug_w, bl_reason)

        # 行背景色：剔除→淡红，偏差>3%→淡黄，否则交替白/灰
        if bl_reason:
            row_bg = "FFF0F0"
        elif abs(gap) > DRIFT_WARN:
            row_bg = "FFFCE8"
        else:
            row_bg = "F2F2F2" if i % 2 == 0 else "FFFFFF"

        sd      = _find_stock_data(ticker)
        sector  = sd["sector"] if sd else ""
        is_fin  = sd["is_fin"] if sd else "N"
        is_cyc  = sd["is_cyc"] if sd else "N"
        tags    = ("🏦" if is_fin == "Y" else "") + ("⚡" if is_cyc == "Y" else "")

        price_now  = pos.get("price_now")
        events_str = " / ".join(event_index.get(ticker, [])) or "─"
        bl_str     = f"❌ {bl_reason}" if bl_reason else "✅ 通过"

        # 17列数据（与列头顺序一一对应）
        row_data = [
            i,          # A 序号
            name,       # B 名称
            ticker,     # C 代码
            mkt,        # D 市场
            sector,     # E 行业
            tags or "─",# F 标签
            price_now,  # G 最新价格
            target_w,   # H 原固定目标%
            sug_w,      # I 评分建议%   ← 核心新列
            cur_w,      # J 当前实际%
            gap,        # K 与建议差额%
            at_yield,   # L 税后股息率%
            spread,     # M 超额利差%
            score,      # N 综合评分
            bl_str,     # O 黑名单状态
            action,     # P 建议操作
            events_str, # Q 近期事件
        ]

        ws.append(row_data)
        r = ws.max_row

        # ── 行整体样式 ──
        for j in range(1, 18):
            cell = ws.cell(r, j)
            cell.fill      = _xl_fill(row_bg)
            cell.font      = _xl_font(size=9)
            cell.border    = _xl_brd()
            cell.alignment = (
                _xl_aln("left")  if j in (2, 5, 15, 16, 17) else
                _xl_aln("right") if j == 7 else
                _xl_aln("center")
            )
        ws.row_dimensions[r].height = 18

        # ── 评分建议%列（I）：深绿文字加粗，强调核心信号 ──
        sug_cell = ws.cell(r, 9)
        sug_cell.fill = _xl_fill("E2EFDA" if sug_w > 0 else "FFF0F0")
        sug_cell.font = _xl_font(
            size=9, bold=True,
            color="375623" if sug_w > 0 else "C00000"
        )

        # ── 与建议差额%列（K）：超配橙，低配蓝，正常绿 ──
        gap_cell = ws.cell(r, 11)
        if abs(gap) > DRIFT_WARN:
            gap_cell.font = _xl_font(size=9, bold=True,
                                     color="C55A11" if gap > 0 else "2E75B6")
        else:
            gap_cell.font = _xl_font(size=9, color="375623")

        # ── 超额利差列（M）：不足标红 ──
        if spread is not None and spread < SPREAD_MIN:
            ws.cell(r, 13).font = _xl_font(size=9, bold=True, color="C00000")
        elif spread is not None and spread >= SPREAD_MIN + 2:
            ws.cell(r, 13).font = _xl_font(size=9, color="375623")

        # ── 建议操作列（P）：彩色背景 ──
        p_cell = ws.cell(r, 16)
        p_cell.fill = _xl_fill(action_bg)
        if action_bg != "FFFFFF":
            p_cell.font = _xl_font(size=9, bold=True)

        # ── 数值格式 ──
        ws.cell(r, 7).number_format  = "0.00"           # 价格
        ws.cell(r, 8).number_format  = "0.0"            # 原固定目标%
        ws.cell(r, 9).number_format  = "0.0"            # 评分建议%
        ws.cell(r, 10).number_format = "0.0"            # 当前实际%
        ws.cell(r, 11).number_format = '+0.0;-0.0;0.0'  # 差额%
        ws.cell(r, 12).number_format = "0.00"           # 税后股息率%
        ws.cell(r, 13).number_format = '+0.00;-0.00;0.00'  # 利差%

    # ── 合计行 ──
    r_sum = ws.max_row + 1
    total_tgt_w = sum(wt for _, _, _, _, wt in PORTFOLIO)
    total_sug_w = round(sum(score_weights.get(tkr, 0) for _, tkr, *_ in PORTFOLIO), 1)
    total_cur_w = round(sum(
        pos_map.get(tkr, {}).get("current_w", wt) for _, tkr, _, _, wt in PORTFOLIO
    ), 1)
    for j in range(1, 18):
        cell           = ws.cell(r_sum, j)
        cell.fill      = _xl_fill("D9E1F2")
        cell.font      = _xl_font(bold=True, size=9)
        cell.alignment = _xl_aln()
        cell.border    = _xl_brd()
    ws.cell(r_sum, 1).value  = "合计"
    ws.cell(r_sum, 8).value  = total_tgt_w
    ws.cell(r_sum, 9).value  = total_sug_w
    ws.cell(r_sum, 10).value = total_cur_w
    ws.row_dimensions[r_sum].height = 18

    # 冻结前两行（标题+列头）
    ws.freeze_panes = "A3"


def write_excel(summary: dict):
    """写入「每日复查」sheet，保留最近 MAX_RECORDS 行"""
    try:
        wb = openpyxl.load_workbook(EXCEL_PATH)
    except Exception as e:
        print(f"  {_c('[Excel] 加载失败:', RED)} {e}")
        return

    if "每日复查" not in wb.sheetnames:
        ws = wb.create_sheet("每日复查")
        _init_daily_sheet(ws)
    else:
        ws = wb["每日复查"]

    DATA_START = 3
    # 删除超额行（保留最近 MAX_RECORDS-1 条，为新行腾位）
    while ws.max_row >= DATA_START + MAX_RECORDS - 1:
        ws.delete_rows(DATA_START)

    # 清理 ANSI 颜色后写入建议摘要
    import re
    def strip_ansi(s):
        return re.sub(r'\033\[[0-9;]*m', '', s) if s else ''

    sug_list = summary.get("suggestions", [])
    sug_clean = [strip_ansi(s) for s in sug_list]
    sug_summary = ("无调仓建议" if (len(sug_clean) == 1 and "无需调仓" in sug_clean[0])
                   else "; ".join(s[:25] for s in sug_clean[:3]))

    drift_issues = [p for p in summary.get("positions", []) if abs(p["drift"]) > DRIFT_WARN]
    drift_str    = ("全部正常" if not drift_issues
                    else " / ".join(f"{p['name']}{p['drift']:+.1f}%" for p in drift_issues))

    row_data = [
        summary["run_time"],
        summary["rfr"],
        json.dumps(summary["prices_now"],    ensure_ascii=False),
        json.dumps(summary["at_yields_now"], ensure_ascii=False),
        drift_str,
        summary["event_count"],
        summary.get("hsi_chg"),
        summary.get("tnx_price"),
        len(sug_list),
        sug_summary,
        summary.get("data_completeness", ""),
    ]
    ws.append(row_data)
    _style_data_row(ws, ws.max_row)
    daily_row = ws.max_row

    # 同步更新「最新持仓」sheet
    write_holdings_sheet(wb, summary)

    try:
        wb.save(EXCEL_PATH)
        print(f"  {_c('[Excel]', CYN)} 已写入「每日复查」第 {daily_row} 行 + 刷新「最新持仓」sheet")
    except Exception as e:
        print(f"  {_c('[Excel] 保存失败:', RED)} {e}")


# ══════════════════════════════════════════════════════════════════════════════
# Section 6  终端输出
# ══════════════════════════════════════════════════════════════════════════════
SEP = "═" * 62

def print_report(run_time, rfr, market, positions, div_events, suggestions, at_yields_now,
                 score_weights=None):
    """带 ANSI 颜色的结构化终端报告"""
    print(f"\n{BOLD}{CYN}{SEP}{RST}")
    print(f"{BOLD}{CYN}  高股息低波动组合 — 每日复查 "
          f" [{run_time.strftime('%Y-%m-%d %H:%M')}]  RFR={rfr:.1f}%{RST}")
    print(f"{BOLD}{CYN}{SEP}{RST}")

    # ── 市场概况 ──
    print(f"\n{BOLD}【市场概况】{RST}")
    for ticker, info in market.items():
        name  = info["name"]
        price = info.get("price")
        chg   = info.get("chg")

        if price is None:
            print(f"  {name:<10}  {_c('数据不可用', DIM)}")
            continue

        if info.get("is_rate"):
            # ^TNX — 显示收益率值
            chg_str   = f"{chg:+.3f}pp" if chg is not None else ""
            rfr_val   = info.get("rfr", RFR_DEFAULT)
            alert_str = (f"  {_c('⚠ 接近 RFR 上调门槛（RFR=' + str(rfr_val) + '%）', YLW)}"
                         if info.get("alert") else "")
            print(f"  {name:<10}  {price:.2f}%  {_c(chg_str, YLW)}{alert_str}")
        else:
            if chg is None:
                chg_str, col = "  N/A  ", DIM
                arrow = "─"
            elif chg > 0:
                chg_str, col, arrow = f"+{chg:.2f}%", GRN, "▲"
            elif chg < 0:
                chg_str, col, arrow = f"{chg:.2f}%", RED, "▼"
            else:
                chg_str, col, arrow = "0.00%", RST, "─"
            print(f"  {name:<10}  {_c(chg_str, col):<16}  {arrow}")

    # ── 仓位状况 ──
    sw = score_weights or {}
    print(f"\n{BOLD}【仓位状况】{RST}（持仓 {len(positions)} 只）")
    print(f"  {'股票':<10}  {'评分建议':>6}  {'当前':>5}  {'差额':>6}  {'操作建议':<10}  {'今日价格':>10}")
    print(f"  {'─'*10}  {'─'*6}  {'─'*5}  {'─'*6}  {'─'*10}  {'─'*10}")
    for pos in positions:
        ticker  = pos["ticker"]
        sug_w   = sw.get(ticker, 0.0)
        gap     = round(pos["current_w"] - sug_w, 1)
        gap_col = (RED if gap > DRIFT_WARN else
                   YLW if gap < -DRIFT_WARN else
                   GRN)
        price_str = f"{pos['price_now']:.2f}" if pos["price_now"] else "N/A"
        if pos["price_chg"] is not None:
            arr = "▲" if pos["price_chg"] > 0 else ("▼" if pos["price_chg"] < 0 else "─")
            price_str += f" {arr}"
        gap_str = f"{gap:+.1f}%"

        # 操作建议简写
        if sug_w == 0:
            act = _c("考虑剔除 ❌", RED)
        elif gap > DRIFT_WARN:
            act = _c("建议减仓 ⬇", YLW)
        elif gap < -DRIFT_WARN:
            act = _c("建议增仓 ⬆", CYN)
        else:
            act = _c("持有 ✅", GRN)

        print(
            f"  {pos['name']:<10}  "
            f"{_c(f'{sug_w:.1f}%', GRN if sug_w > 0 else RED):>14}  "
            f"{pos['current_w']:>4.1f}%  "
            f"{_c(gap_str, gap_col):>14}  "
            f"{act:<18}  "
            f"{_c(price_str, DIM):>10}"
        )

    # ── 股息 & 财报提醒 ──
    print(f"\n{BOLD}【股息 & 财报提醒】{RST}（未来 {HORIZON_DAYS} 天）")
    if not div_events:
        print(f"  {_c('未来30天内无除息/财报事件（或 yfinance 数据不可用）', DIM)}")
    else:
        for evt in div_events:
            date_str = evt["event_date"].strftime("%Y-%m-%d") if evt["event_date"] else "日期未知"
            if evt["event_type"] == "ex_div":
                amt = evt["est_amount"]
                amt_str = f"估算派息: {amt}" if amt else "估算派息: N/A"
                print(
                    f"  {_c('⚠ ' + evt['name'], YLW)} [{evt['ticker']}]"
                    f"  ─  预计除息日: {date_str}"
                    f"  |  {amt_str}"
                    f"  |  {evt['div_change']}"
                )
            else:
                print(
                    f"  {_c('📊 ' + evt['name'], CYN)} [{evt['ticker']}]"
                    f"  ─  业绩公告: {date_str}"
                )

    # ── 调仓建议 ──
    print(f"\n{BOLD}【调仓建议】{RST}")
    for s in suggestions:
        print(f"  {s}")

    print(f"\n{BOLD}{CYN}{SEP}{RST}\n")


# ══════════════════════════════════════════════════════════════════════════════
# main
# ══════════════════════════════════════════════════════════════════════════════
def main():
    run_time = datetime.datetime.now()
    print(f"\n{DIM}初始化每日审查...  {run_time.strftime('%H:%M:%S')}{RST}")

    # 0. 读取配置 & 上期快照
    rfr       = read_rfr_from_excel()
    last      = read_last_run_data()
    rfr_prev  = last.get("rfr", rfr)
    p_prev    = last.get("prices", {})
    ay_prev   = last.get("at_yields", {})

    print(f"  RFR = {_c(f'{rfr:.1f}%', CYN)}  |  上期记录: {'有' if p_prev else _c('无（首次运行）', YLW)}")
    print(f"  持仓股票数: {len(PORTFOLIO)}")

    # 1. 获取当前价格
    print(f"\n{DIM}[1/4] 获取持仓价格...{RST}", end="", flush=True)
    prices_now = {}
    ok_count   = 0
    for name, ticker, mkt, wht, weight in PORTFOLIO:
        p, _ = safe_get_price(ticker)
        prices_now[ticker] = p
        if p:
            ok_count += 1
        time.sleep(API_DELAY)
    print(f" {_c(f'{ok_count}/{len(PORTFOLIO)} 成功', GRN if ok_count == len(PORTFOLIO) else YLW)}")

    # 2. 获取 TTM 股息率
    print(f"{DIM}[2/4] 获取 TTM 股息率...{RST}", end="", flush=True)
    at_yields_now = {}
    ay_ok = 0
    for name, ticker, mkt, wht, weight in PORTFOLIO:
        raw = safe_get_ttm_yield(ticker)
        sd  = _find_stock_data(ticker)
        ref_yield = sd["pre_yield"] if sd else None  # 硬编码参考值
        if raw and raw > 0.1 and (ref_yield is None or raw >= ref_yield * 0.4):
            # yfinance 值可信：非零且不低于硬编码值的 40%（过滤汇率错乱导致的异常低值）
            at_yields_now[ticker] = round(raw * (1 - wht / 100), 2)
            ay_ok += 1
        else:
            # 降级：用硬编码 pre_yield（yfinance 数据缺失或异常）
            if ref_yield:
                at_yields_now[ticker] = round(ref_yield * (1 - wht / 100), 2)
            else:
                at_yields_now[ticker] = None
        time.sleep(API_DELAY)
    fallback = len(PORTFOLIO) - ay_ok
    print(f" {_c(f'{ay_ok}/{len(PORTFOLIO)} 实时获取', GRN if ay_ok == len(PORTFOLIO) else YLW)}"
          f"{_c(f'，{fallback} 只回退硬编码值（yfinance 数据异常）', DIM) if fallback > 0 else ''}")

    # 3. 市场指数
    print(f"{DIM}[3/4] 获取市场指数 (^HSI ^HSCE ^SPX ^TNX)...{RST}", end="", flush=True)
    market = review_market(rfr)
    idx_ok = sum(1 for v in market.values() if v.get("price") is not None)
    print(f" {_c(f'{idx_ok}/4 成功', GRN if idx_ok == 4 else YLW)}")

    # 4. 股息/财报事件
    print(f"{DIM}[4/4] 扫描未来30天股息/财报事件...{RST}", end="", flush=True)
    div_events = review_dividends_earnings()
    print(f" {_c(f'发现 {len(div_events)} 个事件', GRN if div_events else DIM)}")

    # 本地计算
    positions     = review_positions(prices_now, p_prev)
    score_weights = calc_score_weights(at_yields_now, rfr)
    suggestions   = review_rebalance(positions, at_yields_now, ay_prev, rfr, rfr_prev, score_weights)

    # 5. Excel 写入
    hsi_info = market.get("^HSI", {})
    tnx_info = market.get("^TNX", {})
    summary  = {
        "run_time":        run_time,
        "rfr":             rfr,
        "prices_now":      {k: v for k, v in prices_now.items() if v is not None},
        "at_yields_now":   {k: v for k, v in at_yields_now.items() if v is not None},
        "positions":       positions,
        "score_weights":   score_weights,
        "div_events":      div_events,
        "event_count":     len(div_events),
        "hsi_chg":         hsi_info.get("chg"),
        "tnx_price":       tnx_info.get("price"),
        "suggestions":     suggestions,
        "data_completeness": f"{ok_count}/{len(PORTFOLIO)} 成功",
    }
    write_excel(summary)

    # 6. 终端输出
    print_report(run_time, rfr, market, positions, div_events, suggestions, at_yields_now,
                 score_weights)

    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from tier_delivery import deliver_hk
        deliver_hk()
    except Exception as _e:
        print(f"[tier_delivery] 分发失败（{_e}）")


if __name__ == "__main__":
    main()
