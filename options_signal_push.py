"""
期权链异动信号 → 推送 Cloudflare KV
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
KV key : signal:options:latest
指标   :
  PCR         = puts_volume / calls_volume（SPY + QQQ 近 30 天到期合约）
  IV Percentile = VIX 当前值在过去 52 周历史中的分位数（用 VIX 代替 ATM IV）
  Skew        = OTM put IV 均值 - OTM call IV 均值（yfinance option_chain）
信号判断：
  pcr > 1.2       → bearish flag
  vix_pct > 70    → elevated vol flag
  skew > 5        → put premium flag
  bearish_flags ≥ 2 → "bearish_hedge"
  bearish_flags = 1  → "neutral"
  bearish_flags = 0  → "bullish"
运行   : python3 options_signal_push.py
"""

import json, os, shutil, subprocess, sys, tempfile, time
from datetime import date, datetime, timedelta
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

PCR_BEARISH_THRESHOLD  = 1.2   # PCR > 此值 → bearish flag
VIX_PCT_THRESHOLD      = 70    # VIX 分位数 > 此值 → elevated vol flag
SKEW_THRESHOLD         = 5     # Skew > 此值 → put premium flag
OTM_PCT                = 0.05  # OTM 范围：±5% 以外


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


def calc_pcr(ticker: str) -> dict | None:
    """计算 PCR（看跌/看涨量比）— 取最近 30 天内到期的合约"""
    try:
        import yfinance as yf
        tk = yf.Ticker(ticker)
        today = date.today()
        expirations = tk.options  # list of 'YYYY-MM-DD' strings
        if not expirations:
            return None

        # 筛选 30 天内到期
        near = [
            exp for exp in expirations
            if (date.fromisoformat(exp) - today).days <= 30
        ]
        if not near:
            near = expirations[:2]  # fallback: 最近2个到期日

        total_puts = total_calls = 0
        put_ivs = []
        call_ivs = []

        for exp in near[:4]:  # 最多取4个到期日，避免太慢
            try:
                chain = tk.option_chain(exp)
                puts   = chain.puts
                calls  = chain.calls
                if puts is None or calls is None:
                    continue

                # 获取当前股价（用中间价估算）
                try:
                    hist = tk.history(period="1d")
                    spot = float(hist["Close"].iloc[-1]) if not hist.empty else None
                except Exception:
                    spot = None

                # 累计成交量
                total_puts  += int(puts["volume"].fillna(0).sum())
                total_calls += int(calls["volume"].fillna(0).sum())

                # OTM skew 计算（需要 spot）
                if spot and spot > 0:
                    otm_put_ivs  = puts[puts["strike"] < spot * (1 - OTM_PCT)]["impliedVolatility"].dropna()
                    otm_call_ivs = calls[calls["strike"] > spot * (1 + OTM_PCT)]["impliedVolatility"].dropna()
                    put_ivs.extend(otm_put_ivs.tolist())
                    call_ivs.extend(otm_call_ivs.tolist())
            except Exception:
                continue
            time.sleep(0.3)

        if total_calls == 0:
            return None

        pcr  = round(total_puts / total_calls, 3)
        skew = None
        if put_ivs and call_ivs:
            avg_put  = sum(put_ivs)  / len(put_ivs)  * 100
            avg_call = sum(call_ivs) / len(call_ivs) * 100
            skew = round(avg_put - avg_call, 2)

        return {
            "pcr":         pcr,
            "total_puts":  total_puts,
            "total_calls": total_calls,
            "skew":        skew,
        }
    except Exception as e:
        print(f"  ⚠ {ticker} 期权数据失败: {e}")
        return None


def calc_vix_percentile() -> float | None:
    """VIX 当前值在过去 52 周历史中的分位数（0-100）"""
    try:
        import yfinance as yf
        hist = yf.Ticker("^VIX").history(period="1y", interval="1d")
        if hist.empty:
            return None
        closes = hist["Close"].dropna()
        if len(closes) < 10:
            return None
        current = float(closes.iloc[-1])
        below   = (closes < current).sum()
        pct     = round(below / len(closes) * 100, 1)
        return pct, round(current, 2)
    except Exception as e:
        print(f"  ⚠ VIX 数据失败: {e}")
        return None, None


def main():
    today = date.today()
    print(f"期权链异动扫描开始... {today}")

    # VIX 分位数
    vix_pct, vix_current = calc_vix_percentile()
    print(f"  VIX: {vix_current} | 分位数: {vix_pct}%")

    # SPY PCR
    print("  计算 SPY 期权...")
    spy_result = calc_pcr("SPY")
    spy_pcr    = spy_result["pcr"]  if spy_result else None
    spy_skew   = spy_result["skew"] if spy_result else None
    if spy_result:
        print(f"  SPY PCR: {spy_pcr} | Skew: {spy_skew}")

    # QQQ PCR
    print("  计算 QQQ 期权...")
    qqq_result = calc_pcr("QQQ")
    qqq_pcr    = qqq_result["pcr"]  if qqq_result else None
    if qqq_result:
        print(f"  QQQ PCR: {qqq_pcr}")

    # 合成信号
    bearish_flags = 0
    flag_details  = []

    if spy_pcr is not None and spy_pcr > PCR_BEARISH_THRESHOLD:
        bearish_flags += 1
        flag_details.append(f"SPY PCR={spy_pcr}>{PCR_BEARISH_THRESHOLD}")

    if vix_pct is not None and vix_pct > VIX_PCT_THRESHOLD:
        bearish_flags += 1
        flag_details.append(f"VIX分位数={vix_pct}%>{VIX_PCT_THRESHOLD}%")

    if spy_skew is not None and spy_skew > SKEW_THRESHOLD:
        bearish_flags += 1
        flag_details.append(f"Skew={spy_skew}>{SKEW_THRESHOLD}")

    if bearish_flags >= 2:
        signal = "bearish_hedge"
        signal_cn = "机构对冲升级"
    elif bearish_flags == 1:
        signal = "neutral"
        signal_cn = "中性偏谨慎"
    else:
        signal = "bullish"
        signal_cn = "看涨为主"

    kv_data = {
        "date":           today.isoformat(),
        "spy_pcr":        spy_pcr,
        "qqq_pcr":        qqq_pcr,
        "spy_skew":       spy_skew,
        "vix_current":    vix_current,
        "vix_percentile": vix_pct,
        "signal":         signal,
        "signal_cn":      signal_cn,
        "bearish_flags":  bearish_flags,
        "flag_details":   flag_details,
        "thresholds": {
            "pcr":     PCR_BEARISH_THRESHOLD,
            "vix_pct": VIX_PCT_THRESHOLD,
            "skew":    SKEW_THRESHOLD,
        },
    }

    push_kv("signal:options:latest", kv_data)
    print(f"\n  综合信号: {signal_cn}（{bearish_flags}/3 看空标志）")
    for d in flag_details:
        print(f"    ⚠ {d}")


if __name__ == "__main__":
    main()
