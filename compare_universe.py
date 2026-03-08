"""
compare_universe.py — 美股 vs 美股+港股 回测对比
=================================================
复用缓存数据做快速筛选；若请求窗口超出缓存范围，
自动为已筛选的 ~44 只股票补充下载扩展历史（一次性，缓存30天）。

用法：
  python3 compare_universe.py          # 默认 2年/3年/5年 窗口
  python3 compare_universe.py --fast   # 仅 2年/3年（跳过扩展下载）
"""

import os
import sys
import time
import argparse
import numpy as np
import pandas as pd
import yfinance as yf

_BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _BASE)

from config_v2 import (
    RISK_FREE_RATE, LOOKBACK_DAYS, MAX_HOLDINGS,
    TOP_N, CASH_COL, CASH_VOL, FORCE_INCLUDE,
    OTC_TICKERS, MIN_DATA_DAYS,
    COST_LISTED_BPS, COST_OTC_BPS, COST_HK_BPS,
    RANK_W_SHARPE, RANK_W_ANNUAL, RANK_W_DRAWDOWN,
    VOL_TARGET, VOL_LOOKBACK, VOL_SCALE_MAX, VOL_SCALE_MIN,
    DD_THRESHOLD, DD_SCALE, CACHE_FILE,
)
from strategies_v2 import STRATEGIES_V2, trim_weights, apply_cluster_caps
from data_v2 import screen_stocks_v2, validate_data_integrity

_VOLUME_CACHE = CACHE_FILE.replace('.csv', '_volume.csv')
_EXT_CACHE    = os.path.join(_BASE, 'compare_extended_cache.csv')

REBAL_DAYS    = 21
W             = 90
EXT_YEARS     = 7      # 扩展下载年数（保证5年窗口足够用）
EXT_CACHE_DAYS = 30   # 扩展缓存有效期（天）


# ═══════════════════════════════════════════════════════════════
#  基础指标
# ═══════════════════════════════════════════════════════════════

def calc_metrics(rets: pd.Series) -> dict:
    rf_daily = RISK_FREE_RATE / 252
    n = len(rets)
    if n < 20:
        return {k: float('nan') for k in ['年化', '夏普', '最大回撤', '卡玛']}
    cum    = (1 + rets).cumprod()
    total  = cum.iloc[-1] - 1
    ann    = (1 + total) ** (252 / n) - 1
    maxdd  = ((cum - cum.cummax()) / cum.cummax()).min()
    sharpe = (rets - rf_daily).mean() / (rets.std() + 1e-10) * np.sqrt(252)
    calmar = ann / abs(maxdd) if abs(maxdd) > 1e-9 else float('nan')
    return {'年化': ann, '夏普': sharpe, '最大回撤': maxdd, '卡玛': calmar}


# ═══════════════════════════════════════════════════════════════
#  Vol目标 / 回撤熔断（与 optimizer 保持一致）
# ═══════════════════════════════════════════════════════════════

def _apply_vol_target(w, hist_rets, tickers):
    cash_idx     = tickers.index(CASH_COL) if CASH_COL in tickers else -1
    non_cash_idx = [i for i, t in enumerate(tickers) if t != CASH_COL]
    if not non_cash_idx or len(hist_rets) < VOL_LOOKBACK:
        return w
    cols_nc = [tickers[i] for i in non_cash_idx if tickers[i] in hist_rets.columns]
    if not cols_nc:
        return w
    nc_idx  = [tickers.index(c) for c in cols_nc]
    recent  = hist_rets[cols_nc].iloc[-VOL_LOOKBACK:].values
    rv      = float(np.std(recent @ w[nc_idx]) * np.sqrt(252))
    if rv < 1e-6:
        return w
    scale   = float(np.clip(VOL_TARGET / rv, VOL_SCALE_MIN, VOL_SCALE_MAX))
    w_new   = w.copy().astype(float)
    for i in non_cash_idx:
        w_new[i] *= scale
    if cash_idx >= 0:
        w_new[cash_idx] = max(0.0, 1.0 - sum(w_new[i] for i in non_cash_idx))
    t = w_new.sum()
    return w_new / t if t > 0 else w_new


