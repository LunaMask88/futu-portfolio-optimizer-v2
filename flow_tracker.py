#!/usr/bin/env python3
"""
flow_tracker.py — 每日跨资产资金流向追踪

数据来源：
  日频：yfinance ETF totalAssets
        净流量 = ΔAUM − 价格涨幅 × 昨日AUM（剔除价格效应，还原真实申赎）
  周频：CFTC 金融期货持仓报告（COT Disaggregated Financial Futures）

缓存文件（本机）：
  flow_aum_cache.json  — 近6日 AUM 滚动窗口
  flow_cot_cache.json  — COT 上次数据（网络失败时备用）

输出：/tmp/flows_data.json
"""

import csv, io, json, os, sys, time, zipfile, datetime
import urllib.request
import yfinance as yf

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
AUM_CACHE  = os.path.join(SCRIPT_DIR, 'flow_aum_cache.json')
COT_CACHE  = os.path.join(SCRIPT_DIR, 'flow_cot_cache.json')
OUTPUT     = '/tmp/flows_data.json'
TODAY      = datetime.date.today().isoformat()

# ─── ETF 追踪列表 ──────────────────────────────────────────────────────────────
ETF_CLASSES = {
    'US Equity': ['SPY', 'QQQ', 'IWM'],
    'Bonds':     ['TLT', 'AGG', 'HYG'],
    'Gold':      ['GLD', 'IAU'],
    'Oil':       ['USO', 'XLE'],
    'Europe':    ['VGK'],
    'Japan':     ['EWJ'],
    'China':     ['MCHI', 'FXI'],
    'EM ex-CN':  ['INDA', 'EWZ', 'EWT', 'EWY'],
    'USD':       ['UUP'],
    'Crypto':    ['IBIT', 'GBTC'],
}
ALL_TICKERS = [t for tickers in ETF_CLASSES.values() for t in tickers]

# ─── COT 合约映射 ──────────────────────────────────────────────────────────────
# source='fin'  → fut_fin_txt_{year}.zip   (股指/利率/外汇)
# source='comm' → fut_disagg_txt_{year}.zip (商品: 黄金/原油)
COT_CONTRACTS = [
    {'key': 'E-MINI S&P 500',             'name': 'S&P 500',         'asset_class': 'US Equity', 'source': 'fin'},
    {'key': 'NASDAQ-100 Consolidated',    'name': 'Nasdaq 100',      'asset_class': 'US Equity', 'source': 'fin'},
    {'key': 'UST 10Y NOTE',               'name': '10-Year Treasury','asset_class': 'Bonds',     'source': 'fin'},
    {'key': 'GOLD - COMMODITY EXCHANGE',  'name': 'Gold',            'asset_class': 'Gold',      'source': 'comm'},
    {'key': 'CRUDE OIL, LIGHT SWEET-WTI', 'name': 'Crude Oil',       'asset_class': 'Oil',       'source': 'comm'},
    {'key': 'EURO FX',                    'name': 'Euro/USD',        'asset_class': 'USD',       'source': 'fin'},
    {'key': 'BITCOIN',                    'name': 'Bitcoin (CME)',   'asset_class': 'Crypto',    'source': 'fin'},
]

# ─── COT 名义价值乘数 ───────────────────────────────────────────────────────────
# notional($) = net_long × multiplier × price
# Treasury: price 是期货报价（占面值%），需 /100 × 100_000
COT_NOTIONAL = {
    'S&P 500':          {'ticker': 'ES=F',      'multiplier': 50},
    'Nasdaq 100':       {'ticker': 'NQ=F',      'multiplier': 20},
    '10-Year Treasury': {'ticker': 'ZN=F',      'multiplier': 100_000, 'pct_price': True},
    'Gold':             {'ticker': 'GC=F',      'multiplier': 100},
    'Crude Oil':        {'ticker': 'CL=F',      'multiplier': 1_000},
    'Euro/USD':         {'ticker': 'EURUSD=X',  'multiplier': 125_000},
    'Bitcoin (CME)':    {'ticker': 'BTC-USD',   'multiplier': 5},
}

def fetch_cot_prices():
    """拉取各合约标的现价，返回 {name: price}"""
    prices = {}
    for name, cfg in COT_NOTIONAL.items():
        try:
            hist = yf.Ticker(cfg['ticker']).history(period='3d', interval='1d')
            if hist.empty:
                continue
            price = float(hist['Close'].dropna().iloc[-1])
            if cfg.get('pct_price'):   # Treasury: 报价是面值的百分比
                price = price / 100
            prices[name] = price
            print(f'  [COT价格] {name}: {price:.2f}', flush=True)
        except Exception as e:
            print(f'  [COT价格] {name} 获取失败: {e}', flush=True)
    return prices

# ─── 工具 ──────────────────────────────────────────────────────────────────────
def load_json(path, default=None):
    if os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except Exception:
            pass
    return {} if default is None else default

