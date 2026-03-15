#!/usr/bin/env python3
"""
IB Paper Trading — HTML Dashboard 生成器
==========================================
读取 ib_paper_state.json，生成可公开分享的 ib_paper_dashboard.html

用法：
  python3 ib_dashboard.py
"""

import json, os, math
from datetime import date

BASE_DIR    = os.path.dirname(os.path.abspath(__file__))
STATE_FILE  = os.path.join(BASE_DIR, "ib_paper_state.json")
OUTPUT_HTML = os.path.join(BASE_DIR, "ib_paper_dashboard.html")

COLORS = [
    "#FF6384", "#36A2EB", "#FFCE56", "#4BC0C0",
    "#9966FF", "#FF9F40", "#C9CBCF", "#00D4AA",
    "#FF6B6B", "#4CAF50",
]

def calc_metrics(nav_history):
    latest = nav_history[-1]["nav"] if nav_history else 0
    if len(nav_history) < 2:
        return {"total_return": 0.0, "annual_return": 0.0, "sharpe": 0.0, "max_drawdown": 0.0, "days": len(nav_history), "latest_nav": latest, "initial_nav": latest}
    navs = [r["nav"] for r in nav_history]
    rets = [navs[i] / navs[i-1] - 1 for i in range(1, len(navs))]
    days = len(nav_history) - 1
    total_ret  = navs[-1] / navs[0] - 1
    annual_ret = (1 + total_ret) ** (252 / max(days, 1)) - 1
    rf_daily   = 0.045 / 252
    excess     = [r - rf_daily for r in rets]
    import numpy as np
    sharpe  = (float(np.mean(excess)) / float(np.std(excess)) * math.sqrt(252)) if len(excess) > 1 and float(np.std(excess)) > 0 else 0.0
    peak    = navs[0]
    max_dd  = 0.0
    for nav in navs:
        peak = max(peak, nav)
        max_dd = min(max_dd, nav / peak - 1)
    return {
        "total_return": round(total_ret, 4),
        "annual_return": round(annual_ret, 4),
        "sharpe": round(sharpe, 3),
        "max_drawdown": round(max_dd, 4),
        "days": days,
        "latest_nav": round(navs[-1], 2),
        "initial_nav": round(navs[0], 2),
    }


def format_pct(v, plus=True):
    sign = "+" if v > 0 and plus else ""
    return f"{sign}{v*100:.2f}%"


