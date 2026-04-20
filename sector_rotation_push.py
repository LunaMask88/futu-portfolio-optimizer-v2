"""
板块轮动罗盘 → 推送 Cloudflare KV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KV key : tracker:sectors:latest
内容   : {date, sectors:[{ticker,name,rs_score,excess_5d,excess_30d,
                          above_ma20,above_ma50,rank,momentum_arrow}],
          leader, laggard, rotation_signal}
运行   : python3 sector_rotation_push.py
"""

import json, os, shutil, subprocess, sys, tempfile, time
from datetime import date, timedelta
from pathlib import Path

_BASE = Path(__file__).parent
_LOCAL_WRANGLER = _BASE / "node_modules" / ".bin" / "wrangler"
_WRANGLER: list = (
    ["wrangler"] if shutil.which("wrangler")
    else [str(_LOCAL_WRANGLER)] if _LOCAL_WRANGLER.is_file()
    else ["/usr/local/bin/npx", "--yes", "wrangler@4"]
)
_KV_NS_ID = "a19249b2148042b38f7830b98b6f58aa"
_WRANGLER_ENV = {**os.environ,
                 "CLOUDFLARE_API_TOKEN": os.environ.get("CLOUDFLARE_API_TOKEN", "")}

SECTORS = {
    "XLK": "科技",
    "XLF": "金融",
    "XLV": "医疗健康",
    "XLY": "可选消费",
    "XLP": "必选消费",
    "XLE": "能源",
    "XLI": "工业",
    "XLU": "公用事业",
    "XLC": "通信服务",
}
BENCHMARK = "SPY"


def push_kv(key: str, data: dict):
    value = json.dumps(data, ensure_ascii=False)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json",
                                     encoding="utf-8", delete=False) as tf:
        tf.write(value)
        tmp = tf.name
    try:
        r = subprocess.run(
            [*_WRANGLER, "kv", "key", "put", "--remote",
             f"--namespace-id={_KV_NS_ID}", "--path", tmp, key],
            capture_output=True, text=True, timeout=60,
            cwd=str(_BASE), env=_WRANGLER_ENV,
        )
        os.unlink(tmp)
        if r.returncode == 0:
            print(f"  [KV] ✓ {key}")
        else:
            print(f"  [KV] ⚠ {key} 失败: {r.stderr.strip()[:200]}")
    except Exception as e:
        try: os.unlink(tmp)
        except: pass
        print(f"  [KV] ⚠ 异常: {e}")


def fetch_prices(tickers: list, days: int = 35):
    """批量拉取过去 N 天日收盘价，返回 {ticker: [close,...]}"""
    try:
        import yfinance as yf
    except ImportError:
        print("  ⚠ yfinance 未安装")
        return {}

    all_tickers = tickers + [BENCHMARK]
    start = (date.today() - timedelta(days=days + 10)).strftime("%Y-%m-%d")
    try:
        raw = yf.download(
            all_tickers, start=start, interval="1d",
            auto_adjust=True, progress=False
        )
    except Exception as e:
        print(f"  ⚠ yfinance 下载失败: {e}")
        return {}

    prices = {}
    try:
        close_df = raw["Close"] if "Close" in raw.columns else raw.xs("Close", axis=1, level=0)
        for tk in all_tickers:
            if tk in close_df.columns:
                series = close_df[tk].dropna()
                prices[tk] = [float(v) for v in series.values]
    except Exception:
        # 单 ticker fallback
        try:
            prices[all_tickers[0]] = [float(v) for v in raw["Close"].dropna().values]
        except Exception:
            pass
    return prices


def calc_return(prices: list, lookback: int) -> float | None:
    """计算过去 lookback 个交易日的收益率"""
    if len(prices) < lookback + 1:
        return None
    start_p = prices[-(lookback + 1)]
    end_p   = prices[-1]
    if start_p <= 0:
        return None
    return (end_p - start_p) / start_p * 100


def calc_return_offset(prices: list, offset: int, lookback: int) -> float | None:
    """计算 offset 天前结束、lookback 天区间的收益率（用于上周对比）"""
    if len(prices) < offset + lookback + 1:
        return None
    start_p = prices[-(offset + lookback + 1)]
    end_p   = prices[-(offset + 1)]
    if start_p <= 0:
        return None
    return (end_p - start_p) / start_p * 100


def above_ma(prices: list, window: int) -> bool:
    """当前价是否高于 N 日均线"""
    if len(prices) < window + 1:
        return False
    ma = sum(prices[-window:]) / window
    return prices[-1] > ma


