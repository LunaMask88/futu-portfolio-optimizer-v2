#!/usr/bin/env python3
"""
美股 Short Squeeze 扫描器
监控做空集中度高的股票，识别轧空机会，输出买入点和固定风险仓位建议

用法:
    python scanner.py              # 扫描 config.py 中的 WATCHLIST
    python scanner.py GME AMC SPCE # 扫描指定股票
"""

import sys
import time
import warnings
from datetime import datetime
from typing import Optional

import numpy as np
import pandas as pd
import requests
import yfinance as yf
from rich import box
from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

import config as cfg

warnings.filterwarnings("ignore")

console = Console()


# ============================================================
# 市场环境检查（SPY 20日均线过滤器）
# ============================================================

def check_market_regime() -> tuple[bool, str]:
    """
    检查当前大盘环境：SPY 收盘价是否站上 20日均线。
    返回 (is_bull: bool, description: str)
    """
    import io, contextlib
    try:
        spy = yf.Ticker("SPY")
        with contextlib.redirect_stderr(io.StringIO()):
            hist = spy.history(period="3mo", auto_adjust=True)
        if hist.empty or len(hist) < 20:
            return True, "SPY数据不足，跳过环境过滤"
        price = float(hist["Close"].iloc[-1])
        ma20  = float(hist["Close"].rolling(20).mean().iloc[-1])
        is_bull = price > ma20
        pct = (price - ma20) / ma20 * 100
        direction = f"+{pct:.1f}%" if pct >= 0 else f"{pct:.1f}%"
        desc = f"SPY ${price:.2f}  {'>' if is_bull else '<'}  MA20 ${ma20:.2f}  ({direction})"
        return is_bull, desc
    except Exception as e:
        return True, f"SPY获取失败({e})，跳过环境过滤"


# ============================================================
# Finviz 动态 Watchlist
# ============================================================

# Finviz 筛选器代码映射
_FINVIZ_SHORT_MAP = {
    5: "sh_short_o5", 10: "sh_short_o10", 15: "sh_short_o15",
    20: "sh_short_o20", 25: "sh_short_o25", 30: "sh_short_o30",
}
_FINVIZ_VOL_MAP = {
    100: "sh_avgvol_o100", 200: "sh_avgvol_o200", 500: "sh_avgvol_o500",
    750: "sh_avgvol_o750", 1000: "sh_avgvol_o1000",
}
_FINVIZ_PRICE_MAP = {
    (1, 5):   "sh_price_1to5",   (1, 10):  "sh_price_1to10",
    (1, 20):  "sh_price_1to20",  (1, 50):  "sh_price_1to50",
    (1, 100): "sh_price_1to100", (1, 200): "sh_price_1to200",
}


def fetch_finviz_watchlist() -> list[str]:
    """
    从 Finviz 免费筛选器动态获取高做空潜力股列表。
    筛选条件由 config.py 中的 FINVIZ_* 参数控制。
    失败时返回空列表，main() 将自动降级到静态 WATCHLIST。
    """
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        console.print("[yellow]缺少 beautifulsoup4，请运行: pip install beautifulsoup4[/yellow]")
        return []

    # 拼接筛选器代码
    sf_pct   = getattr(cfg, "FINVIZ_SHORT_FLOAT",  15)
    min_vol  = getattr(cfg, "FINVIZ_MIN_AVG_VOL",  500)
    min_px   = getattr(cfg, "FINVIZ_MIN_PRICE",    1.0)
    max_px   = getattr(cfg, "FINVIZ_MAX_PRICE",    200.0)
    max_res  = getattr(cfg, "FINVIZ_MAX_RESULTS",  100)

    short_f  = _FINVIZ_SHORT_MAP.get(sf_pct, "sh_short_o15")
    vol_f    = min((_FINVIZ_VOL_MAP.keys()), key=lambda k: abs(k - min_vol))
    vol_f    = _FINVIZ_VOL_MAP[vol_f]
    price_f  = _FINVIZ_PRICE_MAP.get((int(min_px), int(max_px)), "sh_price_1to200")
    filters  = f"{short_f},{vol_f},{price_f}"

    headers  = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        )
    }

    tickers = []
    row     = 1

    while len(tickers) < max_res:
        url = (
            f"https://finviz.com/screener.ashx"
            f"?v=111&f={filters}&o=-short&r={row}"
        )
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
        except Exception as e:
            console.print(f"[yellow]Finviz 请求失败 (row={row}): {e}[/yellow]")
            break

        import re as _re
        soup         = BeautifulSoup(resp.text, "html.parser")
        ticker_links = soup.find_all(
            "a", class_="tab-link",
            href=_re.compile(r"quote\.ashx\?t=")
        )

        if not ticker_links:
            break

        for link in ticker_links:
            t = link.text.strip()
            if t and t not in tickers:
                tickers.append(t)

        if len(ticker_links) < 20:
            break   # 已是最后一页

        row += 20
        time.sleep(0.4)   # 避免触发速率限制

    return tickers[:max_res]


# ============================================================
# 数据获取
# ============================================================

def fetch_stock_data(ticker: str) -> Optional[dict]:
    """从 Yahoo Finance 拉取股价历史和基础面数据"""
    import io
    import contextlib
    try:
        stock = yf.Ticker(ticker)
        # 抑制 yfinance 对退市/无效股票的 stderr 输出
        with contextlib.redirect_stderr(io.StringIO()):
            hist = stock.history(period=cfg.HISTORY_PERIOD, auto_adjust=True)

        if hist.empty or len(hist) < 25:
            return None

        info = {}
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                info = stock.info or {}
        except Exception:
            pass

        # 盘后 / 盘前价格（通过当天分钟线 prepost=True 获取）
        ext = {"post_price": None, "post_chg_pct": None,
               "pre_price":  None, "pre_chg_pct":  None}
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                day1 = stock.history(period="1d", interval="1m",
                                     prepost=True, auto_adjust=True)
            if not day1.empty:
                regular_close = float(hist["Close"].iloc[-1])
                # 盘后：marketHours == False，时间 > 16:00
                post = day1[day1.index.hour >= 16]
                # 过滤掉正常交易时段（9:30-16:00 为正常），只保留收盘后
                post = post[post.index.hour >= 16]
                if not post.empty:
                    post_price = float(post["Close"].iloc[-1])
                    ext["post_price"]   = post_price
                    ext["post_chg_pct"] = (post_price - regular_close) / regular_close * 100
                # 盘前：时间 < 9:30
                pre = day1[day1.index.hour < 9]
                if not pre.empty:
                    pre_price = float(pre["Close"].iloc[-1])
                    ext["pre_price"]   = pre_price
                    ext["pre_chg_pct"] = (pre_price - regular_close) / regular_close * 100
        except Exception:
            pass

        return {"ticker": ticker, "hist": hist, "info": info, "ext": ext}
    except Exception:
        return None


# ============================================================
# 技术指标计算
# ============================================================

def calc_atr(hist: pd.DataFrame, period: int = 14) -> float:
    hi, lo, cl = hist["High"], hist["Low"], hist["Close"]
    tr = pd.concat(
        [hi - lo, (hi - cl.shift()).abs(), (lo - cl.shift()).abs()], axis=1
    ).max(axis=1)
    return tr.rolling(period).mean().iloc[-1]


def calc_rsi(close: pd.Series, period: int = 14) -> float:
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    rs = gain / loss.replace(0, np.nan)
    return float(100 - 100 / (1 + rs.iloc[-1]))


def safe_get(info: dict, key: str, default=0):
    val = info.get(key, default)
    return val if val is not None else default


# ============================================================
# 预测辅助函数
# ============================================================

BASE_WIN_RATE = 0.45   # 45日持有回测基准胜率（2年历史，量比≥1.5+突破）


def calc_win_rate_est(metrics: dict, score: int, score_breakdown: dict) -> float:
    """
    估算胜率，以 45日持有回测基准 45% 为起点做调整，范围 [15%, 72%]
    量比分层依据回测：
      2.0~2.5x → +19%（历史 64.7%）
      2.5~3.5x → +16%（历史 61.5%）
      3.5~5.0x →  +5%（历史 50.0%）
      >5.0x    →  +8%（历史 52.9%）
      1.5~2.0x → -7%（历史 38.5%）
    """
    wr = BASE_WIN_RATE
    vr = metrics.get("vol_ratio", 0)
    if 2.0 <= vr < 2.5:
        wr += 0.19
    elif 2.5 <= vr < 3.5:
        wr += 0.16
    elif 3.5 <= vr < 5.0:
        wr += 0.05
    elif vr >= 5.0:
        wr += 0.08
    elif vr >= 1.5:
        wr -= 0.07

    if metrics.get("breakout") and vr >= 1.5:
        wr += 0.03
    if metrics.get("short_float", 0) >= 30:
        wr += 0.02
    if metrics.get("above_ma20") and metrics.get("above_ma50"):
        wr += 0.02
    if metrics.get("rsi", 50) > 75:
        wr -= 0.04
    post_chg = metrics.get("post_chg_pct") or 0
    pre_chg  = metrics.get("pre_chg_pct") or 0
    ext_chg  = max(post_chg, pre_chg)
    if ext_chg > 8:
        wr -= 0.03   # 盘后已大涨，次日缺口风险
    if score >= 75:
        wr += 0.02
    return round(max(0.15, min(0.72, wr)), 4)