def _apply_dd_cb(w, recent_pr, tickers):
    if len(recent_pr) < 5:
        return w
    cum    = (1 + recent_pr).cumprod()
    cur_dd = float((cum.iloc[-1] - cum.cummax().iloc[-1]) / (cum.cummax().iloc[-1] + 1e-10))
    if cur_dd < DD_THRESHOLD:
        cash_idx  = tickers.index(CASH_COL) if CASH_COL in tickers else -1
        non_cash  = [i for i, t in enumerate(tickers) if t != CASH_COL]
        w_new     = w.copy().astype(float)
        for i in non_cash:
            w_new[i] *= DD_SCALE
        if cash_idx >= 0:
            w_new[cash_idx] = max(0.0, 1.0 - sum(w_new[i] for i in non_cash))
        t = w_new.sum()
        return w_new / t if t > 0 else w_new
    return w


# ═══════════════════════════════════════════════════════════════
#  成本向量
# ═══════════════════════════════════════════════════════════════

def _cost_vec(tickers):
    return np.array([
        COST_OTC_BPS   / 10000 if t in OTC_TICKERS else
        COST_HK_BPS    / 10000 if t.endswith('.HK') else
        COST_LISTED_BPS / 10000
        for t in tickers
    ])


# ═══════════════════════════════════════════════════════════════
#  扩展历史下载（仅对已筛选的 ~44 只股票，速度快）
# ═══════════════════════════════════════════════════════════════

def _ensure_extended_prices(all_top_codes: list) -> pd.DataFrame:
    """
    确保 all_top_codes（US+HK 合集）有足够长的历史数据（EXT_YEARS 年）。
    优先读取缓存（30天有效期），否则重新下载。
    返回 DataFrame（不含 CASH 列）。
    """
    non_cash = [t for t in all_top_codes if t != CASH_COL]
    needed   = int(EXT_YEARS * 252 * 1.05)

    # 尝试读缓存
    if os.path.exists(_EXT_CACHE):
        age = (pd.Timestamp.today() -
               pd.Timestamp(os.path.getmtime(_EXT_CACHE), unit='s')).days
        if age < EXT_CACHE_DAYS:
            ext = pd.read_csv(_EXT_CACHE, index_col=0, parse_dates=True)
            ext.index = pd.to_datetime(ext.index).tz_localize(None)
            missing = [t for t in non_cash if t not in ext.columns]
            if not missing and len(ext) >= needed:
                print(f"  读取扩展缓存（{age}天前）: {len(ext)} 天 × {ext.shape[1]} 只")
                return ext[non_cash]
            # 缓存存在但缺少港股列或数据不足，追加下载缺失列
            if missing:
                print(f"  缓存缺失 {len(missing)} 只，补充下载: "
                      f"{', '.join(missing[:6])}{'...' if len(missing)>6 else ''}")
                extra = _download_batch(missing)
                if not extra.empty:
                    ext = pd.concat([ext, extra], axis=1)
                    ext = ext.loc[~ext.index.duplicated()].sort_index()
                    ext.to_csv(_EXT_CACHE)
                    print(f"  缓存已更新 → {len(ext)} 天 × {ext.shape[1]} 只")
                avail = [t for t in non_cash if t in ext.columns]
                return ext[avail]

    # 全量下载
    print(f"  下载 {len(non_cash)} 只标的 {EXT_YEARS} 年历史...")
    ext = _download_batch(non_cash)
    if not ext.empty:
        ext.to_csv(_EXT_CACHE)
        print(f"  下载完成 → {len(ext)} 天 × {ext.shape[1]} 只，已缓存")
    return ext