def main():
    today = date.today()
    print(f"板块轮动扫描开始... {today}")

    all_tickers = list(SECTORS.keys())
    prices = fetch_prices(all_tickers, days=40)

    spy_prices   = prices.get(BENCHMARK, [])
    spy_ret5     = calc_return(spy_prices, 5)
    spy_ret30    = calc_return(spy_prices, 30)
    spy_ret5_prev = calc_return_offset(spy_prices, 5, 5)  # 上周同期

    if spy_ret5 is None:
        print("  ⚠ SPY 数据不足，中止")
        return

    sectors_out = []
    for ticker, name in SECTORS.items():
        p = prices.get(ticker, [])
        if len(p) < 6:
            print(f"  ⚠ {ticker} 数据不足，跳过")
            continue

        ret5      = calc_return(p, 5)
        ret30     = calc_return(p, 30)
        ret5_prev = calc_return_offset(p, 5, 5)
        excess5      = round(ret5      - spy_ret5,      2) if ret5      is not None and spy_ret5      is not None else 0
        excess30     = round(ret30     - spy_ret30,     2) if ret30     is not None and spy_ret30     is not None else None
        excess5_prev = round(ret5_prev - spy_ret5_prev, 2) if ret5_prev is not None and spy_ret5_prev is not None else None
        ma20  = above_ma(p, 20)
        ma50  = above_ma(p, 50)

        # 动量箭头（基于 5日超额收益）
        if excess5 > 1.5:
            arrow = "↑↑"
        elif excess5 > 0.5:
            arrow = "↑"
        elif excess5 > -0.5:
            arrow = "→"
        elif excess5 > -1.5:
            arrow = "↓"
        else:
            arrow = "↓↓"

        sectors_out.append({
            "ticker":         ticker,
            "name":           name,
            "excess_5d":      excess5,
            "excess_5d_prev": excess5_prev,
            "excess_30d":     excess30,
            "ret_5d":         round(ret5, 2)  if ret5  is not None else None,
            "ret_30d":        round(ret30, 2) if ret30 is not None else None,
            "above_ma20":     ma20,
            "above_ma50":     ma50,
            "momentum_arrow": arrow,
        })

    if not sectors_out:
        print("  ⚠ 无可用板块数据")
        return

    # 按 5日超额排名（高→低），计算 rs_score 0-100
    sectors_out.sort(key=lambda x: x["excess_5d"], reverse=True)
    n = len(sectors_out)
    for i, s in enumerate(sectors_out):
        # rank 1=最强，n=最弱；rs_score: rank1→100, rankN→0
        s["rank"] = i + 1
        s["rs_score"] = round((n - i) / n * 100)

    # 上周排名（按 excess_5d_prev 排序）→ 计算排名变化
    prev_valid = [s for s in sectors_out if s["excess_5d_prev"] is not None]
    if prev_valid:
        prev_sorted = sorted(prev_valid, key=lambda x: x["excess_5d_prev"], reverse=True)
        prev_rank_map = {s["ticker"]: i + 1 for i, s in enumerate(prev_sorted)}
        for s in sectors_out:
            prev_rank = prev_rank_map.get(s["ticker"])
            if prev_rank is not None:
                s["rank_change"] = prev_rank - s["rank"]  # 正数=排名上升
            else:
                s["rank_change"] = None
    else:
        for s in sectors_out:
            s["rank_change"] = None

    leader  = sectors_out[0]["ticker"]
    laggard = sectors_out[-1]["ticker"]

    # 轮动信号：基于排名稳定性和动量
    strong_sectors = [s for s in sectors_out if s["excess_5d"] > 1]
    weak_sectors   = [s for s in sectors_out if s["excess_5d"] < -1]

    if len(strong_sectors) >= 4:
        rotation_signal = "risk_on"
        rotation_cn     = "风险偏好升温，多板块同步上涨"
    elif len(weak_sectors) >= 4:
        rotation_signal = "risk_off"
        rotation_cn     = "风险规避，资金撤离多数板块"
    elif (sectors_out[0]["name"] in ["公用事业", "必选消费", "医疗健康"] and
          sectors_out[-1]["name"] in ["科技", "可选消费", "金融"]):
        rotation_signal = "defensive"
        rotation_cn     = "防御板块领涨，市场情绪谨慎"
    elif (sectors_out[0]["name"] in ["科技", "可选消费", "金融", "工业"] and
          sectors_out[-1]["name"] in ["公用事业", "必选消费"]):
        rotation_signal = "growth"
        rotation_cn     = "成长板块强势，进攻型轮动"
    else:
        rotation_signal = "neutral"
        rotation_cn     = "板块分化，无明显轮动方向"

    kv_data = {
        "date":            today.isoformat(),
        "sectors":         sectors_out,
        "leader":          leader,
        "leader_name":     SECTORS.get(leader, ""),
        "laggard":         laggard,
        "laggard_name":    SECTORS.get(laggard, ""),
        "rotation_signal": rotation_signal,
        "rotation_cn":     rotation_cn,
        "spy_ret_5d":      round(spy_ret5, 2),
        "spy_ret_30d":     round(spy_ret30, 2) if spy_ret30 is not None else None,
    }

    push_kv("tracker:sectors:latest", kv_data)

    print(f"\n  领涨: {leader}({SECTORS[leader]}) 超额 {sectors_out[0]['excess_5d']:+.1f}%")
    print(f"  垫底: {laggard}({SECTORS[laggard]}) 超额 {sectors_out[-1]['excess_5d']:+.1f}%")
    print(f"  信号: {rotation_cn}")


if __name__ == "__main__":
    main()
