"""
tier_delivery.py — 套餐分档文件分发
=====================================================
每次日/月任务完成后自动将产出文件归档到三档套餐目录。

目录结构：
  delivery/
  ├── tier1_free/                         # 免费版
  │   ├── nav_chart_data.js               # 净值曲线（月度更新）
  │   ├── regime_YYYYMMDD.json            # 制度状态（延迟1日）
  │   └── monthly_top5_YYYYMM.json        # 月度 Top5 持仓摘要
  │
  ├── tier2_pro/                          # 专业版
  │   ├── daily_positions_YYYYMMDD.xlsx   # 每日完整仓位（归档版）
  │   ├── daily_positions_latest.xlsx     # 每日完整仓位（最新）
  │   ├── regime_YYYYMMDD.json            # 制度状态（实时）
  │   ├── signal_YYYYMMDD.json            # 调仓信号（有信号时生成）
  │   └── hk_dividend/
  │       ├── review_YYYYMMDD.xlsx        # 高股息每日复盘（归档版）
  │       └── review_latest.xlsx          # 高股息每日复盘（最新）
  │
  └── tier3_inst/                         # 机构版（tier2 全量 + 月报）
      ├── daily_positions_YYYYMMDD.xlsx   # 同步自 tier2
      ├── daily_positions_latest.xlsx     # 同步自 tier2
      ├── regime_YYYYMMDD.json            # 同步自 tier2
      ├── signal_YYYYMMDD.json            # 同步自 tier2（有信号时）
      ├── monthly_report_YYYYMM.xlsx      # 月度回测报告（机构专属）
      ├── strategy_equity_YYYYMM.png      # 10年净值曲线（归档版）
      ├── strategy_equity_latest.png      # 10年净值曲线（最新）
      └── hk_dividend/
          ├── review_YYYYMMDD.xlsx        # 同步自 tier2
          ├── review_latest.xlsx          # 同步自 tier2
          ├── framework_YYYYMM.docx       # Word研究报告（归档版）
          └── framework_latest.docx       # Word研究报告（最新）

调用方式：
  from tier_delivery import deliver_daily, deliver_monthly, deliver_hk, deliver_hk_word
"""

import os
import sys
import json
import shutil
import glob
from datetime import datetime

_BASE         = os.path.dirname(os.path.abspath(__file__))
DELIVERY_ROOT = os.path.join(_BASE, "delivery")
TIER1         = os.path.join(DELIVERY_ROOT, "tier1_free")
TIER2         = os.path.join(DELIVERY_ROOT, "tier2_pro")
TIER3         = os.path.join(DELIVERY_ROOT, "tier3_inst")
HIST_DIR      = os.path.join(_BASE, "run_history_v2")

# wrangler 调用命令：优先全局安装，回退到 npx（launchd 环境 PATH 可能残缺）
_NPX = "/usr/local/bin/npx"
_WRANGLER: list = (
    ["wrangler"] if shutil.which("wrangler")
    else [_NPX, "--yes", "wrangler@3"]
)
_WRANGLER_ENV  = {**os.environ, "npm_config_cache": "/tmp/npm-cache"}
_KV_NS_ID      = "a19249b2148042b38f7830b98b6f58aa"   # TIER1_KV namespace ID

# 高股息子模型产出路径（与 daily_review.py / build_word.py 保持一致）
_HK_DIR      = os.path.join(_BASE, "high_dividend_low_vol")
HK_EXCEL_SRC = os.path.join(_HK_DIR, "高股息低波动模型.xlsx")
HK_WORD_SRC  = os.path.join(_HK_DIR, "高股息低波动模型框架说明_v3.docx")


# ══════════════════════════════════════════════════════════════════════
#  公共工具
# ══════════════════════════════════════════════════════════════════════

def _mkdir(*paths: str) -> None:
    for p in paths:
        os.makedirs(p, exist_ok=True)