def _download_batch(tickers_: list) -> pd.DataFrame:
    """批量下载 EXT_YEARS 年价格，返回 price DataFrame。"""
    end_   = pd.Timestamp.today()
    start_ = end_ - pd.Timedelta(days=int(EXT_YEARS * 365 * 1.1))
    n_b    = (len(tickers_) + 50 - 1) // 50
    frames = []
    for i in range(0, len(tickers_), 50):
        batch = tickers_[i:i + 50]
        b_num = i // 50 + 1
        print(f"    批次 {b_num}/{n_b}（{len(batch)} 只）...", end=" ", flush=True)
        try:
            raw = yf.download(batch, start=start_, end=end_,
                              auto_adjust=True, progress=False, threads=True)
            cl  = (raw['Close'] if isinstance(raw.columns, pd.MultiIndex)
                   else raw[['Close']].rename(columns={'Close': batch[0]}))
            cl.index = pd.to_datetime(cl.index).tz_localize(None)
            frames.append(cl)
            print(f"✓ {cl.shape[1]} 只")
        except Exception as e:
            print(f"失败: {e}")
        if b_num < n_b:
            time.sleep(0.5)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, axis=1)
    return df.loc[~df.index.duplicated()].sort_index()


# ═══════════════════════════════════════════════════════════════
#  准备回测数据（ffill + 过滤早期缺失 + 注入现金）
# ═══════════════════════════════════════════════════════════════

def _prep(top_codes: list, price_source: pd.DataFrame) -> tuple:
    """
    从 price_source 中取 top_codes，返回 (price_sel, all_rets, codes)。
    过滤起始日期过晚的股票，防止 dropna() 截短时间轴。
    """
    avail = [t for t in top_codes if t in price_source.columns]
    sel   = price_source[avail].ffill()

    # 剔除数据量不足的列
    sel = sel.loc[:, sel.notna().sum() >= MIN_DATA_DAYS]

    # 剔除起始日期过晚的列（数据集开始后 90 天内须有首条数据）
    cutoff = sel.index[0] + pd.Timedelta(days=90)
    valid  = [c for c in sel.columns
              if sel[c].first_valid_index() is not None
              and pd.Timestamp(sel[c].first_valid_index()) <= cutoff]
    if len(valid) >= 5:
        sel = sel[valid]

    codes = sel.columns.tolist()
    rng   = np.random.default_rng(42)
    n     = len(sel)
    sel   = sel.copy()
    sel[CASH_COL] = 100.0 * np.cumprod(1.0 + RISK_FREE_RATE / 252
                                        + rng.normal(0, CASH_VOL, n))
    codes.append(CASH_COL)
    all_rets = sel.pct_change().dropna()
    return sel, all_rets, codes


# ═══════════════════════════════════════════════════════════════
#  走前向回测（月度调仓）
# ═══════════════════════════════════════════════════════════════

