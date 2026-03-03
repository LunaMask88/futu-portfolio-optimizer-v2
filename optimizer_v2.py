"""
Futu Portfolio Optimizer V2 — 每日优化器主入口
================================================
改进：
  1. 流动性过滤 + V2 三因子筛选
  2. 制度判断（SPY 200MA 牛熊切换）
  3. 12种策略优化（主板10% / OTC 5% 上限）
  4. Top3 softmax 集成仓位
  5. 制度权重叠加（可选 bull/bear 切换）
  6. 输出成本估算 + 制度标签 + 集成权重分解

用法：python3 optimizer_v2.py
"""

import os
import json
import numpy as np
import pandas as pd
import yfinance as yf
from datetime import datetime

from config_v2 import (
    _BASE, HISTORY_DIR, RISK_FREE_RATE, DATA_YEARS,
    LOOKBACK_DAYS, MAX_HOLDINGS, TOP_N, CASH_COL, CASH_VOL,
    RANK_W_SHARPE, RANK_W_ANNUAL, RANK_W_DRAWDOWN,
    FORCE_INCLUDE, UNIVERSE_SIZE,
    COST_LISTED_BPS, COST_OTC_BPS, OTC_TICKERS,
    REGIME_BOOST, MIN_DATA_DAYS, REGIME_CONFIRM_DAYS,
    VOL_TARGET, VOL_SCALE_MIN, VOL_SCALE_MAX,
    DD_THRESHOLD,
)
from strategies_v2 import (
    STRATEGIES_V2, trim_weights, STRAT_DESC,
    apply_cluster_caps,
)
from data_v2 import (
    get_universe, download_universe_prices,
    screen_stocks_v2, validate_data_integrity,
)
from backtest_v2 import (
    calc_metrics, get_regime, get_regime_confirmed,
    apply_vol_target, apply_drawdown_cb,
)

EVAL_WINDOWS = [90, 180, 360, 720, 1260]


# ═══════════════════════════════════════════════════════════════════
#  综合评分（IS 数据，与 V1 保持一致）
# ═══════════════════════════════════════════════════════════════════

def _composite_score(all_weights: dict, all_returns: pd.DataFrame,
                     rf_daily: float) -> dict:
    """
    对每种策略在优化窗口【之前】的多个历史窗口上计算平均夏普/年化/回撤。

    IS修复原理：
      · 权重由 all_returns.iloc[-LOOKBACK_DAYS:] 计算（优化窗口）
      · 评分在 all_returns.iloc[-(win+LOOKBACK_DAYS):-LOOKBACK_DAYS] 上进行
      · 两段数据完全不重叠，消除自循环IS偏差
      · 所有 EVAL_WINDOWS 均偏移 LOOKBACK_DAYS 天，指向优化窗口前的历史
    """
    score_end = len(all_returns) - LOOKBACK_DAYS   # 优化窗口开始位置（不含）
    scores_raw: dict = {}

    for name, w in all_weights.items():
        sharpes, annuals, draws = [], [], []
        for win in EVAL_WINDOWS:
            start  = max(0, score_end - win)
            n_days = score_end - start
            if n_days < 20:
                continue
            period = all_returns.iloc[start:score_end]
            pr     = period.values @ w
            m      = calc_metrics(pd.Series(pr), rf_daily)
            if not np.isnan(m["夏普比率"]):
                sharpes.append(m["夏普比率"])
            if not np.isnan(m["年化收益"]):
                annuals.append(m["年化收益"])
            if not np.isnan(m["最大回撤"]):
                draws.append(m["最大回撤"])
        scores_raw[name] = {
            "平均夏普": np.mean(sharpes)  if sharpes  else float("nan"),
            "平均年化": np.mean(annuals)  if annuals  else float("nan"),
            "平均回撤": np.mean(draws)    if draws    else float("nan"),
        }

    names   = list(scores_raw.keys())
    sharpes = np.array([scores_raw[n]["平均夏普"] for n in names])
    annuals = np.array([scores_raw[n]["平均年化"] for n in names])
    draws   = np.array([scores_raw[n]["平均回撤"] for n in names])

    def _pct(arr):
        return pd.Series(arr).rank(pct=True).values

    sp = _pct(sharpes)
    ap = _pct(annuals)
    dp = _pct(-draws)

    composite = {
        n: (RANK_W_SHARPE * sp[i]
            + RANK_W_ANNUAL * ap[i]
            + RANK_W_DRAWDOWN * dp[i])
        for i, n in enumerate(names)
    }
    return composite, scores_raw


