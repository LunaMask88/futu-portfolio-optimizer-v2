"""
Futu Portfolio Optimizer V2 — 数据管道
========================================
复用 V1 的 get_universe / download_universe_prices 逻辑
新增：Volume 下载、流动性过滤、screen_stocks_v2、get_fixed_pool
"""

import os
import re
import json
import time
import numpy as np
import pandas as pd
import yfinance as yf
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

from config_v2 import (
    _BASE, CACHE_FILE, TICKER_CACHE_FILE, HK_TICKER_CACHE_FILE,
    DATA_YEARS, BATCH_SIZE, UNIVERSE_SIZE,
    TICKER_CACHE_DAYS, CACHE_MAX_HOURS, MARKET_CAP_MIN, HK_MARKET_CAP_MIN,
    MIN_DATA_DAYS, PRED_WINDOW, FORCE_INCLUDE,
    MIN_ADV_USD, MIN_ADV_HKD, HK_ZERO_VOL_MAX, TOP_N, OTC_TICKERS,
    FORCE_EXCLUDE,
    QUALITY_CACHE_DAYS, QUALITY_CACHE_FILE,
    CROWD_CACHE_FILE, CROWD_CACHE_DAYS,
)

# ── 内置备用列表（Screener 不可用时回退）────────────────────────────
_FALLBACK = [
    'AAPL','MSFT','NVDA','AMZN','META','TSLA','GOOGL','GOOG','AVGO','COST',
    'NFLX','TMUS','AMD','PEP','LIN','CSCO','ADBE','TXN','AMGN','INTU',
    'QCOM','ISRG','CMCSA','AMAT','BKNG','HON','VRTX','MU','PANW','ADP',
    'ADI','GILD','REGN','LRCX','KLAC','SNPS','CDNS','MELI','ABNB','MAR',
    'CSX','FTNT','ORLY','PYPL','MRVL','ROP','CPRT','NXPI','PCAR','WDAY',
    'ROST','DDOG','IDXX','MCHP','PAYX','ODFL','FAST','CTSH','VRSK','TEAM',
    'CRWD','DXCM','EA','MRNA','TTD','ZS','ANSS','CDW',
    'JPM','BAC','WFC','GS','MS','C','BLK','SCHW','AXP','COF','USB','PNC',
    'TFC','SPGI','MCO','JNJ','UNH','LLY','PFE','ABBV','MRK','TMO','ABT',
    'DHR','BSX','SYK','MDT','ELV','CI','CVS','WMT','HD','MCD','NKE','TGT',
    'LOW','TJX','HLT','YUM','CMG','XOM','CVX','COP','EOG','SLB','MPC',
    'PSX','VLO','OXY','DVN','GE','CAT','RTX','DE','BA','LMT','NOC','GD',
    'FDX','UPS','UNP','ETN','EMR','PH','IBM','ORCL','ACN','INTC','DELL',
    'VZ','T','DIS','APD','SHW','FCX','NEM','ALB','PPG','ECL',
    'AMT','PLD','CCI','EQIX','PSA','NEE','DUK','SO','PG','KO','PM','MO',
]

# ── 港股内置备用列表（市值远超 HKD 100亿，Screener 不可用时回退）────────────
_HK_FALLBACK = [
    # 科技/互联网
    '0700.HK', '9988.HK', '3690.HK', '9618.HK', '9999.HK',  # 腾讯/阿里/美团/京东/网易
    '9626.HK', '6690.HK',                                      # B站/海尔智家
    # 金融
    '0005.HK', '0939.HK', '1398.HK', '3988.HK', '0388.HK',  # 汇丰/建行/工行/中行/港交所
    '2318.HK', '1299.HK', '2628.HK',                          # 平安/友邦/中国人寿
    # 消费/零售
    '9961.HK', '1044.HK', '6862.HK', '2020.HK', '0291.HK',  # 携程/恒安/海底捞/安踏/华润啤
    # 电信/基建
    '0941.HK', '0762.HK', '0728.HK',                          # 中国移动/联通/电信
    # 能源/资源
    '0883.HK', '0857.HK', '0386.HK',                          # 中海油/中石油/中石化
    # 地产
    '0016.HK', '0001.HK', '0012.HK',                          # 新鸿基/长和/恒基兆业
    # 医药/生物
    '2269.HK', '1177.HK',                                      # 药明生物/中国生物制药
    # 汽车/新能源
    '9868.HK', '2015.HK', '0175.HK', '1211.HK',              # 小鹏/理想/吉利/比亚迪
    # 科技硬件
    '1810.HK', '0992.HK',                                      # 小米/联想
]