def _run_backtest(all_rets: pd.DataFrame, price_sel: pd.DataFrame,
                  rf_daily: float, years: int, label: str) -> dict:
    needed = int(years * 252) + LOOKBACK_DAYS + 10
    if len(all_rets) < needed:
        print(f"    ⚠ [{label}] {years}年窗口数据不足"
              f"（{len(all_rets)} < {needed} 天），跳过")
        return {}

    rets_w  = all_rets.iloc[-needed:]
    price_w = price_sel.iloc[-needed:]
    T, n    = rets_w.shape
    n_rebal = (T - LOOKBACK_DAYS) // REBAL_DAYS
    tickers = list(rets_w.columns)
    cost_v  = _cost_vec(tickers)

    strat_rets: dict = {nm: [] for nm in STRATEGIES_V2}
    w_prev:     dict = {nm: np.zeros(n) for nm in STRATEGIES_V2}

    for i in range(n_rebal):
        t0  = LOOKBACK_DAYS + i * REBAL_DAYS
        t1  = min(t0 + REBAL_DAYS, T)
        trn = rets_w.iloc[t0 - LOOKBACK_DAYS: t0]
        ptr = price_w.iloc[t0 - LOOKBACK_DAYS: t0]
        hld = rets_w.iloc[t0: t1]
        pl  = t1 - t0
        his = rets_w.iloc[:t0]
        print(f"    [{label} {years}年] 期 {i+1:>3}/{n_rebal}  "
              f"{rets_w.index[t0].date()}", end="\r")

        for name, fn in STRATEGIES_V2.items():
            try:
                w = fn(returns=trn, rf_daily=rf_daily, price_df=ptr, tickers=tickers)
                w = trim_weights(w, MAX_HOLDINGS)
            except Exception:
                w = np.ones(n) / n
            w = apply_cluster_caps(w, tickers)
            w = _apply_vol_target(w, his, tickers)
            if len(strat_rets[name]) >= 20:
                w = _apply_dd_cb(w, pd.Series(strat_rets[name][-60:]), tickers)
            turnover = np.abs(w - w_prev[name])
            daily_c  = (turnover * cost_v).sum() / max(pl, 1)
            strat_rets[name].extend((hld.values @ w - daily_c).tolist())
            w_prev[name] = w.copy()

    print()
    return {nm: calc_metrics(pd.Series(r)) for nm, r in strat_rets.items() if r}


# ═══════════════════════════════════════════════════════════════
#  综合得分
# ═══════════════════════════════════════════════════════════════

def _comp_score(results: dict) -> dict:
    """Min-Max 归一化综合得分（与 backtest_v2._comp_scores 对齐）。"""
    ns = list(results.keys())

    def _scale(arr):
        a = np.array(arr, dtype=float)
        lo, hi = np.nanmin(a), np.nanmax(a)
        if hi - lo < 1e-12:
            return np.full_like(a, 0.5)
        return np.nan_to_num((a - lo) / (hi - lo), nan=0.0)

    sh = _scale([results[n]['夏普']      for n in ns])
    an = _scale([results[n]['年化']      for n in ns])
    dd = _scale([-results[n]['最大回撤'] for n in ns])
    total_w = RANK_W_SHARPE + RANK_W_ANNUAL + RANK_W_DRAWDOWN   # 0.75，归一化至 1.0
    return {n: (RANK_W_SHARPE / total_w * sh[i]
                + RANK_W_ANNUAL / total_w * an[i]
                + RANK_W_DRAWDOWN / total_w * dd[i])
            for i, n in enumerate(ns)}


# ═══════════════════════════════════════════════════════════════
#  打印对比表
# ═══════════════════════════════════════════════════════════════

