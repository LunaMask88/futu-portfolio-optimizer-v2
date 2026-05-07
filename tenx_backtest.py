"""
十倍股雷达 — 历史回测（v3）
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
数据限制说明：yfinance income_stmt 最旧财年（~FY2021）Revenue 行普遍为 NaN，
因此使用两个截面日做全条件回测：
  - 2024-01-02（使用 FY2023/FY2022 数据）→ 前向 1y（到2025-01）/ 2y（到2026-01）
  - 2025-01-02（使用 FY2024/FY2023 数据）→ 前向 1y（到2026-01）

指标：
  - 入选率（通过过滤器的比例）
  - 各期胜率（正收益 / 跑赢SPY）
  - 中位 & 均值收益
  - 2x+ / 5x+ 比例
  - 召回：已知大涨股中被识别的比例
  - 漏网：哪些大涨股被哪条规则剔除
"""

import sys, time, warnings
from datetime import datetime
import numpy as np
import pandas as pd
import yfinance as yf

warnings.filterwarnings("ignore")

SCAN_DATES = ["2024-01-02", "2025-01-02"]

# v3：扩展行业覆盖（新增 Financial Services / Communication Services）
HOT_SECTORS = {
    "Technology", "Healthcare", "Energy",
    "Consumer Cyclical", "Industrials",
    "Financial Services",      # 新增：Fintech（COIN/SQ/PYPL等）
    "Communication Services",  # 新增：互联网科技（META/GOOGL/APP等）
}

FILTER = {
    "market_cap_min":    500_000_000,
    "market_cap_max": 150_000_000_000,
    "revenue_growth_min": 15.0,
    "gross_margin_min":   25.0,   # 兜底（被 GROSS_MARGIN_BY_SECTOR 覆盖）
}

# v3：行业差异化毛利阈值（扩展到7个 sector）
GROSS_MARGIN_BY_SECTOR = {
    "Technology":             25.0,
    "Healthcare":             25.0,
    "Consumer Cyclical":      20.0,
    "Industrials":            12.0,
    "Energy":                 15.0,
    "Financial Services":     40.0,   # Fintech 高毛利
    "Communication Services": 35.0,   # 互联网平台
}

# ── 股票池（含已知该期大涨股作为召回样本）────────────────────────────────
UNIVERSE = [
    # 科技/软件
    "MSFT","AAPL","GOOGL","META","AMZN","NFLX","CRM","NOW","INTU","ADSK",
    "VEEV","WDAY","OKTA","TEAM","ZM","DOCU","TWLO","DDOG","MDB","SNOW",
    "NET","CRWD","ZS","PANW","FTNT","ANET","ORCL","CDNS","SNPS","ANSS",
    "PAYC","HUBS","BILL","TTD","RBLX","ABNB","UBER","PLTR","APP","GTLB",
    # 半导体
    "NVDA","AMD","AVGO","QCOM","TXN","MU","LRCX","AMAT","KLAC","MCHP",
    "ON","WOLF","AMBA","ONTO","RMBS","ACLS","MPWR","SWKS","QRVO","FORM",
    # 医疗
    "LLY","NVO","ABBV","MRK","ISRG","DXCM","PODD","ALGN","IDXX","MRNA",
    "REGN","VRTX","GILD","INSP","EXAS","NTRA","CELH","IRTC","TMDX","ELF",
    # 能源
    "XOM","CVX","COP","EOG","OXY","SLB","HAL","MPC","VLO","CTRA",
    "AR","RRC","SM","NOG","CHRD","VTLE",
    # 可选消费
    "TSLA","SHOP","MELI","NKE","LULU","DECK","ONON","BOOT","CROX","TSCO",
    "WING","BROS","RH","ETSY","PTON","ELF","CELH",
    # 工业/国防/太空
    "GE","ETN","PWR","EMR","ROK","CARR","GNRC","VRT","AXON","RKLB",
    "ACHR","HEI","TDG","LDOS","LHX","KTOS","JOBY",
    # v3新增：金融科技
    "COIN","SQ","PYPL","NU","AFRM","SOFI","HOOD","SMAR",
    # v3新增：互联网/传媒科技
    "META","GOOGL","SNAP","PINS","APP","TTD","ROKU","TMUS",
]
UNIVERSE = list(dict.fromkeys(UNIVERSE))  # 去重

