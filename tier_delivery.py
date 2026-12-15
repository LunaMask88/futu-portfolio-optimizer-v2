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

# wrangler 调用命令：优先全局安装，其次本地项目安装，回退到 npx（launchd 环境 PATH 可能残缺）
_NPX = "/usr/local/bin/npx"
_LOCAL_WRANGLER = os.path.join(_BASE, "node_modules", ".bin", "wrangler")
_WRANGLER: list = (
    ["wrangler"] if shutil.which("wrangler")
    else [_LOCAL_WRANGLER] if os.path.isfile(_LOCAL_WRANGLER)
    else [_NPX, "--yes", "wrangler@4"]
)
def _load_env_local() -> dict:
    """从 .env.local 读取键值对，作为环境变量补充（launchd 不读 ~/.bash_profile）"""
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

_WRANGLER_ENV  = {
    **os.environ,
    **_load_env_local(),           # 显式注入 .env.local（含 CLOUDFLARE_API_TOKEN）
    "npm_config_cache": "/tmp/npm-cache",
    # launchd 环境 PATH 不含 node，强制补全
    "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:" + os.environ.get("PATH", ""),
}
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

def _sanitize_for_json(obj):
    """递归将 NaN / Infinity 替换为 None，确保生成合规 JSON（JS JSON.parse 不支持 NaN 字面量）。"""
    import math
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_for_json(v) for v in obj]
    return obj


def _push_kv(key: str, data: dict) -> None:
    """
    通过 wrangler CLI 将数据写入 Cloudflare KV（TIER1_KV 绑定）。
    使用临时文件传值（避免命令行参数长度限制），失败时静默跳过。
    """
    import subprocess, tempfile
    try:
        value = json.dumps(_sanitize_for_json(data), ensure_ascii=False)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json',
                                         encoding='utf-8', delete=False) as tf:
            tf.write(value)
            tmp_path = tf.name
        result = subprocess.run(
            [*_WRANGLER, "kv", "key", "put", "--remote",
             f"--namespace-id={_KV_NS_ID}",
             "--path", tmp_path, key],
            capture_output=True, text=True, timeout=120,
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
            [*_WRANGLER, "kv", "key", "get", "--remote",
             f"--namespace-id={_KV_NS_ID}", key],
            capture_output=True, text=True, timeout=120,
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
            [*_WRANGLER, "kv", "key", "list", "--remote",
             f"--namespace-id={_KV_NS_ID}", "--prefix", prefix],
            capture_output=True, text=True, timeout=120,
            cwd=_BASE, env=_WRANGLER_ENV,
        )
        if result.returncode == 0:
            items = json.loads(result.stdout.strip())
            return [item["name"] for item in items if "name" in item]
        return []
    except Exception:
        return []


def _call_send_daily_emails() -> None:
    """
    调用 Cloudflare Pages Function 给所有注册用户发送每日仪表盘直达邮件。
    免费用户收到 tier1 链接，Pro 用户收到 tier2 链接（含制度/信号/VIX）。
    ADMIN_SECRET 从环境变量读取，失败时静默跳过，不影响主流程。
    """
    import urllib.request
    secret = os.environ.get("ADMIN_SECRET", "")
    if not secret:
        print("     [P5b] ADMIN_SECRET 未设置，跳过每日仪表盘邮件")
        return
    req = urllib.request.Request(
        "https://www.quantarcfund.com/api/admin/send-daily-emails",
        data=b"{}",
        headers={
            "Authorization": f"Bearer {secret}",
            "Content-Type": "application/json",
            "User-Agent":   "curl/7.88.1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            print(f"     [P5b] 每日仪表盘邮件: 发送 {body.get('sent', 0)} 封，"
                  f"跳过 {body.get('skipped', 0)}，失败 {body.get('failed', 0)}")
    except Exception as e:
        print(f"     [P5b] 每日仪表盘邮件调用失败（{e}），不影响主流程")


# ── P6 helpers ────────────────────────────────────────────────────────

def _fetch_market_data() -> dict | None:
    """
    从 Yahoo Finance v8 API 获取 SPY 和 HSI 当日涨跌幅。
    无需 API Key，失败时返回 None，不影响主流程。
    """
    import urllib.request as _ur
    result = {}
    tickers = {"spy": "SPY", "hsi": "%5EHSI"}
    for key, sym in tickers.items():
        try:
            url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
                   f"?interval=1d&range=2d")
            req = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with _ur.urlopen(req, timeout=15) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            closes = raw["chart"]["result"][0]["indicators"]["quote"][0]["close"]
            closes = [c for c in closes if c is not None]
            if len(closes) >= 2:
                prev, last = closes[-2], closes[-1]
                pct = (last - prev) / prev * 100
                sign = "+" if pct >= 0 else ""
                result[f"{key}_pct"]   = f"{sign}{pct:.2f}"
                result[f"{key}_price"] = (f"{last:,.2f}" if key == "spy"
                                          else f"{last:,.0f}")
        except Exception as e:
            print(f"     [P6] 市场数据获取失败（{sym}）: {e}")
    return result if result else None


def _fetch_news_rss(n: int = 5) -> list:
    """
    从 CNBC RSS 抓取最新财经新闻标题，无需 API Key。
    失败时返回空列表。
    """
    import urllib.request as _ur
    import xml.etree.ElementTree as ET
    url = ("https://search.cnbc.com/rs/search/combinedcms/view.xml"
           "?partnerId=wrss01&id=10000664")
    try:
        req = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with _ur.urlopen(req, timeout=15) as resp:
            xml_data = resp.read().decode("utf-8")
        root   = ET.fromstring(xml_data)
        titles = []
        for item in root.iter("item"):
            title_el = item.find("title")
            if title_el is not None and title_el.text:
                titles.append(title_el.text.strip())
            if len(titles) >= n:
                break
        return titles
    except Exception as e:
        print(f"     [P6] 新闻 RSS 抓取失败: {e}")
        return []