def calc_buy_price(metrics: dict, trade: dict) -> dict:
    """
    推荐买入价与挂单类型：
      LIMIT    — RSI > 70 或大幅高开，稍低挂单等回踩
      STOP_BUY — 突破20日高点+放量，突破后追入
      MARKET   — 其他情况，以现价市价入场
    """
    price     = metrics["price"]
    atr       = metrics["atr"]
    rsi       = metrics.get("rsi", 50)
    vol_ratio = metrics.get("vol_ratio", 0)
    px_chg    = metrics.get("px_chg_pct", 0)
    breakout  = metrics.get("breakout", False)

    if rsi > 70 or (vol_ratio > 4 and px_chg > 5):
        entry_label = "LIMIT"
        buy_price   = round(price - 0.3 * atr, 2)
    elif breakout and vol_ratio >= 1.5:
        entry_label = "STOP_BUY"
        buy_price   = round(price + 0.1 * atr, 2)
    else:
        entry_label = "MARKET"
        buy_price   = round(price, 2)

    return {"buy_price": buy_price, "entry_label": entry_label}


def calc_expected_gain(metrics: dict, trade: dict, win_rate_est: float) -> dict:
    """
    预计涨幅：
      conservative = 止损距离×2 / 入场价  (1:2 风险回报)
      aggressive   = 止损距离×2.5 / 入场价
      expected     = 胜率×保守涨幅 − (1−胜率)×止损比例  (期望值)
    """
    price     = trade["entry"]
    stop_dist = trade["stop_dist"]
    if price <= 0:
        return {"gain_conservative": 0, "gain_aggressive": 0, "gain_expected": 0}

    loss_pct      = stop_dist / price * 100
    conservative  = stop_dist * 2   / price * 100
    aggressive    = stop_dist * 2.5 / price * 100
    expected      = win_rate_est * conservative - (1 - win_rate_est) * loss_pct

    return {
        "gain_conservative": round(conservative, 1),
        "gain_aggressive":   round(aggressive,   1),
        "gain_expected":     round(expected,      1),
    }


def calc_hold_days(metrics: dict, score: int) -> int:
    """建议持有天数，范围 [3, 10]，基准 7 天"""
    base      = 7
    price     = metrics["price"]
    atr       = metrics["atr"]
    vol_ratio = metrics.get("vol_ratio", 1)

    if price > 0:
        atr_ratio = atr / price
        if atr_ratio > 0.05:
            base -= 2   # 高波动，缩短持有期
        elif atr_ratio < 0.02:
            base += 1   # 低波动，可稍长

    if vol_ratio >= 4:
        base -= 1       # 异常放量，动作宜快
    if score >= 75:
        base += 1       # 强信号，可多持一天

    return max(3, min(10, base))


def calc_confidence(metrics: dict, score: int, score_breakdown: dict) -> dict:
    """
    模型置信度 (0–95)，三维合成：
      A. 数据完整性  /35
      B. 信号一致性  /40
      C. 多维确认度  /25
    """
    # A. 数据完整性
    score_a = 0
    if metrics.get("short_float", 0) > 0:
        score_a += 15
    if metrics.get("days_cover", 0) > 0:
        score_a += 10
    if metrics.get("float_m", 0) > 0:
        score_a += 5
    if metrics.get("atr", 0) > 0:
        score_a += 5

    # B. 信号一致性
    score_b = 0
    if score >= 75:
        score_b += 20
    elif score >= 60:
        score_b += 12
    else:
        score_b += 6

    if metrics.get("breakout") and metrics.get("vol_ratio", 0) >= 1.5:
        score_b += 10
    if metrics.get("above_ma20") and metrics.get("above_ma50"):
        score_b += 5
    rsi = metrics.get("rsi", 50)
    if 45 <= rsi <= 70:
        score_b += 5
    elif rsi > 80:
        score_b -= 5
    # 盘后/盘前数据存在，增加可信度
    if metrics.get("post_chg_pct") is not None or metrics.get("pre_chg_pct") is not None:
        score_b += 5
    score_b = max(0, min(40, score_b))

    # C. 多维确认度（有多少维度有正向得分）
    positive_dims = sum(1 for v in score_breakdown.values() if v > 0)
    score_c = min(25, positive_dims * 4)

    total = score_a + score_b + score_c
    total = max(10, min(95, total))

    if total >= 75:
        level = "高"
    elif total >= 50:
        level = "中"
    else:
        level = "低"

    return {"confidence": total, "confidence_level": level}


# ============================================================
# 核心分析：Short Squeeze 评分 + 仓位计算
# ============================================================