def _cp(src: str, dst: str) -> bool:
    """安全复制：源文件不存在时静默跳过，返回是否成功。"""
    if not os.path.exists(src):
        return False
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
    return True


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _latest_daily_json() -> dict:
    """读取 run_history_v2/ 中最新的日度 JSON，返回 dict（失败返回 {}）。"""
    files = sorted(glob.glob(os.path.join(HIST_DIR, "2*.json")))
    if not files:
        return {}
    try:
        with open(files[-1], encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _prev_daily_json(before_yyyymmdd: str) -> dict:
    """返回 before_yyyymmdd 之前（不含）最新的日度 JSON（用于免费层延迟1日）。"""
    files = sorted(glob.glob(os.path.join(HIST_DIR, "2*.json")))
    for fpath in reversed(files):
        if os.path.basename(fpath)[:8] < before_yyyymmdd:
            try:
                with open(fpath, encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return {}
    # 没有更早的文件时，回退到最新（兜底）
    return _latest_daily_json()


# ══════════════════════════════════════════════════════════════════════
#  Cloudflare KV 推送（将 tier1 数据写入 CF KV，供网站 API 读取）
# ══════════════════════════════════════════════════════════════════════

def _push_kv(key: str, data: dict) -> None:
    """
    通过 wrangler CLI 将数据写入 Cloudflare KV（TIER1_KV 绑定）。
    使用临时文件传值（避免命令行参数长度限制），失败时静默跳过。
    """
    import subprocess, tempfile
    try:
        value = json.dumps(data, ensure_ascii=False)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json',
                                         encoding='utf-8', delete=False) as tf:
            tf.write(value)
            tmp_path = tf.name
        result = subprocess.run(
            [*_WRANGLER, "kv:key", "put",
             f"--namespace-id={_KV_NS_ID}",
             "--path", tmp_path, key],
            capture_output=True, text=True, timeout=60,
            cwd=_BASE, env=_WRANGLER_ENV,
        )
        os.unlink(tmp_path)
        if result.returncode == 0:
            print(f"     [KV] ✓ {key}")
        else:
            print(f"     [KV] ⚠ {key} 推送失败: {result.stderr.strip()[:200]}")
    except Exception as e:
        print(f"     [KV] ⚠ KV 推送异常: {e}")


def _push_kv_excel(key: str, filepath: str, filename: str, date_str: str) -> None:
    """
    将 Excel 文件 base64 编码后存入 Cloudflare KV，供 tier2-download API 下载。
    直接将 JSON 字符串作为参数传给 wrangler（macOS exec 限制远大于文件大小）。
    """
    import base64
    if not os.path.exists(filepath):
        print(f"     [KV] ⚠ {key} 源文件不存在，跳过：{filepath}")
        return
    try:
        with open(filepath, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        size_kb = os.path.getsize(filepath) // 1024
        _push_kv(key, {"filename": filename, "data_b64": b64, "updated": date_str})
        # _push_kv 内部已打印 ✓，此处补充文件大小
        print(f"             ({size_kb}KB Excel)")
    except Exception as e:
        print(f"     [KV] ⚠ 文件编码异常: {e}")


def _get_kv(key: str):
    """从 Cloudflare KV 读取一个 Key，返回原始字符串（失败返回 None）。"""
    import subprocess
    try:
        result = subprocess.run(
            [*_WRANGLER, "kv:key", "get",
             f"--namespace-id={_KV_NS_ID}", key],
            capture_output=True, text=True, timeout=60,
            cwd=_BASE, env=_WRANGLER_ENV,
        )
        return result.stdout.strip() if result.returncode == 0 else None
    except Exception:
        return None


def _list_kv_keys(prefix: str) -> list:
    """列出 Cloudflare KV 中指定前缀的所有 Key 名，返回 list[str]（失败返回 []）。"""
    import subprocess
    try:
        result = subprocess.run(
            [*_WRANGLER, "kv:key", "list",
             f"--namespace-id={_KV_NS_ID}", "--prefix", prefix],
            capture_output=True, text=True, timeout=60,
            cwd=_BASE, env=_WRANGLER_ENV,
        )
        if result.returncode == 0:
            items = json.loads(result.stdout.strip())
            return [item["name"] for item in items if "name" in item]
        return []
    except Exception:
        return []


_REGIME_LABELS = {
    "bull":    "牛市·低波动",
    "bull_lv": "牛市·低波动",
    "bull_hv": "牛市·高波动",
    "neutral": "中性",
    "bear":    "熊市·防御",
    "bear_lv": "熊市·低波动",
    "bear_hv": "熊市·高波动",
}


def _send_regime_alert(old_regime: str, new_regime: str, emails: list,
                       api_key: str, from_addr: str) -> None:
    """通过 Resend 批量发送制度切换提醒邮件（每批最多100封，使用 stdlib urllib）。"""
    import urllib.request
    old_label = _REGIME_LABELS.get(old_regime, old_regime)
    new_label = _REGIME_LABELS.get(new_regime, new_regime)
    subject   = f"QuantEdge 市场制度切换：{old_label} → {new_label}"
    html_body = f"""
<div style="font-family:-apple-system,sans-serif;max-width:520px;margin:0 auto;
            padding:36px 32px;background:#0D1626;color:#F1F5F9;border-radius:12px;
            border:1px solid #1E2E45;">
  <div style="font-size:1.2rem;font-weight:800;margin-bottom:4px;">
    Quant<span style="color:#3B82F6">Edge</span>
  </div>
  <div style="color:#64748B;font-size:0.8rem;margin-bottom:28px;">制度切换提醒</div>
  <h2 style="font-size:1.1rem;font-weight:700;margin-bottom:16px;">市场制度已发生变化</h2>
  <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;
              padding:16px 20px;margin-bottom:24px;font-size:0.95rem;">
    <span style="color:#94A3B8;">{old_label}</span>
    <span style="margin:0 12px;color:#64748B;">→</span>
    <span style="color:#3B82F6;font-weight:700;">{new_label}</span>
  </div>
  <p style="color:#CBD5E1;font-size:0.88rem;line-height:1.7;margin-bottom:24px;">
    系统已根据最新制度状态调整策略权重。免费版仪表盘将于明日更新，
    专业版用户可实时查看完整持仓与调仓信号。
  </p>
  <a href="https://www.quantedgefund.com/tier1"
     style="display:inline-block;padding:12px 24px;background:#3B82F6;color:#fff;
            text-decoration:none;border-radius:8px;font-weight:600;font-size:0.9rem;">
    查看仪表盘
  </a>
  <div style="margin-top:24px;padding-top:16px;border-top:1px solid #1E2E45;
              color:#64748B;font-size:0.75rem;line-height:1.6;">
    您收到此邮件是因为您订阅了 QuantEdge 市场制度提醒。
  </div>
</div>
"""
    for i in range(0, len(emails), 100):
        batch = emails[i: i + 100]
        payload = json.dumps([
            {"from": from_addr, "to": email,
             "subject": subject, "html": html_body}
            for email in batch
        ], ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            "https://api.resend.com/emails/batch",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30):
                print(f"     [P4] 制度提醒已发送 {len(batch)} 封（批次 {i // 100 + 1}）")
        except Exception as e:
            print(f"     [P4] 制度提醒发送失败（批次 {i // 100 + 1}）: {e}")


# ══════════════════════════════════════════════════════════════════════
#  对外接口
# ══════════════════════════════════════════════════════════════════════

def deliver_daily(data: dict) -> None:
    """
    每日任务（daily_record.py）完成后调用。

    Parameters
    ----------
    data : dict
        _load_latest_json() 返回的当日 JSON 数据。

    产出
    ----
    tier1 : regime（延迟1日 JSON）
    tier2 : daily_positions.xlsx（带日期 + latest）+ regime + signal
    tier3 : tier2 全量同步
    """
    run_date = data.get("run_date") or datetime.now().strftime("%Y-%m-%d")
    yyyymmdd = run_date.replace("-", "")

    _mkdir(TIER1, TIER2, TIER3,
           os.path.join(TIER2, "hk_dividend"),
           os.path.join(TIER3, "hk_dividend"))

    # ── Tier 1：制度状态（延迟1日）────────────────────────────────
    prev = _prev_daily_json(yyyymmdd)
    if prev:
        free_regime = {
            "date":      prev.get("run_date"),
            "regime":    prev.get("regime"),
            "vix":       prev.get("vix"),
            "vol_scale": prev.get("vol_scale"),
            "note":      "delayed_1_day — free tier",
        }
        _write_json(os.path.join(TIER1, f"regime_{yyyymmdd}.json"), free_regime)

    # ── Tier 2：完整仓位报告 ──────────────────────────────────────
    src_xlsx = os.path.join(_BASE, "daily_positions.xlsx")
    _cp(src_xlsx, os.path.join(TIER2, f"daily_positions_{yyyymmdd}.xlsx"))
    _cp(src_xlsx, os.path.join(TIER2, "daily_positions_latest.xlsx"))

    # 制度状态（实时）
    regime_data = {
        "run_date":           data.get("run_date"),
        "run_time":           data.get("run_time"),
        "regime":             data.get("regime"),
        "vix":                data.get("vix"),
        "vol_scale":          data.get("vol_scale"),
        "momentum_ic":        data.get("momentum_ic"),
        "port_drawdown":      data.get("port_drawdown"),
        "cb_triggered":       data.get("cb_triggered"),
        "rebal_signal":       data.get("rebal_signal"),
        "td_since_rebal":     data.get("td_since_rebal"),
        "ensemble_breakdown": data.get("ensemble_breakdown", []),
        "top3":               data.get("top3", []),
    }
    _write_json(os.path.join(TIER2, f"regime_{yyyymmdd}.json"), regime_data)

    # 调仓信号（有信号时才生成）
    signal = data.get("rebal_signal")
    if signal:
        sig_data = {
            "run_date":  data.get("run_date"),
            "run_time":  data.get("run_time"),
            "signal":    signal,
            "regime":    data.get("regime"),
            "positions": data.get("positions", {}),
            "composite": data.get("composite", {}),
        }
        _write_json(os.path.join(TIER2, f"signal_{yyyymmdd}.json"), sig_data)

    # ── Tier 3：同步 Tier 2 所有日度文件 ─────────────────────────
    for fname in [
        f"daily_positions_{yyyymmdd}.xlsx",
        "daily_positions_latest.xlsx",
        f"regime_{yyyymmdd}.json",
        f"signal_{yyyymmdd}.json",
    ]:
        src = os.path.join(TIER2, fname)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(TIER3, fname))

    # ── 推送 tier1 制度数据到 Cloudflare KV ──────────────────────
    if prev:
        _push_kv("tier1:regime:latest", free_regime)

    # ── 推送 tier2 完整持仓到 Cloudflare KV（实时，非延迟）────────
    # 读取标的元数据（sector / market / name）
    _meta_path = os.path.join(_BASE, "ticker_meta_cache.json")
    _ticker_meta: dict = {}
    if os.path.exists(_meta_path):
        try:
            with open(_meta_path, encoding="utf-8") as _mf:
                _all_meta = json.load(_mf)
            _positions = data.get("positions", {})
            _ticker_meta = {t: _all_meta[t] for t in _positions if t in _all_meta}
        except Exception:
            pass

    tier2_kv = {
        "run_date":           data.get("run_date"),
        "run_time":           data.get("run_time"),
        "signal":             data.get("rebal_signal") or "watch",
        "regime":             data.get("regime"),
        "vix":                data.get("vix"),
        "vol_scale":          data.get("vol_scale"),
        "positions":          data.get("positions", {}),
        "composite":          data.get("composite", {}),
        "ensemble_breakdown": data.get("ensemble_breakdown", []),
        "scores_raw":         data.get("scores_raw", {}),
        "ticker_meta":        _ticker_meta,
    }
    _push_kv("tier2:signal:latest", tier2_kv)

    # ── 推送 tier2 仓位报告 Excel 到 KV（供在线下载）────────────────
    _push_kv_excel(
        "tier2:file:positions_latest",
        src_xlsx,
        f"positions_{yyyymmdd}.xlsx",
        run_date,
    )

    # ── P4：制度变化邮件提醒 ───────────────────────────────────────
    if prev:
        current_regime = free_regime.get("regime")
        last_raw = _get_kv("meta:last_notified_regime")
        if last_raw is None:
            # 首次运行，仅初始化，不发通知
            _push_kv("meta:last_notified_regime", {"regime": current_regime})
            print("     [P4] 初始化制度基准，不发送通知")
        else:
            try:
                last_regime = json.loads(last_raw).get("regime")
            except Exception:
                last_regime = last_raw.strip('"')
            if last_regime != current_regime:
                emails = [k[len("user:"):] for k in _list_kv_keys("user:")]
                api_key  = os.environ.get("RESEND_API_KEY", "")
                from_addr = os.environ.get("RESEND_FROM",
                                           "QuantEdge <noreply@quantedgefund.com>")
                if emails and api_key:
                    print(f"     [P4] 制度切换 {last_regime} → {current_regime}，"
                          f"发送通知至 {len(emails)} 位用户")
                    _send_regime_alert(last_regime, current_regime,
                                       emails, api_key, from_addr)
                elif not api_key:
                    print("     [P4] RESEND_API_KEY 未设置，跳过邮件通知（请在 ~/.zshrc 中 export）")
                _push_kv("meta:last_notified_regime", {"regime": current_regime})

    _log("日度分发", run_date, {
        "tier1": [f"regime_{yyyymmdd}.json"],
        "tier2": [f"daily_positions_{yyyymmdd}.xlsx", f"regime_{yyyymmdd}.json"]
                 + ([f"signal_{yyyymmdd}.json"] if signal else []),
        "tier3": "← tier2 同步",
    })


def deliver_monthly(ym: str = None) -> None:
    """
    月度任务（monthly_report.py）完成后调用。

    Parameters
    ----------
    ym : str, optional
        '202603' 格式，默认当月。

    产出
    ----
    tier1 : nav_chart_data.js + monthly_top5_YYYYMM.json
    tier3 : monthly_report_YYYYMM.xlsx + strategy_equity_YYYYMM.png（+ latest）
    """
    if ym is None:
        ym = datetime.now().strftime("%Y%m")

    _mkdir(TIER1, TIER3, os.path.join(TIER3, "hk_dividend"))

    # ── Tier 1：净值曲线 JS + Top5 摘要 ──────────────────────────
    chart_src = os.path.join(_BASE, "website", "chart_data.js")
    _cp(chart_src, os.path.join(TIER1, "nav_chart_data.js"))

    d = _latest_daily_json()
    if d:
        positions = d.get("positions", {})
        top5 = sorted(positions.items(), key=lambda x: -x[1])[:5]
        total_weight = sum(positions.values())
        cash_pct = round(max(0.0, 1.0 - total_weight) * 100, 2)
        summary = {
            "month":          ym,
            "run_date":       d.get("run_date"),
            "regime":         d.get("regime"),
            "cash_pct":       cash_pct,
            "top5_holdings":  [
                {"ticker": t, "weight_pct": round(w * 100, 2)}
                for t, w in top5
            ],
            "note": "free_tier — top5 only, full weights in pro/inst",
        }
        _write_json(os.path.join(TIER1, f"monthly_top5_{ym}.json"), summary)
        # 推送 top5 数据到 Cloudflare KV
        _push_kv("tier1:top5:latest", summary)

    # ── Tier 3：月度报告 + 净值曲线图 ────────────────────────────
    monthly_src = os.path.join(_BASE, f"monthly_report_{ym}.xlsx")
    _cp(monthly_src, os.path.join(TIER3, f"monthly_report_{ym}.xlsx"))

    equity_src = os.path.join(_BASE, "strategy_equity_10y.png")
    _cp(equity_src, os.path.join(TIER3, f"strategy_equity_{ym}.png"))
    _cp(equity_src, os.path.join(TIER3, "strategy_equity_latest.png"))

    _log("月度分发", ym, {
        "tier1": ["nav_chart_data.js", f"monthly_top5_{ym}.json"],
        "tier3": [f"monthly_report_{ym}.xlsx", f"strategy_equity_{ym}.png"],
    })


def deliver_hk(run_date: str = None) -> None:
    """
    高股息每日复盘（daily_review.py）完成后调用。

    Parameters
    ----------
    run_date : str, optional
        'YYYY-MM-DD' 格式，默认今日。

    产出
    ----
    tier2 / tier3 的 hk_dividend/ 目录：
        review_YYYYMMDD.xlsx（归档）+ review_latest.xlsx（最新）
    """
    yyyymmdd = (run_date or datetime.now().strftime("%Y-%m-%d")).replace("-", "")

    t2_hk = os.path.join(TIER2, "hk_dividend")
    t3_hk = os.path.join(TIER3, "hk_dividend")
    _mkdir(t2_hk, t3_hk)

    for dst_dir in (t2_hk, t3_hk):
        _cp(HK_EXCEL_SRC, os.path.join(dst_dir, f"review_{yyyymmdd}.xlsx"))
        _cp(HK_EXCEL_SRC, os.path.join(dst_dir, "review_latest.xlsx"))

    # ── 推送 HK 高股息模型 Excel 到 KV（供在线下载）─────────────────
    _push_kv_excel(
        "tier2:file:hk_review_latest",
        HK_EXCEL_SRC,
        f"hk_review_{yyyymmdd}.xlsx",
        yyyymmdd,
    )
    # 单独记录 HK 文件日期（供 tier2-data API 展示，无需读 base64 数据）
    run_date_fmt = f"{yyyymmdd[:4]}-{yyyymmdd[4:6]}-{yyyymmdd[6:]}"
    _push_kv("tier2:meta:hk_date", {"date": run_date_fmt})

    _log("高股息复盘分发", yyyymmdd, {
        "tier2/hk_dividend": [f"review_{yyyymmdd}.xlsx", "review_latest.xlsx"],
        "tier3/hk_dividend": "← 同步",
    })


def deliver_hk_word() -> None:
    """
    高股息 Word 研报（build_word.py）生成后调用。

    产出
    ----
    tier3/hk_dividend/：framework_YYYYMM.docx（归档）+ framework_latest.docx
    """
    ym = datetime.now().strftime("%Y%m")
    t3_hk = os.path.join(TIER3, "hk_dividend")
    _mkdir(t3_hk)

    _cp(HK_WORD_SRC, os.path.join(t3_hk, f"framework_{ym}.docx"))
    _cp(HK_WORD_SRC, os.path.join(t3_hk, "framework_latest.docx"))

    _log("Word报告分发", ym, {
        "tier3/hk_dividend": [f"framework_{ym}.docx", "framework_latest.docx"],
    })


# ══════════════════════════════════════════════════════════════════════
#  日志输出
# ══════════════════════════════════════════════════════════════════════

def _log(action: str, label: str, files: dict) -> None:
    print(f"\n[tier_delivery] ✓ {action}完成（{label}）")
    for tier, flist in files.items():
        if isinstance(flist, list):
            for fname in flist:
                print(f"   {tier:25s}← {fname}")
        else:
            print(f"   {tier:25s}{flist}")


# ══════════════════════════════════════════════════════════════════════
#  独立运行：手动触发全量分发（调试用）
# ══════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="手动触发套餐文件分发")
    ap.add_argument("--daily",   action="store_true", help="触发日度分发（使用最新 JSON）")
    ap.add_argument("--monthly", action="store_true", help="触发月度分发（当月）")
    ap.add_argument("--hk",      action="store_true", help="触发高股息复盘分发")
    ap.add_argument("--word",    action="store_true", help="触发 Word 报告分发")
    ap.add_argument("--all",     action="store_true", help="触发所有分发")
    args = ap.parse_args()

    if args.daily or args.all:
        d = _latest_daily_json()
        if d:
            deliver_daily(d)
        else:
            print("[tier_delivery] 未找到日度 JSON，跳过 --daily")

    if args.monthly or args.all:
        deliver_monthly()

    if args.hk or args.all:
        deliver_hk()

    if args.word or args.all:
        deliver_hk_word()

    if not any(vars(args).values()):
        ap.print_help()