def save_json(path, data):
    with open(path, 'w') as f:
        json.dump(data, f, indent=2)

def fmt_mn(v):
    """美元 → 百万美元，保留1位小数"""
    return round(float(v) / 1_000_000, 1) if v else 0.0

def _col(row, *keys):
    """容忍字段名中连字符/下划线变体"""
    for k in keys:
        if k in row and row[k].strip():
            return row[k].strip()
        alt = k.replace('-', '_')
        if alt in row and row[alt].strip():
            return row[alt].strip()
    return '0'

# ─── ETF 净流量 ────────────────────────────────────────────────────────────────
def fetch_etf_flows():
    aum_cache = load_json(AUM_CACHE)   # { ticker: [aum_oldest, ..., aum_newest] }
    results   = {}

    for ticker in ALL_TICKERS:
        try:
            t    = yf.Ticker(ticker)
            info = t.info or {}
            aum  = info.get('totalAssets') or info.get('netAssets') or 0
            if aum < 1_000_000:
                print(f'  [ETF] {ticker}: AUM={aum} 太小或缺失，跳过', flush=True)
                continue

            hist = t.history(period='12d', interval='1d')
            if len(hist) < 2:
                print(f'  [ETF] {ticker}: 历史不足，跳过', flush=True)
                continue

            closes   = hist['Close'].dropna().values
            daily_ret = float(closes[-1] / closes[-2] - 1)

            prev_list = aum_cache.get(ticker, [])
            prev_aum  = prev_list[-1] if prev_list else None

            # 1日净流量
            flow_1d = fmt_mn(aum - prev_aum * (1 + daily_ret)) if prev_aum else 0.0

            # 5日净流量（需要 ≥5 个历史 AUM + 5个日收益）
            if len(prev_list) >= 5 and len(closes) >= 6:
                aum_5d_ago = prev_list[-5]
                cum_ret_5d = float(closes[-1] / closes[-6] - 1) if len(closes) >= 6 else 0.0
                flow_5d = fmt_mn(aum - aum_5d_ago * (1 + cum_ret_5d))
                flow_5d_reliable = True
            else:
                flow_5d = flow_1d
                flow_5d_reliable = False

            # 更新滚动窗口（保留最近6个）
            aum_cache[ticker] = (prev_list + [aum])[-6:]

            results[ticker] = {
                'ticker':          ticker,
                'aum_bn':          round(aum / 1e9, 2),
                'flow_1d_mn':      flow_1d,
                'flow_5d_mn':      flow_5d,
                'flow_5d_reliable': flow_5d_reliable,
                'pct_change_1d':   round(daily_ret, 4),
            }
            print(f'  [ETF] {ticker}: AUM={aum/1e9:.1f}B  1d={flow_1d:+.0f}M  5d={flow_5d:+.0f}M', flush=True)

        except Exception as e:
            print(f'  [ETF] {ticker} 异常: {e}', flush=True)

    save_json(AUM_CACHE, aum_cache)
    return results


def build_asset_classes(etf_results):
    classes = []
    for cls_name, tickers in ETF_CLASSES.items():
        etfs    = [etf_results[t] for t in tickers if t in etf_results]
        flow_1d = round(sum(e['flow_1d_mn'] for e in etfs), 1)
        flow_5d = round(sum(e['flow_5d_mn'] for e in etfs), 1)
        flow_5d_reliable = all(e.get('flow_5d_reliable', True) for e in etfs)
        classes.append({
            'name':             cls_name,
            'etfs':             etfs,
            'flow_1d_mn':       flow_1d,
            'flow_5d_mn':       flow_5d,
            'flow_5d_reliable': flow_5d_reliable,
            'direction_1d': 'inflow' if flow_1d > 0 else ('outflow' if flow_1d < 0 else 'flat'),
            'direction_5d': 'inflow' if flow_5d > 0 else ('outflow' if flow_5d < 0 else 'flat'),
        })
    return classes


# ─── COT 数据 ──────────────────────────────────────────────────────────────────
def _download_cot_rows(url):
    """下载 CFTC ZIP → 返回 CSV 行列表，失败返回 []"""
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        raw = urllib.request.urlopen(req, timeout=60).read()
        zf  = zipfile.ZipFile(io.BytesIO(raw))
        csv_name = next((n for n in zf.namelist() if n.lower().endswith(('.txt', '.csv'))), None)
        if not csv_name:
            return []
        lines = zf.read(csv_name).decode('latin-1').splitlines()
        reader = csv.DictReader(lines)
        rows   = list(reader)
        rows.sort(key=lambda r: r.get('Report_Date_as_YYYY-MM-DD', ''), reverse=True)
        return rows
    except Exception as e:
        print(f'  [COT] 下载失败 {url}: {e}', flush=True)
        return []