# ── 工具函数 ──────────────────────────────────────────────────────────────

def get_price_on(hist: pd.DataFrame, date_str: str):
    target = pd.Timestamp(date_str)
    subset = hist[hist.index <= target]
    return float(subset["Close"].iloc[-1]) if not subset.empty else None

def get_ma200_on(hist: pd.DataFrame, date_str: str):
    target = pd.Timestamp(date_str)
    subset = hist[hist.index <= target]
    return float(subset["Close"].tail(200).mean()) if len(subset) >= 50 else None

def _is_valid(v):
    """检查数值是否有效（非None、非NaN、非零）"""
    if v is None:
        return False
    try:
        f = float(v)
        return not np.isnan(f) and not np.isinf(f)
    except:
        return False

def get_hist_financials(tkr, scan_date: str):
    """
    取截面日 前最近完整财年 的营收增速和毛利率。
    yfinance income_stmt columns 为 Timestamp，降序排列。
    注意：最旧财年列往往 Revenue 为 NaN，需严格检查。
    """
    scan_ts = pd.Timestamp(scan_date)
    try:
        is_ = tkr.income_stmt
        if is_ is None or is_.empty:
            return None, None
        # 只取截面日之前的财年（年末日期 < 截面日）
        valid = [c for c in is_.columns if c < scan_ts]
        if len(valid) < 2:
            return None, None

        # 找两个连续的、Revenue均有效的财年对
        r0_val = r1_val = gp_val = None
        for i in range(len(valid) - 1):
            c0, c1 = valid[i], valid[i+1]
            rv0 = rv1 = gp = None
            for row in is_.index:
                s = str(row)
                if s == "Total Revenue":
                    rv0 = is_.at[row, c0]
                    rv1 = is_.at[row, c1]
                elif s == "Gross Profit":
                    gp = is_.at[row, c0]
            if _is_valid(rv0) and _is_valid(rv1) and float(rv1) > 0:
                r0_val, r1_val, gp_val = float(rv0), float(rv1), gp
                break  # 找到第一对有效的财年

        if r0_val is None or r1_val is None:
            return None, None

        rev_growth   = (r0_val - r1_val) / abs(r1_val) * 100
        gross_margin = None
        if _is_valid(gp_val) and r0_val > 0:
            gross_margin = float(gp_val) / r0_val * 100
        return round(rev_growth, 1), (round(gross_margin, 1) if gross_margin is not None else None)
    except:
        return None, None

# ── 主回测 ────────────────────────────────────────────────────────────────

print("=" * 68)
print("十倍股雷达  历史回测（v2）  " + datetime.now().strftime("%Y-%m-%d %H:%M"))
print("=" * 68)
print(f"股票池：{len(UNIVERSE)} 只  ×  截面日：{SCAN_DATES}\n")

print("获取 SPY 基准...")
spy_hist = yf.Ticker("SPY").history(start="2020-01-01", end="2026-12-31", auto_adjust=True)
spy_hist.index = spy_hist.index.tz_localize(None)

records = []
total = len(UNIVERSE)

