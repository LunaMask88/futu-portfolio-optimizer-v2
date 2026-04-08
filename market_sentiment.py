#!/usr/bin/env python3
"""
market_sentiment.py — 每日市场情绪综合评分 (0-100)

六个分项指标（全部来自 yfinance，无需额外 API）：
  1. VIX 水平        (25%)  — 恐慌指数绝对值
  2. VIX 期限结构     (15%)  — VIX/VIX3M 比率（backwardation=恐慌）
  3. 风险偏好         (15%)  — HYG/AGG 比率 z-score
  4. 避险需求         (15%)  — GLD/SPY 比率 z-score（反向）
  5. 市场动量         (15%)  — SPY vs 125日均线偏离
  6. 市场广度         (15%)  — 板块 ETF 在50日均线上方比例

输出：/tmp/sentiment_data.json
缓存：sentiment_history.json（30天历史）
"""

import json, os, sys, time, datetime
import numpy as np
import yfinance as yf

SCRIPT_DIR   = os.path.dirname(os.path.abspath(__file__))
HISTORY_FILE = os.path.join(SCRIPT_DIR, 'sentiment_history.json')
OUTPUT       = '/tmp/sentiment_data.json'
TODAY        = datetime.date.today().isoformat()

SECTOR_ETFS = ['XLK', 'XLF', 'XLV', 'XLY', 'XLP', 'XLE', 'XLI', 'XLU', 'XLC']

# ─── 工具函数 ────────────────────────────────────────────────────────────────────

def load_json(path, default=None):
    if os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except Exception:
            pass
    return [] if default is None else default

def save_json(path, data):
    with open(path, 'w') as f:
        json.dump(data, f, indent=2)

def clamp(v, lo=0, hi=100):
    return max(lo, min(hi, v))

def get_closes(ticker, period='6mo'):
    """获取收盘价 Series，失败返回 None"""
    try:
        hist = yf.Ticker(ticker).history(period=period, interval='1d')
        if hist.empty:
            return None
        return hist['Close'].dropna()
    except Exception as e:
        print(f'  [情绪] {ticker} 获取失败: {e}', flush=True)
        return None

def zscore_last(series, window=20):
    """计算最后一个值的 z-score（相对于最近 window 日）"""
    if len(series) < window:
        return 0.0
    tail = series.iloc[-window:]
    mu   = tail.mean()
    std  = tail.std()
    if std < 1e-10:
        return 0.0
    return float((tail.iloc[-1] - mu) / std)

# ─── 分项评分函数 ────────────────────────────────────────────────────────────────

def score_vix_level(vix_close):
    """VIX ≤12 → 100（极度贪婪），≥35 → 0（极度恐慌），线性插值"""
    return clamp((35 - vix_close) / (35 - 12) * 100)

def score_vix_term(vix, vix3m):
    """VIX/VIX3M ratio: <0.9 → 100 (contango=乐观), >1.05 → 0 (backwardation=恐慌)"""
    ratio = vix / vix3m if vix3m > 0 else 1.0
    return clamp((1.05 - ratio) / (1.05 - 0.9) * 100)

def score_risk_appetite(z):
    """HYG/AGG z-score: z>1 → 85, z<-1 → 15, 线性"""
    return clamp(50 + z * 35, 15, 85)

def score_safe_haven(z):
    """GLD/SPY z-score: z>1 → 15（避险强=恐慌）, z<-1 → 85, 反向"""
    return clamp(50 - z * 35, 15, 85)

def score_momentum(spy_closes):
    """SPY vs 125日均线偏离%: >5% → 90, <-5% → 10, 线性"""
    if len(spy_closes) < 125:
        return 50  # 数据不足，给中性
    ma125  = spy_closes.iloc[-125:].mean()
    last   = float(spy_closes.iloc[-1])
    pct    = (last / ma125 - 1) * 100  # 偏离百分比
    return clamp(50 + pct * 8, 10, 90)