def _print_table(wname: str, r_us: dict, r_hk: dict):
    strategies = list(STRATEGIES_V2.keys())
    comp_us = _comp_score(r_us) if r_us else {}
    comp_hk = _comp_score(r_hk) if r_hk else {}

    def _fa(v): return f"{v:>+9.1%}" if not np.isnan(v) else f"{'N/A':>9}"
    def _fs(v): return f"{v:>6.2f}"  if not np.isnan(v) else f"{'N/A':>6}"
    def _fc(v): return f"{v:>6.3f}"  if not np.isnan(v) else f"{'N/A':>6}"

    print(f"\n  ── {wname}窗口（月度调仓）{'─' * (W - 16)}")
    print(f"  {'策略':<12}  "
          f"{'─── 纯美股 ───':^31}  "
          f"{'─── 美股+港股 ───':^31}  {'对比':^7}")
    print(f"  {'':12}  "
          f"{'年化':>9}  {'夏普':>6}  {'最大回撤':>9}  {'综合':>6}  "
          f"{'年化':>9}  {'夏普':>6}  {'最大回撤':>9}  {'综合':>6}  "
          f"{'△年化':>8}")
    print("  " + "─" * (W - 2))

    for sname in strategies:
        mu = r_us.get(sname, {})
        mh = r_hk.get(sname, {})
        cu = comp_us.get(sname, float('nan'))
        ch = comp_hk.get(sname, float('nan'))
        ann_us = mu.get('年化', float('nan'))
        ann_hk = mh.get('年化', float('nan'))
        delta  = ann_hk - ann_us if not (np.isnan(ann_us) or np.isnan(ann_hk)) else float('nan')
        tag    = (" +港▲" if not np.isnan(delta) and delta >  0.01 else
                  " -港▼" if not np.isnan(delta) and delta < -0.01 else
                  " 持平─")
        print(f"  {sname:<12}  "
              f"{_fa(ann_us)}  {_fs(mu.get('夏普',float('nan')))}  "
              f"{_fa(mu.get('最大回撤',float('nan')))}  {_fc(cu)}  "
              f"{_fa(ann_hk)}  {_fs(mh.get('夏普',float('nan')))}  "
              f"{_fa(mh.get('最大回撤',float('nan')))}  {_fc(ch)}  "
              f"{_fa(delta):>8}{tag}")

    wins = sum(
        1 for s in strategies
        if s in r_us and s in r_hk
        and not np.isnan(r_us[s].get('年化', float('nan')))
        and not np.isnan(r_hk[s].get('年化', float('nan')))
        and r_hk[s]['年化'] > r_us[s]['年化']
    )
    total = sum(1 for s in strategies if s in r_us and s in r_hk)
    print(f"\n  {wname} 胜负：美股+港股 年化超越纯美股 {wins}/{total} 个策略")