def analyze(data: dict) -> dict:
    """
    对单只股票完整评估。
    始终返回结果（包含 score_breakdown），passed=True 表示通过所有过滤条件。
    """
    ticker = data["ticker"]
    hist   = data["hist"]
    info   = data["info"]
    ext    = data.get("ext", {})

    close   = hist["Close"]
    volume  = hist["Volume"]
    price   = float(close.iloc[-1])
    prev_px = float(close.iloc[-2]) if len(close) > 1 else price

    avg_vol   = float(volume.rolling(20).mean().iloc[-1])
    today_vol = float(volume.iloc[-1])
    vol_ratio = today_vol / avg_vol if avg_vol > 0 else 0.0

    ma20  = float(close.rolling(20).mean().iloc[-1])
    ma50  = float(close.rolling(50).mean().iloc[-1])  if len(close) >= 50  else None
    ma200 = float(close.rolling(200).mean().iloc[-1]) if len(close) >= 200 else None
    atr  = calc_atr(hist, cfg.ATR_PERIOD)
    rsi  = calc_rsi(close)

    high_20d = float(hist["High"].rolling(20).max().shift(1).iloc[-1])
    breakout = price > high_20d

    short_float_raw = safe_get(info, "shortPercentOfFloat", 0)
    short_float     = float(short_float_raw) * 100
    days_to_cover   = float(safe_get(info, "shortRatio", 0))
    float_shares    = float(safe_get(info, "floatShares", 0))
    px_chg_pct      = (price - prev_px) / prev_px * 100
    float_m         = float_shares / 1e6 if float_shares > 0 else 0

    # ── 过滤检查（记录原因，不提前退出） ─────────────────────
    filter_reasons = []
    if short_float < cfg.MIN_SHORT_FLOAT:
        filter_reasons.append(f"Short Float {short_float:.1f}% < 最低 {cfg.MIN_SHORT_FLOAT}%")
    if days_to_cover < cfg.MIN_DAYS_COVER:
        filter_reasons.append(f"Days to Cover {days_to_cover:.1f} < 最低 {cfg.MIN_DAYS_COVER}")

    # ── 各维度评分（满分 100） ────────────────────────────────
    signals = []
    warns   = []

    # 1. Short Float % (满分 30)
    if short_float >= 30:
        sf_score = 30; signals.append(f"极高做空比例 {short_float:.1f}%")
    elif short_float >= 20:
        sf_score = 20; signals.append(f"高做空比例 {short_float:.1f}%")
    elif short_float >= 15:
        sf_score = 12; signals.append(f"较高做空比例 {short_float:.1f}%")
    elif short_float >= 10:
        sf_score = 6
    else:
        sf_score = 0

    # 2. Days to Cover (满分 25)
    if days_to_cover >= 10:
        dtc_score = 25; signals.append(f"Days to Cover {days_to_cover:.1f}天")
    elif days_to_cover >= 5:
        dtc_score = 18; signals.append(f"Days to Cover {days_to_cover:.1f}天")
    elif days_to_cover >= 3:
        dtc_score = 10
    elif days_to_cover >= 2:
        dtc_score = 5
    else:
        dtc_score = 0

    # 3. 成交量比率 (满分 20)
    # 回测最优区间：2.0~3.5x（45日胜率 61~65%）；>5x 过热易反转
    if 2.0 <= vol_ratio < 2.5:
        vol_score = 20; signals.append(f"甜区放量 {vol_ratio:.1f}x（最优量比）")
    elif 2.5 <= vol_ratio < 3.5:
        vol_score = 18; signals.append(f"优质放量 {vol_ratio:.1f}x")
    elif 3.5 <= vol_ratio < 5.0:
        vol_score = 12; signals.append(f"显著放量 {vol_ratio:.1f}x")
    elif vol_ratio >= 5.0:
        vol_score = 8;  signals.append(f"异常放量 {vol_ratio:.1f}x（注意过热）")
    elif vol_ratio >= 1.5:
        vol_score = 5;  signals.append(f"温和放量 {vol_ratio:.1f}x")
    elif vol_ratio >= cfg.MIN_VOL_RATIO:
        vol_score = 2
    else:
        vol_score = 0

    # 4. 价格动量 (满分 15 = MA20×5 + MA50×5 + RSI×5)
    ma20_score = 5 if price > ma20 else 0
    ma50_score = (5 if (ma50 is not None and price > ma50) else 0)
    if 45 <= rsi <= 70:
        rsi_score = 5; signals.append(f"RSI 健康 ({rsi:.0f})")
    else:
        rsi_score = 0
        if rsi > 75:
            warns.append(f"RSI 超买 ({rsi:.0f})")
        elif rsi < 30:
            warns.append(f"RSI 超卖 ({rsi:.0f})")
    momentum_score = ma20_score + ma50_score + rsi_score

    # 5. Float 规模 (满分 10)
    if float_m > 0:
        if float_m < 10:
            float_score = 10; signals.append(f"极小流通股 {float_m:.0f}M")
        elif float_m < 30:
            float_score = 7;  signals.append(f"小流通股 {float_m:.0f}M")
        elif float_m < 100:
            float_score = 3
        else:
            float_score = 0
    else:
        float_score = 0

    # 6. 突破加分 (满分 10)
    if breakout and vol_ratio >= 1.5:
        breakout_score = 10; signals.append("突破20日高点 + 放量确认")
    elif breakout:
        breakout_score = 5;  signals.append("突破20日高点")
    else:
        breakout_score = 0

    # 7. 盘后/盘前动能加分 (满分 10)
    post_price   = ext.get("post_price")
    post_chg_pct = ext.get("post_chg_pct")
    pre_price    = ext.get("pre_price")
    pre_chg_pct  = ext.get("pre_chg_pct")

    # 取盘后或盘前中变动幅度更大的一个
    ext_chg = None
    if post_chg_pct is not None:
        ext_chg = post_chg_pct
    if pre_chg_pct is not None:
        ext_chg = pre_chg_pct if ext_chg is None else (
            pre_chg_pct if abs(pre_chg_pct) > abs(ext_chg) else ext_chg
        )

    if ext_chg is not None and ext_chg > 0:
        if ext_chg >= 8:
            ext_score = 10; signals.append(f"盘后/盘前大涨 +{ext_chg:.1f}%")
        elif ext_chg >= 4:
            ext_score = 7;  signals.append(f"盘后/盘前上涨 +{ext_chg:.1f}%")
        elif ext_chg >= 2:
            ext_score = 4;  signals.append(f"盘后/盘前小涨 +{ext_chg:.1f}%")
        else:
            ext_score = 1
    elif ext_chg is not None and ext_chg < -4:
        ext_score = 0
        warns.append(f"盘后/盘前下跌 {ext_chg:.1f}%")
    else:
        ext_score = 0

    score = min(sf_score + dtc_score + vol_score + momentum_score
                + float_score + breakout_score + ext_score, 100)

    # 软性过滤（量比不足且评分不够）
    if vol_ratio < cfg.MIN_VOL_RATIO and score < 60:
        filter_reasons.append(f"量比 {vol_ratio:.2f}x < {cfg.MIN_VOL_RATIO}x 且评分 {score} < 60")
    if score < cfg.MIN_SCORE:
        filter_reasons.append(f"综合评分 {score} < 最低 {cfg.MIN_SCORE}")

    # ── 多维共振过滤器 ────────────────────────────────────────
    # 统计 4 个强信号维度命中数量
    strong_signals = sum([
        short_float   >= 20,          # 强：Short Float ≥ 20%
        days_to_cover >= 5,           # 强：Days to Cover ≥ 5天
        vol_ratio     >= 2.5,         # 强：成交量比率 ≥ 2.5x
        breakout and vol_ratio >= 1.5, # 强：突破20日高点 + 放量
    ])
    if getattr(cfg, "REQUIRE_MULTI_SIGNAL", False):
        min_strong = getattr(cfg, "MIN_STRONG_SIGNALS", 2)
        if strong_signals < min_strong:
            filter_reasons.append(
                f"多维共振不足：强信号 {strong_signals}/{min_strong} "
                f"(需要 Short Float≥20% / DtCover≥5 / 量比≥2.5x / 突破放量 中的 {min_strong} 个)"
            )

    passed = len(filter_reasons) == 0

    # ── 仓位计算（仅 passed 时有效） ─────────────────────────
    trade = None
    if passed:
        stop_dist = atr * cfg.ATR_STOP_MULT
        if stop_dist > 0:
            risk_amt  = cfg.TOTAL_CAPITAL * cfg.RISK_PER_TRADE
            shares    = max(1, int(risk_amt / stop_dist))
            pos_value = shares * price
            trade = {
                "entry":      price,
                "stop":       price - stop_dist,
                "stop_dist":  stop_dist,
                "target1":    price + stop_dist * 2,
                "target2":    price + stop_dist * 3,
                "shares":     shares,
                "pos_value":  pos_value,
                "pos_pct":    pos_value / cfg.TOTAL_CAPITAL * 100,
                "risk_amt":   risk_amt,
            }
        else:
            passed = False
            filter_reasons.append("ATR ≤ 0，无法计算止损")

    score_breakdown = {
        "short_float":    sf_score,        # 满分 30
        "days_cover":     dtc_score,       # 满分 25
        "vol_ratio":      vol_score,       # 满分 20
        "ma20":           ma20_score,      # 满分  5
        "ma50":           ma50_score,      # 满分  5
        "rsi":            rsi_score,       # 满分  5
        "float_size":     float_score,     # 满分 10
        "breakout":       breakout_score,  # 满分 10
        "ext_hours":      ext_score,       # 满分 10
    }

    metrics = {
        "price":         price,
        "px_chg_pct":    px_chg_pct,
        "short_float":   short_float,
        "days_cover":    days_to_cover,
        "float_m":       float_m,
        "vol_ratio":     vol_ratio,
        "rsi":           rsi,
        "ma20_val":      round(ma20, 2),
        "ma200_val":     round(ma200, 2) if ma200 is not None else None,
        "above_ma20":    price > ma20,
        "above_ma50":    (ma50 is not None and price > ma50),
        "above_ma200":   (ma200 is not None and price > ma200),
        "breakout":      breakout,
        "atr":           atr,
        "post_price":    post_price,
        "post_chg_pct":  post_chg_pct,
        "pre_price":     pre_price,
        "pre_chg_pct":   pre_chg_pct,
    }

    # ── 预测字段（仅 passed 时计算） ──────────────────────────
    if trade is not None:
        win_rate_est = calc_win_rate_est(metrics, score, score_breakdown)
        bp_info      = calc_buy_price(metrics, trade)
        gain_info    = calc_expected_gain(metrics, trade, win_rate_est)
        hold_days    = calc_hold_days(metrics, score)
        conf_info    = calc_confidence(metrics, score, score_breakdown)

        trade.update({
            "buy_price":        bp_info["buy_price"],
            "entry_label":      bp_info["entry_label"],
            "win_rate_est":     win_rate_est,
            "gain_conservative": gain_info["gain_conservative"],
            "gain_aggressive":   gain_info["gain_aggressive"],
            "gain_expected":     gain_info["gain_expected"],
            "hold_days":         hold_days,
            "confidence":        conf_info["confidence"],
            "confidence_level":  conf_info["confidence_level"],
        })

    return {
        "ticker":         ticker,
        "score":          score,
        "passed":         passed,
        "signals":        signals,
        "warns":          warns,
        "filter_reasons": filter_reasons,
        "score_breakdown": score_breakdown,
        "metrics":         metrics,
        "trade":           trade,
    }


# ============================================================
# 终端显示
# ============================================================

def score_style(score: int) -> str:
    if score >= 75: return "bold bright_green"
    if score >= 60: return "bold yellow"
    return "bold orange3"


def score_label(score: int) -> str:
    if score >= 75: return "强烈"
    if score >= 60: return "中等"
    return "弱"


