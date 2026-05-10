"""
invest_pool_strategy.py — 周六运行，聪明钱投资池策略

从 Cloudflare KV 读取 7 个信号源，交叉计分，选出 Top 8 等权持仓
（2+信号源优先，不足则补1+信号源高分标的，均不足时持 CASH）

输出：
  - {SCRIPT_DIR}/invest_pool_positions.json（本地缓存，供每日 Excel / IB Paper 读取）
  - KV: tracker:invest_pool:latest

计分规则（同 summary.js）：
  insider  极强=3 / 强=2 / 中=1
  congress ★★★=3 / ★★=2 / ★=1，bipartisan +0.5
  tenx     score≥8.5=3 / ≥7=2 / ≥5.5=1
  squeeze  score≥80=2 / else=1
  guru     min(持有基金数, 3)
  strategy 权重≥10%=2 / ≥2%=1
"""

import os
import sys
import json
import math
import shutil
import subprocess
import tempfile
import time
from collections import defaultdict
from datetime import datetime

_BASE = os.path.dirname(os.path.abspath(__file__))
_KV_NS = "a19249b2148042b38f7830b98b6f58aa"
_LOCAL_WRANGLER = os.path.join(_BASE, "node_modules", ".bin", "wrangler")
_OUTPUT_FILE = os.path.join(_BASE, "invest_pool_positions.json")


# ── 环境变量 ─────────────────────────────────────────────────────────
def _load_env() -> dict:
    env_file = os.path.join(_BASE, ".env.local")
    result = {}
    if os.path.exists(env_file):
        with open(env_file) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, _, v = line.partition("=")
                    result[k.strip()] = v.strip()
    return result

_ENV_LOCAL = _load_env()

def _wrangler_env():
    return {
        **os.environ,
        **_ENV_LOCAL,
        "npm_config_cache": "/tmp/npm-cache",
        "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:" + os.environ.get("PATH", ""),
    }

def _wrangler_cmd():
    if shutil.which("wrangler"):
        return ["wrangler"]
    if os.path.isfile(_LOCAL_WRANGLER):
        return [_LOCAL_WRANGLER]
    return ["/usr/local/bin/npx", "--yes", "wrangler@4"]


# ── KV 读写 ───────────────────────────────────────────────────────────
def _get_kv(key: str) -> dict | None:
    """从 KV 读取 JSON，失败返回 None"""
    try:
        result = subprocess.run(
            [*_wrangler_cmd(), "kv", "key", "get", "--remote",
             f"--namespace-id={_KV_NS}", key],
            capture_output=True, text=True, timeout=30,
            cwd=_BASE, env=_wrangler_env(),
        )
        if result.returncode == 0 and result.stdout.strip():
            return json.loads(result.stdout.strip())
    except Exception as e:
        print(f"  ⚠ KV 读取失败 [{key}]: {e}")
    return None