def score_breadth(sector_data):
    """9个板块ETF中，收盘价在50日均线上方的比例 → 0/9=10, 9/9=90"""
    above = 0
    total = 0
    for closes in sector_data:
        if closes is None or len(closes) < 50:
            continue
        total += 1
        ma50 = closes.iloc[-50:].mean()
        if float(closes.iloc[-1]) > ma50:
            above += 1
    if total == 0:
        return 50
    ratio = above / total
    return clamp(10 + ratio * 80, 10, 90)

# ─── 分类标签 ────────────────────────────────────────────────────────────────────

def classify(score):
    if score < 20:   return 'extreme_fear'
    if score < 40:   return 'fear'
    if score < 60:   return 'neutral'
    if score < 80:   return 'greed'
    return 'extreme_greed'

LABEL_CN = {
    'extreme_fear':  '极度恐慌',
    'fear':          '恐慌',
    'neutral':       '中性',
    'greed':         '贪婪',
    'extreme_greed': '极度贪婪',
}

# ─── 主程序 ──────────────────────────────────────────────────────────────────────

def main():
    print(f'[市场情绪] 开始  {TODAY}', flush=True)
    t0 = time.time()

    # ── 1. 拉取数据 ──────────────────────────────────────────
    print('  [情绪] 拉取 VIX / VIX3M ...', flush=True)
    vix_closes   = get_closes('^VIX', '3mo')
    vix3m_closes = get_closes('^VIX3M', '3mo')

    print('  [情绪] 拉取 HYG / AGG ...', flush=True)
    hyg_closes = get_closes('HYG', '3mo')
    agg_closes = get_closes('AGG', '3mo')

    print('  [情绪] 拉取 GLD / SPY ...', flush=True)
    gld_closes = get_closes('GLD', '9mo')
    spy_closes = get_closes('SPY', '9mo')

    print('  [情绪] 拉取板块 ETF ...', flush=True)
    sector_data = [get_closes(t, '3mo') for t in SECTOR_ETFS]

    # ── 2. 计算分项 ──────────────────────────────────────────
    components = []

    # 2a. VIX 水平
    if vix_closes is not None and len(vix_closes) > 0:
        vix_last = float(vix_closes.iloc[-1])
        s = score_vix_level(vix_last)
        components.append({'name': 'vix_level', 'score': round(s, 1), 'raw': round(vix_last, 2),
                          'detail': f'VIX={vix_last:.1f}', 'weight': 0.25})
        print(f'  [情绪] VIX水平: {vix_last:.1f} → {s:.0f}/100', flush=True)
    else:
        print('  [情绪] VIX 数据缺失，跳过', flush=True)

    # 2b. VIX 期限结构
    if vix_closes is not None and vix3m_closes is not None and len(vix_closes) > 0 and len(vix3m_closes) > 0:
        vix_last  = float(vix_closes.iloc[-1])
        vix3m_last = float(vix3m_closes.iloc[-1])
        ratio = vix_last / vix3m_last if vix3m_last > 0 else 1.0
        s = score_vix_term(vix_last, vix3m_last)
        components.append({'name': 'vix_term', 'score': round(s, 1), 'raw': round(ratio, 3),
                          'detail': f'VIX/VIX3M={ratio:.3f}', 'weight': 0.15})
        print(f'  [情绪] VIX期限: {ratio:.3f} → {s:.0f}/100', flush=True)
    else:
        print('  [情绪] VIX3M 数据缺失，跳过', flush=True)

    # 2c. 风险偏好 (HYG/AGG)
    if hyg_closes is not None and agg_closes is not None and len(hyg_closes) >= 20 and len(agg_closes) >= 20:
        # 对齐日期
        common_idx = hyg_closes.index.intersection(agg_closes.index)
        if len(common_idx) >= 20:
            ratio_series = hyg_closes[common_idx] / agg_closes[common_idx]
            z = zscore_last(ratio_series, 20)
            s = score_risk_appetite(z)
            components.append({'name': 'risk_appetite', 'score': round(s, 1), 'raw': round(z, 2),
                              'detail': f'HYG/AGG z={z:+.2f}', 'weight': 0.15})
            print(f'  [情绪] 风险偏好: z={z:+.2f} → {s:.0f}/100', flush=True)
    else:
        print('  [情绪] HYG/AGG 数据不足，跳过', flush=True)

    # 2d. 避险需求 (GLD/SPY)
    if gld_closes is not None and spy_closes is not None and len(gld_closes) >= 20 and len(spy_closes) >= 20:
        common_idx = gld_closes.index.intersection(spy_closes.index)
        if len(common_idx) >= 20:
            ratio_series = gld_closes[common_idx] / spy_closes[common_idx]
            z = zscore_last(ratio_series, 20)
            s = score_safe_haven(z)
            components.append({'name': 'safe_haven', 'score': round(s, 1), 'raw': round(z, 2),
                              'detail': f'GLD/SPY z={z:+.2f}', 'weight': 0.15})
            print(f'  [情绪] 避险需求: z={z:+.2f} → {s:.0f}/100', flush=True)
    else:
        print('  [情绪] GLD/SPY 数据不足，跳过', flush=True)

    # 2e. 市场动量 (SPY vs MA125)
    if spy_closes is not None and len(spy_closes) >= 125:
        s = score_momentum(spy_closes)
        ma125 = spy_closes.iloc[-125:].mean()
        pct = (float(spy_closes.iloc[-1]) / ma125 - 1) * 100
        components.append({'name': 'momentum', 'score': round(s, 1), 'raw': round(pct, 2),
                          'detail': f'SPY vs MA125 {pct:+.1f}%', 'weight': 0.15})
        print(f'  [情绪] 市场动量: {pct:+.1f}% → {s:.0f}/100', flush=True)
    else:
        print('  [情绪] SPY 数据不足125日，跳过动量', flush=True)

    # 2f. 市场广度
    valid_sectors = [s for s in sector_data if s is not None and len(s) >= 50]
    if valid_sectors:
        s = score_breadth(sector_data)
        above = sum(1 for c in valid_sectors if float(c.iloc[-1]) > c.iloc[-50:].mean())
        total = len(valid_sectors)
        components.append({'name': 'breadth', 'score': round(s, 1), 'raw': above,
                          'detail': f'{above}/{total} sectors above MA50', 'weight': 0.15})
        print(f'  [情绪] 市场广度: {above}/{total} → {s:.0f}/100', flush=True)
    else:
        print('  [情绪] 板块ETF数据不足，跳过广度', flush=True)

    # ── 3. 综合评分 ──────────────────────────────────────────
    if not components:
        print('[市场情绪] 所有指标获取失败，写入 ok=false', flush=True)
        save_json(OUTPUT, {'ok': False, 'error': 'all_indicators_failed', 'date': TODAY})
        return 1

    # 重新归一化权重（某些分项可能缺失）
    total_weight = sum(c['weight'] for c in components)
    composite = sum(c['score'] * c['weight'] for c in components) / total_weight
    composite = round(clamp(composite), 1)
    label = classify(composite)

    print(f'  [情绪] 综合: {composite}/100 → {LABEL_CN[label]} ({len(components)}/{6} 指标可用)', flush=True)

    # ── 4. 更新历史 ──────────────────────────────────────────
    history = load_json(HISTORY_FILE, [])
    # 去重（同一天只保留最新）
    history = [h for h in history if h.get('date') != TODAY]
    history.append({
        'date': TODAY,
        'score': composite,
        'label': label,
        'components': {c['name']: c['score'] for c in components},
    })
    # 保留最近30天
    history = history[-30:]
    save_json(HISTORY_FILE, history)

    # ── 5. 输出 ──────────────────────────────────────────────
    # 清理输出中的 weight 字段
    out_components = [{k: v for k, v in c.items() if k != 'weight'} for c in components]

    output = {
        'ok':         True,
        'date':       TODAY,
        'score':      composite,
        'label':      label,
        'label_cn':   LABEL_CN[label],
        'components': out_components,
        'history':    [{'date': h['date'], 'score': h['score']} for h in history],
    }
    save_json(OUTPUT, output)

    elapsed = time.time() - t0
    print(f'[市场情绪] 完成  分数:{composite}  {LABEL_CN[label]}  '
          f'{len(components)}/6指标  耗时:{elapsed:.1f}s  输出:{OUTPUT}', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