# ═══════════════════════════════════════════════════════════════════
#  1. 获取大市值美股列表（与 V1 相同逻辑）
# ═══════════════════════════════════════════════════════════════════

def _screener_fetch() -> list:
    query = yf.EquityQuery('and', [
        yf.EquityQuery('eq', ['region', 'us']),
        yf.EquityQuery('gt', ['intradaymarketcap', MARKET_CAP_MIN]),
    ])
    all_symbols = []
    offset = 0
    page_size = 250
    while True:
        resp   = yf.screen(query, offset=offset, size=page_size,
                           sortField='intradaymarketcap', sortAsc=False)
        quotes = resp.get('quotes', [])
        if not quotes:
            break
        batch = [q['symbol'] for q in quotes if q.get('symbol')]
        all_symbols.extend(batch)
        print(f"    第 {offset // page_size + 1} 页  累计 {len(all_symbols)} 只...",
              end="\r", flush=True)
        if len(quotes) < page_size:
            break
        offset += page_size
        time.sleep(0.3)
    print()
    return [s for s in dict.fromkeys(all_symbols) if re.match(r'^[A-Z]{1,5}$', s)]


def get_universe() -> list:
    """返回大市值美股 ticker 列表（优先本地缓存 → Screener → 备用）"""
    if os.path.exists(TICKER_CACHE_FILE):
        age = datetime.now() - datetime.fromtimestamp(
            os.path.getmtime(TICKER_CACHE_FILE))
        if age < timedelta(days=TICKER_CACHE_DAYS):
            with open(TICKER_CACHE_FILE, encoding="utf-8") as f:
                tickers = json.load(f)
            print(f"  读取 ticker 缓存: {len(tickers)} 只"
                  f"（{int(age.total_seconds()//3600)} 小时前更新）")
            return tickers

    print(f"  通过 yfinance Screener 获取美股（市值 > "
          f"{MARKET_CAP_MIN/1e9:.0f}B USD）...")
    try:
        tickers = _screener_fetch()
        if tickers:
            with open(TICKER_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(tickers, f)
            print(f"  共获取 {len(tickers)} 只，已缓存")
            return tickers
    except Exception as e:
        print(f"  ⚠ Screener 失败: {e}")

    print(f"  使用内置备用列表（{len(_FALLBACK)} 只）")
    return list(dict.fromkeys(_FALLBACK))


# ═══════════════════════════════════════════════════════════════════
#  1b. 获取大市值港股列表
# ═══════════════════════════════════════════════════════════════════

def _hk_screener_fetch() -> list:
    """通过 yfinance EquityQuery 筛选港股（市值 > HKD 100亿）。"""
    query = yf.EquityQuery('and', [
        yf.EquityQuery('eq', ['region', 'hk']),
        yf.EquityQuery('gt', ['intradaymarketcap', HK_MARKET_CAP_MIN]),
    ])
    all_symbols = []
    offset      = 0
    page_size   = 250
    while True:
        resp   = yf.screen(query, offset=offset, size=page_size,
                           sortField='intradaymarketcap', sortAsc=False)
        quotes = resp.get('quotes', [])
        if not quotes:
            break
        batch = [q['symbol'] for q in quotes if q.get('symbol')]
        all_symbols.extend(batch)
        print(f"    港股第 {offset // page_size + 1} 页  累计 {len(all_symbols)} 只...",
              end="\r", flush=True)
        if len(quotes) < page_size:
            break
        offset += page_size
        time.sleep(0.3)
    print()
    # 只保留 4位数字.HK 格式（港股标准格式）
    return [s for s in dict.fromkeys(all_symbols)
            if re.match(r'^\d{4}\.HK$', s)]


def get_hk_universe() -> list:
    """返回大市值港股 ticker 列表（优先本地缓存 → Screener → 备用）。"""
    if os.path.exists(HK_TICKER_CACHE_FILE):
        age = datetime.now() - datetime.fromtimestamp(
            os.path.getmtime(HK_TICKER_CACHE_FILE))
        if age < timedelta(days=TICKER_CACHE_DAYS):
            with open(HK_TICKER_CACHE_FILE, encoding="utf-8") as f:
                tickers = json.load(f)
            print(f"  读取港股 ticker 缓存: {len(tickers)} 只"
                  f"（{int(age.total_seconds() // 3600)} 小时前更新）")
            return tickers

    print(f"  通过 yfinance Screener 获取港股"
          f"（市值 > HKD {HK_MARKET_CAP_MIN / 1e8:.0f}亿）...")
    try:
        tickers = _hk_screener_fetch()
        if tickers:
            with open(HK_TICKER_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(tickers, f)
            print(f"  共获取 {len(tickers)} 只港股，已缓存")
            return tickers
    except Exception as e:
        print(f"  ⚠ 港股 Screener 失败: {e}")

    print(f"  使用港股内置备用列表（{len(_HK_FALLBACK)} 只）")
    return list(dict.fromkeys(_HK_FALLBACK))


# ═══════════════════════════════════════════════════════════════════
#  2. 批量价格+成交量下载（带本地缓存）
# ═══════════════════════════════════════════════════════════════════

_VOLUME_CACHE = CACHE_FILE.replace(".csv", "_volume.csv")


def _cache_valid() -> bool:
    if not os.path.exists(CACHE_FILE):
        return False
    age = datetime.now() - datetime.fromtimestamp(os.path.getmtime(CACHE_FILE))
    return age < timedelta(hours=CACHE_MAX_HOURS)


def _init_yf_cache() -> None:
    """将 yfinance SQLite 缓存重定向到当日专属临时目录。
    避免多线程并发写同一个 SQLite 文件导致 OperationalError。
    每天首次调用时建好目录并完成重定向，幂等。
    """
    tmp_dir = os.path.join("/tmp", f"yf-cache-{datetime.now().strftime('%Y%m%d')}")
    os.makedirs(tmp_dir, exist_ok=True)
    try:
        yf.set_tz_cache_location(tmp_dir)
    except Exception:
        pass


def _download_batch(tickers_: list) -> tuple:
    """下载一批 ticker 的价格+成交量，返回 (price_df, volume_df)。"""
    _init_yf_cache()
    end_   = pd.Timestamp.today()
    start_ = end_ - pd.Timedelta(days=int(DATA_YEARS * 365 * 1.1))
    n_b    = (len(tickers_) + BATCH_SIZE - 1) // BATCH_SIZE
    cls, vls = [], []
    for i in range(0, len(tickers_), BATCH_SIZE):
        batch = tickers_[i:i + BATCH_SIZE]
        b_num = i // BATCH_SIZE + 1
        print(f"  批次 {b_num}/{n_b}（{len(batch)} 只）...", end=" ", flush=True)
        try:
            raw = yf.download(batch, start=start_, end=end_,
                              auto_adjust=True, progress=False, threads=8)
            if raw is None or raw.empty:
                print(f"空结果，跳过")
                continue
            if isinstance(raw.columns, pd.MultiIndex):
                cl, vl = raw["Close"], raw["Volume"]
            else:
                cl = raw[["Close"]].rename(columns={"Close": batch[0]})
                vl = raw[["Volume"]].rename(columns={"Volume": batch[0]})
            cl.index = pd.to_datetime(cl.index).tz_localize(None)
            vl.index = pd.to_datetime(vl.index).tz_localize(None)
            cls.append(cl); vls.append(vl)
            print(f"✓ {cl.shape[1]} 只")
        except Exception as e:
            print(f"失败: {e}")
        if b_num < n_b:
            time.sleep(1.0)
    if not cls:
        return pd.DataFrame(), pd.DataFrame()
    p = pd.concat(cls, axis=1).loc[lambda df: ~df.index.duplicated()].sort_index()
    v = pd.concat(vls, axis=1).loc[lambda df: ~df.index.duplicated()].sort_index()
    return p, v


def download_universe_prices(tickers: list) -> tuple:
    """
    返回 (price_df, volume_df)。
    缓存命中时，补充下载请求列表中缓存没有的 ticker（如新加入的港股），
    并写回缓存，避免每次重新下载全量数据。
    """
    if _cache_valid() and os.path.exists(_VOLUME_CACHE):
        print(f"  读取本地缓存: {os.path.basename(CACHE_FILE)}")
        price_df  = pd.read_csv(CACHE_FILE, index_col=0, parse_dates=True)
        volume_df = pd.read_csv(_VOLUME_CACHE, index_col=0, parse_dates=True)
        price_df.index  = pd.to_datetime(price_df.index).tz_localize(None)
        volume_df.index = pd.to_datetime(volume_df.index).tz_localize(None)

        # 补充下载缓存中缺失的 ticker（主要是新加入的港股）
        missing = [t for t in tickers if t not in price_df.columns]
        if missing:
            print(f"  缓存缺失 {len(missing)} 只，补充下载: "
                  f"{', '.join(missing[:8])}{'...' if len(missing) > 8 else ''}")
            extra_p, extra_v = _download_batch(missing)
            if not extra_p.empty:
                price_df  = pd.concat([price_df,  extra_p], axis=1)
                volume_df = pd.concat([volume_df, extra_v], axis=1)
                price_df  = price_df.loc[~price_df.index.duplicated()].sort_index()
                volume_df = volume_df.loc[~volume_df.index.duplicated()].sort_index()
                # 写缓存前剔除全 NaN 列
                price_df  = price_df.dropna(axis=1, how="all")
                volume_df = volume_df.dropna(axis=1, how="all")
                price_df.to_csv(CACHE_FILE)
                volume_df.to_csv(_VOLUME_CACHE)
                print(f"  缓存已更新（新增 {extra_p.shape[1]} 只）")

        return price_df, volume_df

    _init_yf_cache()
    end   = pd.Timestamp.today()
    start = end - pd.Timedelta(days=int(DATA_YEARS * 365 * 1.1))
    all_close  = []
    all_volume = []
    n_batches  = (len(tickers) + BATCH_SIZE - 1) // BATCH_SIZE

    for i in range(0, len(tickers), BATCH_SIZE):
        batch = tickers[i:i + BATCH_SIZE]
        b_num = i // BATCH_SIZE + 1
        print(f"  批次 {b_num}/{n_batches}（{len(batch)} 只）...", end=" ", flush=True)
        try:
            raw = yf.download(batch, start=start, end=end,
                              auto_adjust=True, progress=False, threads=8)
            if raw is None or raw.empty:
                print(f"空结果，跳过")
                continue
            if isinstance(raw.columns, pd.MultiIndex):
                close  = raw["Close"]
                volume = raw["Volume"]
            else:
                close  = raw[["Close"]].rename(columns={"Close": batch[0]})
                volume = raw[["Volume"]].rename(columns={"Volume": batch[0]})
            all_close.append(close)
            all_volume.append(volume)
            print(f"✓ {close.shape[1]} 只")
        except Exception as e:
            print(f"失败: {e}")
        if b_num < n_batches:
            time.sleep(1.0)

    if not all_close:
        return pd.DataFrame(), pd.DataFrame()

    price_df  = pd.concat(all_close,  axis=1)
    volume_df = pd.concat(all_volume, axis=1)

    for df in (price_df, volume_df):
        df.index = pd.to_datetime(df.index).tz_localize(None)

    price_df  = price_df.loc[~price_df.index.duplicated()].sort_index()
    volume_df = volume_df.loc[~volume_df.index.duplicated()].sort_index()

    # 写缓存前剔除全 NaN 列，防止网络失败时污染缓存（下次读取仍全空）
    price_df  = price_df.dropna(axis=1, how="all")
    volume_df = volume_df.dropna(axis=1, how="all")

    # 最小覆盖率保护：下载结果严重不足（< 200 只）时放弃写入，沿用旧缓存
    # 避免网络未就绪时的残缺结果覆盖正常缓存
    _MIN_TICKERS = 200
    if price_df.shape[1] < _MIN_TICKERS and os.path.exists(CACHE_FILE):
        print(f"  ⚠ 本次下载仅 {price_df.shape[1]} 只（< {_MIN_TICKERS}），"
              f"网络可能未就绪，放弃写入，沿用旧缓存")
        old_p = pd.read_csv(CACHE_FILE,    index_col=0, parse_dates=True)
        old_v = pd.read_csv(_VOLUME_CACHE, index_col=0, parse_dates=True)
        old_p.index = pd.to_datetime(old_p.index).tz_localize(None)
        old_v.index = pd.to_datetime(old_v.index).tz_localize(None)
        return old_p, old_v

    price_df.to_csv(CACHE_FILE)
    volume_df.to_csv(_VOLUME_CACHE)
    print(f"  已缓存 → {os.path.basename(CACHE_FILE)}（{CACHE_MAX_HOURS}小时内有效）")
    return price_df, volume_df


# ═══════════════════════════════════════════════════════════════════
#  3. 流动性过滤（V2 新增）
# ═══════════════════════════════════════════════════════════════════

def filter_liquidity(price_df: pd.DataFrame, volume_df: pd.DataFrame) -> list:
    """
    流动性过滤（含壳股/仙股排除）。
    1. FORCE_EXCLUDE 黑名单直接排除
    2. 日均成交额（近60天）过滤：
       - 美股：ADV >= MIN_ADV_USD（USD 100万）
       - 港股（.HK 后缀）：ADV >= MIN_ADV_HKD（HKD 1000万）
         HKD/USD 联系汇率约 7.8，HKD 1000万 ≈ USD 128万，阈值大体相当
    3. 港股壳股/仙股排除：过去252天中零成交日比例 > HK_ZERO_VOL_MAX（20%）
       → 长期无成交是壳股休眠期的典型特征，暴涨前往往连续数月零成交
    4. OTC 股票豁免流动性检查（已通过 OTC 上限控制风险）
    """
    common = price_df.columns.intersection(volume_df.columns)
    p   = price_df[common].tail(60)
    v   = volume_df[common].tail(60)
    adv = (p * v).mean()

    liquid = []
    for ticker in adv.index:
        # 1. 黑名单排除
        if ticker in FORCE_EXCLUDE:
            continue

        # 2. 日均成交额过滤
        threshold = MIN_ADV_HKD if ticker.endswith('.HK') else MIN_ADV_USD
        if adv[ticker] < threshold:
            continue

        # 3. 港股壳股检测：252天零成交日比例
        if ticker.endswith('.HK') and ticker in volume_df.columns:
            v_long = volume_df[ticker].tail(252)
            if len(v_long) >= 60:
                zero_ratio = float((v_long == 0).mean())
                if zero_ratio > HK_ZERO_VOL_MAX:
                    continue  # 零成交日过多，视为壳股/仙股

        liquid.append(ticker)

    # OTC 股票豁免（但仍受黑名单约束）
    otc_in_df = [t for t in OTC_TICKERS
                 if t in common and t not in FORCE_EXCLUDE]
    result = list(dict.fromkeys(liquid + otc_in_df))
    return result


# ═══════════════════════════════════════════════════════════════════
#  3b. 盈利质量过滤（改进4：排除亏损主板股票）
# ═══════════════════════════════════════════════════════════════════

def filter_quality(tickers: list) -> list:
    """
    过滤掉主板中 trailingEps <= 0 AND returnOnEquity <= 0 的标的。
    OTC 股票豁免（数据缺失率高）。任一字段缺失视为通过（保守策略）。
    结果缓存 QUALITY_CACHE_DAYS 天，用 ThreadPoolExecutor 并行拉取。
    """
    # ── 加载缓存 ──────────────────────────────────────────────────
    cache: dict = {}
    cutoff = datetime.now() - timedelta(days=QUALITY_CACHE_DAYS)
    if os.path.exists(QUALITY_CACHE_FILE):
        try:
            with open(QUALITY_CACHE_FILE, encoding="utf-8") as f:
                raw_cache = json.load(f)
            for t, entry in raw_cache.items():
                ts = datetime.fromisoformat(entry.get("ts", "2000-01-01"))
                if ts >= cutoff:
                    cache[t] = entry
        except Exception:
            cache = {}

    # ── 找出需要拉取的主板 ticker ──────────────────────────────────
    need_fetch = [t for t in tickers
                  if t not in OTC_TICKERS and t not in cache]

    def _fetch_one(ticker: str) -> tuple:
        try:
            info = yf.Ticker(ticker).info
            eps  = info.get("trailingEps", None)
            roe  = info.get("returnOnEquity", None)
            return ticker, {"eps": eps, "roe": roe,
                            "ts": datetime.now().isoformat()}
        except Exception:
            return ticker, {"eps": None, "roe": None,
                            "ts": datetime.now().isoformat()}

    if need_fetch:
        print(f"  质量过滤：拉取 {len(need_fetch)} 只主板数据...", end=" ", flush=True)
        with ThreadPoolExecutor(max_workers=10) as ex:
            futures = {ex.submit(_fetch_one, t): t for t in need_fetch}
            for fut in as_completed(futures):
                t, entry = fut.result()
                cache[t] = entry
        print("完成")
        # 保存缓存
        try:
            with open(QUALITY_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ── 过滤 ──────────────────────────────────────────────────────
    excluded = []
    result   = []
    for t in tickers:
        if t in OTC_TICKERS:
            result.append(t)
            continue
        entry = cache.get(t, {})
        eps   = entry.get("eps", None)
        roe   = entry.get("roe", None)
        # 任一字段有效且 <= 0 即排除（OR 逻辑；两者均缺失时保留，视为数据不足）
        if (eps is not None and eps <= 0) or (roe is not None and roe <= 0):
            excluded.append(t)
        else:
            result.append(t)

    if excluded:
        print(f"  质量过滤：排除 {len(excluded)} 只"
              f"（trailingEps≤0 或 ROE≤0）: "
              f"{', '.join(excluded[:8])}"
              f"{'...' if len(excluded) > 8 else ''}")
    else:
        print(f"  质量过滤：所有标的盈利质量合格（{len(result)} 只通过）")
    return result


# ═══════════════════════════════════════════════════════════════════
#  3b-2. 反拥挤因子（机构持仓比例，越低越好）
# ═══════════════════════════════════════════════════════════════════

def _fetch_crowding_scores(tickers: list) -> dict:
    """获取机构持仓比例作为拥挤度代理，缓存 CROWD_CACHE_DAYS 天。

    反拥挤分 = 1 - heldPercentInstitutions（低持仓=高分=低拥挤）。
    数据缺失（多数港股）时返回 0.5（中性，不影响港股筛选）。
    缓存结构与 quality_cache.json 完全对称：{ticker: {score, ts}}。
    """
    # ── 加载缓存 ──────────────────────────────────────────────────
    cache: dict = {}
    cutoff = datetime.now() - timedelta(days=CROWD_CACHE_DAYS)
    if os.path.exists(CROWD_CACHE_FILE):
        try:
            with open(CROWD_CACHE_FILE, encoding="utf-8") as f:
                raw_cache = json.load(f)
            for t, entry in raw_cache.items():
                ts = datetime.fromisoformat(entry.get("ts", "2000-01-01"))
                if ts >= cutoff:
                    cache[t] = entry
        except Exception:
            cache = {}

    # ── 找出需要拉取的 ticker ──────────────────────────────────────
    need_fetch = [t for t in tickers if t not in cache]

    def _fetch_one(ticker: str) -> tuple:
        try:
            info  = yf.Ticker(ticker).info
            inst  = info.get("heldPercentInstitutions")
            score = float(max(0.0, min(1.0, 1.0 - inst))) if inst is not None else 0.5
            return ticker, {"score": score, "ts": datetime.now().isoformat()}
        except Exception:
            return ticker, {"score": 0.5, "ts": datetime.now().isoformat()}

    if need_fetch:
        print(f"  反拥挤因子：拉取 {len(need_fetch)} 只数据...", end=" ", flush=True)
        with ThreadPoolExecutor(max_workers=10) as ex:
            futures = {ex.submit(_fetch_one, t): t for t in need_fetch}
            for fut in as_completed(futures):
                t, entry = fut.result()
                cache[t] = entry
        try:
            with open(CROWD_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        has_data = sum(1 for t in need_fetch
                       if cache.get(t, {}).get("score", 0.5) != 0.5)
        neutral  = len(need_fetch) - has_data
        print(f"完成（{has_data} 只有数据，{neutral} 只使用中性值 0.5）")
    else:
        has_data = sum(1 for t in tickers
                       if cache.get(t, {}).get("score", 0.5) != 0.5)
        neutral  = len(tickers) - has_data
        print(f"  反拥挤因子：读取缓存（{has_data} 只有数据，{neutral} 只中性）")

    return {t: cache.get(t, {}).get("score", 0.5) for t in tickers}


# ═══════════════════════════════════════════════════════════════════
#  3c. 数据完整性校验（V2 新增）
# ═══════════════════════════════════════════════════════════════════

def validate_data_integrity(price_df: pd.DataFrame,
                             volume_df: 'pd.DataFrame | None' = None,
                             context: str = "") -> bool:
    """
    校验下载数据的完整性，打印报告并返回是否通过。

    检查项：
      1. 数据非空
      2. 日期时效性（最后交易日距今 ≤ 7个自然日）
      3. 最低数据行数（MIN_DATA_DAYS）
      4. 全列NaN的标的
      5. 负价格（数据错误指标）
      6. 无穷值
      7. 成交量负值（如提供 volume_df）
    返回 True = 全部通过；False = 存在问题（已打印详情）
    """
    prefix = f"[{context}] " if context else ""
    issues = []

    if price_df.empty:
        print(f"  {prefix}✗ 价格数据为空，请检查网络或缓存")
        return False

    last_date  = price_df.index[-1]
    first_date = price_df.index[0]
    lag_days   = (pd.Timestamp.today().normalize() - last_date).days
    n_rows     = len(price_df)
    n_cols     = price_df.shape[1]
    nan_ratio  = float(price_df.isna().mean().mean())

    # 1. 时效性
    if lag_days > 7:
        issues.append(
            f"数据滞后 {lag_days} 天（最后日期 {last_date.date()}），"
            f"可能下载不完整")

    # 2. 最低行数
    if n_rows < MIN_DATA_DAYS:
        issues.append(f"数据行数 {n_rows} < 最低要求 {MIN_DATA_DAYS}")

    # 3. 全列NaN
    all_nan = [c for c in price_df.columns if price_df[c].isna().all()]
    if all_nan:
        issues.append(
            f"全列NaN的标的 {len(all_nan)} 只"
            f"（示例: {', '.join(all_nan[:3])}）")

    # 4. 负价格
    neg_px = [c for c in price_df.columns
              if (price_df[c].dropna() < 0).any()]
    if neg_px:
        issues.append(
            f"存在负价格的标的 {len(neg_px)} 只"
            f"（示例: {', '.join(neg_px[:3])}）")

    # 5. 无穷值
    inf_cols = [c for c in price_df.columns
                if np.isinf(price_df[c].dropna().values).any()]
    if inf_cols:
        issues.append(
            f"存在无穷值的标的 {len(inf_cols)} 只"
            f"（示例: {', '.join(inf_cols[:3])}）")

    # 6. 成交量完整性（可选）
    if volume_df is not None and not volume_df.empty:
        neg_vol = [c for c in volume_df.columns
                   if (volume_df[c].dropna() < 0).any()]
        if neg_vol:
            issues.append(
                f"成交量为负的标的 {len(neg_vol)} 只"
                f"（示例: {', '.join(neg_vol[:3])}）")

    if not issues:
        print(f"  {prefix}✓ 数据完整性校验通过"
              f"（{n_cols}只 × {n_rows}天"
              f"  {first_date.date()} → {last_date.date()}"
              f"  NaN率={nan_ratio:.1%}）")
        return True
    else:
        print(f"  {prefix}⚠ 数据完整性校验 — {len(issues)} 个问题：")
        for iss in issues:
            print(f"    · {iss}")
        print(f"    （数据概况: {n_cols}只 × {n_rows}天"
              f"  {first_date.date()} → {last_date.date()}"
              f"  NaN率={nan_ratio:.1%}）")
        return False


# ═══════════════════════════════════════════════════════════════════
#  3d. 200日均线趋势过滤
# ═══════════════════════════════════════════════════════════════════

def filter_ma200(tickers: list, price_df: pd.DataFrame) -> list:
    """
    硬过滤：只保留最新收盘价 >= 200日均线的股票。
    保护机制：
      - 数据不足200天 → 直接通过（避免新股被错误排除）
      - 价格数据缺失  → 直接通过（保守策略）
    FORCE_INCLUDE 股票在调用方补回，自动绕过本过滤。
    """
    passed, filtered = [], []
    for t in tickers:
        if t not in price_df.columns:
            passed.append(t)
            continue
        px = price_df[t].dropna()
        if len(px) < 200:          # 数据不足，不强制过滤
            passed.append(t)
            continue
        ma200 = px.iloc[-200:].mean()
        if px.iloc[-1] >= ma200:
            passed.append(t)
        else:
            filtered.append(t)
    if filtered:
        print(f"  MA200过滤：{len(filtered)} 只低于均线排除"
              f"（{', '.join(filtered[:5])}{'...' if len(filtered)>5 else ''}）"
              f"，{len(passed)} 只通过")
    return passed


# ═══════════════════════════════════════════════════════════════════
#  4. V2 三因子筛选（流动性过滤 + 原有三因子）
# ═══════════════════════════════════════════════════════════════════

def screen_stocks_v2(price_df: pd.DataFrame, volume_df: pd.DataFrame,
                     top_n: int, rf_daily: float) -> tuple:
    """
    先流动性过滤，再三因子筛选。
    接口与 V1 screen_stocks() 相同，返回 (top_codes, scores_df)。
    """
    # 流动性过滤
    liquid_tickers = filter_liquidity(price_df, volume_df)
    # 盈利质量过滤（改进4）
    liquid_tickers = filter_quality(liquid_tickers)
    # 200日均线趋势过滤（FORCE_INCLUDE 在下方补回，自动绕过）
    liquid_tickers = filter_ma200(liquid_tickers, price_df)
    # 补全 FORCE_INCLUDE（FORCE_EXCLUDE 优先级更高，黑名单股票不得被强制加入）
    for t in FORCE_INCLUDE:
        if t in price_df.columns and t not in liquid_tickers and t not in FORCE_EXCLUDE:
            liquid_tickers.append(t)

    p = price_df[liquid_tickers].copy()

    # 数据充足性过滤
    valid = p.columns[p.notna().sum() >= MIN_DATA_DAYS].tolist()
    p     = p[valid]
    ret   = p.pct_change().dropna()

    scores = pd.DataFrame(index=valid)

    # 因子1：12-1 动量
    n_days = len(ret)
    if n_days >= 252:
        r12 = (1 + ret.iloc[-252:]).prod() - 1
        r1  = (1 + ret.iloc[-21:]).prod() - 1
        scores['momentum'] = (r12 - r1).reindex(valid)
    else:
        scores['momentum'] = ((1 + ret).prod() - 1).reindex(valid)

    # 因子2：夏普比率
    excess = ret - rf_daily
    scores['sharpe'] = (
        excess.mean() / (excess.std() + 1e-10) * np.sqrt(252)
    ).reindex(valid)

    # 因子3：近 PRED_WINDOW 天价格趋势
    trend = {}
    for code in valid:
        px = p[code].dropna().iloc[-PRED_WINDOW:]
        if len(px) >= 20:
            lp = np.log(px.values.astype(float))
            slope, _ = np.polyfit(np.arange(len(lp)), lp, 1)
            trend[code] = slope
        else:
            trend[code] = 0.0
    scores['trend'] = pd.Series(trend)

    # 因子4：反拥挤（机构持仓比例越低越好）
    crowd_raw = _fetch_crowding_scores(valid)
    scores['anti_crowd'] = pd.Series(crowd_raw).reindex(valid).fillna(0.5)

    for col in scores.columns:
        scores[col] = scores[col].rank(pct=True)
    scores['composite'] = scores.mean(axis=1)   # 等权 1/4（4因子）
    scores = scores.dropna(subset=['composite'])

    top_codes = scores.nlargest(top_n, 'composite').index.tolist()
    return top_codes, scores


# ═══════════════════════════════════════════════════════════════════
#  5. 固定股票池（V2 新增）
# ═══════════════════════════════════════════════════════════════════

def get_fixed_pool(price_df: pd.DataFrame, volume_df: pd.DataFrame,
                   anchor_date) -> list:
    """
    只返回从 anchor_date 就存在、且流动性合格的股票。
    用于 backtest_v2 保证跨3/5/10年窗口的股票池一致性。
    anchor_date: pd.Timestamp 或日期字符串
    """
    anchor = pd.Timestamp(anchor_date)
    # 从 anchor_date 开始就存在的股票（无缺失起始数据）
    available = []
    for col in price_df.columns:
        series = price_df[col].dropna()
        if len(series) > 0 and series.index[0] <= anchor + pd.Timedelta(days=30):
            available.append(col)

    p_avail = price_df[available]
    v_avail = volume_df.reindex(columns=available)

    # 流动性过滤（使用全部数据的近60天，确保当前仍有流动性）
    liquid = filter_liquidity(p_avail, v_avail)
    return liquid