def generate_html(state: dict) -> str:
    inception  = state.get("inception_date", "N/A")
    updated    = state.get("last_updated", date.today().isoformat())
    portfolios = state.get("portfolios", {})
    initial    = state.get("initial_capital_usd", 30000)

    # ── 构建图表数据 ──
    all_dates = sorted(set(
        r["date"]
        for port in portfolios.values()
        for r in port.get("nav_history", [])
    ))

    chart_datasets = []
    for idx, (name, port) in enumerate(portfolios.items()):
        nav_map = {r["date"]: r["nav"] for r in port.get("nav_history", [])}
        navs    = [nav_map.get(d) for d in all_dates]
        color   = COLORS[idx % len(COLORS)]
        chart_datasets.append({
            "label": name,
            "data": navs,
            "borderColor": color,
            "backgroundColor": color + "22",
            "fill": False,
            "tension": 0.3,
            "pointRadius": 2,
            "spanGaps": True,   # 跨越缺失数据点，避免折线断开
        })

    labels_js   = json.dumps(all_dates)
    datasets_js = json.dumps(chart_datasets, ensure_ascii=False)

    # ── 绩效表格行 ──
    rows_html = ""
    sorted_ports = sorted(
        portfolios.items(),
        key=lambda x: calc_metrics(x[1].get("nav_history", []))["total_return"],
        reverse=True
    )
    for idx, (name, port) in enumerate(sorted_ports):
        m   = calc_metrics(port.get("nav_history", []))
        nav = m["latest_nav"]
        ret_color  = "#22c55e" if m["total_return"] >= 0 else "#ef4444"
        dd_color   = "#ef4444" if m["max_drawdown"] < -0.10 else "#f59e0b" if m["max_drawdown"] < -0.05 else "#6b7280"
        regime_now = port["nav_history"][-1]["regime"] if port.get("nav_history") else "—"
        # 前5持仓
        top5 = sorted(
            port.get("positions", {}).items(),
            key=lambda x: x[1]["shares"] * x[1]["current_price_usd"],
            reverse=True
        )[:5]
        top5_str = ", ".join(t for t, _ in top5) if top5 else "—"
        rows_html += f"""
        <tr>
          <td class="fw-semibold">{name}</td>
          <td>${nav:,.0f}</td>
          <td style="color:{ret_color};font-weight:600">{format_pct(m['total_return'])}</td>
          <td>{format_pct(m['annual_return'])}</td>
          <td>{m['sharpe']:.2f}</td>
          <td style="color:{dd_color}">{format_pct(m['max_drawdown'], plus=False)}</td>
          <td>{m['days']}</td>
          <td style="font-size:0.78rem;color:#94a3b8">{top5_str}</td>
        </tr>"""

    # ── 当前制度状态 ──
    regime_sample = ""
    for port in portfolios.values():
        if port.get("nav_history"):
            r = port["nav_history"][-1].get("regime", "")
            if r:
                regime_sample = r
                break
    regime_badge_color = {
        "bull_lv": "#22c55e", "bull_hv": "#f59e0b",
        "bear_lv": "#3b82f6", "bear_hv": "#ef4444",
    }.get(regime_sample, "#6b7280")
    regime_label = {
        "bull_lv": "牛市低波", "bull_hv": "牛市高波",
        "bear_lv": "熊市低波", "bear_hv": "熊市高波",
    }.get(regime_sample, regime_sample)

    return f"""<!DOCTYPE html>
<html lang="zh-Hans">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>QuantEdge — IB Paper Trading 模拟组合</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
  <style>
    :root {{--bg:#0f172a;--card:#1e293b;--border:#334155;--text:#e2e8f0;--muted:#94a3b8;--accent:#00D4AA;}}
    *{{box-sizing:border-box;margin:0;padding:0}}
    body{{background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;padding:24px}}
    h1{{font-size:1.6rem;font-weight:700;margin-bottom:4px}}
    .sub{{color:var(--muted);font-size:.875rem;margin-bottom:24px}}
    .stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:24px}}
    .stat{{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:16px}}
    .stat-label{{font-size:.75rem;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}}
    .stat-value{{font-size:1.5rem;font-weight:700;margin-top:4px}}
    .badge{{display:inline-block;padding:2px 10px;border-radius:20px;font-size:.8rem;font-weight:600}}
    .chart-card{{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:20px;margin-bottom:24px}}
    .chart-card h2{{font-size:1rem;margin-bottom:16px;color:var(--muted)}}
    table{{width:100%;border-collapse:collapse;font-size:.875rem}}
    th{{text-align:left;padding:10px 12px;color:var(--muted);font-weight:500;border-bottom:1px solid var(--border);font-size:.8rem;text-transform:uppercase}}
    td{{padding:10px 12px;border-bottom:1px solid var(--border)}}
    tr:hover td{{background:rgba(255,255,255,.03)}}
    .fw-semibold{{font-weight:600}}
    footer{{margin-top:32px;text-align:center;color:var(--muted);font-size:.75rem}}
  </style>
</head>
<body>
  <h1>QuantEdge — IB Paper Trading 模拟组合</h1>
  <p class="sub">
    起始日期：{inception} &nbsp;|&nbsp;
    最后更新：{updated} &nbsp;|&nbsp;
    初始资金：USD {initial:,} / 组合 &nbsp;|&nbsp;
    当前制度：<span class="badge" style="background:{regime_badge_color}22;color:{regime_badge_color};border:1px solid {regime_badge_color}">{regime_label}</span>
  </p>

  <!-- 统计卡片 -->
  <div class="stats">
    <div class="stat">
      <div class="stat-label">组合数量</div>
      <div class="stat-value" style="color:var(--accent)">{len(portfolios)}</div>
    </div>
    <div class="stat">
      <div class="stat-label">总模拟资产</div>
      <div class="stat-value">${sum(
          (p['nav_history'][-1]['nav'] if p.get('nav_history') else initial)
          for p in portfolios.values()
      ):,.0f}</div>
    </div>
    <div class="stat">
      <div class="stat-label">初始总投入</div>
      <div class="stat-value">${initial * len(portfolios):,}</div>
    </div>
    <div class="stat">
      <div class="stat-label">运行天数</div>
      <div class="stat-value">{max((calc_metrics(p.get('nav_history', []))['days'] for p in portfolios.values()), default=0)}</div>
    </div>
  </div>

  <!-- 净值曲线图 -->
  <div class="chart-card">
    <h2>10 组合净值曲线对比（USD）</h2>
    <canvas id="navChart" height="90"></canvas>
  </div>

  <!-- 绩效表格 -->
  <div class="chart-card">
    <h2>绩效汇总（按总收益排序）</h2>
    <table>
      <thead>
        <tr>
          <th>组合名称</th><th>当前净值</th><th>总收益</th><th>年化收益</th>
          <th>夏普比率</th><th>最大回撤</th><th>运行天数</th><th>主要持仓</th>
        </tr>
      </thead>
      <tbody>{rows_html}</tbody>
    </table>
  </div>

  <footer>
    数据由 QuantEdge 量化投资组合优化系统生成 &nbsp;|&nbsp;
    模拟账户不代表真实收益 &nbsp;|&nbsp; 投资须知风险
  </footer>

  <script>
    const ctx = document.getElementById('navChart').getContext('2d');
    new Chart(ctx, {{
      type: 'line',
      data: {{
        labels: {labels_js},
        datasets: {datasets_js}
      }},
      options: {{
        responsive: true,
        interaction: {{ mode: 'index', intersect: false }},
        plugins: {{
          legend: {{ labels: {{ color: '#e2e8f0', font: {{ size: 11 }} }} }},
          tooltip: {{
            backgroundColor: '#1e293b',
            borderColor: '#334155',
            borderWidth: 1,
            titleColor: '#e2e8f0',
            bodyColor: '#94a3b8',
            callbacks: {{
              label: ctx => ` ${{ctx.dataset.label}}: ${{ctx.parsed.y?.toLocaleString('en-US', {{minimumFractionDigits:0, maximumFractionDigits:0}}) ?? '—'}}`
            }}
          }}
        }},
        scales: {{
          x: {{ ticks: {{ color: '#94a3b8', maxTicksLimit: 10 }}, grid: {{ color: '#334155' }} }},
          y: {{ ticks: {{ color: '#94a3b8', callback: v => '$' + v.toLocaleString() }}, grid: {{ color: '#334155' }} }}
        }}
      }}
    }});
  </script>
</body>
</html>"""


def main():
    if not os.path.exists(STATE_FILE):
        print(f"❌  找不到 {STATE_FILE}，请先运行：python3 ib_paper_portfolios.py --init")
        return
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)
    html = generate_html(state)
    with open(OUTPUT_HTML, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"✅  仪表盘已生成 → {OUTPUT_HTML}")
    print(f"   用浏览器打开查看，或上传到 Cloudflare Pages 公开分享")

    # 上传持仓摘要到 Cloudflare KV（供网站 /paper-trading 页面使用）
    try:
        import sys as _sys
        _sys.path.insert(0, BASE_DIR)
        from tier_delivery import deliver_paper_portfolios
        deliver_paper_portfolios()
    except Exception as _e:
        print(f"⚠️  KV 上传跳过: {_e}")


if __name__ == "__main__":
    main()