def _push_kv(key: str, data: dict, max_retries: int = 3) -> bool:
    """推送到 KV"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json",
                                     encoding="utf-8", delete=False) as tf:
        json.dump(data, tf, ensure_ascii=False)
        tmp = tf.name
    try:
        for attempt in range(1, max_retries + 1):
            result = subprocess.run(
                [*_wrangler_cmd(), "kv", "key", "put", "--remote",
                 f"--namespace-id={_KV_NS}", "--path", tmp, key],
                capture_output=True, text=True, timeout=60,
                cwd=_BASE, env=_wrangler_env(),
            )
            if result.returncode == 0:
                print(f"  [KV] ✓ {key}（第 {attempt} 次）")
                return True
            err = result.stderr.strip()[:200]
            if attempt < max_retries:
                print(f"  [KV] ⚠ 第 {attempt}/{max_retries} 次失败: {err}，10s 后重试...")
                time.sleep(10)
            else:
                print(f"  [KV] ✘ 推送失败（已放弃）: {err}")
    finally:
        os.unlink(tmp)
    return False


# ── Pool 计分 ─────────────────────────────────────────────────────────
def _add(pool: dict, ticker: str, company: str,
         source: str, pts: float, label: str) -> None:
    if not ticker:
        return
    if ticker not in pool:
        pool[ticker] = {
            "ticker": ticker,
            "company": company or ticker,
            "score": 0.0,
            "sources": set(),
            "signals": [],
            "has_sell_warning": False,
        }
    p = pool[ticker]
    if p["company"] == p["ticker"] and company and company != ticker:
        p["company"] = company
    p["score"] += pts
    p["sources"].add(source)
    p["signals"].append({"type": source, "pts": round(pts, 2), "label": label})


def _fmt_val(v: float) -> str:
    if not v or v <= 0:
        return ""
    if v >= 1e6:
        return f"${v/1e6:.1f}M"
    if v >= 1e3:
        return f"${v/1e3:.0f}K"
    return f"${v:.0f}"


def compute_invest_pool() -> list:
    """读取所有 KV 信号源，计算并返回完整 Pool（已按 score 降序排列）"""

    print("  读取 KV 信号源...")
    keys = [
        "tracker:insider:latest",
        "tracker:insider:sells:latest",
        "tracker:congress:latest",
        "tracker:tenx:latest",
        "tracker:squeeze:latest",
        "tracker:guru:latest",
        "tier2:signal:latest",
    ]
    # 串行读取（wrangler 不支持真正并发进程）
    kvs = {}
    for k in keys:
        kvs[k] = _get_kv(k)
        print(f"    {k}: {'✓' if kvs[k] else '✗ 空'}")

    pool: dict = {}

    # ── 1. 内幕买入 ─────────────────────────────────────────────────
    insider_data = kvs["tracker:insider:latest"] or []
    insider_trades = insider_data if isinstance(insider_data, list) \
        else insider_data.get("trades", [])
    score_map = {"极强": 3, "强": 2, "中": 1}
    for t in insider_trades:
        if t.get("txType") == "sell":
            continue
        pts = score_map.get(t.get("signal", ""), 0)
        if pts <= 0:
            continue
        val_str = _fmt_val(t.get("value", 0))
        label = f"{t.get('owner', '')}（{t.get('title', '—')}）{val_str + '买入，' if val_str else ''}{t.get('signal', '')}信号"
        _add(pool, t.get("ticker", ""), t.get("company", ""), "insider", pts, label)

    # ── 2. 内幕卖出预警 ─────────────────────────────────────────────
    sells_data = kvs["tracker:insider:sells:latest"] or []
    sells_trades = sells_data if isinstance(sells_data, list) \
        else sells_data.get("trades", [])
    for t in sells_trades:
        ticker = t.get("ticker", "")
        if ticker and ticker in pool:
            pool[ticker]["has_sell_warning"] = True

    # ── 3. 国会信号 ─────────────────────────────────────────────────
    congress_raw  = kvs["tracker:congress:latest"] or {}
    congress_data = congress_raw if isinstance(congress_raw, dict) else {}
    level_map = {"★★★": 3, "★★": 2, "★": 1}
    for sig in congress_data.get("signals", []):
        if sig.get("direction") != "buy":
            continue
        pts = level_map.get(sig.get("level", ""), 0) \
              + (0.5 if sig.get("bipartisan") else 0)
        if pts <= 0:
            continue
        buyers = sig.get("buyers", [])
        buyer_str = "、".join(
            b.get("person", "").split()[-1] for b in buyers[:3] if b.get("person")
        )
        label = (f"{sig.get('buyCount', '')}位议员买入"
                 f"{'（两党共识）' if sig.get('bipartisan') else ''}，"
                 f"{sig.get('level', '')}"
                 f"{' · ' + buyer_str if buyer_str else ''}")
        _add(pool, sig.get("ticker", ""), sig.get("asset", ""), "congress", pts, label)

    # ── 4. 十倍股雷达 ───────────────────────────────────────────────
    tenx_data = kvs["tracker:tenx:latest"] or {}
    for s in tenx_data.get("results", []):
        score = float(s.get("overall_score") or 0)
        pts = 3 if score >= 8.5 else 2 if score >= 7.0 else 1 if score >= 5.5 else 0
        if pts <= 0:
            continue
        reason = (s.get("buy_reason") or "")[:55]
        if len(s.get("buy_reason") or "") > 55:
            reason += "…"
        label = (f"{s.get('industry_cn') or s.get('sector_cn') or ''} "
                 f"{score:.1f}分{(' — ' + reason) if reason else ''}")
        _add(pool, s.get("ticker", ""), s.get("name", ""), "tenx", pts, label.strip())

    # ── 5. 轧空扫描（仅对已有其他信号的标的叠加，作为技术确认）─────
    squeeze_data = kvs["tracker:squeeze:latest"] or {}
    for s in squeeze_data.get("results", []):
        ticker = s.get("ticker", "")
        if not ticker or ticker not in pool:  # 只增强已在池中的标的
            continue
        squeeze_score = float(s.get("score") or 0)
        pts = 2 if squeeze_score >= 80 else 1
        short_f = s.get("short_float")
        label = (f"空头比率{short_f}%" if short_f is not None else "做空比率—") \
              + f"，爆仓压力{squeeze_score:.0f}分"
        _add(pool, ticker, ticker, "squeeze", pts, label)

    # ── 6. Guru 持仓 ────────────────────────────────────────────────
    guru_data = kvs["tracker:guru:latest"] or []
    guru_funds = guru_data if isinstance(guru_data, list) \
        else guru_data.get("funds", [])
    guru_holdings: dict = defaultdict(set)
    for fund in guru_funds:
        fund_name = fund.get("name") or fund.get("fund") or "?"
        for h in fund.get("holdings", []):
            ticker = h.get("ticker", "")
            if ticker:
                guru_holdings[ticker].add(fund_name)
    for ticker, gurus in guru_holdings.items():
        gurus_list = sorted(gurus)
        pts = min(len(gurus_list), 3)
        if pts <= 0:
            continue
        label = f"{len(gurus_list)}位大师持仓：{'、'.join(gurus_list[:3])}"
        _add(pool, ticker, ticker, "guru", float(pts), label)

    # ── 7. 制度集成策略持仓 ─────────────────────────────────────────
    strategy_data = kvs["tier2:signal:latest"] or {}
    positions_map = strategy_data.get("positions", {})
    regime = strategy_data.get("regime", "")
    for ticker, weight in positions_map.items():
        if ticker == "CASH" or not weight or float(weight) < 0.02:
            continue
        w = float(weight)
        pts = 2.0 if w >= 0.10 else 1.0
        label = f"制度集成策略持仓 {w*100:.1f}%{'（' + regime + '制度）' if regime else ''}"
        _add(pool, ticker, ticker, "strategy", pts, label)

    # ── 序列化 Set，排序 ────────────────────────────────────────────
    result = []
    for p in pool.values():
        p["source_count"] = len(p["sources"])
        p["sources"] = sorted(p["sources"])
        p["score"] = round(p["score"], 2)
        result.append(p)
    result.sort(key=lambda p: (-p["score"], -p["source_count"]))
    return result


def build_positions(pool_members: list) -> dict:
    """等权持仓：先取 2+源 成员，不足再补 1+源 高分标的，总共 8 只"""
    TARGET = 8
    tier2 = [p for p in pool_members if p["source_count"] >= 2][:TARGET]
    if len(tier2) < TARGET:
        tier1 = [p for p in pool_members
                 if p["source_count"] == 1 and p not in tier2]
        tier2 = tier2 + tier1[:TARGET - len(tier2)]

    selected = tier2[:TARGET]
    n = len(selected)
    if n == 0:
        return {"CASH": 1.0}
    w = round(1.0 / n, 6)
    return {p["ticker"]: w for p in selected}


# ── 主入口 ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("💡  聪明钱投资池 — 开始计算...")

    all_pool = compute_invest_pool()

    if not all_pool:
        print("  ⚠ 所有 KV 均为空，跳过")
        sys.exit(0)

    positions = build_positions(all_pool)
    pool_members = [p for p in all_pool
                    if p["ticker"] in positions]

    today = datetime.now().strftime("%Y-%m-%d")
    output = {
        "date":         today,
        "positions":    positions,
        "pool_members": pool_members,
        "total_pool":   len(all_pool),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    # 保存本地缓存
    with open(_OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"  本地缓存: {_OUTPUT_FILE}")
    print(f"  选出标的: {list(positions.keys())}")

    # 推送 KV
    _push_kv("tracker:invest_pool:latest", output)

    # 打印摘要
    pool_cnt  = sum(1 for p in pool_members if p["source_count"] >= 2)
    print(f"\n📊 投资池摘要 ({today})")
    print(f"  总 Pool 候选: {len(all_pool)} 只 | 2+源成员: {pool_cnt} 只 | 入选: {len(positions)} 只")
    for i, p in enumerate(pool_members, 1):
        src_str = "+".join(p["sources"])
        print(f"  #{i:2d} {p['ticker']:<6} {p['score']:.1f}分  [{src_str}]")