def render_header(n_stocks: int):
    now = datetime.now().strftime("%Y-%m-%d  %H:%M:%S")
    info_line = (
        f"[dim]{now}   |   监控: {n_stocks} 只   |   "
        f"总资金: [white]${cfg.TOTAL_CAPITAL:,.0f}[/white]   |   "
        f"每笔风险: [white]{cfg.RISK_PER_TRADE*100:.1f}%[/white]   |   "
        f"止损: [white]{cfg.ATR_STOP_MULT}×ATR[/white][/dim]"
    )
    console.print(
        Panel(
            f"[bold cyan]美股 Short Squeeze 扫描器[/bold cyan]\n{info_line}",
            box=box.DOUBLE_EDGE,
            style="bold",
            expand=False,
        )
    )
    console.print()


def render_overview(results: list):
    tbl = Table(
        title="[bold]Short Squeeze 机会概览[/bold]",
        box=box.ROUNDED,
        header_style="bold cyan",
        highlight=True,
        show_lines=False,
    )
    tbl.add_column("评分",     justify="center", width=6,  no_wrap=True)
    tbl.add_column("强度",     justify="center", width=6,  no_wrap=True)
    tbl.add_column("代码",     justify="center", width=7,  no_wrap=True)
    tbl.add_column("现价",     justify="right",  width=9,  no_wrap=True)
    tbl.add_column("涨跌%",    justify="right",  width=8,  no_wrap=True)
    tbl.add_column("Short%",   justify="right",  width=8,  no_wrap=True)
    tbl.add_column("DtCover",  justify="right",  width=8,  no_wrap=True)
    tbl.add_column("量比",     justify="right",  width=7,  no_wrap=True)
    tbl.add_column("RSI",      justify="right",  width=5,  no_wrap=True)
    tbl.add_column("Float(M)", justify="right",  width=9,  no_wrap=True)
    tbl.add_column("MA20/50",  justify="center", width=10, no_wrap=True)
    tbl.add_column("主要信号", justify="left",   min_width=20)

    for r in results:
        m   = r["metrics"]
        sty = score_style(r["score"])
        chg_color = "green" if m["px_chg_pct"] >= 0 else "red"

        ma20_mark = "[green]▲[/green]" if m["above_ma20"] else "[red]▼[/red]"
        ma50_mark = "[green]▲[/green]" if m["above_ma50"] else "[red]▼[/red]"
        ma_str = f"{ma20_mark}20 {ma50_mark}50"

        sig_str = " | ".join(r["signals"][:2]) if r["signals"] else "-"

        float_str = f"{m['float_m']:.0f}" if m["float_m"] > 0 else "N/A"

        tbl.add_row(
            f"[{sty}]{r['score']}[/{sty}]",
            f"[{sty}]{score_label(r['score'])}[/{sty}]",
            f"[bold]{r['ticker']}[/bold]",
            f"${m['price']:.2f}",
            f"[{chg_color}]{m['px_chg_pct']:+.2f}%[/{chg_color}]",
            f"{m['short_float']:.1f}%",
            f"{m['days_cover']:.1f}",
            f"{m['vol_ratio']:.1f}x",
            f"{m['rsi']:.0f}",
            float_str,
            ma_str,
            f"[dim]{sig_str}[/dim]",
        )

    console.print(tbl)
    console.print()


def render_trade_detail(r: dict):
    m   = r["metrics"]
    t   = r["trade"]
    sty = score_style(r["score"])

    # ── 价格行 ─────────────────────────────────────────────
    price_tbl = Table.grid(padding=(0, 2))
    price_tbl.add_column(min_width=20, no_wrap=True)
    price_tbl.add_column(min_width=24, no_wrap=True)
    price_tbl.add_column(min_width=24, no_wrap=True)
    price_tbl.add_column(min_width=24, no_wrap=True)
    price_tbl.add_row(
        f"[bold]入场价[/bold]  [cyan]${t['entry']:.2f}[/cyan]",
        f"[bold]止损价[/bold]  [red]${t['stop']:.2f}[/red]  [dim](-${t['stop_dist']:.2f})[/dim]",
        f"[bold]目标①[/bold]  [green]${t['target1']:.2f}[/green]  [dim](+${t['stop_dist']*2:.2f})[/dim]",
        f"[bold]目标②[/bold]  [bright_green]${t['target2']:.2f}[/bright_green]  [dim](+${t['stop_dist']*3:.2f})[/dim]",
    )

    # ── 仓位行 ─────────────────────────────────────────────
    pos_tbl = Table.grid(padding=(0, 2))
    pos_tbl.add_column(min_width=20, no_wrap=True)
    pos_tbl.add_column(min_width=24, no_wrap=True)
    pos_tbl.add_column(min_width=24, no_wrap=True)
    pos_tbl.add_column(min_width=24, no_wrap=True)
    pos_tbl.add_row(
        f"[bold]建议股数[/bold]  [yellow]{t['shares']:,} 股[/yellow]",
        f"[bold]仓位价值[/bold]  [yellow]${t['pos_value']:,.0f}[/yellow]",
        f"[bold]仓位占比[/bold]  [yellow]{t['pos_pct']:.1f}%[/yellow]",
        f"[bold]单笔风险[/bold]  [yellow]${t['risk_amt']:,.0f}[/yellow]  [dim]({cfg.RISK_PER_TRADE*100:.1f}%)[/dim]",
    )

    # ── 信号行 ─────────────────────────────────────────────
    sig_parts = [f"[green]✓[/green] {s}" for s in r["signals"]]
    warn_parts = [f"[red]⚠[/red] {w}" for w in r["warns"]]
    all_parts  = sig_parts + warn_parts
    sig_line   = "    ".join(all_parts) if all_parts else "[dim]无信号[/dim]"

    # 盘后/盘前价格附注
    ext_parts = []
    if m.get("post_chg_pct") is not None:
        sign = "+" if m["post_chg_pct"] >= 0 else ""
        color = "green" if m["post_chg_pct"] >= 0 else "red"
        ext_parts.append(
            f"盘后 [{color}]${m['post_price']:.2f}  {sign}{m['post_chg_pct']:.2f}%[/{color}]"
        )
    if m.get("pre_chg_pct") is not None:
        sign = "+" if m["pre_chg_pct"] >= 0 else ""
        color = "green" if m["pre_chg_pct"] >= 0 else "red"
        ext_parts.append(
            f"盘前 [{color}]${m['pre_price']:.2f}  {sign}{m['pre_chg_pct']:.2f}%[/{color}]"
        )
    ext_line = "   ".join(ext_parts) if ext_parts else "[dim]盘后数据不可用[/dim]"

    console.print(
        Panel(
            Text.assemble(
                (f"评分: {r['score']}/100  [{score_label(r['score'])}信号]  |  "
                 f"ATR: {m['atr']:.2f}  |  风险回报 = 1:2 / 1:3", sty),
            ),
            title=f"[bold]{r['ticker']}[/bold]  ${m['price']:.2f}  "
                  f"[{'+' if m['px_chg_pct']>=0 else ''}{m['px_chg_pct']:.2f}%]"
                  f"   {ext_line}",
            border_style=sty.replace("bold ", ""),
            expand=False,
        )
    )
    console.print(price_tbl)
    console.print(pos_tbl)
    console.print(sig_line)
    console.print()


def render_no_result():
    console.print(
        Panel(
            "[yellow]未发现满足条件的 Short Squeeze 机会[/yellow]\n"
            "[dim]尝试放宽 config.py 中的过滤参数，或扩充 WATCHLIST[/dim]",
            box=box.ROUNDED,
        )
    )


# ============================================================
# Excel 导出
# ============================================================