# ═══════════════════════════════════════════════════════════════════
#  制度自适应 Ensemble（替代原 Top3 + regime_overlay 两步方案）
# ═══════════════════════════════════════════════════════════════════

def apply_regime_boost(all_weights: dict, composite: dict,
                       regime: str) -> tuple:
    """全6策略制度自适应集成。

    流程：
      1. 从 REGIME_BOOST 取当前制度的加成系数
      2. adjusted_score[s] = composite[s] × boost[s]
      3. softmax(adjusted_scores) → blend_weights（所有6策略均参与）
      4. 加权混合 → 最终仓位向量

    vs 旧方案（Top3 softmax + 50:50 REGIME_BLENDS）：
      · 不人工指定制度下用哪几个策略，评分高且制度契合的自然获高权重
      · 所有策略均参与，避免完全排除任何一个
      · 制度偏好通过连续加成系数表达，而非离散的策略名单
    """
    boost = REGIME_BOOST.get(regime, {s: 1.0 for s in composite})

    names      = list(composite.keys())
    adj_scores = np.array(
        [composite[n] * boost.get(n, 1.0) for n in names], dtype=float
    )

    # 数值稳定 softmax
    adj_scores -= adj_scores.max()
    blend_w     = np.exp(adj_scores) / np.exp(adj_scores).sum()

    # 加权混合
    n_assets = len(next(iter(all_weights.values())))
    combined = np.zeros(n_assets)
    for i, name in enumerate(names):
        combined += blend_w[i] * all_weights[name]
    total    = combined.sum()
    combined = combined / total if total > 0 else combined

    # breakdown 供输出（按 blend_weight 降序）
    breakdown = sorted([
        {
            "name":         n,
            "score":        composite[n],
            "boost":        boost.get(n, 1.0),
            "adj_score":    float(composite[n] * boost.get(n, 1.0)),
            "blend_weight": float(blend_w[i]),
        }
        for i, n in enumerate(names)
    ], key=lambda x: x["blend_weight"], reverse=True)

    return combined, breakdown


# ═══════════════════════════════════════════════════════════════════
#  成本估算
# ═══════════════════════════════════════════════════════════════════

def estimate_cost_bps(new_w: np.ndarray, old_w: np.ndarray,
                      tickers: list) -> float:
    """估算本次调仓的单边成本（bps）。"""
    total_bps = 0.0
    for i, t in enumerate(tickers):
        turnover = abs(new_w[i] - old_w[i])
        cost_bps = COST_OTC_BPS if t in OTC_TICKERS else COST_LISTED_BPS
        total_bps += turnover * cost_bps
    return total_bps


# ═══════════════════════════════════════════════════════════════════
#  历史记录 & 保存
# ═══════════════════════════════════════════════════════════════════

def _load_last_v2() -> dict | None:
    if not os.path.exists(HISTORY_DIR):
        return None
    files = sorted(f for f in os.listdir(HISTORY_DIR)
                   if f.endswith(".json") and f[0].isdigit())
    if not files:
        return None
    with open(os.path.join(HISTORY_DIR, files[-1]), encoding="utf-8") as f:
        return json.load(f)


