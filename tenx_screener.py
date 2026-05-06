"""
十倍股雷达 — 潜在 10-Bagger 周度筛选 → 推送 Cloudflare KV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KV key : tracker:tenx:latest
TTL    : 691200 秒（8 天）

筛选管道：
  Step1 — yfinance 定量预筛（市值 / 营收增长 / 毛利率 / 价格 > MA200）
  Step2 — 分析师评级过滤（recommendationMean ≤ 2.5，即 Buy/Strong Buy 区间）
  Step3 — HOT_SECTORS 行业匹配（科技/医疗/能源/可选消费/工业）
  Step4 — Claude claude-opus-4-6 四人委员会评审（逐只打分）
  Step5 — 按综合得分降序，推送 top 15

运行：python3 tenx_screener.py
"""

import json, os, shutil, subprocess, sys, tempfile, time
from datetime import datetime
from pathlib import Path

import anthropic
import pandas as pd
import yfinance as yf

# ── KV 配置（与其他推送脚本一致）─────────────────────────────────────────
_BASE     = Path(__file__).parent
_KV_NS_ID = "a19249b2148042b38f7830b98b6f58aa"
_NPX      = "/usr/local/bin/npx"
_LOCAL_WRANGLER = _BASE / "node_modules" / ".bin" / "wrangler"
_WRANGLER: list = (
    ["wrangler"] if shutil.which("wrangler")
    else [str(_LOCAL_WRANGLER)] if _LOCAL_WRANGLER.is_file()
    else [_NPX, "--yes", "wrangler@4"]
)
_WRANGLER_ENV = {**os.environ,
                 "CLOUDFLARE_API_TOKEN": os.environ.get("CLOUDFLARE_API_TOKEN", "")}

# ── 参数配置 ──────────────────────────────────────────────────────────────
TOP_N     = 15       # KV 中保留的最大标的数
CLAUDE_N  = 20       # 进入 Claude 委员会评审的最大标的数
SLEEP_YF  = 0.3     # yfinance 请求间隔（秒）

HOT_SECTORS = {
    "Technology":        "科技",
    "Healthcare":        "医疗",
    "Energy":            "能源",
    "Consumer Cyclical": "可选消费",
    "Industrials":       "工业",
}

# 定量预筛阈值（历史十倍股共性分析：NVDA/TSLA/MU/AMZN/AAPL早期特征）
FILTER = {
    "market_cap_min":    500_000_000,     # $500M
    "market_cap_max": 100_000_000_000,    # $100B（排除已成熟超大盘）
    "revenue_growth_min": 15.0,           # TTM 营收增速 ≥ 15%
    "gross_margin_min":   25.0,           # 毛利率 ≥ 25%
    "ps_ratio_max":       20.0,           # 市销率 < 20x（估值护栏）
    "analyst_mean_max":    2.5,           # 分析师评级 ≤ 2.5（Buy 区间）
}

# Claude 委员会 prompt
COMMITTEE_PROMPT = """\
你是一个4人投资委员会，正在评估 {ticker}（{name}）是否具备成为十倍股的潜力。

历史十倍股共同特征（NVDA/TSLA/MU/AMZN早期）：
- 所在赛道处于技术变革爆发前夕
- 营收增速持续加速（不只是一次性高点）
- 毛利率持续改善，规模效应显现
- 市占率快速提升，竞争对手难以复制

当前财务快照：
{financials}

请4位委员分别以自己的视角给出评分（0-10分），然后给出综合建议：

1. 成长分析师（权重35%）：评估营收加速潜力、TAM规模、竞争护城河
2. 技术分析师（权重20%）：评估相对强度、价格形态、成交量趋势
3. 宏观分析师（权重25%）：评估行业顺风、政策环境、周期位置
4. 风险官（权重20%）：识别估值泡沫、竞争威胁、财务杠杆风险（风险低=高分）

请严格以如下JSON格式输出，不要加任何markdown：
{{"growth_score": 8, "tech_score": 7, "macro_score": 8, "risk_score": 6, "buy_reason": "一句话买入理由（中文）", "key_risks": "一句话主要风险（中文）"}}
"""

# ── S&P 500 标的列表（从 Wikipedia 获取）────────────────────────────────
def get_sp500_tickers() -> list[str]:
    try:
        tables = pd.read_html("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")
        sp500 = tables[0]["Symbol"].tolist()
        # 清理特殊字符（如 BRK.B → BRK-B）
        sp500 = [t.replace(".", "-") for t in sp500]
        print(f"  S&P500: 获取到 {len(sp500)} 只")
        return sp500
    except Exception as e:
        print(f"  S&P500 获取失败: {e}，使用备用名单")
        return FALLBACK_TICKERS