for i, sym in enumerate(UNIVERSE):
    if (i + 1) % 20 == 0:
        pct = (i + 1) / total * 100
        passed_n = sum(1 for r in records if r["passed"])
        print(f"  进度 {i+1}/{total} ({pct:.0f}%)  入选 {passed_n} 条...")
    try:
        tkr  = yf.Ticker(sym)
        info = tkr.info
        sector  = info.get("sector") or ""
        shares  = info.get("sharesOutstanding") or 0
        name    = info.get("shortName") or sym

        hist = tkr.history(start="2020-01-01", end="2026-12-31", auto_adjust=True)
        if hist.empty:
            continue
        hist.index = hist.index.tz_localize(None)

        rev_growth_cache = {}
        gm_cache = {}

        for scan_date in SCAN_DATES:
            price0 = get_price_on(hist, scan_date)
            if not price0:
                continue  # IPO 晚于截面日

            ma200  = get_ma200_on(hist, scan_date)
            market_cap = price0 * shares if shares else None

            if scan_date not in rev_growth_cache:
                rg, gm = get_hist_financials(tkr, scan_date)
                rev_growth_cache[scan_date] = rg
                gm_cache[scan_date] = gm
            rev_growth   = rev_growth_cache[scan_date]
            gross_margin = gm_cache[scan_date]

            # 前向收益
            fwd = {}
            for label, yrs in [("1y",1),("2y",2),("3y",3)]:
                fwd_date = (pd.Timestamp(scan_date) + pd.DateOffset(years=yrs)).strftime("%Y-%m-%d")
                pf = get_price_on(hist, fwd_date)
                fwd[label] = round((pf / price0 - 1) * 100, 1) if pf else None

            # SPY 基准
            spy0 = get_price_on(spy_hist, scan_date)
            spy_fwd = {}
            for label, yrs in [("1y",1),("2y",2),("3y",3)]:
                fwd_date = (pd.Timestamp(scan_date) + pd.DateOffset(years=yrs)).strftime("%Y-%m-%d")
                pf = get_price_on(spy_hist, fwd_date)
                spy_fwd[label] = round((pf / spy0 - 1) * 100, 1) if (pf and spy0) else None

            # 过滤
            passed = True
            reasons = []

            if not market_cap:
                passed = False; reasons.append("无市值")
            elif market_cap < FILTER["market_cap_min"]:
                passed = False; reasons.append(f"市值过小 ${market_cap/1e9:.1f}B")
            elif market_cap > FILTER["market_cap_max"]:
                passed = False; reasons.append(f"市值过大 ${market_cap/1e9:.0f}B")

            if rev_growth is None or not _is_valid(rev_growth):
                passed = False; reasons.append("无营收数据")
            elif rev_growth < FILTER["revenue_growth_min"]:
                passed = False; reasons.append(f"营收增速低 {rev_growth:.0f}%")

            gm_threshold = GROSS_MARGIN_BY_SECTOR.get(sector, FILTER["gross_margin_min"])
            if gross_margin is None or not _is_valid(gross_margin):
                passed = False; reasons.append("无毛利数据")
            elif gross_margin < gm_threshold:
                passed = False; reasons.append(f"毛利率低 {gross_margin:.0f}%(<{gm_threshold:.0f}%)")

            if ma200 and price0 < ma200:
                passed = False; reasons.append("价格<MA200")

            if sector not in HOT_SECTORS:
                passed = False; reasons.append(f"行业:{sector[:12]}")

            # 周期阶段：基于 YoY 营收增速推断（年度数据代理）
            if rev_growth is None or not _is_valid(rev_growth):
                cycle_stage = "unknown"
            elif rev_growth >= 30:
                cycle_stage = "acceleration"
            elif rev_growth >= 15:
                cycle_stage = "mature"
            elif rev_growth >= 0:
                cycle_stage = "bottom_recovery"
            else:
                cycle_stage = "deceleration"

            records.append({
                "ticker":       sym,
                "name":         name,
                "sector":       sector,
                "scan_date":    scan_date,
                "price0":       round(price0, 2),
                "market_cap_b": round(market_cap / 1e9, 1) if market_cap else None,
                "rev_growth":   rev_growth,
                "gross_margin": gross_margin,
                "cycle_stage":  cycle_stage,
                "passed":       passed,
                "fail_reason":  "; ".join(reasons),
                **{f"ret_{k}": v for k, v in fwd.items()},
                **{f"spy_{k}": v for k, v in spy_fwd.items()},
            })
    except Exception as e:
        pass
    time.sleep(0.2)

print(f"\n数据获取完成。共 {len(records)} 条记录。")

# ── 报告 ─────────────────────────────────────────────────────────────────

df = pd.DataFrame(records)
passed_df = df[df["passed"] == True].copy()
failed_df = df[df["passed"] == False].copy()