# ═══════════════════════════════════════════════════════════════
#  主流程
# ═══════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--fast', action='store_true',
                        help='仅运行 2年/3年 窗口，跳过扩展下载')
    args = parser.parse_args()

    windows     = {'1年': 1, '2年': 2, '3年': 3} if args.fast else {'1年': 1, '2年': 2, '3年': 3, '5年': 5}
    need_extend = not args.fast          # 5年需要扩展数据
    rf_daily    = RISK_FREE_RATE / 252

    print("═" * W)
    print("  美股 vs 美股+港股 回测对比（综合评估）")
    wlist = ' / '.join(windows.keys())
    print(f"  回测窗口：{wlist}  调仓频率：月度（21天）  含交易成本+Vol目标+回撤熔断")
    print("═" * W)

    # ── 1. 加载 5年缓存 ───────────────────────────────────────────────
    print("\n[1/4] 加载 5年价格/成交量缓存...")
    price_df  = pd.read_csv(CACHE_FILE,   index_col=0, parse_dates=True)
    volume_df = pd.read_csv(_VOLUME_CACHE, index_col=0, parse_dates=True)
    price_df.index  = pd.to_datetime(price_df.index).tz_localize(None)
    volume_df.index = pd.to_datetime(volume_df.index).tz_localize(None)
    hk_n = sum(1 for c in price_df.columns if c.endswith('.HK'))
    print(f"  {price_df.shape[1]} 只 × {price_df.shape[0]} 天  "
          f"（{price_df.index[0].date()} → {price_df.index[-1].date()}）"
          f"  美股 {price_df.shape[1]-hk_n} / 港股 {hk_n}")

    # ── 2. 筛选候选池（基于 5年缓存，筛选算法不变）────────────────────
    print(f"\n[2/4] 构建股票池（TOP_N={TOP_N}）...")

    us_cols   = [c for c in price_df.columns if not c.endswith('.HK')]
    us_price  = price_df[us_cols]
    us_volume = volume_df.reindex(columns=us_cols)

    print("  筛选 [纯美股] 候选池...")
    us_top, _ = screen_stocks_v2(us_price, us_volume, TOP_N, rf_daily)
    for t in FORCE_INCLUDE:
        if t in us_price.columns and t not in us_top:
            us_top.append(t)
    print(f"  → 纯美股: {len(us_top)} 只")

    print("  筛选 [美股+港股] 候选池...")
    hk_top, _ = screen_stocks_v2(price_df, volume_df, TOP_N, rf_daily)
    for t in FORCE_INCLUDE:
        if t in price_df.columns and t not in hk_top:
            hk_top.append(t)
    hk_sel = [t for t in hk_top if t.endswith('.HK')]
    print(f"  → 美股+港股: {len(hk_top)} 只（含港股 {len(hk_sel)} 只）")

    # ── 3. 扩展历史（仅5年窗口需要）─────────────────────────────────
    ext_price = None
    if need_extend:
        all_top = list(dict.fromkeys(us_top + hk_top))   # 合集去重
        print(f"\n[3/4] 准备扩展历史（{EXT_YEARS}年，共 {len(all_top)} 只）...")
        ext_price = _ensure_extended_prices(all_top)
        if ext_price.empty:
            print("  ⚠ 扩展下载失败，5年窗口将跳过")
            ext_price = None
        else:
            print(f"  扩展历史：{len(ext_price)} 天 × {ext_price.shape[1]} 只  "
                  f"（{ext_price.index[0].date()} → {ext_price.index[-1].date()}）")
    else:
        print("\n[3/4] 跳过扩展下载（--fast 模式）")

    # ── 4. 逐窗口回测 ────────────────────────────────────────────────
    print(f"\n[4/4] 走前向回测...")

    results: dict = {}

    for wname, yrs in windows.items():
        needed_days = int(yrs * 252) + LOOKBACK_DAYS + 10
        print(f"\n  ── {wname} 窗口（需要 {needed_days} 天）──")

        # 选择数据源：5年缓存 or 扩展缓存
        use_ext = (yrs >= 5) and (ext_price is not None)
        src_label = "扩展7年缓存" if use_ext else "5年缓存"

        # 纯美股
        price_src_us = ext_price if use_ext else price_df
        us_price_sel, us_rets, _ = _prep(us_top, price_src_us)
        print(f"  [纯美股  ← {src_label}  {len(us_rets)} 天]")
        r_us = _run_backtest(us_rets, us_price_sel, rf_daily, yrs, "纯美股")

        # 美股+港股
        price_src_hk = ext_price if use_ext else price_df
        hk_price_sel, hk_rets, _ = _prep(hk_top, price_src_hk)
        print(f"  [美股+港股← {src_label}  {len(hk_rets)} 天]")
        r_hk = _run_backtest(hk_rets, hk_price_sel, rf_daily, yrs, "美港")

        results[(wname, '纯美股')] = r_us
        results[(wname, '美港')]   = r_hk

    # ── 汇总输出 ────────────────────────────────────────────────────
    print("\n\n" + "═" * W)
    print("  回测对比结果（含交易成本：美股主板10bps / 港股20bps / OTC 150bps）")
    print("═" * W)

    for wname in windows:
        r_us = results.get((wname, '纯美股'), {})
        r_hk = results.get((wname, '美港'),   {})
        if r_us or r_hk:
            _print_table(wname, r_us, r_hk)

    # ── 港股入选明细 ────────────────────────────────────────────────
    print(f"\n\n{'═' * W}")
    print("  港股贡献分析（美股+港股池，最新筛选结果）")
    print(f"{'═' * W}")
    print(f"  入选港股（共 {len(hk_sel)} 只）：")
    for i in range(0, len(hk_sel), 8):
        print(f"    {'  '.join(hk_sel[i:i+8])}")
    print(f"\n  港股占候选池比例：{len(hk_sel)}/{len(hk_top)} = {len(hk_sel)/len(hk_top):.0%}")
    print(f"  成本：港股 {COST_HK_BPS}bps / 美股主板 {COST_LISTED_BPS}bps / OTC {COST_OTC_BPS}bps（双边）")
    print(f"\n  ⚠  以上为量化模型回测，不构成投资建议。")
    print("═" * W)


if __name__ == "__main__":
    main()