def _save_v2(positions: dict, scores_raw: dict, composite: dict,
             top3_data: list, regime: str, cost_bps: float,
             ensemble_breakdown: list,
             vix: float = float('nan'),
             vol_scale: float = 1.0,
             port_drawdown: float = 0.0,
             cb_triggered: bool = False) -> str:
    os.makedirs(HISTORY_DIR, exist_ok=True)
    record = {
        "run_time":     datetime.now().isoformat(timespec="seconds"),
        "run_date":     datetime.now().strftime("%Y-%m-%d"),
        "version":      "v2",
        "regime":       regime,
        "vix":          round(vix, 2) if not np.isnan(vix) else None,
        "vol_scale":    round(vol_scale, 4),
        "port_drawdown": round(port_drawdown, 4),
        "cb_triggered": cb_triggered,
        "cost_bps":     round(cost_bps, 2),
        "positions": {k: round(v, 6) for k, v in positions.items()},
        "composite": {k: round(float(v), 4) for k, v in composite.items()},
        "scores_raw": {
            n: {k: round(float(v), 4) for k, v in s.items()}
            for n, s in scores_raw.items()
        },
        "top3": [
            {
                "rank":      i + 1,
                "name":      e["name"],
                "sharpe":    round(float(e["sharpe"]),   4),
                "drawdown":  round(float(e["drawdown"]), 4),
                "annual":    round(float(e["annual"]),   4),
                "score":     round(float(e["score"]),    4),
                "positions": {k: round(v, 6)
                              for k, v in e["positions"].items()},
            }
            for i, e in enumerate(top3_data)
        ],
        "ensemble_breakdown": ensemble_breakdown,
    }
    fname = datetime.now().strftime("%Y%m%d_%H%M%S") + ".json"
    fpath = os.path.join(HISTORY_DIR, fname)
    with open(fpath, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    return fpath


# ═══════════════════════════════════════════════════════════════════
#  输出函数
# ═══════════════════════════════════════════════════════════════════

_REGIME_LABELS = {
    'bull_lv': "牛市低波（SPY>200MA, VIX<20）",
    'bull_hv': "牛市高波（SPY>200MA, VIX≥20）",
    'bear_lv': "熊市低波（SPY<200MA, VIX<30）",
    'bear_hv': "熊市高波（SPY<200MA, VIX≥30）",
    'bull':    "牛市（SPY > 200MA）",
    'bear':    "熊市（SPY < 200MA）",
}


def print_v2_output(final_w: np.ndarray, top_codes: list,
                    composite: dict, scores_raw: dict,
                    regime: str, cost_bps: float,
                    top3_data: list, ensemble_breakdown: list,
                    prev_result: dict | None,
                    vix_latest: float = float('nan'),
                    vol_scale: float = 1.0,
                    realized_vol: float = float('nan'),
                    port_dd: float = 0.0,
                    cb_triggered: bool = False) -> None:
    W     = 80
    today = datetime.now().strftime("%Y-%m-%d")
    regime_label = _REGIME_LABELS.get(regime, regime)

    vix_s   = f"  VIX={vix_latest:.1f}" if not np.isnan(vix_latest) else ""
    vol_s   = (f"  实现波动率={realized_vol:.1%}→目标{VOL_TARGET:.0%}"
               f"→缩放{vol_scale:.2f}×"
               if not np.isnan(realized_vol) else "")
    cb_s    = (f"  ⚠ 回撤熔断已触发（回撤={port_dd:.1%}）" if cb_triggered
               else f"  回撤={port_dd:.1%}（阈值{DD_THRESHOLD:.0%}）")

    print("\n" + "═" * W)
    print(f"  Futu Portfolio Optimizer V2  {today}")
    print(f"  当前市场制度：{regime_label}{vix_s}")
    print(f"  交易成本：主板双边{COST_LISTED_BPS}bps / OTC双边{COST_OTC_BPS}bps")
    print(f"  本次预计调仓成本：≈ {cost_bps:.1f} bps")
    print(f"  动态风险目标（目标{VOL_TARGET:.0%}）：{vol_s}")
    print(f"  回撤熔断：{cb_s}")
    print("═" * W)

    # ── 综合排名 ──────────────────────────────────────────────────
    ranked = sorted(composite.items(), key=lambda x: x[1], reverse=True)
    medals = ["★★★", "★★☆", "★☆☆"] + ["☆☆☆"] * 20
    print(f"\n  综合排名（夏普{RANK_W_SHARPE:.0%}·年化{RANK_W_ANNUAL:.0%}"
          f"·回撤{RANK_W_DRAWDOWN:.0%}）")
    print(f"  {'排名':<5} {'策略':<12} {'综合':>6}  {'均值夏普':>8}  "
          f"{'均值年化':>8}  {'均值回撤':>8}")
    print("  " + "─" * 56)
    for i, (name, sc) in enumerate(ranked):
        r = scores_raw[name]
        print(f"  {medals[i]}  {name:<12} {sc:>6.3f}  "
              f"{r['平均夏普']:>8.2f}  "
              f"{r['平均年化']:>+8.1%}  "
              f"{r['平均回撤']:>8.1%}")

    # ── 制度自适应集成分解 ────────────────────────────────────────
    print(f"\n  ── 制度自适应集成分解（制度={regime}）──")
    print(f"  {'策略':<12}  {'评分':>6}  {'制度加成':>8}  {'调整分':>8}  {'混合权重':>8}")
    print("  " + "─" * 52)
    for item in ensemble_breakdown:
        print(f"  {item['name']:<12}  {item['score']:>6.3f}  "
              f"  ×{item['boost']:.1f}    "
              f"{item['adj_score']:>8.3f}  "
              f"{item['blend_weight']:>8.1%}")

    # ── 最终仓位 ──────────────────────────────────────────────────
    print(f"\n  ── 最终集成仓位 ──")
    prev_pos = {}
    if prev_result:
        prev_pos = prev_result.get("positions", {})

    n_holdings = 0
    rows = []
    for i in np.argsort(final_w)[::-1]:
        w = final_w[i]
        if w < 0.001:
            continue
        code  = top_codes[i]
        pw    = prev_pos.get(code, 0.0)
        delta = w - pw
        tag   = ("新进" if pw < 0.001 else
                 f"▲+{delta:.1%}" if delta >= 0.005 else
                 f"▼{delta:.1%}"  if delta <= -0.005 else "持平")
        otc   = " [OTC]" if code in OTC_TICKERS else ""
        rows.append((code, w, pw, delta, tag, otc))
        if code != CASH_COL:
            n_holdings += 1

    print(f"  {'代码':<10} {'权重':>6}  {'上次':>6}  {'变化':>8}  状态")
    print("  " + "─" * 46)
    for code, w, pw, delta, tag, otc in rows:
        pw_s = f"{pw:.1%}" if pw >= 0.001 else "—"
        print(f"  {code+otc:<14} {w:>5.1%}  {pw_s:>6}  {delta:>+7.1%}  {tag}")

    cash_w = next((w for i, w in enumerate(final_w)
                   if top_codes[i] == CASH_COL and w >= 0.001), 0.0)
    print(f"  " + "─" * 46)
    print(f"  持股 {n_holdings} 只  现金 {cash_w:.1%}  "
          f"合计 {sum(w for _, w, *_ in rows):.1%}")

    # ── Top3 策略详情 ─────────────────────────────────────────────
    print(f"\n  ── Top3 策略详情 ──")
    for i, entry in enumerate(top3_data):
        name = entry["name"]
        desc = STRAT_DESC.get(name, "")
        print(f"\n  [{i+1}] 「{name}」  夏普={entry['sharpe']:.2f}  "
              f"年化≈{entry['annual']:+.0%}  综合={entry['score']:.3f}")
        print(f"       {desc}")
        top_pos = sorted(entry["positions"].items(),
                         key=lambda x: x[1], reverse=True)[:8]
        print("       仓位: " + "  ".join(
            f"{c} {w:.1%}" for c, w in top_pos if w >= 0.005))

    print(f"\n  ⚠  以上为量化模型输出，不构成投资意见。请结合基本面独立决策。")
    print("═" * W)


# ═══════════════════════════════════════════════════════════════════
#  制度切换辅助
# ═══════════════════════════════════════════════════════════════════

_REGIME_LOG = os.path.join(HISTORY_DIR, "regime_log.csv")

def _handle_regime_switch(from_r: str, to_r: str,
                          spy_px: float, ma200_px: float,
                          confirmed: bool, confirm_days: int) -> None:
    """打印切换警报 + 追加写入 regime_log.csv"""
    import unicodedata

    def _wlen(s: str) -> int:
        """计算终端显示宽度（中文/emoji 占2列）"""
        w = 0
        for c in s:
            eaw = unicodedata.east_asian_width(c)
            w += 2 if eaw in ('W', 'F') else 1
        return w

    arrow   = "bull → bear  📉" if to_r == 'bear' else "bear → bull  📈"
    conf_s  = f"连续{confirm_days}日确认" if confirmed else "单日信号（混合）"
    dev_pct = (spy_px / ma200_px - 1) * 100 if ma200_px else float('nan')
    W = 72
    border = "╔" + "═" * (W - 2) + "╗"
    foot   = "╚" + "═" * (W - 2) + "╝"

    def row(text):
        pad = W - 4 - _wlen(text)
        return "║  " + text + " " * max(pad, 0) + "  ║"

    print("\n" + border)
    print(row(f"⚡  制度切换  {arrow}"))
    print(row(f"   SPY={spy_px:.2f}  MA200={ma200_px:.2f}"
              f"  偏离={dev_pct:+.2f}%  {conf_s}"))
    print(row(f"   当前制度已变更，仓位将按{'防御' if to_r=='bear' else '进攻'}模式重新计算"))
    print(foot)

    # 追加 CSV 日志
    os.makedirs(HISTORY_DIR, exist_ok=True)
    write_header = not os.path.exists(_REGIME_LOG)
    with open(_REGIME_LOG, "a", encoding="utf-8") as f:
        if write_header:
            f.write("date,from_regime,to_regime,"
                    "spy_price,ma200,deviation_pct,confirmed\n")
        f.write(f"{datetime.now().strftime('%Y-%m-%d')},"
                f"{from_r},{to_r},"
                f"{spy_px:.2f},{ma200_px:.2f},"
                f"{dev_pct:.2f},{confirmed}\n")
    print(f"   切换记录已写入 {os.path.basename(_REGIME_LOG)}\n")


# ═══════════════════════════════════════════════════════════════════
#  主流程
# ═══════════════════════════════════════════════════════════════════

def run_v2(force_regime: str | None = None):
    rf_daily = RISK_FREE_RATE / 252
    today    = pd.Timestamp.today()

    print("═" * 80)
    print("  Futu Portfolio Optimizer V2 — 每日优化器")
    print(f"  TOP_N={TOP_N}  MAX_HOLDINGS={MAX_HOLDINGS}  "
          f"数据年限={DATA_YEARS}年  优化窗口={LOOKBACK_DAYS}天")
    print(f"  单票上限：主板{10}%  OTC{5}%  最小仓位{0.5}%")
    print("═" * 80)

    # 0. 加载上次结果
    prev_result = _load_last_v2()

    # 1. 获取成分股
    print("\n[1/5] 获取指数成分股...")
    tickers = get_universe()
    if UNIVERSE_SIZE > 0 and len(tickers) > UNIVERSE_SIZE:
        tickers = tickers[:UNIVERSE_SIZE]
    for t in FORCE_INCLUDE:
        if t not in tickers:
            tickers.append(t)

    # 2. 下载价格 + 成交量
    print(f"\n[2/5] 下载历史价格+成交量（{DATA_YEARS}年）...")
    price_df, volume_df = download_universe_prices(tickers)
    if price_df.empty:
        print("价格数据为空，请检查网络。")
        return

    # 补全 FORCE_INCLUDE
    missing = [t for t in FORCE_INCLUDE if t not in price_df.columns]
    if missing:
        end_   = pd.Timestamp.today()
        start_ = end_ - pd.Timedelta(days=int(DATA_YEARS * 365 * 1.1))
        try:
            raw = yf.download(missing, start=start_, end=end_,
                              auto_adjust=True, progress=False, threads=True)
            cl = (raw['Close'] if isinstance(raw.columns, pd.MultiIndex)
                  else raw[['Close']].rename(columns={'Close': missing[0]}))
            vo = (raw['Volume'] if isinstance(raw.columns, pd.MultiIndex)
                  else raw[['Volume']].rename(columns={'Volume': missing[0]}))
            cl.index = pd.to_datetime(cl.index).tz_localize(None)
            vo.index = pd.to_datetime(vo.index).tz_localize(None)
            price_df  = pd.concat([price_df, cl], axis=1)
            volume_df = pd.concat([volume_df, vo], axis=1)
        except Exception as e:
            print(f"  ⚠ 强制标的补全失败: {e}")

    print(f"  获取到 {price_df.shape[1]} 只股票 × {price_df.shape[0]} 天数据")
    validate_data_integrity(price_df, volume_df, "优化器数据")

    # ── 下载 VIX（用于四制度判断）────────────────────────────────
    vix_latest = float('nan')
    vix_series: pd.Series = pd.Series(dtype=float)
    try:
        end_   = pd.Timestamp.today()
        start_ = end_ - pd.Timedelta(days=int(DATA_YEARS * 365 * 1.1))
        vix_raw = yf.download("^VIX", start=start_, end=end_,
                               auto_adjust=False, progress=False)
        if not vix_raw.empty:
            _cl = (vix_raw["Close"] if "Close" in vix_raw.columns
                   else vix_raw.iloc[:, 0])
            if isinstance(_cl, pd.DataFrame):
                _cl = _cl.iloc[:, 0]
            _cl.index = pd.to_datetime(_cl.index).tz_localize(None)
            vix_series  = _cl.dropna()
            vix_latest  = float(vix_series.iloc[-1]) if len(vix_series) else float('nan')
            print(f"  VIX 最新值: {vix_latest:.1f}")
    except Exception as e:
        print(f"  ⚠ VIX 下载失败: {e}")

    # 3. 流动性过滤 + 三因子筛选
    print(f"\n[3/5] 流动性过滤 + 三因子筛选 TOP {TOP_N}...")
    top_codes, scores_df = screen_stocks_v2(price_df, volume_df, TOP_N, rf_daily)
    for t in FORCE_INCLUDE:
        if t in price_df.columns and t not in top_codes:
            top_codes.append(t)
    price_sel = price_df[top_codes].ffill().dropna(axis=1, thresh=MIN_DATA_DAYS)
    top_codes = price_sel.columns.tolist()
    print(f"  入选 {len(top_codes)} 只: "
          f"{', '.join(top_codes[:10])}{'...' if len(top_codes) > 10 else ''}")

    # 注入现金
    rng = np.random.default_rng(42)
    cash_rets = rf_daily + rng.normal(0, CASH_VOL, len(price_sel))
    price_sel = price_sel.copy()
    price_sel[CASH_COL] = 100.0 * np.cumprod(1.0 + cash_rets)
    top_codes = top_codes + [CASH_COL]

    # bfill：将近期上市/复牌股票的早期缺失价格反向填充为首个有效价格
    # 确保 pct_change().dropna() 只丢弃第一行，而非截断整段时间轴
    all_returns = price_sel.bfill().pct_change().dropna()
    opt_returns = all_returns.iloc[-LOOKBACK_DAYS:]

    # 4. 制度判断（四制度：bull_lv/bull_hv/bear_lv/bear_hv）
    spy_px    = float('nan')
    ma200_px  = float('nan')
    confirmed = True
    _valid_regimes = set(_REGIME_LABELS.keys())
    if force_regime in _valid_regimes:
        regime = force_regime
        if "SPY" in price_df.columns:
            spy_close = price_df["SPY"].dropna()
            spy_px    = float(spy_close.iloc[-1])
            ma200_px  = float(spy_close.tail(200).mean())
        vix_s = f"  VIX={vix_latest:.1f}" if not np.isnan(vix_latest) else ""
        print(f"\n[4/5] 制度判断: {_REGIME_LABELS.get(regime, regime)}{vix_s}"
              f"  ⚠ 强制覆盖（--{regime}）")
    elif "SPY" in price_df.columns:
        spy_close = price_df["SPY"].dropna()
        regime, spy_px, ma200_px, confirmed = get_regime_confirmed(
            spy_close, REGIME_CONFIRM_DAYS,
            vix_series=vix_series if len(vix_series) else None)
        conf_tag = "" if confirmed else "  （信号混合，取最新日）"
        vix_s = f"  VIX={vix_latest:.1f}" if not np.isnan(vix_latest) else ""
        print(f"\n[4/5] 制度判断: {_REGIME_LABELS.get(regime, regime)}"
              f"  SPY={spy_px:.2f}  MA200={ma200_px:.2f}{vix_s}"
              f"  偏离={spy_px/ma200_px-1:+.2%}{conf_tag}")
    else:
        regime = 'bull_lv' if not np.isnan(vix_latest) else 'bull'
        print(f"\n[4/5] 制度判断: {_REGIME_LABELS.get(regime, regime)}"
              f"  （无SPY数据，默认）")

    # ── 制度切换检测 ──────────────────────────────────────────────────
    # 使用 bull/bear 基础制度比较（忽略 lv/hv 后缀），避免 VIX 波动触发误报
    def _base_regime(r: str) -> str:
        return 'bull' if str(r).startswith('bull') else 'bear'

    prev_regime = prev_result.get("regime") if prev_result else None
    regime_switched = (prev_regime is not None
                       and _base_regime(prev_regime) != _base_regime(regime)
                       and force_regime is None)
    if regime_switched:
        _handle_regime_switch(prev_regime, regime, spy_px, ma200_px,
                              confirmed, REGIME_CONFIRM_DAYS)

    # 5. 12种策略优化
    print(f"\n[5/5] 运行 {len(STRATEGIES_V2)} 个策略...")
    all_weights: dict = {}
    tickers_list = list(opt_returns.columns)
    for name, fn in STRATEGIES_V2.items():
        try:
            w = fn(returns=opt_returns, rf_daily=rf_daily,
                   price_df=price_sel, tickers=tickers_list)
            w = trim_weights(w, MAX_HOLDINGS)
        except Exception as e:
            print(f"  ⚠ {name} 失败: {e}")
            n = opt_returns.shape[1]
            w = np.ones(n) / n
        # 集群集中度约束（黄金≤15%，OTC≤25%）
        all_weights[name] = apply_cluster_caps(w, tickers_list)

    # 综合评分（评估窗口在优化窗口之前，消除IS偏差）
    composite, scores_raw = _composite_score(all_weights, all_returns, rf_daily)

    # 制度自适应集成：全6策略 × regime boost → softmax → 混合仓位
    # 取代原有「Top3 softmax + 50:50 regime_overlay」两步方案
    final_w, ensemble_breakdown = apply_regime_boost(
        all_weights, composite, regime)

    # 集群压仓（混合后再执行一次，保证最终仓位满足约束）
    final_w = apply_cluster_caps(final_w, top_codes)

    # ── 改进2：动态风险目标 ───────────────────────────────────────
    final_w, realized_vol, vol_scale = apply_vol_target(
        final_w, all_returns, top_codes)

    # ── 改进3：回撤熔断 ───────────────────────────────────────────
    recent_pr  = pd.Series(
        all_returns[top_codes].iloc[-60:].values @ final_w)
    final_w, port_dd, cb_triggered = apply_drawdown_cb(
        final_w, recent_pr, top_codes)
    if cb_triggered:
        print(f"  ⚠ 回撤熔断触发！当前回撤={port_dd:.1%}（阈值{DD_THRESHOLD:.0%}）"
              f"  股票仓位已减半")

    # 成本估算
    prev_pos = prev_result.get("positions", {}) if prev_result else {}
    old_w    = np.array([prev_pos.get(t, 0.0) for t in top_codes])
    cost_bps = estimate_cost_bps(final_w, old_w, top_codes)

    # Top3 数据（取 ensemble_breakdown 中 blend_weight 最高的前3个策略）
    top3_names = [b["name"] for b in ensemble_breakdown[:3]]
    top3_data  = []
    for b in ensemble_breakdown[:3]:
        name = b["name"]
        w    = all_weights[name]
        top3_data.append({
            "name":         name,
            "weights":      w,
            "positions":    {top_codes[j]: round(float(w[j]), 6)
                             for j in range(len(top_codes)) if w[j] >= 0.001},
            "sharpe":       scores_raw[name]["平均夏普"],
            "drawdown":     scores_raw[name]["平均回撤"],
            "annual":       scores_raw[name]["平均年化"],
            "score":        composite[name],
            "boost":        b["boost"],
            "blend_weight": b["blend_weight"],
        })

    # 最终仓位字典
    final_positions = {
        top_codes[i]: round(float(final_w[i]), 6)
        for i in range(len(top_codes)) if final_w[i] >= 0.001
    }

    # 输出
    print_v2_output(
        final_w           = final_w,
        top_codes         = top_codes,
        composite         = composite,
        scores_raw        = scores_raw,
        regime            = regime,
        cost_bps          = cost_bps,
        top3_data         = top3_data,
        ensemble_breakdown= ensemble_breakdown,
        prev_result       = prev_result,
        vix_latest        = vix_latest,
        vol_scale         = vol_scale,
        realized_vol      = realized_vol,
        port_dd           = port_dd,
        cb_triggered      = cb_triggered,
    )

    # 保存
    saved = _save_v2(
        positions          = final_positions,
        scores_raw         = scores_raw,
        composite          = composite,
        top3_data          = top3_data,
        regime             = regime,
        cost_bps           = cost_bps,
        ensemble_breakdown = ensemble_breakdown,
        vix                = vix_latest,
        vol_scale          = vol_scale,
        port_drawdown      = port_dd,
        cb_triggered       = cb_triggered,
    )
    print(f"\n  结果已保存至 run_history_v2/{os.path.basename(saved)}")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Futu Portfolio Optimizer V2")
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--bear",    action="store_true", help="强制熊市（自动选低/高波子制度）")
    grp.add_argument("--bull",    action="store_true", help="强制牛市（自动选低/高波子制度）")
    grp.add_argument("--bear_lv", action="store_true", help="强制熊市低波")
    grp.add_argument("--bear_hv", action="store_true", help="强制熊市高波（极度防御）")
    grp.add_argument("--bull_lv", action="store_true", help="强制牛市低波（进攻）")
    grp.add_argument("--bull_hv", action="store_true", help="强制牛市高波（防守进攻）")
    args  = ap.parse_args()
    force = (
        "bear_lv" if args.bear_lv else
        "bear_hv" if args.bear_hv else
        "bull_lv" if args.bull_lv else
        "bull_hv" if args.bull_hv else
        "bear"    if args.bear    else
        "bull"    if args.bull    else None
    )
    run_v2(force_regime=force)