print("\n" + "═" * 68)
print("  十倍股雷达 历史回测报告（2024 & 2025 截面）")
print("═" * 68)

# 1. 入选概况
n_total  = len(df)
n_passed = len(passed_df)
n_failed = len(failed_df)
u_passed = passed_df["ticker"].nunique()

print(f"""
【入选概况】
  总评估：{n_total} 条（{len(SCAN_DATES)} 截面 × {len(UNIVERSE)} 只）
  通过过滤：{n_passed} 条（唯一标的 {u_passed} 只），入选率 {n_passed/n_total*100:.1f}%
  未通过：{n_failed} 条
""")
for sd in SCAN_DATES:
    sub = df[df["scan_date"] == sd]
    p   = sub[sub["passed"] == True]
    print(f"  {sd}：扫描 {len(sub)} 只，入选 {len(p)} 只 ({len(p)/len(sub)*100:.0f}%)")
    for _, r in p.iterrows():
        print(f"    ✓ {r['ticker']:8s} {r['sector'][:10]:12s} 市值${r['market_cap_b']}B  成长{r['rev_growth']}%  毛利{r['gross_margin']}%")

# 2. 各期胜率
print(f"""
【入选股各期表现】
  （基于 {n_passed} 条入选记录，{u_passed} 唯一标的）
""")
hdr = f"  {'期限':6s}  {'N':>4s}  {'胜率':>6s}  {'跑赢SPY':>8s}  {'中位':>8s}  {'均值':>8s}  {'2x+':>6s}  {'5x+':>6s}  {'vs SPY中位':>10s}"
print(hdr)
print("  " + "─" * (len(hdr)-2))
for h, sc, label in [("ret_1y","spy_1y","1 年"),("ret_2y","spy_2y","2 年"),("ret_3y","spy_3y","3 年")]:
    sub = passed_df[passed_df[h].notna()].copy()
    if sub.empty:
        print(f"  {label:6s}  {'—':>4s}")
        continue
    win_rate  = (sub[h] > 0).mean() * 100
    x2        = (sub[h] >= 100).mean() * 100
    x5        = (sub[h] >= 400).mean() * 100
    med       = sub[h].median()
    mean      = sub[h].mean()
    both      = sub[sub[sc].notna()]
    beat_spy  = ((both[h] - both[sc]) > 0).mean() * 100 if len(both) else float("nan")
    spy_med   = both[sc].median() if len(both) else float("nan")
    alpha_med = med - spy_med
    print(f"  {label:6s}  {len(sub):>4d}  {win_rate:>5.1f}%  {beat_spy:>7.1f}%  {med:>+7.1f}%  {mean:>+7.1f}%  {x2:>5.1f}%  {x5:>5.1f}%  {alpha_med:>+9.1f}%")

# 3. 对比基准 SPY
print(f"\n【SPY 基准（同期）】")
for h, label in [("spy_1y","1年"),("spy_2y","2年"),("spy_3y","3年")]:
    sub = df[df[h].notna()][h]
    if sub.empty: continue
    print(f"  {label}：中位 {sub.median():+.1f}%  均值 {sub.mean():+.1f}%")

# 4. 召回
print(f"\n【召回率 — 大涨股被识别的比例】")
for h, label in [("ret_2y","2年"), ("ret_3y","3年")]:
    for mult, thresh in [(2,100),(5,400)]:
        bigwin = df[df[h].notna() & (df[h] >= thresh)][["ticker","scan_date"]].drop_duplicates()
        if bigwin.empty: continue
        pk = set(zip(passed_df["ticker"], passed_df["scan_date"]))
        caught = sum(1 for _, r in bigwin.iterrows() if (r["ticker"], r["scan_date"]) in pk)
        print(f"  {mult}x+（{label}内）：共 {len(bigwin)} 次大涨，识别 {caught}，召回 {caught/len(bigwin)*100:.0f}%")

# 5. 命中的大涨股
print(f"\n【命中的大涨股（入选 & 涨幅最大的前10）】")
best_h = "ret_3y" if passed_df["ret_3y"].notna().any() else "ret_2y"
hit = passed_df.dropna(subset=[best_h]).sort_values(best_h, ascending=False).head(10)
if hit.empty:
    print("  （无）")