# 备用名单（常见高成长股，Wikipedia 失败时降级使用）
FALLBACK_TICKERS = [
    "NVDA","TSLA","META","AMZN","GOOG","MSFT","AAPL","AMD","AVGO","PLTR",
    "ORCL","CRM","NOW","SNPS","CDNS","ANET","FTNT","PANW","CRWD","ZS",
    "DDOG","MDB","SNOW","TTD","UBER","LYFT","COIN","MELI","SE","GRAB",
    "LLY","NVO","ABBV","MRNA","ISRG","DXCM","PODD","IDXX","ALGN","CELH",
    "XOM","CVX","SLB","HAL","MPC","VLO","PSX","OXY","COP","EOG",
    "TSCO","DECK","ONON","LULU","NKE","CROX","TPX","POOL","TREX","CASY",
    "GE","ETN","PWR","EMR","ROK","XYL","IEX","RRX","GNRC","CARR",
]

# ── Step 1-3：定量预筛 ─────────────────────────────────────────────────
def screen_universe(tickers: list[str]) -> list[dict]:
    candidates = []
    print(f"  开始定量筛选 {len(tickers)} 只股票...")

    for i, ticker in enumerate(tickers):
        try:
            info = yf.Ticker(ticker).info
            if not info or info.get("quoteType") != "EQUITY":
                continue

            # 市值
            market_cap = info.get("marketCap") or 0
            if not (FILTER["market_cap_min"] <= market_cap <= FILTER["market_cap_max"]):
                continue

            # 营收增长（TTM）
            rev_growth = (info.get("revenueGrowth") or 0) * 100  # 转换为百分比
            if rev_growth < FILTER["revenue_growth_min"]:
                continue

            # 毛利率
            gross_margin = (info.get("grossMargins") or 0) * 100
            if gross_margin < FILTER["gross_margin_min"]:
                continue

            # 价格 > MA200（用 52weekLow/High 判断是否活跃，MA200用当前价vs200日数据）
            current_price = info.get("currentPrice") or info.get("regularMarketPrice") or 0
            ma200 = info.get("twoHundredDayAverage") or 0
            if ma200 > 0 and current_price < ma200:
                continue

            # 市销率
            ps_ratio = info.get("priceToSalesTrailing12Months") or 0
            if ps_ratio > FILTER["ps_ratio_max"] and ps_ratio > 0:
                continue

            # 分析师评级（recommendationMean: 1=Strong Buy, 5=Strong Sell）
            analyst_mean = info.get("recommendationMean") or 0
            if analyst_mean > FILTER["analyst_mean_max"] and analyst_mean > 0:
                continue

            # 行业过滤（HOT_SECTORS）
            sector = info.get("sector") or ""
            if sector not in HOT_SECTORS:
                continue

            # 所有条件通过
            total_revenue = info.get("totalRevenue") or 0
            ps_display = round(ps_ratio, 1) if ps_ratio else None

            candidates.append({
                "ticker":         ticker,
                "name":           info.get("shortName") or ticker,
                "sector":         sector,
                "sector_cn":      HOT_SECTORS[sector],
                "market_cap":     market_cap,
                "revenue_growth": round(rev_growth, 1),
                "gross_margin":   round(gross_margin, 1),
                "current_price":  round(current_price, 2),
                "ma200":          round(ma200, 2),
                "ps_ratio":       ps_display,
                "analyst_mean":   round(analyst_mean, 2) if analyst_mean else None,
                "total_revenue":  total_revenue,
                "trend_bonus":    0.5,  # 在 HOT_SECTORS 内额外奖励
            })
            print(f"    ✓ {ticker:8s}  成长{rev_growth:+.0f}%  毛利{gross_margin:.0f}%  "
                  f"PS {ps_display}x  {sector}")

        except Exception as e:
            pass  # 单只失败不影响整体

        time.sleep(SLEEP_YF)

        if (i + 1) % 50 == 0:
            print(f"  进度: {i+1}/{len(tickers)}，已筛出 {len(candidates)} 只")

    print(f"\n  定量筛选完成：{len(candidates)} 只通过")
    return candidates