def export_excel(results: list, all_evaluated: list, scan_time: datetime) -> str:
    """将扫描结果导出为带格式的 Excel 文件，返回文件路径"""
    import os
    from openpyxl import Workbook
    from openpyxl.styles import (
        PatternFill, Font, Alignment, Border, Side, numbers
    )
    from openpyxl.utils import get_column_letter
    from openpyxl.formatting.rule import ColorScaleRule

    # ── 颜色定义 ────────────────────────────────────────────
    CLR = {
        "header_bg":   "1F3864",   # 深蓝
        "header_fg":   "FFFFFF",
        "strong_bg":   "E2EFDA",   # 浅绿（强烈信号）
        "strong_fg":   "375623",
        "medium_bg":   "FFFACD",   # 浅黄（中等信号）
        "medium_fg":   "7D6608",
        "weak_bg":     "FCE4D6",   # 浅橙（弱信号）
        "weak_fg":     "833C00",
        "meta_bg":     "D9E1F2",   # 浅蓝（元信息区）
        "alt_row":     "F2F2F2",   # 隔行灰
        "red_fg":      "C00000",
        "green_fg":    "375623",
    }

    def fill(hex_color: str) -> PatternFill:
        return PatternFill("solid", fgColor=hex_color)

    def font(bold=False, color="000000", size=10) -> Font:
        return Font(bold=bold, color=color, size=size, name="Arial")

    def center() -> Alignment:
        return Alignment(horizontal="center", vertical="center", wrap_text=False)

    def left() -> Alignment:
        return Alignment(horizontal="left", vertical="center", wrap_text=True)

    def border() -> Border:
        thin = Side(style="thin", color="BFBFBF")
        return Border(left=thin, right=thin, top=thin, bottom=thin)

    def score_colors(score: int):
        if score >= 75:
            return CLR["strong_bg"], CLR["strong_fg"]
        if score >= 60:
            return CLR["medium_bg"], CLR["medium_fg"]
        return CLR["weak_bg"], CLR["weak_fg"]

    wb = Workbook()

    # ════════════════════════════════════════════════════════
    # Sheet 1: 扫描概览
    # ════════════════════════════════════════════════════════
    ws1 = wb.active
    ws1.title = "扫描概览"

    # 元信息区（第1-3行）
    ws1.merge_cells("A1:N1")
    ws1["A1"] = "美股 Short Squeeze 每日扫描报告"
    ws1["A1"].font      = font(bold=True, color="FFFFFF", size=14)
    ws1["A1"].fill      = fill(CLR["header_bg"])
    ws1["A1"].alignment = center()
    ws1.row_dimensions[1].height = 28

    meta = [
        ("扫描时间",  scan_time.strftime("%Y-%m-%d %H:%M:%S")),
        ("总资金",    f"${cfg.TOTAL_CAPITAL:,.0f}"),
        ("每笔风险",  f"{cfg.RISK_PER_TRADE*100:.1f}%"),
        ("止损方式",  f"ATR × {cfg.ATR_STOP_MULT}"),
        ("监控数量",  f"{len(results)} 只命中"),
    ]
    for col, (label, val) in enumerate(meta, start=1):
        lc = ws1.cell(row=2, column=col, value=label)
        vc = ws1.cell(row=3, column=col, value=val)
        lc.font = font(bold=True, color=CLR["header_bg"])
        lc.fill = fill(CLR["meta_bg"])
        lc.alignment = center()
        vc.font = font(bold=True)
        vc.alignment = center()

    # 表头（第5行）
    headers = [
        "代码", "评分", "信号强度", "现价($)", "涨跌%",
        "Short Float%", "Days to Cover", "量比(x)", "RSI",
        "Float(M股)", "在MA20上", "在MA50上", "突破20日高",
        "主要信号",
    ]
    COL_WIDTHS = [8, 7, 9, 10, 9, 13, 14, 9, 7, 11, 10, 10, 11, 45]

    for col, (h, w) in enumerate(zip(headers, COL_WIDTHS), start=1):
        c = ws1.cell(row=5, column=col, value=h)
        c.font      = font(bold=True, color=CLR["header_fg"])
        c.fill      = fill(CLR["header_bg"])
        c.alignment = center()
        c.border    = border()
        ws1.column_dimensions[get_column_letter(col)].width = w
    ws1.row_dimensions[5].height = 20
    ws1.freeze_panes = "A6"

    # 数据行（第6行起）
    FMT_PRICE = '#,##0.00'
    FMT_PCT   = '0.00%'
    FMT_X     = '0.0"x"'
    FMT_INT   = '#,##0'

    for row_i, r in enumerate(results, start=6):
        m  = r["metrics"]
        bg, fg = score_colors(r["score"])
        is_alt = (row_i % 2 == 0)
        row_bg = bg  # 命中行用评分色，不再交替

        vals = [
            r["ticker"],
            r["score"],
            score_label(r["score"]),
            m["price"],
            m["px_chg_pct"] / 100,
            m["short_float"] / 100,
            m["days_cover"],
            m["vol_ratio"],
            m["rsi"],
            m["float_m"] if m["float_m"] > 0 else None,
            "是" if m["above_ma20"] else "否",
            "是" if m["above_ma50"] else "否",
            "是" if m["breakout"] else "否",
            " | ".join(r["signals"]),
        ]
        fmts = [
            None, FMT_INT, None, FMT_PRICE, FMT_PCT,
            FMT_PCT, '0.0', FMT_X, '0',
            '0', None, None, None, None,
        ]

        for col, (val, fmt) in enumerate(zip(vals, fmts), start=1):
            c = ws1.cell(row=row_i, column=col, value=val)
            c.fill      = fill(row_bg)
            c.border    = border()
            c.alignment = left() if col in (1, 14) else center()
            if fmt:
                c.number_format = fmt
            # 代码列加粗
            if col == 1:
                c.font = font(bold=True, color=fg)
            # 评分列加粗
            elif col == 2:
                c.font = font(bold=True, color=fg)
            # 涨跌色
            elif col == 5 and val is not None:
                color = CLR["green_fg"] if val >= 0 else CLR["red_fg"]
                c.font = font(bold=True, color=color)
            else:
                c.font = font(color=fg)

        ws1.row_dimensions[row_i].height = 18

    # ════════════════════════════════════════════════════════
    # Sheet 2: 交易建议
    # ════════════════════════════════════════════════════════
    ws2 = wb.create_sheet("交易建议")

    ws2.merge_cells("A1:R1")
    ws2["A1"] = f"交易建议  —  {scan_time.strftime('%Y-%m-%d')}  |  总资金 ${cfg.TOTAL_CAPITAL:,.0f}  |  每笔风险 {cfg.RISK_PER_TRADE*100:.1f}%"
    ws2["A1"].font      = font(bold=True, color="FFFFFF", size=12)
    ws2["A1"].fill      = fill(CLR["header_bg"])
    ws2["A1"].alignment = center()
    ws2.row_dimensions[1].height = 24

    trade_headers = [
        "代码", "评分",
        "建议买入价($)", "挂单类型",
        "止损价($)", "止损距离($)",
        "目标①($)\n(1:2)", "目标②($)\n(1:3)",
        "建议股数", "仓位价值($)", "仓位占比%",
        "单笔风险($)", "ATR",
        "预计涨幅%\n(期望值)", "建议持有\n天数",
        "预计胜率%", "置信度", "信号 / 警示",
    ]
    TRADE_WIDTHS = [8, 7, 14, 11, 11, 12, 13, 13, 10, 13, 11, 12, 8, 13, 10, 11, 9, 45]

    for col, (h, w) in enumerate(zip(trade_headers, TRADE_WIDTHS), start=1):
        c = ws2.cell(row=2, column=col, value=h)
        c.font      = font(bold=True, color=CLR["header_fg"])
        c.fill      = fill(CLR["header_bg"])
        c.alignment = center()
        c.border    = border()
        ws2.column_dimensions[get_column_letter(col)].width = w
    ws2.row_dimensions[2].height = 36
    ws2.freeze_panes = "A3"

    for row_i, r in enumerate(results, start=3):
        m  = r["metrics"]
        t  = r["trade"]
        bg, fg = score_colors(r["score"])

        sig_warn = " | ".join(r["signals"])
        if r["warns"]:
            sig_warn += "  ⚠ " + " / ".join(r["warns"])

        vals = [
            r["ticker"],
            r["score"],
            t["buy_price"],
            t["entry_label"],
            t["stop"],
            t["stop_dist"],
            t["target1"],
            t["target2"],
            t["shares"],
            t["pos_value"],
            t["pos_pct"] / 100,
            t["risk_amt"],
            m["atr"],
            t["gain_expected"],
            t["hold_days"],
            t["win_rate_est"] * 100,
            f"{t['confidence']} ({t['confidence_level']})",
            sig_warn,
        ]
        fmts = [
            None, FMT_INT,
            FMT_PRICE, None,
            FMT_PRICE, FMT_PRICE,
            FMT_PRICE, FMT_PRICE,
            FMT_INT, '#,##0.00', FMT_PCT,
            '#,##0.00', FMT_PRICE,
            '0.0"%"', '0"天"',
            '0.0"%"', None, None,
        ]

        for col, (val, fmt) in enumerate(zip(vals, fmts), start=1):
            c = ws2.cell(row=row_i, column=col, value=val)
            c.fill      = fill(bg)
            c.border    = border()
            c.alignment = left() if col == 18 else center()
            if fmt:
                c.number_format = fmt
            if col in (1, 2):
                c.font = font(bold=True, color=fg)
            elif col == 3:   # 建议买入价绿色
                c.font = font(bold=True, color=CLR["green_fg"])
            elif col == 5:   # 止损价红色
                c.font = font(bold=True, color=CLR["red_fg"])
            elif col in (7, 8):   # 目标价绿色
                c.font = font(bold=True, color=CLR["green_fg"])
            elif col == 14:  # 预计涨幅
                color = CLR["green_fg"] if (val or 0) >= 0 else CLR["red_fg"]
                c.font = font(bold=True, color=color)
            else:
                c.font = font(color=fg)

        ws2.row_dimensions[row_i].height = 18

    # ════════════════════════════════════════════════════════
    # Sheet 3: 评分明细（所有评估标的）
    # ════════════════════════════════════════════════════════
    ws3 = wb.create_sheet("评分明细")

    ws3.merge_cells("A1:W1")
    ws3["A1"] = f"评分明细 — 全部 {len(all_evaluated)} 只评估标的  |  {scan_time.strftime('%Y-%m-%d')}"
    ws3["A1"].font      = font(bold=True, color="FFFFFF", size=12)
    ws3["A1"].fill      = fill(CLR["header_bg"])
    ws3["A1"].alignment = center()
    ws3.row_dimensions[1].height = 24

    # 表头分两行：第2行=大类，第3行=细项
    # 大类标签及跨列范围
    groups = [
        ("基础信息",         1,  5),
        ("① Short Float%\n满分 30",   6,  6),
        ("② Days to Cover\n满分 25",  7,  7),
        ("③ 成交量比率\n满分 20",      8,  8),
        ("④ 价格动量\n满分 15",        9, 11),
        ("⑤ Float规模\n满分 10",      12, 12),
        ("⑥ 突破确认\n满分 10",       13, 13),
        ("⑦ 盘后动能\n满分 10",       14, 14),
        ("综合",            15, 16),
        ("过滤结果",        17, 18),
        ("原始指标",        19, 22),
    ]
    for label, c_start, c_end in groups:
        col_letter_s = get_column_letter(c_start)
        col_letter_e = get_column_letter(c_end)
        if c_start == c_end:
            cell = ws3.cell(row=2, column=c_start, value=label)
        else:
            ws3.merge_cells(f"{col_letter_s}2:{col_letter_e}2")
            cell = ws3[f"{col_letter_s}2"]
            cell.value = label
        cell.font      = font(bold=True, color=CLR["header_fg"], size=9)
        cell.fill      = fill("2E4057")
        cell.alignment = Alignment(horizontal="center", vertical="center",
                                   wrap_text=True)
        cell.border    = border()
    ws3.row_dimensions[2].height = 36

    sub_headers = [
        # 基础信息
        "代码", "现价($)", "涨跌%", "Short Float%", "Days to Cover",
        # 维度得分
        "得分\n(/30)", "得分\n(/25)", "得分\n(/20)",
        "MA20\n(/5)", "MA50\n(/5)", "RSI\n(/5)",
        "得分\n(/10)", "得分\n(/10)", "得分\n(/10)",
        # 综合
        "总分\n(/100)", "信号强度",
        # 过滤
        "是否命中", "过滤原因",
        # 原始指标
        "量比(x)", "RSI值", "Float(M)", "盘后价($)", "盘后涨跌%",
    ]
    SUB_WIDTHS = [
        8, 9, 8, 13, 13,
        8, 8, 8,
        7, 7, 7,
        8, 8, 8,
        8, 9,
        9, 40,
        8, 7, 9, 10, 10,
    ]
    for col, (h, w) in enumerate(zip(sub_headers, SUB_WIDTHS), start=1):
        c = ws3.cell(row=3, column=col, value=h)
        c.font      = font(bold=True, color=CLR["header_fg"], size=9)
        c.fill      = fill(CLR["header_bg"])
        c.alignment = Alignment(horizontal="center", vertical="center",
                                wrap_text=True)
        c.border    = border()
        ws3.column_dimensions[get_column_letter(col)].width = w
    ws3.row_dimensions[3].height = 32
    ws3.freeze_panes = "A4"

    for row_i, r in enumerate(all_evaluated, start=4):
        m  = r["metrics"]
        bd = r["score_breakdown"]
        bg, fg = score_colors(r["score"]) if r["passed"] else (CLR["alt_row"], "444444")

        vals = [
            # 基础信息
            r["ticker"],
            m["price"],
            m["px_chg_pct"] / 100,
            m["short_float"] / 100,
            m["days_cover"],
            # 维度得分
            bd["short_float"],
            bd["days_cover"],
            bd["vol_ratio"],
            bd["ma20"],
            bd["ma50"],
            bd["rsi"],
            bd["float_size"],
            bd["breakout"],
            bd["ext_hours"],
            # 综合
            r["score"],
            score_label(r["score"]),
            # 过滤
            "✓ 命中" if r["passed"] else "✗ 过滤",
            " | ".join(r["filter_reasons"]) if r["filter_reasons"] else "—",
            # 原始指标
            m["vol_ratio"],
            m["rsi"],
            m["float_m"] if m["float_m"] > 0 else None,
            m.get("post_price"),
            (m.get("post_chg_pct") / 100) if m.get("post_chg_pct") is not None else None,
        ]
        fmts = [
            None, FMT_PRICE, FMT_PCT, FMT_PCT, "0.0",
            FMT_INT, FMT_INT, FMT_INT,
            FMT_INT, FMT_INT, FMT_INT,
            FMT_INT, FMT_INT, FMT_INT,
            FMT_INT, None,
            None, None,
            '0.00"x"', "0", "0", FMT_PRICE, FMT_PCT,
        ]

        for col, (val, fmt) in enumerate(zip(vals, fmts), start=1):
            c = ws3.cell(row=row_i, column=col, value=val)
            c.fill      = fill(bg)
            c.border    = border()
            c.alignment = left() if col in (17,) else center()
            if fmt:
                c.number_format = fmt
            # 代码 + 总分加粗
            if col in (1, 14):
                c.font = font(bold=True, color=fg, size=9)
            # 是否命中：命中绿色，过滤红色
            elif col == 16:
                color = CLR["green_fg"] if r["passed"] else CLR["red_fg"]
                c.font = font(bold=True, color=color, size=9)
            # 涨跌颜色
            elif col == 3 and val is not None:
                color = CLR["green_fg"] if val >= 0 else CLR["red_fg"]
                c.font = font(color=color, size=9)
            # 得分列：0分显示为暗色
            elif col in range(6, 14):
                dim_color = "AAAAAA" if (val == 0 or val is None) else fg
                c.font = font(color=dim_color, size=9)
            else:
                c.font = font(color=fg, size=9)

        ws3.row_dimensions[row_i].height = 16

    # ════════════════════════════════════════════════════════
    # 保存文件
    # ════════════════════════════════════════════════════════
    out_dir = os.path.join(os.path.dirname(__file__), "output")
    os.makedirs(out_dir, exist_ok=True)
    filename = f"squeeze_{scan_time.strftime('%Y%m%d_%H%M%S')}.xlsx"
    filepath = os.path.join(out_dir, filename)
    wb.save(filepath)
    return filepath