else:
    for _, r in hit.iterrows():
        spy_col = "spy_3y" if best_h == "ret_3y" else "spy_2y"
        spy_r   = r[spy_col]
        alpha   = r[best_h] - spy_r if spy_r else float("nan")
        print(f"  {r['ticker']:8s} [{r['scan_date']}]  {best_h[4:]}: {r[best_h]:+.0f}%  α: {alpha:+.0f}%  市值${r['market_cap_b']}B  成长{r['rev_growth']}%  毛利{r['gross_margin']}%")

# 6. 漏网的大涨股
print(f"\n【漏网的大涨股（未入选 & 3年涨幅最大的前15）】")
best_h = "ret_3y"
miss = failed_df.dropna(subset=[best_h]).sort_values(best_h, ascending=False).head(15)
for _, r in miss.iterrows():
    print(f"  {r['ticker']:8s} [{r['scan_date']}]  {best_h[4:]}: {r[best_h]:+.0f}%  原因: {r['fail_reason']}")

# 7. 未通过原因分布
print(f"\n【未通过原因统计（所有 {n_failed} 条未通过记录）】")
reason_count = {}
for r in failed_df["fail_reason"]:
    for part in r.split("; "):
        key = part.split(" ")[0] + " " + part.split(" ")[1] if len(part.split(" ")) > 1 else part
        reason_count[key] = reason_count.get(key, 0) + 1
for k, v in sorted(reason_count.items(), key=lambda x: -x[1])[:15]:
    print(f"  {k:25s}  {v:>4d} 次 ({v/n_failed*100:.0f}%)")

# 8. 周期阶段分析（入选股中各阶段的1年收益对比）
print(f"\n【周期阶段分析 — 入选股1年收益按增速阶段分组】")
print(f"  （周期阶段基于截面日YoY营收增速推断：≥30%=加速 / 15-30%=成熟 / 0-15%=底部反转）")
stage_order = ["acceleration", "mature", "bottom_recovery", "deceleration", "unknown"]
h1 = "ret_1y"
print(f"\n  {'阶段':15s}  {'N':>4s}  {'1y胜率':>7s}  {'1y中位':>8s}  {'1y均值':>8s}  {'2x+':>6s}")
for stage in stage_order:
    sub = passed_df[(passed_df["cycle_stage"] == stage) & passed_df[h1].notna()]
    if sub.empty:
        continue
    win  = (sub[h1] > 0).mean() * 100
    med  = sub[h1].median()
    mean = sub[h1].mean()
    x2   = (sub[h1] >= 100).mean() * 100
    stage_label = {
        "acceleration":    "加速增长(>30%)",
        "mature":          "成熟增长(15-30%)",
        "bottom_recovery": "底部反转(0-15%)",
        "deceleration":    "增速下滑(<0%)",
        "unknown":         "未知",
    }.get(stage, stage)
    print(f"  {stage_label:15s}  {len(sub):>4d}  {win:>6.1f}%  {med:>+7.1f}%  {mean:>+7.1f}%  {x2:>5.1f}%")

# 9. 新增行业覆盖统计
print(f"\n【行业覆盖分布（入选股）】")
sector_stats = passed_df.groupby("sector").agg(
    n=("ticker", "count"),
    med_1y=("ret_1y", "median"),
).sort_values("n", ascending=False)
for sector, row in sector_stats.iterrows():
    print(f"  {sector:25s}  {int(row['n']):>3d} 条  1y中位{row['med_1y']:>+7.1f}%")

print("\n" + "═" * 68)
print("⚠ 幸存者偏差：名单仅含2024年仍存在的公司，不含已退市失败股")
print("⚠ PS市销率 & 分析师评级未作历史过滤（宽口径，实际准确率更低）")
print("⚠ 市值 = 历史价格 × 当前股本（近似）")
print("⚠ 周期阶段基于年度YoY增速推断，非实际季度QoQ数据（近似）")
print("=" * 68)