def _gen_holdings_pie(data: dict, path: str) -> bool:
    """
    用 matplotlib 生成持仓圆环饼图（1080×1080 深色主题），保存到 path。
    """
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.patches as mpatches
        import numpy as np

        positions = data.get("positions", {})
        if not positions:
            return False

        # 按权重降序，取前10，其余合并
        sorted_pos = sorted(positions.items(), key=lambda x: x[1], reverse=True)
        top = sorted_pos[:10]
        others_w = sum(w for _, w in sorted_pos[10:])
        if others_w > 0.001:
            top.append(("Others", others_w))

        labels  = [t for t, _ in top]
        weights = [w for _, w in top]

        # 蓝色系渐变色盘
        base_colors = [
            "#3B82F6", "#60A5FA", "#93C5FD", "#1D4ED8", "#2563EB",
            "#7C3AED", "#8B5CF6", "#A78BFA", "#0EA5E9", "#38BDF8",
            "#64748B",
        ]
        colors = base_colors[:len(labels)]

        bg = "#070D1A"
        fig, ax = plt.subplots(figsize=(10.8, 10.8), facecolor=bg)
        ax.set_facecolor(bg)

        wedges, _ = ax.pie(
            weights,
            labels=None,
            colors=colors,
            startangle=90,
            wedgeprops={"width": 0.55, "edgecolor": bg, "linewidth": 2},
            counterclock=False,
        )

        # 中心文字
        ax.text(0, 0.08, "Portfolio", ha="center", va="center",
                fontsize=18, color="#94A3B8", fontweight="normal")
        ax.text(0, -0.18, "Holdings", ha="center", va="center",
                fontsize=18, color="#94A3B8", fontweight="normal")

        # 图例
        legend_labels = [f"{t}  {w*100:.1f}%" for t, w in zip(labels, weights)]
        patches = [mpatches.Patch(color=c, label=l)
                   for c, l in zip(colors, legend_labels)]
        legend = ax.legend(handles=patches, loc="lower center",
                           bbox_to_anchor=(0.5, -0.22),
                           ncol=3, frameon=False,
                           fontsize=11, labelcolor="#CBD5E1")

        # 标题
        run_date = data.get("run_date", "")
        fig.text(0.5, 0.96, f"Portfolio Holdings — {run_date}",
                 ha="center", va="top", fontsize=16,
                 color="#F1F5F9", fontweight="bold")
        fig.text(0.5, 0.93, "QuantArc Quantitative System",
                 ha="center", va="top", fontsize=11, color="#64748B")

        plt.tight_layout(rect=[0, 0.05, 1, 0.92])
        fig.savefig(path, dpi=100, bbox_inches="tight",
                    facecolor=bg, edgecolor="none")
        plt.close(fig)
        return True
    except Exception as e:
        print(f"     [P6] 持仓饼图生成失败: {e}")
        return False


def _gen_market_card(data: dict, market: dict | None, path: str) -> bool:
    """
    用 matplotlib 生成市场摘要卡片（1080×540 深色主题），保存到 path。
    """
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import FancyBboxPatch

        bg      = "#070D1A"
        bg2     = "#0D1626"
        border  = "#1E2E45"
        t1      = "#F1F5F9"
        t3      = "#94A3B8"
        t4      = "#64748B"
        green   = "#10B981"
        red     = "#EF4444"
        blue    = "#3B82F6"
        gold    = "#F59E0B"

        fig, ax = plt.subplots(figsize=(10.8, 5.4), facecolor=bg)
        ax.set_facecolor(bg)
        ax.set_xlim(0, 10.8)
        ax.set_ylim(0, 5.4)
        ax.axis("off")

        # 背景卡片
        card = FancyBboxPatch((0.3, 0.3), 10.2, 4.8,
                               boxstyle="round,pad=0.1",
                               linewidth=1.5, edgecolor=border,
                               facecolor=bg2)
        ax.add_patch(card)

        # 顶部 logo 行
        ax.text(5.4, 4.7, "QuantArc", ha="center", va="top",
                fontsize=22, color=t1, fontweight="bold")
        ax.text(5.4, 4.25, "Quantitative · Daily Market Update",
                ha="center", va="top", fontsize=11, color=t4)

        # 分隔线
        ax.plot([0.6, 10.2], [3.9, 3.9], color=border, linewidth=1)

        # 左列：制度指标
        regime  = data.get("regime", "N/A")
        signal  = data.get("rebal_signal") or "hold"
        vix     = data.get("vix", "N/A")
        vol_sc  = data.get("vol_scale")
        vs_str  = f"{vol_sc:.0%}" if vol_sc is not None else "N/A"
        run_date = data.get("run_date", "")

        regime_color = green if "bull" in str(regime) else (red if "bear" in str(regime) else gold)

        items_left = [
            ("REGIME",    regime.upper().replace("_", " "), regime_color),
            ("SIGNAL",    signal.upper(), blue),
            ("VIX",       str(vix), gold if float(vix or 0) > 20 else green),
            ("VOL SCALE", vs_str, t1),
        ]
        y_left = 3.5
        for label, val, color in items_left:
            ax.text(1.0, y_left, label, ha="left", va="center",
                    fontsize=9, color=t4, fontweight="bold")
            ax.text(1.0, y_left - 0.35, val, ha="left", va="center",
                    fontsize=17, color=color, fontweight="bold")
            y_left -= 0.88

        # 右列：市场行情
        spy_pct   = market.get("spy_pct",   "N/A") if market else "N/A"
        spy_price = market.get("spy_price", "N/A") if market else "N/A"
        hsi_pct   = market.get("hsi_pct",   "N/A") if market else "N/A"
        hsi_price = market.get("hsi_price", "N/A") if market else "N/A"

        def pct_color(v):
            try:
                return green if float(v) >= 0 else red
            except Exception:
                return t3

        items_right = [
            ("S&P 500 ETF (SPY)", f"{spy_pct}%", f"${spy_price}", pct_color(spy_pct)),
            ("HANG SENG INDEX",   f"{hsi_pct}%", hsi_price,       pct_color(hsi_pct)),
        ]
        y_right = 3.5
        for label, pct, price, color in items_right:
            ax.text(5.8, y_right, label, ha="left", va="center",
                    fontsize=9, color=t4, fontweight="bold")
            ax.text(5.8, y_right - 0.35, pct, ha="left", va="center",
                    fontsize=22, color=color, fontweight="bold")
            ax.text(8.5, y_right - 0.35, price, ha="left", va="center",
                    fontsize=14, color=t3)
            y_right -= 1.0

        ax.text(5.8, 1.4, run_date, ha="left", va="center",
                fontsize=13, color=t4)

        # 底部
        ax.plot([0.6, 10.2], [0.75, 0.75], color=border, linewidth=0.8)
        ax.text(5.4, 0.5, "Not financial advice · For informational purposes only",
                ha="center", va="center", fontsize=9, color=t4)

        fig.savefig(path, dpi=100, bbox_inches="tight",
                    facecolor=bg, edgecolor="none")
        plt.close(fig)
        return True
    except Exception as e:
        print(f"     [P6] 市场摘要卡片生成失败: {e}")
        return False