# ============================================================
# 历史总表（每日追加）
# ============================================================

def update_master_excel(all_evaluated: list, scan_time: datetime) -> str:
    """将本次扫描结果追加到 squeeze_master.xlsx 的历史总览 Sheet"""
    import os
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    out_dir  = os.path.join(os.path.dirname(__file__), "output")
    os.makedirs(out_dir, exist_ok=True)
    master   = os.path.join(out_dir, "squeeze_master.xlsx")

    HEADERS = [
        "扫描日期", "代码", "是否命中", "总分",
        "现价($)", "涨跌%", "Short Float%", "Days to Cover",
        "量比(x)", "RSI",  "Float(M)",
        "盘后价($)", "盘后涨跌%",
        "Short Float得分(/30)", "DtCover得分(/25)", "量比得分(/20)",
        "MA20得分(/5)", "MA50得分(/5)", "RSI得分(/5)",
        "Float规模得分(/10)", "突破得分(/10)", "盘后动能得分(/10)",
        "过滤原因",
    ]

    def thin_border():
        s = Side(style="thin", color="BFBFBF")
        return Border(left=s, right=s, top=s, bottom=s)

    def hdr_style(cell):
        cell.font      = Font(bold=True, color="FFFFFF", name="Arial", size=9)
        cell.fill      = PatternFill("solid", fgColor="1F3864")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border    = thin_border()

    def data_style(cell, passed: bool):
        bg = "E2EFDA" if passed else "F2F2F2"
        cell.fill      = PatternFill("solid", fgColor=bg)
        cell.font      = Font(name="Arial", size=9)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border    = thin_border()

    # 加载或新建
    if os.path.exists(master):
        wb = load_workbook(master)
        ws = wb["历史总览"] if "历史总览" in wb.sheetnames else wb.create_sheet("历史总览", 0)
        if ws.max_row == 0 or ws.cell(1, 1).value != HEADERS[0]:
            ws.delete_rows(1, ws.max_row)
            for col, h in enumerate(HEADERS, 1):
                c = ws.cell(1, col, h); hdr_style(c)
                ws.column_dimensions[get_column_letter(col)].width = max(len(h) + 2, 10)
            ws.freeze_panes = "A2"
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "历史总览"
        for col, h in enumerate(HEADERS, 1):
            c = ws.cell(1, col, h); hdr_style(c)
            ws.column_dimensions[get_column_letter(col)].width = max(len(h) + 2, 10)
        ws.freeze_panes = "A2"

    date_str = scan_time.strftime("%Y-%m-%d")
    FMT_PRICE = '#,##0.00'
    FMT_PCT   = '0.00%'

    for r in all_evaluated:
        m  = r["metrics"]
        bd = r["score_breakdown"]
        row = ws.max_row + 1
        vals = [
            date_str,
            r["ticker"],
            "✓" if r["passed"] else "✗",
            r["score"],
            m["price"],
            m["px_chg_pct"] / 100,
            m["short_float"] / 100,
            m["days_cover"],
            m["vol_ratio"],
            m["rsi"],
            m["float_m"] if m["float_m"] > 0 else None,
            m.get("post_price"),
            (m.get("post_chg_pct") / 100) if m.get("post_chg_pct") is not None else None,
            bd["short_float"], bd["days_cover"], bd["vol_ratio"],
            bd["ma20"], bd["ma50"], bd["rsi"],
            bd["float_size"], bd["breakout"], bd["ext_hours"],
            " | ".join(r["filter_reasons"]) if r["filter_reasons"] else "—",
        ]
        fmts = [
            None, None, None, None,
            FMT_PRICE, FMT_PCT, FMT_PCT, "0.0",
            '0.00"x"', "0", "0",
            FMT_PRICE, FMT_PCT,
            None, None, None, None, None, None, None, None, None,
            None,
        ]
        for col, (v, f) in enumerate(zip(vals, fmts), 1):
            c = ws.cell(row, col, v)
            data_style(c, r["passed"])
            if f:
                c.number_format = f
            if col in (2, 4):
                c.font = Font(bold=True, name="Arial", size=9)

    wb.save(master)
    return master