# ── Step 4：Claude 委员会评审 ──────────────────────────────────────────
def evaluate_with_claude(client: anthropic.Anthropic, stock: dict) -> dict | None:
    financials = (
        f"市值: ${stock['market_cap']/1e9:.1f}B | "
        f"营收增速(TTM): +{stock['revenue_growth']}% | "
        f"毛利率: {stock['gross_margin']}% | "
        f"当前价: ${stock['current_price']} | "
        f"MA200: ${stock['ma200']} | "
        f"市销率: {stock['ps_ratio']}x | "
        f"行业: {stock['sector_cn']}({stock['sector']})"
    )

    prompt = COMMITTEE_PROMPT.format(
        ticker=stock["ticker"],
        name=stock["name"],
        financials=financials,
    )

    try:
        msg = client.messages.create(
            model="claude-opus-4-6",
            max_tokens=400,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = msg.content[0].text.strip()
        # 提取 JSON（防止模型在回复中加了多余文字）
        start = raw.find("{")
        end   = raw.rfind("}") + 1
        if start < 0 or end <= start:
            raise ValueError("无法解析 JSON")
        scores = json.loads(raw[start:end])

        # 计算综合得分
        g = float(scores.get("growth_score", 5))
        t = float(scores.get("tech_score",   5))
        m = float(scores.get("macro_score",  5))
        r = float(scores.get("risk_score",   5))
        overall = g * 0.35 + t * 0.20 + m * 0.25 + r * 0.20 + stock["trend_bonus"]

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


# ── KV 推送 ───────────────────────────────────────────────────────────
def push_kv(key: str, data: dict, ttl: int = 691200):
    value = json.dumps(data, ensure_ascii=False)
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


# ── 主流程 ─────────────────────────────────────────────────────────────
def main():
    print("=" * 60)
    print("十倍股雷达  " + datetime.now().strftime("%Y-%m-%d %H:%M"))
    print("=" * 60)

    # Step 1-3：获取 universe 并定量筛选
    tickers    = get_sp500_tickers()
    candidates = screen_universe(tickers)

    if not candidates:
        print("  无候选标的，退出")
        return

    # Step 4：Claude 委员会评审（最多 CLAUDE_N 只）
    # 优先评审营收增速最高的股票
    candidates.sort(key=lambda x: x["revenue_growth"], reverse=True)
    to_review = candidates[:CLAUDE_N]

    print(f"\n  Claude 委员会评审 {len(to_review)} 只（上限 {CLAUDE_N}）...")
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not anthropic_key:
        print("  ⚠ 未设置 ANTHROPIC_API_KEY，跳过 Claude 评审")
        # 降级：只用定量得分估算
        for s in to_review:
            g = min(10, s["revenue_growth"] / 10)
            s.update({
                "growth_score":  round(g, 1),
                "tech_score":    6.0,
                "macro_score":   6.0,
                "risk_score":    6.0,
                "overall_score": round(g * 0.35 + 6.0 * 0.65 + s["trend_bonus"], 2),
                "buy_reason":    f"高成长（+{s['revenue_growth']}%）+ 毛利率{s['gross_margin']}%",
                "key_risks":     "估值与竞争风险需进一步评估",
            })
        results = to_review
    else:
        client  = anthropic.Anthropic(api_key=anthropic_key)
        results = []
        for i, stock in enumerate(to_review):
            print(f"  [{i+1}/{len(to_review)}] 评审 {stock['ticker']}...", end=" ", flush=True)
            scores = evaluate_with_claude(client, stock)
            if scores:
                results.append({**stock, **scores})
                print(f"综合 {scores['overall_score']:.1f}  {scores['buy_reason'][:30]}")
            else:
                # 评审失败：用定量得分兜底，仍加入结果
                g = min(10, stock["revenue_growth"] / 10)
                fallback = {
                    "growth_score":  round(g, 1),
                    "tech_score":    6.0,
                    "macro_score":   6.0,
                    "risk_score":    6.0,
                    "overall_score": round(g * 0.35 + 6.0 * 0.65 + stock["trend_bonus"], 2),
                    "buy_reason":    f"高成长（+{stock['revenue_growth']}%）+ 毛利率{stock['gross_margin']}%",
                    "key_risks":     "委员会评审暂时不可用",
                }
                results.append({**stock, **fallback})
                print("（降级评分）")
            time.sleep(1.0)  # Claude API 速率保护

    # Step 5：排序并推送 top 15
    results.sort(key=lambda x: x["overall_score"], reverse=True)
    top15 = results[:TOP_N]

    payload = {
        "date":            datetime.now().strftime("%Y-%m-%d"),
        "total_screened":  len(tickers),
        "total_qualified": len(candidates),
        "total_reviewed":  len(results),
        "results":         top15,
    }

    push_kv("tracker:tenx:latest", payload, ttl=691200)

    print(f"\n  完成！Top {len(top15)} 十倍股候选：")
    for i, s in enumerate(top15[:5], 1):
        print(f"  #{i} {s['ticker']:8s} {s['sector_cn']:6s}  综合 {s['overall_score']:.1f}  {s['buy_reason'][:40]}")


if __name__ == "__main__":
    main()