def fetch_cot_data():
    # Asset Manager = 养老金/共同基金等大机构净多空（Long - Short）
    year      = datetime.date.today().year
    cot_cache = load_json(COT_CACHE, {})

    def _int(row, key):
        try:
            return int(row.get(key, '0').strip() or 0)
        except ValueError:
            return 0

    try:
        fin_rows  = _download_cot_rows(f'https://www.cftc.gov/files/dea/history/fut_fin_txt_{year}.zip')
        comm_rows = _download_cot_rows(f'https://www.cftc.gov/files/dea/history/fut_disagg_txt_{year}.zip')
        cot_prices = fetch_cot_prices()

        # 从两份报告的最新一行取报告日期
        as_of = (fin_rows[0].get('Report_Date_as_YYYY-MM-DD', '') if fin_rows else '')

        contracts = []
        for cfg in COT_CONTRACTS:
            rows = fin_rows if cfg['source'] == 'fin' else comm_rows
            matches = [r for r in rows
                       if cfg['key'].upper() in r.get('Market_and_Exchange_Names', '').upper()]
            if not matches:
                print(f"  [COT] 未找到: {cfg['key']}", flush=True)
                continue

            latest = matches[0]
            prev   = matches[1] if len(matches) > 1 else None

            try:
                # 金融期货用 Asset_Mgr（大机构）；商品期货用 Managed_Money（对冲基金）
                if cfg['source'] == 'fin':
                    long_col, short_col = 'Asset_Mgr_Positions_Long_All', 'Asset_Mgr_Positions_Short_All'
                else:
                    long_col, short_col = 'M_Money_Positions_Long_All', 'M_Money_Positions_Short_All'

                nl  = _int(latest, long_col)
                ns  = _int(latest, short_col)
                net = nl - ns

                if prev:
                    prev_net = _int(prev, long_col) - _int(prev, short_col)
                else:
                    prev_net = cot_cache.get(cfg['name'], {}).get('net_long', net)

                change     = net - prev_net
                change_pct = round(change / abs(prev_net) * 100, 1) if prev_net else 0.0

                # 计算名义价值（十亿美元）
                notional_bn = None
                ncfg = COT_NOTIONAL.get(cfg['name'])
                if ncfg and cfg['name'] in cot_prices:
                    notional_bn = round(net * ncfg['multiplier'] * cot_prices[cfg['name']] / 1e9, 1)

                contracts.append({
                    'name':          cfg['name'],
                    'asset_class':   cfg['asset_class'],
                    'net_long':      net,
                    'prev_net_long': prev_net,
                    'change':        change,
                    'change_pct':    change_pct,
                    'notional_bn':   notional_bn,
                })
                print(f'  [COT] {cfg["name"]}: net={net:+,d}  chg={change:+,d} ({change_pct:+.1f}%)', flush=True)
            except Exception as e:
                print(f'  [COT] {cfg["name"]} 解析异常: {e}', flush=True)

        result = {'as_of': as_of, 'contracts': contracts}

        # 更新缓存
        for c in contracts:
            cot_cache[c['name']] = {'net_long': c['net_long'], 'as_of': as_of}
        cot_cache['_as_of'] = as_of
        save_json(COT_CACHE, cot_cache)
        return result

    except Exception as e:
        print(f'  [COT] 下载/解析失败: {e}，尝试使用缓存', flush=True)
        if cot_cache:
            contracts = []
            for cfg in COT_CONTRACTS:
                c = cot_cache.get(cfg['name'])
                if c:
                    contracts.append({
                        'name':          cfg['name'],
                        'asset_class':   cfg['asset_class'],
                        'net_long':      c['net_long'],
                        'prev_net_long': c['net_long'],
                        'change':        0,
                        'change_pct':    0.0,
                    })
            return {'as_of': cot_cache.get('_as_of', ''), 'contracts': contracts, 'cached': True}
        return {'as_of': '', 'contracts': [], 'error': str(e)}


# ─── 主程序 ────────────────────────────────────────────────────────────────────
def main():
    print(f'[资金流向] 开始  {TODAY}', flush=True)
    t0 = time.time()

    etf_results   = fetch_etf_flows()
    asset_classes = build_asset_classes(etf_results)
    cot_data      = fetch_cot_data()

    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()

    output = {
        'ok':   True,
        'date': TODAY,
        'daily': {
            'as_of':         yesterday,
            'asset_classes': asset_classes,
        },
        'weekly_cot': cot_data,
    }

    with open(OUTPUT, 'w') as f:
        json.dump(output, f, indent=2)

    n_etf = len(etf_results)
    n_cot = len(cot_data.get('contracts', []))
    print(f'[资金流向] 完成  ETF:{n_etf}只  COT:{n_cot}合约  耗时:{time.time()-t0:.1f}s  输出:{OUTPUT}', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