# ============================================================
# Word 日报
# ============================================================

def export_word(results: list, all_evaluated: list, scan_time: datetime) -> str:
    """生成当日 Short Squeeze 日报 Word 文档"""
    import os
    from docx import Document
    from docx.shared import Pt, Cm, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_ALIGN_VERTICAL
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    def set_cell_bg(cell, hex_color: str):
        tc   = cell._tc
        tcPr = tc.get_or_add_tcPr()
        shd  = OxmlElement("w:shd")
        shd.set(qn("w:val"),   "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"),  hex_color)
        tcPr.append(shd)

    def bold_para(doc, text: str, size: int = 12, color="000000", align=WD_ALIGN_PARAGRAPH.LEFT):
        p = doc.add_paragraph()
        p.alignment = align
        run = p.add_run(text)
        run.bold = True
        run.font.size  = Pt(size)
        run.font.color.rgb = RGBColor.from_string(color)
        return p

    doc = Document()

    # ── 页面边距 ─────────────────────────────────────────────
    for sec in doc.sections:
        sec.top_margin    = Cm(2)
        sec.bottom_margin = Cm(2)
        sec.left_margin   = Cm(2.5)
        sec.right_margin  = Cm(2.5)

    # ── 标题 ─────────────────────────────────────────────────
    title = doc.add_heading("美股 Short Squeeze 每日扫描报告", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.runs[0].font.color.rgb = RGBColor(0x1F, 0x38, 0x64)

    sub = doc.add_paragraph(scan_time.strftime("%Y 年 %m 月 %d 日"))
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub.runs[0].font.size = Pt(11)
    sub.runs[0].font.color.rgb = RGBColor(0x44, 0x44, 0x44)

    doc.add_paragraph()

    # ── 扫描概要 ─────────────────────────────────────────────
    doc.add_heading("一、扫描概要", level=1)
    meta_tbl = doc.add_table(rows=2, cols=4)
    meta_tbl.style = "Table Grid"
    meta_headers = ["扫描时间", "总资金", "每笔风险", "止损方式"]
    meta_values  = [
        scan_time.strftime("%H:%M:%S"),
        f"${cfg.TOTAL_CAPITAL:,.0f}",
        f"{cfg.RISK_PER_TRADE*100:.1f}%",
        f"ATR × {cfg.ATR_STOP_MULT}",
    ]
    for col, (h, v) in enumerate(zip(meta_headers, meta_values)):
        hc = meta_tbl.cell(0, col)
        hc.text = h
        hc.paragraphs[0].runs[0].bold = True
        set_cell_bg(hc, "1F3864")
        hc.paragraphs[0].runs[0].font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        vc = meta_tbl.cell(1, col)
        vc.text = v
        vc.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_paragraph()
    summary = doc.add_paragraph()
    summary.add_run(f"本次共扫描 {len(all_evaluated)} 只标的，"
                    f"命中信号 {len(results)} 只，"
                    f"其余 {len(all_evaluated)-len(results)} 只未通过过滤条件。")

    doc.add_paragraph()

    # ── 命中信号概览 ─────────────────────────────────────────
    doc.add_heading("二、命中信号概览", level=1)
    if not results:
        doc.add_paragraph("本次扫描未发现满足条件的 Short Squeeze 机会。")
    else:
        ov_cols = ["代码", "总分", "现价($)", "涨跌%",
                   "Short Float%", "Days to Cover", "量比", "RSI",
                   "盘后涨跌%", "主要信号"]
        ov_tbl = doc.add_table(rows=1 + len(results), cols=len(ov_cols))
        ov_tbl.style = "Table Grid"
        for col, h in enumerate(ov_cols):
            c = ov_tbl.cell(0, col)
            c.text = h
            c.paragraphs[0].runs[0].bold = True
            c.paragraphs[0].runs[0].font.size = Pt(9)
            set_cell_bg(c, "1F3864")
            c.paragraphs[0].runs[0].font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER

        for ri, r in enumerate(results, 1):
            m = r["metrics"]
            post_str = (f"{m['post_chg_pct']:+.2f}%"
                        if m.get("post_chg_pct") is not None else "—")
            row_vals = [
                r["ticker"],
                str(r["score"]),
                f"${m['price']:.2f}",
                f"{m['px_chg_pct']:+.2f}%",
                f"{m['short_float']:.1f}%",
                f"{m['days_cover']:.1f}",
                f"{m['vol_ratio']:.1f}x",
                f"{m['rsi']:.0f}",
                post_str,
                " | ".join(r["signals"][:2]),
            ]
            bg = "E2EFDA" if r["score"] >= 75 else ("FFFACD" if r["score"] >= 60 else "FCE4D6")
            for col, val in enumerate(row_vals):
                c = ov_tbl.cell(ri, col)
                c.text = val
                c.paragraphs[0].runs[0].font.size = Pt(9)
                c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
                set_cell_bg(c, bg)

    doc.add_paragraph()

    # ── 交易建议详情 ─────────────────────────────────────────
    doc.add_heading("三、交易建议详情", level=1)
    for r in results[: cfg.SHOW_TOP_N]:
        m, t = r["metrics"], r["trade"]
        doc.add_heading(f"{r['ticker']}  |  评分 {r['score']}/100", level=2)

        tr_tbl = doc.add_table(rows=3, cols=4)
        tr_tbl.style = "Table Grid"
        price_row = [
            ("入场价",  f"${t['entry']:.2f}"),
            ("止损价",  f"${t['stop']:.2f}  (−${t['stop_dist']:.2f})"),
            ("目标①",  f"${t['target1']:.2f}  (+${t['stop_dist']*2:.2f})"),
            ("目标②",  f"${t['target2']:.2f}  (+${t['stop_dist']*3:.2f})"),
        ]
        pos_row = [
            ("建议股数",  f"{t['shares']:,} 股"),
            ("仓位价值",  f"${t['pos_value']:,.0f}"),
            ("仓位占比",  f"{t['pos_pct']:.1f}%"),
            ("单笔风险",  f"${t['risk_amt']:,.0f}  ({cfg.RISK_PER_TRADE*100:.1f}%)"),
        ]
        ext_str = "—"
        if m.get("post_chg_pct") is not None:
            ext_str = f"盘后 ${m['post_price']:.2f}  {m['post_chg_pct']:+.2f}%"
        if m.get("pre_chg_pct") is not None:
            ext_str += f"   盘前 ${m['pre_price']:.2f}  {m['pre_chg_pct']:+.2f}%"
        ext_row = [
            ("ATR",        f"{m['atr']:.2f}"),
            ("风险回报",   "1:2 / 1:3"),
            ("盘后/盘前",  ext_str),
            ("信号",       " | ".join(r["signals"])),
        ]
        HEADER_BG = "2E4057"
        for row_idx, (label_vals, row_bg) in enumerate(
            [(price_row, "D9E1F2"), (pos_row, "EAF2EA"), (ext_row, "FFF8E7")]
        ):
            for col, (label, val) in enumerate(label_vals):
                c = tr_tbl.cell(row_idx, col)
                p = c.paragraphs[0]
                p.clear()
                r1 = p.add_run(label + ": ")
                r1.bold = True
                r1.font.size = Pt(9)
                r2 = p.add_run(val)
                r2.font.size = Pt(9)
                set_cell_bg(c, row_bg)

        if r["warns"]:
            wp = doc.add_paragraph()
            wp.add_run("⚠ 警示: " + "  ".join(r["warns"])).font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
        doc.add_paragraph()

    # ── 全部评估明细 ─────────────────────────────────────────
    doc.add_heading("四、全部标的评分明细", level=1)
    detail_cols = ["代码", "总分", "命中",
                   "SF得分\n(/30)", "DtC得分\n(/25)", "量比得分\n(/20)",
                   "动量得分\n(/15)", "Float得分\n(/10)", "突破得分\n(/10)", "盘后得分\n(/10)",
                   "过滤原因"]
    dtl_tbl = doc.add_table(rows=1 + len(all_evaluated), cols=len(detail_cols))
    dtl_tbl.style = "Table Grid"
    for col, h in enumerate(detail_cols):
        c = dtl_tbl.cell(0, col)
        c.text = h
        c.paragraphs[0].runs[0].bold = True
        c.paragraphs[0].runs[0].font.size = Pt(8)
        set_cell_bg(c, "1F3864")
        c.paragraphs[0].runs[0].font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        c.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER

    for ri, r in enumerate(all_evaluated, 1):
        bd = r["score_breakdown"]
        momentum = bd["ma20"] + bd["ma50"] + bd["rsi"]
        row_vals = [
            r["ticker"], str(r["score"]),
            "✓" if r["passed"] else "✗",
            str(bd["short_float"]), str(bd["days_cover"]), str(bd["vol_ratio"]),
            str(momentum), str(bd["float_size"]), str(bd["breakout"]), str(bd["ext_hours"]),
            " | ".join(r["filter_reasons"]) if r["filter_reasons"] else "—",
        ]
        bg = "E2EFDA" if r["passed"] else "F5F5F5"
        for col, val in enumerate(row_vals):
            c = dtl_tbl.cell(ri, col)
            c.text = val
            c.paragraphs[0].runs[0].font.size = Pt(8)
            c.paragraphs[0].alignment = (WD_ALIGN_PARAGRAPH.LEFT if col == 10
                                          else WD_ALIGN_PARAGRAPH.CENTER)
            set_cell_bg(c, bg)

    # ── 免责声明 ─────────────────────────────────────────────
    doc.add_paragraph()
    disc = doc.add_paragraph()
    disc.add_run("免责声明：").bold = True
    disc.add_run("本报告由自动化程序生成，所有数据来源于公开市场信息，"
                 "仅供参考，不构成任何投资建议。投资涉及风险，请结合自身情况独立决策。")
    disc.runs[1].font.color.rgb = RGBColor(0x88, 0x88, 0x88)
    disc.runs[1].font.size = Pt(9)

    out_dir  = os.path.join(os.path.dirname(__file__), "output")
    os.makedirs(out_dir, exist_ok=True)
    filename = f"squeeze_{scan_time.strftime('%Y%m%d')}.docx"
    filepath = os.path.join(out_dir, filename)
    doc.save(filepath)
    return filepath


# ============================================================
# 主流程
# ============================================================

def main():
    # CLI 传参时直接使用，否则看是否启用 Finviz 动态筛选
    if len(sys.argv) > 1:
        watchlist = [t.upper() for t in sys.argv[1:]]
        watchlist_source = "CLI 参数"
    elif getattr(cfg, "USE_FINVIZ_SCREENER", False):
        console.print(
            f"[dim]正在从 Finviz 拉取 Short Float ≥ {cfg.FINVIZ_SHORT_FLOAT}% "
            f"/ 均量 ≥ {cfg.FINVIZ_MIN_AVG_VOL}K / 价格 ${cfg.FINVIZ_MIN_PRICE:.0f}–"
            f"${cfg.FINVIZ_MAX_PRICE:.0f} 的标的...[/dim]"
        )
        watchlist = fetch_finviz_watchlist()
        if watchlist:
            watchlist_source = f"Finviz 动态筛选（{len(watchlist)} 只）"
            console.print(
                f"[dim green]✓ Finviz 返回 {len(watchlist)} 只标的[/dim green]\n"
            )
        else:
            watchlist = [t.upper() for t in cfg.WATCHLIST]
            watchlist_source = f"静态 WATCHLIST（Finviz 失败，降级）"
            console.print(
                "[yellow]Finviz 获取失败，降级使用静态 WATCHLIST[/yellow]\n"
            )
    else:
        watchlist = [t.upper() for t in cfg.WATCHLIST]
        watchlist_source = "静态 WATCHLIST"

    scan_time = datetime.now()
    render_header(len(watchlist))

    # ── 市场环境过滤器 ────────────────────────────────────────
    if getattr(cfg, "MARKET_REGIME_FILTER", False):
        is_bull, regime_desc = check_market_regime()
        regime_color = "green" if is_bull else "red"
        regime_label = "牛市环境 ✓ 继续扫描" if is_bull else "熊市环境 ✗ 大盘偏弱，跳过所有信号"
        console.print(
            f"[bold]市场环境：[/{regime_color}][{regime_color}]{regime_desc}[/]  "
            f"[dim]→ {regime_label}[/dim]\n"
        )
        if not is_bull:
            console.print(
                Panel(
                    "[yellow]SPY 当前低于 20日均线，处于熊市环境。\n"
                    "Short Squeeze 在下跌趋势中成功率大幅下降，本次跳过所有信号。\n"
                    "可在 config.py 中将 MARKET_REGIME_FILTER = False 关闭此过滤。[/yellow]",
                    title="[bold red]市场环境过滤：已阻断[/bold red]",
                    expand=False,
                )
            )
            return

    results       = []   # 通过过滤的标的（用于终端 + 交易建议）
    all_evaluated = []   # 所有成功取数的标的（用于评分明细 Sheet）
    errors        = []

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
        transient=True,
    ) as prog:
        task = prog.add_task(
            f"[cyan]正在扫描 {len(watchlist)} 只股票...",
            total=len(watchlist),
        )
        for ticker in watchlist:
            prog.update(task, description=f"[cyan]分析 {ticker} ...")
            data = fetch_stock_data(ticker)
            if data:
                res = analyze(data)
                all_evaluated.append(res)
                if res["passed"]:
                    results.append(res)
            else:
                errors.append(ticker)
            prog.advance(task)
            time.sleep(0.25)

    results.sort(key=lambda x: x["score"], reverse=True)
    all_evaluated.sort(key=lambda x: x["score"], reverse=True)

    console.print(
        f"[dim]扫描完成  ·  "
        f"总计: {len(watchlist)} 只  ·  "
        f"命中信号: [white]{len(results)}[/white] 只  ·  "
        f"数据获取失败: {len(errors)} 只[/dim]\n"
    )

    if not results:
        render_no_result()
        return

    render_overview(results)

    console.print(Rule("[bold cyan]交易建议详情（前 {} 名）[/bold cyan]".format(
        min(cfg.SHOW_TOP_N, len(results))
    )))
    console.print()

    for r in results[: cfg.SHOW_TOP_N]:
        render_trade_detail(r)

    if errors:
        console.print(
            f"[dim red]以下股票数据获取失败: {', '.join(errors)}[/dim red]\n"
        )

    console.print(
        "[dim]⚠  以上分析仅供参考，不构成任何投资建议。"
        "美股投资存在较大风险，请结合自身风险承受能力独立决策。[/dim]"
    )

    # ── 当日 Excel（快照） ───────────────────────────────────
    try:
        xlsx_path = export_excel(results, all_evaluated, scan_time)
        console.print(
            f"\n[bold green]✓ 当日 Excel:[/bold green] [cyan]{xlsx_path}[/cyan]"
        )
    except Exception as e:
        console.print(f"[red]当日 Excel 导出失败: {e}[/red]")

    # ── 历史总表（追加） ─────────────────────────────────────
    try:
        master_path = update_master_excel(all_evaluated, scan_time)
        console.print(
            f"[bold green]✓ 历史总表已更新:[/bold green] [cyan]{master_path}[/cyan]"
        )
    except Exception as e:
        console.print(f"[red]历史总表更新失败: {e}[/red]")



if __name__ == "__main__":
    main()