def _gen_ai_image(regime: str, path: str) -> bool:
    """
    调用 SiliconFlow FLUX API 生成 AI 风格配图，保存到 path。
    需要 SILICONFLOW_API_KEY 环境变量（siliconflow.cn 注册，新用户有免费额度）。
    """
    import urllib.request as _ur
    api_key = os.environ.get("SILICONFLOW_API_KEY", "")
    if not api_key:
        print("     [P6] SILICONFLOW_API_KEY 未设置，跳过 AI 配图"
              "（请注册 siliconflow.cn 获取 Key）")
        return False

    regime_lower = str(regime).lower()
    if "bull" in regime_lower:
        prompt = (
            "quantitative investment dashboard, bull market, upward trending charts, "
            "electric blue glowing lines, dark cinematic background, "
            "professional financial data visualization, 4k, ultra detailed"
        )
    elif "bear" in regime_lower:
        prompt = (
            "financial risk management shield, protective strategy, amber blue warning "
            "indicators, dark professional background, quantitative analysis art, "
            "4k, ultra detailed"
        )
    else:
        prompt = (
            "algorithmic trading system, neural network patterns, dark blue digital art, "
            "glowing circuit lines, cinematic lighting, financial technology, 4k"
        )

    payload = json.dumps({
        "model":              "black-forest-labs/FLUX.1-schnell",
        "prompt":             prompt,
        "image_size":         "1024x1024",
        "num_inference_steps": 4,
        "num_images":          1,
    }).encode("utf-8")

    req = _ur.Request(
        "https://api.siliconflow.cn/v1/images/generations",
        data=payload,
        headers={
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with _ur.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        img_url = body["images"][0]["url"]
        # 下载图片
        img_req = _ur.Request(img_url, headers={"User-Agent": "Mozilla/5.0"})
        with _ur.urlopen(img_req, timeout=30) as img_resp:
            img_bytes = img_resp.read()
        with open(path, "wb") as f:
            f.write(img_bytes)
        return True
    except Exception as e:
        print(f"     [P6] AI 配图生成失败: {e}")
        return False


def _gen_ytd_chart(run_date: str, path: str) -> bool:
    """
    YTD 净值对比图（1080×540）：读取 daily_positions.xlsx「YTD净值」sheet 的
    真实每日 NAV（制度集成策略），对比 SPY / HSI（Yahoo Finance 日度数据）。
    所有系列归一到第一个交易日 = 100。
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    import openpyxl
    import urllib.request as _ur
    from datetime import datetime

    DARK_BG = "#070D1A"
    BLUE    = "#3B82F6"
    GREEN   = "#10B981"
    AMBER   = "#F59E0B"
    MUTED   = "#94A3B8"
    GRID    = "#1E293B"

    # ── 1. 读取 daily_positions.xlsx YTD净值 sheet ───────────────
    xlsx_path = os.path.join(_BASE, "daily_positions.xlsx")
    try:
        wb = openpyxl.load_workbook(xlsx_path, data_only=True)
        ws = wb["YTD净值"]
        rows = [list(r) for r in ws.iter_rows(values_only=True)
                if any(v is not None for v in r)]
    except Exception as e:
        print(f"     [P6] YTD图：读取 daily_positions.xlsx 失败: {e}")
        return False

    header = next((r for r in rows if r[0] == "日期"), None)
    if header is None:
        print("     [P6] YTD图：未找到表头行")
        return False

    # 读取「制度集成」列
    try:
        col_model = header.index("制度集成")
    except ValueError:
        print("     [P6] YTD图：未找到「制度集成」列")
        return False

    model_raw: dict[str, float] = {}
    for r in rows:
        d = r[0]
        if not isinstance(d, str) or len(d) < 10:
            continue
        try:
            datetime.strptime(d[:10], "%Y-%m-%d")
        except ValueError:
            continue
        v = r[col_model]
        if isinstance(v, (int, float)) and v > 0:
            model_raw[d[:10]] = float(v)

    if not model_raw:
        print("     [P6] YTD图：无模型净值数据")
        return False

    sorted_dates  = sorted(model_raw)
    first_date    = sorted_dates[0]
    initial_nav   = 30000.0          # xlsx 初始本金

    # ── 2. Yahoo Finance 获取 SPY / ^HSI 日度收盘 ────────────────
    def _fetch(symbol: str) -> dict[str, float]:
        t1 = int(datetime.strptime(first_date, "%Y-%m-%d").timestamp())
        t2 = int(datetime.strptime(run_date,   "%Y-%m-%d").timestamp()) + 86400
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
            f"?interval=1d&period1={t1}&period2={t2}"
        )
        try:
            req = _ur.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with _ur.urlopen(req, timeout=20) as r:
                d = json.loads(r.read())
            res    = d["chart"]["result"][0]
            tss    = res["timestamp"]
            closes = res["indicators"]["quote"][0]["close"]
            return {
                datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d"): c
                for ts, c in zip(tss, closes) if c
            }
        except Exception as e:
            print(f"     [P6] YTD图：获取 {symbol} 失败: {e}")
            return {}

    spy_raw = _fetch("SPY")
    hsi_raw = _fetch("%5EHSI")
    if not spy_raw or not hsi_raw:
        return False

    # 以各自最早数据点为基准 100
    spy_base = spy_raw[min(spy_raw)]
    hsi_base = hsi_raw[min(hsi_raw)]

    # ── 3. 构建绘图数组（全部归一到 first_date = 100）────────────
    mdl_x = [datetime.strptime(d, "%Y-%m-%d") for d in sorted_dates]
    mdl_y = [model_raw[d] / initial_nav * 100  for d in sorted_dates]

    spy_items = sorted(spy_raw.items())
    spy_x = [datetime.strptime(k, "%Y-%m-%d") for k, _ in spy_items]
    spy_y = [v / spy_base * 100                for _, v in spy_items]

    hsi_items = sorted(hsi_raw.items())
    hsi_x = [datetime.strptime(k, "%Y-%m-%d") for k, _ in hsi_items]
    hsi_y = [v / hsi_base * 100                for _, v in hsi_items]

    # ── 4. 绘图 ──────────────────────────────────────────────────
    fig, ax = plt.subplots(figsize=(10.8, 5.4), facecolor=DARK_BG)
    ax.set_facecolor(DARK_BG)

    ax.plot(spy_x, spy_y, color=BLUE,  linewidth=2.0, label="SPY",       zorder=3)
    ax.plot(hsi_x, hsi_y, color=GREEN, linewidth=2.0, label="HSI",       zorder=3)
    ax.plot(mdl_x, mdl_y, color=AMBER, linewidth=2.5, label="QuantArc", zorder=4)

    # 基准线 100
    ax.axhline(100, color=MUTED, linewidth=0.7, linestyle=":", alpha=0.5)

    # 填色：模型收益区域
    ax.fill_between(mdl_x, 100, mdl_y,
                    where=[y >= 100 for y in mdl_y],
                    color=AMBER, alpha=0.08)

    # 网格
    ax.yaxis.grid(True, color=GRID, linewidth=0.7, alpha=0.8)
    ax.set_axisbelow(True)
    ax.spines[:].set_visible(False)

    # 轴格式
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m/%d"))
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=0))
    plt.setp(ax.get_xticklabels(), rotation=30, ha="right", color=MUTED, fontsize=9)
    plt.setp(ax.get_yticklabels(), color=MUTED, fontsize=9)
    ax.set_ylabel("NAV  (2026-01-02 = 100)", color=MUTED, fontsize=10)
    ax.set_title(f"YTD Performance  —  {run_date}",
                 color="#F1F5F9", fontsize=14, pad=14, fontweight="bold")

    # 图例
    ax.legend(facecolor="#0F172A", edgecolor=GRID,
              labelcolor="#F1F5F9", fontsize=11, loc="upper left")

    # 末端收益率标注
    for xs, ys, col in [(spy_x, spy_y, BLUE), (hsi_x, hsi_y, GREEN),
                        (mdl_x, mdl_y, AMBER)]:
        if not xs:
            continue
        ret  = ys[-1] - 100
        sign = "+" if ret >= 0 else ""
        ax.annotate(
            f"{sign}{ret:.1f}%",
            xy=(xs[-1], ys[-1]),
            xytext=(8, 0), textcoords="offset points",
            color=col, fontsize=10, va="center", fontweight="bold",
        )

    plt.tight_layout(pad=1.2)
    try:
        fig.savefig(path, dpi=100, bbox_inches="tight", facecolor=DARK_BG)
        plt.close(fig)
        return True
    except Exception as e:
        print(f"     [P6] YTD图保存失败: {e}")
        plt.close(fig)
        return False


def _generate_images(data: dict, market: dict | None,
                     run_date: str) -> dict:
    """
    生成三张图片并保存到 marketing/posts/ 目录，返回各图路径 dict。
    任何图片生成失败时对应值为 None，不影响其他图片。
    """
    post_dir = os.path.join(_BASE, "marketing", "posts")
    os.makedirs(post_dir, exist_ok=True)

    paths = {
        "ytd":      os.path.join(post_dir, f"{run_date}_ytd.png"),
        "card":     os.path.join(post_dir, f"{run_date}_card.png"),
        "holdings": os.path.join(post_dir, f"{run_date}_holdings.png"),
    }
    result = {}

    print("     [P6] 生成 YTD 净值对比图...")
    result["ytd"] = paths["ytd"] if _gen_ytd_chart(run_date, paths["ytd"]) else None

    print("     [P6] 生成市场摘要卡片...")
    result["card"] = paths["card"] if _gen_market_card(data, market, paths["card"]) else None

    print("     [P6] 生成持仓饼图...")
    result["holdings"] = paths["holdings"] if _gen_holdings_pie(data, paths["holdings"]) else None

    generated = sum(1 for v in result.values() if v)
    print(f"     [P6] 图片生成完成：{generated}/3 张")
    return result


def _call_claude_generate_post(model_ctx: str, market_ctx: str,
                                news_ctx: str) -> dict | None:
    """
    调用 DeepSeek API 生成各平台推广内容（OpenAI 兼容格式）。
    需要 DEEPSEEK_API_KEY 环境变量（platform.deepseek.com 申请，500万 tokens 免费）。
    返回含 futu / xueqiu / xiaohongshu / youtube 的 dict，失败返回 None。
    """
    import urllib.request as _ur
    api_key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        print("     [P6] DEEPSEEK_API_KEY 未设置，跳过内容生成"
              "（请在 ~/.bash_profile 中 export DEEPSEEK_API_KEY=...）")
        return None

    system_prompt = (
        "你是 QuantArc 量化基金的内容官。"
        "根据模型信号、市场行情和财经新闻，为4个平台各生成一篇推广内容。"
        "仅输出 JSON，key 为 futu / xueqiu / xiaohongshu / youtube，"
        "不要输出任何额外文字、代码块标记或解释。\n\n"
        "各平台格式要求（严格遵守）：\n\n"
        "futu（富途牛牛，500字内）：\n"
        "  第1行：【标题】含制度状态和信号关键词\n"
        "  正文3段：①制度分析 ②市场行情数据 ③量化策略解读\n"
        "  最后1行：#量化投资 #标签2 #标签3（3-5个话题标签）\n\n"
        "xueqiu（雪球，600字内）：\n"
        "  第1行：📊 吸睛标题\n"
        "  第2行：数据摘要（格式：制度: XX | VIX: XX | SPY: XX% | HSI: XX%）\n"
        "  正文2段：市场解读 + 策略展望\n"
        "  含 $SPY $HSI 等 ticker 引用\n"
        "  最后1行：#量化策略 #标签2（3-4个）\n\n"
        "xiaohongshu（小红书，400字内）：\n"
        "  第1行：吸睛emoji标题（如：📈今日量化信号来了！）\n"
        "  正文：每段2-3行，每段段首有emoji，段落间空行\n"
        "  结尾：📌标签1 📌标签2 📌标签3（4-6个）\n\n"
        "youtube（YouTube Community Post，英文，200字内）：\n"
        "  第1行：emoji + 英文标题\n"
        "  正文：3个要点，每点用 • 开头\n"
        "  最后1行：Call to action（如：Follow for daily signals!）\n"
    )
    user_prompt = f"{model_ctx}\n\n{market_ctx}\n\n{news_ctx}\n\n请生成各平台内容。"

    payload = json.dumps({
        "model":       "deepseek-chat",
        "max_tokens":  2048,
        "temperature": 0.7,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": user_prompt},
        ],
    }).encode("utf-8")

    req = _ur.Request(
        "https://api.deepseek.com/v1/chat/completions",
        data=payload,
        headers={
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with _ur.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = body["choices"][0]["message"]["content"].strip()
        # 去除可能的 ```json ... ``` 包裹
        if text.startswith("```"):
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
        return json.loads(text)
    except Exception as e:
        print(f"     [P6] DeepSeek 内容生成失败: {e}")
        return None


def _save_and_email_post(run_date: str, posts: dict,
                          summary_line: str,
                          images: dict | None = None) -> None:
    """
    保存推广内容到 marketing/posts/{run_date}.md（含图片引用），
    并通过 QQ SMTP 发邮件给管理员（含 base64 嵌入图片）。
    """
    import base64

    platform_labels = {
        "futu":        "富途牛牛",
        "xueqiu":      "雪球",
        "xiaohongshu": "小红书",
        "youtube":     "YouTube（英文）",
    }
    images = images or {}

    # ── 保存 Markdown 文件 ──────────────────────────────────────
    post_dir = os.path.join(_BASE, "marketing", "posts")
    os.makedirs(post_dir, exist_ok=True)
    md_path  = os.path.join(post_dir, f"{run_date}.md")

    lines = [
        f"# QuantArc 每日推广内容 — {run_date}",
        "",
        "## 数据摘要",
        summary_line,
        "",
        "## 配套图片",
    ]
    for key, img_path in images.items():
        if img_path:
            fname = os.path.basename(img_path)
            label = {"holdings": "持仓饼图", "card": "市场摘要卡片",
                     "ai": "AI 风格配图", "ytd": "YTD 净值对比"}.get(key, key)
            lines.append(f"- {label}: `{fname}`")
    lines.append("")

    for key, label in platform_labels.items():
        lines += [f"## {label}", "", posts.get(key, "（生成失败）"), ""]

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"     [P6] 内容文件已保存：{md_path}")

    # ── 发邮件（QQ SMTP） ────────────────────────────────────────
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart

    qq_pass   = os.environ.get("QQ_SMTP_PASS", "")
    from_addr = os.environ.get("ADMIN_EMAIL", "herman4326@qq.com")
    to_addr   = from_addr
    if not qq_pass:
        print("     [P6] QQ_SMTP_PASS 未设置，跳过邮件发送")
        return

    def _html_section(label: str, content: str) -> str:
        c = (content.replace("&", "&amp;")
                    .replace("<", "&lt;")
                    .replace("\n", "<br>"))
        return (
            '<div style="margin:20px 0;padding:16px;background:#f8f9fa;'
            'border-radius:8px;border-left:4px solid #3B82F6">'
            f'<div style="font-weight:700;font-size:13px;color:#3B82F6;'
            f'margin-bottom:8px">{label}</div>'
            f'<div style="font-size:14px;line-height:1.7;color:#1a1a2e">{c}</div>'
            '</div>'
        )

    def _html_img(img_path: str, label: str, width: str = "100%") -> str:
        try:
            with open(img_path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode()
            return (
                f'<div style="margin:12px 0">'
                f'<p style="font-size:11px;color:#999;margin:0 0 4px">{label}</p>'
                f'<img src="data:image/png;base64,{b64}" '
                f'style="width:{width};border-radius:8px;display:block">'
                f'</div>'
            )
        except Exception:
            return ""

    html_parts = [
        '<div style="font-family:system-ui,sans-serif;max-width:700px;margin:0 auto">',
        f'<h2 style="color:#1a1a2e">📢 QuantArc 每日推广内容 — {run_date}</h2>',
        f'<p style="color:#666;font-size:13px">{summary_line}</p>',
    ]

    # 图片区域：YTD净值（全宽）→ 市场卡片（全宽）→ 持仓饼图（全宽）
    ytd_path      = images.get("ytd")
    card_path     = images.get("card")
    holdings_path = images.get("holdings")

    if ytd_path:
        html_parts.append(_html_img(ytd_path, "YTD 净值对比", "100%"))
    if card_path:
        html_parts.append(_html_img(card_path, "市场摘要卡片", "100%"))
    if holdings_path:
        html_parts.append(_html_img(holdings_path, "持仓饼图", "100%"))

    html_parts.append('<hr style="border:none;border-top:1px solid #eee;margin:20px 0">')
    for key, label in platform_labels.items():
        html_parts.append(_html_section(label, posts.get(key, "（生成失败）")))
    html_parts.append("</div>")

    msg = MIMEMultipart("alternative")
    msg["From"]    = from_addr
    msg["To"]      = to_addr
    msg["Subject"] = f"📢 QuantArc 每日推广内容 {run_date}"
    msg.attach(MIMEText("".join(html_parts), "html", "utf-8"))

    try:
        with smtplib.SMTP("smtp.qq.com", 587, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(from_addr, qq_pass)
            smtp.sendmail(from_addr, [to_addr], msg.as_bytes())
        print(f"     [P6] 推广内容邮件已发送至 {to_addr}")
    except Exception as e:
        print(f"     [P6] 推广内容邮件发送失败: {e}")


def _generate_daily_post(data: dict) -> None:
    """
    P6：每日推广内容生成主入口。
    模型数据 → 市场行情 → 财经新闻 → Claude 生成 → 保存文件 + 发邮件。
    任何环节失败均静默跳过，不影响主流程。
    """
    run_date  = data.get("run_date") or datetime.now().strftime("%Y-%m-%d")
    regime    = data.get("regime", "unknown")
    vix       = data.get("vix")
    vol_scale = data.get("vol_scale")
    signal    = data.get("rebal_signal") or "hold"
    top3      = data.get("top3", [])
    top3_str  = "、".join(
        f"{p.get('ticker','')} {p.get('weight',0)*100:.1f}%"
        for p in top3 if isinstance(p, dict)
    ) or "暂无"

    vs_str = f"{vol_scale:.0%}" if vol_scale is not None else "N/A"
    model_ctx = (
        f"【今日模型数据】\n"
        f"制度状态：{regime} | VIX：{vix} | 波动率缩放：{vs_str}\n"
        f"调仓信号：{signal}\n"
        f"前3大持仓：{top3_str}\n"
        f"运行日期：{run_date}"
    )

    # 市场行情
    market = _fetch_market_data()
    market_ctx = (
        f"【市场行情】\n"
        f"SPY：{market.get('spy_pct','N/A')}%，现价 ${market.get('spy_price','N/A')}\n"
        f"恒生指数：{market.get('hsi_pct','N/A')}%，现价 {market.get('hsi_price','N/A')}"
    ) if market else "【市场行情】\n数据获取失败，请参考当日行情"

    # 财经新闻
    headlines = _fetch_news_rss(5)
    news_ctx = (
        "【今日财经新闻（CNBC）】\n"
        + "\n".join(f"{i+1}. {h}" for i, h in enumerate(headlines))
    ) if headlines else "【今日财经新闻】\n新闻获取失败"

    # 生成图片（和文字生成并行准备）
    images = _generate_images(data, market, run_date)

    # 调用 DeepSeek 生成文字内容
    print(f"     [P6] 正在生成推广内容（{run_date}）...")
    posts = _call_claude_generate_post(model_ctx, market_ctx, news_ctx)
    if not posts:
        print("     [P6] 内容生成失败，跳过保存和邮件")
        return

    # 保存 + 发邮件
    spy_pct = market.get("spy_pct", "N/A") if market else "N/A"
    hsi_pct = market.get("hsi_pct", "N/A") if market else "N/A"
    summary_line = (
        f"制度：{regime} | VIX: {vix} | 信号: {signal} | "
        f"SPY: {spy_pct}% | HSI: {hsi_pct}%"
    )
    _save_and_email_post(run_date, posts, summary_line, images)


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
    _all_meta: dict = {}
    if os.path.exists(_meta_path):
        try:
            with open(_meta_path, encoding="utf-8") as _mf:
                _all_meta = json.load(_mf)
        except Exception:
            _all_meta = {}
    _positions = data.get("positions", {})
    _meta_updated = False
    for _t in _positions:
        if _t == "CASH":
            _ticker_meta[_t] = {
                "name": "Cash / Money Market",
                "name_zh": "美元现金 / 货币基金",
                "sector": "Cash",
                "market": "现金",
            }
            continue
        if _t in _all_meta and isinstance(_all_meta[_t], dict) and _all_meta[_t].get("sector") not in (None, "", "-", "—", "Other"):
            _ticker_meta[_t] = _all_meta[_t]
            continue
        # 自动补全缺失的标的元数据并回写缓存，避免仪表盘出现大量 "-" 或 Other
        try:
            import yfinance as _yf
            _info = _yf.Ticker(_t).info or {}
            _qtype = _info.get("quoteType", "")
            _sec = _info.get("sector") or _info.get("category") or ("ETF" if _qtype == "ETF" else "")
            _nm = _info.get("shortName") or _info.get("longName") or _t
            _is_otc = _info.get("exchange") in ("PNK", "OTC", "OQX", "OQB") or (len(_t) == 5 and _t.endswith(("Y", "F")) and "." not in _t)
            _mkt = "港股" if _t.endswith(".HK") else ("美股OTC" if _is_otc else "美股")
            if _sec:
                _entry = {
                    "name": _nm,
                    "name_zh": _all_meta.get(_t, {}).get("name_zh", "-") if isinstance(_all_meta.get(_t), dict) else "-",
                    "sector": _sec,
                    "market": _mkt,
                    "updated": datetime.now().strftime("%Y-%m-%d"),
                }
                _all_meta[_t] = _entry
                _ticker_meta[_t] = _entry
                _meta_updated = True
            elif _t in _all_meta and isinstance(_all_meta[_t], dict):
                _ticker_meta[_t] = _all_meta[_t]
        except Exception:
            if _t in _all_meta and isinstance(_all_meta[_t], dict):
                _ticker_meta[_t] = _all_meta[_t]
    if _meta_updated:
        try:
            with open(_meta_path, "w", encoding="utf-8") as _mf:
                json.dump(_all_meta, _mf, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # VIX fallback：当本次快照 vix 为 None 时，从历史快照中取上一个已知值
    _vix_val = data.get("vix")
    if _vix_val is None:
        try:
            _hist_dir = os.path.join(_BASE, "run_history_v2")
            _snaps = sorted(
                f for f in os.listdir(_hist_dir)
                if f.endswith(".json") and f[0].isdigit()
            )
            for _snap in reversed(_snaps):
                with open(os.path.join(_hist_dir, _snap), encoding="utf-8") as _sf:
                    _prev = json.load(_sf)
                if _prev.get("vix") is not None and _prev.get("run_date") != data.get("run_date"):
                    _vix_val = _prev["vix"]
                    print(f"  [KV] VIX fallback: {_vix_val} (来自 {_snap})")
                    break
        except Exception as _e:
            print(f"  [KV] VIX fallback 失败: {_e}")

    tier2_kv = {
        "run_date":           data.get("run_date"),
        "run_time":           data.get("run_time"),
        "signal":             data.get("rebal_signal") or "watch",
        "regime":             data.get("regime"),
        "vix":                _vix_val,
        "vol_scale":          data.get("vol_scale"),
        "momentum_ic":        data.get("momentum_ic"),
        "port_drawdown":      data.get("port_drawdown"),
        "cb_triggered":       data.get("cb_triggered", False),
        "cost_bps":           data.get("cost_bps"),
        "td_since_rebal":     data.get("td_since_rebal"),
        "positions":          data.get("positions", {}),
        "prices":             data.get("prices", {}),
        "composite":          data.get("composite", {}),
        "ensemble_breakdown": data.get("ensemble_breakdown", []),
        "scores_raw":         data.get("scores_raw", {}),
        "all_strategies":     data.get("all_strategies", {}),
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
                # 不在此处直接发邮件，改为写 KV 标记。
                # send-daily-emails.js 会在每日统一邮件中合并此通知，
                # 避免同一用户同一天收到多封邮件。
                _push_kv("meta:regime_changed_today", {
                    "old":  last_regime,
                    "new":  current_regime,
                    "date": run_date,
                })
                _push_kv("meta:last_notified_regime", {"regime": current_regime})
                print(f"     [P4] 制度切换 {last_regime} → {current_regime}，"
                      f"已写入 KV 标记，将在每日统一邮件中通知用户")

    # ── P5：每日仪表盘邮件由 run_daily_v2.sh 在 ib_dashboard.py 之后统一触发
    # （确保邮件读到的 paper:portfolios:latest KV 是当日最新数据）

    # ── P6：每日推广内容生成 ────────────────────────────────────
    _generate_daily_post(data)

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


def deliver_paper_portfolios() -> None:
    """
    读取 ib_paper_state.json → 构建 10 组合持仓摘要 → 上传 KV paper:portfolios:latest
    由 ib_dashboard.py 在生成 HTML 后自动调用；也可手动触发。
    """
    state_file = os.path.join(_BASE, "ib_paper_state.json")
    if not os.path.exists(state_file):
        print("  [Paper] 跳过：ib_paper_state.json 不存在")
        return

    with open(state_file, encoding="utf-8") as f:
        state = json.load(f)

    # 确定当月和上月的 YYYY-MM 字符串（月报用上月）
    _now   = datetime.now()
    _cur_ym  = _now.strftime("%Y-%m")
    _prev_m  = _now.month - 1 if _now.month > 1 else 12
    _prev_y  = _now.year if _now.month > 1 else _now.year - 1
    _prev_ym = f"{_prev_y}-{_prev_m:02d}"
    # 月报期：若今天是1日则统计上月，否则统计当月
    _report_ym = _prev_ym if _now.day == 1 else _cur_ym

    portfolios_out = {}
    _monthly_returns = {}          # { strategy_name: month_return_decimal }
    _position_perf   = {}          # { ticker: {return_pct, current_price, avg_cost} }

    for name, port in state.get("portfolios", {}).items():
        nav_hist   = port.get("nav_history", [])
        navs       = [r["nav"] for r in nav_hist]
        latest_nav = navs[-1] if navs else 0
        total_ret  = (latest_nav / navs[0] - 1) if len(navs) >= 2 else 0.0

        # 月收益：取报告月内首尾 NAV
        month_entries = [e for e in nav_hist if e["date"].startswith(_report_ym)]
        month_ret = None
        if len(month_entries) >= 2:
            month_ret = round(month_entries[-1]["nav"] / month_entries[0]["nav"] - 1, 4)
        elif len(month_entries) == 1 and nav_hist:
            # 只有一天数据（月初第一天），用全段收益兜底
            month_ret = round(total_ret, 4)
        _monthly_returns[name] = month_ret

        # 按市值降序排列持仓，附带盈亏%
        positions = sorted(
            [
                {
                    "rank":       0,
                    "ticker":     ticker,
                    "weight":     round(p["shares"] * p["current_price_usd"] / latest_nav, 4)
                                  if latest_nav > 0 else 0,
                    "shares":     p["shares"],
                    "value_usd":  round(p["shares"] * p["current_price_usd"], 2),
                    "avg_cost":   round(p.get("avg_cost_usd", 0), 2),
                    "cur_price":  round(p.get("current_price_usd", 0), 2),
                    "return_pct": round(
                        (p["current_price_usd"] / p["avg_cost_usd"] - 1) * 100, 2
                    ) if p.get("avg_cost_usd") and p["avg_cost_usd"] > 0 else None,
                }
                for ticker, p in port.get("positions", {}).items()
            ],
            key=lambda x: -x["value_usd"],
        )
        for i, pos in enumerate(positions, 1):
            pos["rank"] = i
            # 汇总唯一 ticker 的盈亏（跨策略取最新）
            tk = pos["ticker"]
            if tk and tk not in _position_perf and pos["return_pct"] is not None:
                _position_perf[tk] = {
                    "return_pct":  pos["return_pct"],
                    "cur_price":   pos["cur_price"],
                    "avg_cost":    pos["avg_cost"],
                }

        # 精简 nav_history：只保留 date + nav，供前端画曲线
        nav_slim = [{"date": r["date"], "nav": round(r["nav"], 2)} for r in nav_hist]
        portfolios_out[name] = {
            "nav":          round(latest_nav, 2),
            "total_return": round(total_ret, 4),
            "month_return": month_ret,
            "nav_history":  nav_slim,
            "positions":    positions,
        }

    # 从任意组合取最新制度标签
    regime = next(
        (p["nav_history"][-1].get("regime", "")
         for p in state.get("portfolios", {}).values()
         if p.get("nav_history")),
        "",
    )
    days = max(
        (len(p.get("nav_history", [])) - 1
         for p in state.get("portfolios", {}).values()),
        default=0,
    )

    _push_kv("paper:portfolios:latest", {
        "updated":          state.get("last_updated",
                                      datetime.now().strftime("%Y-%m-%d")),
        "inception_date":   state.get("inception_date", ""),
        "regime":           regime,
        "days_running":     days,
        "total_portfolios": len(portfolios_out),
        "portfolios":       portfolios_out,
    })

    # 单独推送月度收益快照（月报读取用）
    _push_kv(f"paper:month:{_report_ym}", {
        "ym":            _report_ym,
        "returns":       _monthly_returns,
        "position_perf": _position_perf,
        "updated":       _now.strftime("%Y-%m-%d"),
    })

    # 月初价格快照：每月1日存当日价格，供月报计算「真正的月度涨跌」
    # paper:month_prices_start:{YYYY-MM} = {ticker: price_at_start_of_month}
    # 月报用：monthly_return = (end_price - start_price) / start_price
    if _now.day == 1:
        _start_prices = {}
        for port in state.get("portfolios", {}).values():
            for ticker, p in port.get("positions", {}).items():
                if ticker not in _start_prices and p.get("current_price_usd"):
                    _start_prices[ticker] = round(p["current_price_usd"], 4)
        if _start_prices:
            _push_kv(f"paper:month_prices_start:{_cur_ym}", {
                "ym":     _cur_ym,
                "date":   _now.strftime("%Y-%m-%d"),
                "prices": _start_prices,
            })
            print(f"  [月初快照] 已存储 {len(_start_prices)} 个 ticker 价格 → paper:month_prices_start:{_cur_ym}")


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
    ap.add_argument("--paper",   action="store_true", help="触发 Paper Trading 持仓上传")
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

    if args.paper or args.all:
        deliver_paper_portfolios()

    if not any(vars(args).values()):
        ap.print_help()
