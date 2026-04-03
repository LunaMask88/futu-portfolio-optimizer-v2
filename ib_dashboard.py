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

BASE_DIR     = os.path.dirname(os.path.abspath(__file__))
STATE_FILE   = os.path.join(BASE_DIR, "ib_paper_state.json")
OUTPUT_HTML  = os.path.join(BASE_DIR, "ib_paper_dashboard.html")
WEBSITE_HTML = os.path.join(BASE_DIR, "website", "paper-dashboard.html")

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
    body{{background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;padding:24px;max-width:1200px;margin:0 auto}}
    h1{{font-size:1.6rem;font-weight:700;margin-bottom:4px}}
    .sub{{color:var(--muted);font-size:.875rem;margin-bottom:24px;line-height:1.9}}
    .stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:24px}}
    .stat{{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:16px}}
    .stat-label{{font-size:.75rem;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}}
    .stat-value{{font-size:1.5rem;font-weight:700;margin-top:4px}}
    .badge{{display:inline-block;padding:2px 10px;border-radius:20px;font-size:.8rem;font-weight:600}}
    .chart-card{{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:20px;margin-bottom:24px}}
    .chart-card h2{{font-size:1rem;margin-bottom:16px;color:var(--muted)}}
    .chart-wrapper{{position:relative;height:360px}}
    .tbl-scroll{{overflow-x:auto;-webkit-overflow-scrolling:touch}}
    table{{width:100%;border-collapse:collapse;font-size:.875rem;min-width:600px}}
    th{{text-align:left;padding:10px 12px;color:var(--muted);font-weight:500;border-bottom:1px solid var(--border);font-size:.8rem;text-transform:uppercase;white-space:nowrap}}
    td{{padding:10px 12px;border-bottom:1px solid var(--border)}}
    tr:hover td{{background:rgba(255,255,255,.03)}}
    .fw-semibold{{font-weight:600}}
    footer{{margin-top:32px;text-align:center;color:var(--muted);font-size:.75rem;padding-bottom:16px}}
    .intro-section{{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:28px;margin-bottom:24px}}
    .intro-section h2{{font-size:1rem;color:var(--muted);margin-bottom:20px;text-transform:uppercase;letter-spacing:.05em}}
    .intro-section h3{{font-size:.9rem;font-weight:600;color:var(--accent);margin:20px 0 8px}}
    .intro-section p{{font-size:.875rem;color:var(--text);line-height:1.75;margin-bottom:8px}}
    .intro-section ul{{font-size:.875rem;color:var(--text);line-height:1.75;padding-left:20px;margin-bottom:8px}}
    .intro-section li{{margin-bottom:4px}}
    .strat-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px;margin-top:8px}}
    .strat-card{{background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:14px}}
    .strat-card .sname{{font-size:.85rem;font-weight:600;color:var(--accent);margin-bottom:4px}}
    .strat-card .sdesc{{font-size:.8rem;color:var(--muted);line-height:1.6}}
    .pipeline{{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px;align-items:center}}
    .pipe-step{{background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:8px 14px;font-size:.8rem;color:var(--text);white-space:nowrap}}
    .pipe-arrow{{color:var(--muted);font-size:1rem}}
    .tag{{display:inline-block;padding:1px 8px;border-radius:4px;font-size:.75rem;font-weight:600;margin-right:4px}}
    .tag-green{{background:#22c55e22;color:#22c55e;border:1px solid #22c55e44}}
    .tag-blue{{background:#3b82f622;color:#3b82f6;border:1px solid #3b82f644}}
    .tag-amber{{background:#f59e0b22;color:#f59e0b;border:1px solid #f59e0b44}}
    .tag-red{{background:#ef444422;color:#ef4444;border:1px solid #ef444444}}
    .top-nav{{display:flex;align-items:center;justify-content:space-between;padding:10px 0 18px;border-bottom:1px solid var(--border);margin-bottom:24px}}
    .btn-back{{display:inline-flex;align-items:center;gap:6px;color:var(--muted);font-size:.875rem;text-decoration:none;padding:6px 14px;border:1px solid var(--border);border-radius:6px;transition:color .15s,border-color .15s}}
    .btn-back:hover{{color:var(--text);border-color:var(--muted)}}
    .lang-btns{{display:flex;gap:4px}}
    .lang-btn{{background:none;border:1px solid var(--border);color:var(--muted);border-radius:4px;padding:4px 10px;font-size:.8rem;cursor:pointer;transition:color .15s,border-color .15s}}
    .lang-btn.active{{border-color:var(--accent);color:var(--accent)}}
    @media (max-width:640px) {{
      body{{padding:14px}}
      h1{{font-size:1.2rem}}
      .sub{{font-size:.78rem}}
      .stats{{grid-template-columns:1fr 1fr;gap:8px}}
      .stat{{padding:12px}}
      .stat-value{{font-size:1.25rem}}
      .chart-card{{padding:14px}}
      .chart-wrapper{{height:260px}}
      .intro-section{{padding:16px}}
      .strat-grid{{grid-template-columns:1fr}}
      .pipe-step{{font-size:.75rem;padding:6px 10px}}
      .top-nav{{padding:8px 0 12px;margin-bottom:16px}}
    }}
  </style>
</head>
<body>
  <nav class="top-nav">
    <a href="/" class="btn-back" data-i18n="nav_back">← 返回主页</a>
    <div class="lang-btns">
      <button class="lang-btn active" id="btn-zh"   onclick="setLang('zh')">中文</button>
      <button class="lang-btn"        id="btn-zhtw" onclick="setLang('zh-tw')">繁中</button>
      <button class="lang-btn"        id="btn-en"   onclick="setLang('en')">EN</button>
    </div>
  </nav>
  <h1 data-i18n="page_title">QuantEdge — IB Paper Trading 模拟组合</h1>
  <p class="sub">
    <span data-i18n="lbl_since">起始日期</span>：{inception} &nbsp;|&nbsp;
    <span data-i18n="lbl_updated">最后更新</span>：{updated} &nbsp;|&nbsp;
    <span data-i18n="lbl_capital">初始资金</span>：USD {initial:,} / <span data-i18n="lbl_portfolio">组合</span> &nbsp;|&nbsp;
    <span data-i18n="lbl_regime">当前制度</span>：<span class="badge" style="background:{regime_badge_color}22;color:{regime_badge_color};border:1px solid {regime_badge_color}" data-regime="{regime_sample}">{regime_label}</span>
  </p>

  <!-- 统计卡片 -->
  <div class="stats">
    <div class="stat">
      <div class="stat-label" data-i18n="stat_count">组合数量</div>
      <div class="stat-value" style="color:var(--accent)">{len(portfolios)}</div>
    </div>
    <div class="stat">
      <div class="stat-label" data-i18n="stat_aum">总模拟资产</div>
      <div class="stat-value">${sum(
          (p['nav_history'][-1]['nav'] if p.get('nav_history') else initial)
          for p in portfolios.values()
      ):,.0f}</div>
    </div>
    <div class="stat">
      <div class="stat-label" data-i18n="stat_init">初始总投入</div>
      <div class="stat-value">${initial * len(portfolios):,}</div>
    </div>
    <div class="stat">
      <div class="stat-label" data-i18n="stat_days">运行天数</div>
      <div class="stat-value">{max((calc_metrics(p.get('nav_history', []))['days'] for p in portfolios.values()), default=0)}</div>
    </div>
  </div>

  <!-- 净值曲线图 -->
  <div class="chart-card">
    <h2 data-i18n="chart_nav">10 组合净值曲线对比（USD）</h2>
    <div class="chart-wrapper">
      <canvas id="navChart"></canvas>
    </div>
  </div>

  <!-- 绩效表格 -->
  <div class="chart-card">
    <h2 data-i18n="tbl_title">绩效汇总（按总收益排序）</h2>
    <p style="font-size:.75rem;color:var(--muted);margin:-8px 0 14px;" data-i18n="tbl_note">
      调仓条件：月度调仓 · 制度切换 &nbsp;|&nbsp; 不含漂移信号 &nbsp;|&nbsp; 本地模拟，非真实 IB 账户
    </p>
    <div class="tbl-scroll">
      <table>
        <thead>
          <tr>
            <th data-i18n="th_name">组合名称</th><th data-i18n="th_nav">当前净值</th><th><span data-i18n="th_ret">总收益</span> <span style="font-weight:400;text-transform:none;font-size:.72rem">({inception} <span data-i18n="lbl_todate">至今</span>)</span></th>
            <th data-i18n="th_sharpe">夏普比率</th><th data-i18n="th_dd">最大回撤</th><th data-i18n="th_days">运行天数</th><th data-i18n="th_hold">主要持仓</th>
          </tr>
        </thead>
        <tbody>{rows_html}</tbody>
      </table>
    </div>
  </div>

  <!-- 方法论介绍 -->
  <div class="intro-section">
    <h2>系统说明 &amp; 方法论</h2>

    <h3>什么是 IB Paper Trading 模拟组合？</h3>
    <p>
      本页面追踪 <strong>10 个独立量化组合</strong>的实时净值表现，每个组合初始资金 <strong>USD 30,000</strong>，
      于 {inception} 同日建仓。所有组合共享同一套底层选股流程，但采用不同的<strong>权重优化策略</strong>，
      对比各策略在相同市场环境下的真实表现差异。
    </p>
    <p>
      数据来源为 QuantEdge 量化优化器每日运行结果，持仓按实际价格每日更新净值，
      调仓仅在特定信号触发时执行，<strong>不含漂移信号（drift）</strong>，以还原月度再平衡的实际体验。
    </p>

    <h3>选股流程 — 如何从全市场筛选到最终持仓</h3>
    <p>每次调仓前，系统对全市场候选标的执行四层漏斗过滤：</p>
    <div class="pipeline">
      <div class="pipe-step">① 市值初筛<br><span style="color:var(--muted);font-size:.75rem">美股 &gt;$10亿 / 港股 &gt;HKD100亿<br>缓存7天自动刷新</span></div>
      <div class="pipe-arrow">→</div>
      <div class="pipe-step">② 流动性过滤<br><span style="color:var(--muted);font-size:.75rem">60天日均成交额<br>美股 &gt;$100万 / 港股 &gt;HKD1000万</span></div>
      <div class="pipe-arrow">→</div>
      <div class="pipe-step">③ 盈利质量<br><span style="color:var(--muted);font-size:.75rem">剔除 EPS≤0 或 ROE≤0<br>亏损股不入池</span></div>
      <div class="pipe-arrow">→</div>
      <div class="pipe-step">④ 四因子评分<br><span style="color:var(--muted);font-size:.75rem">动量 · 夏普 · 趋势 · 反拥挤<br>等权综合排名取 TOP 40</span></div>
      <div class="pipe-arrow">→</div>
      <div class="pipe-step" style="border-color:var(--accent);color:var(--accent)">最终持仓<br><span style="font-size:.75rem">各策略从 TOP 40 中<br>优化权重，保留 ≤20 只</span></div>
    </div>
    <p style="margin-top:12px;color:var(--muted);font-size:.8rem">
      TOP 40 由美港股票合并竞争排名产生，通常包含约 25–30 只美股 + 10–15 只港股。
      每只股票权重下限 0.5%、主板上限 10%、OTC 上限 5%，港股板块总仓位 ≤ 20%。
    </p>
    <p style="margin-top:8px;padding:10px 14px;background:var(--bg);border-radius:6px;border-left:3px solid var(--accent);font-size:.8rem;color:var(--muted)">
      <strong style="color:var(--text)">为什么是 TOP 40？</strong>
      候选池大小经过系统性回测验证：对 [35 / 40 / 45] 三档参数各跑全量历史回测，
      比较各策略夏普比率排名的稳定性，40 在三档中综合评分最优且波动最小，
      同时满足两个硬约束——① 大于最终持仓上限 20 只（保证优化器有真正的选择空间）；
      ② 小于权重下限倒数（1 ÷ 0.5% = 200），避免优化器可行域为空而退化为等权。
    </p>

    <h3>调仓规则</h3>
    <ul>
      <li><span class="tag tag-green">月度调仓</span> 距上次主动调仓 ≥ 21 个交易日时触发，正常节奏约每月一次</li>
      <li><span class="tag tag-amber">制度切换</span> 牛市 ↔ 熊市制度切换（基于 SPY 200日均线确认）时立即执行</li>
      <li><span class="tag tag-red">漂移信号（不触发）</span> 每日对比持仓偏离度，仅记录、不在此处调仓，避免频繁换手</li>
    </ul>

    <h3>8 个量化策略说明</h3>
    <div class="strat-grid">
      <div class="strat-card">
        <div class="sname">最大分散化</div>
        <div class="sdesc">最大化「加权平均波动率 / 组合波动率」比值（分散比率），
        使各资产的波动率尽量相互抵消，牛市表现稳健。</div>
      </div>
      <div class="strat-card">
        <div class="sname">收缩最大分散</div>
        <div class="sdesc">在最大分散化基础上，使用 Ledoit-Wolf 常相关系数压缩协方差矩阵，
        减少历史估计噪音，提升样本外（OOS）稳定性。</div>
      </div>
      <div class="strat-card">
        <div class="sname">HRP 层次风险平价</div>
        <div class="sdesc">通过层次聚类将资产按相关性分组，再递归分配风险预算，
        无需矩阵求逆，对极端市场条件更鲁棒。</div>
      </div>
      <div class="strat-card">
        <div class="sname">风险平价</div>
        <div class="sdesc">令每只资产的风险贡献相等，天然分散于高相关性组合，
        与分散化类策略互补，波动率低的资产权重更高。</div>
      </div>
      <div class="strat-card">
        <div class="sname">最小波动</div>
        <div class="sdesc">直接最小化组合整体波动率，偏好低波动、低相关资产，
        极端行情压仓效果显著，牛市相对跑输但回撤控制最佳。</div>
      </div>
      <div class="strat-card">
        <div class="sname">反转分散化</div>
        <div class="sdesc">最大分散化目标 + 12 个月中期反转信号（γ=0.10），
        押注过去12个月跌幅最大的板块均值回归，震荡熊市表现最佳。</div>
      </div>
      <div class="strat-card">
        <div class="sname">横截面动量</div>
        <div class="sdesc">12-1 月截面动量策略（Jegadeesh &amp; Titman, 1993），
        买入近期相对强势标的，跳过最近1个月避免短期反转，
        唯一纯 Alpha 信号策略，与协方差族策略正交。</div>
      </div>
      <div class="strat-card">
        <div class="sname">制度集成（元策略）</div>
        <div class="sdesc">内部运行上述7个基础策略，根据当前市场制度（牛/熊）
        对各策略按历史综合评分加权，通过 Softmax 混合，
        牛市加权进攻型策略，熊市加权防御型策略。</div>
      </div>
    </div>

    <h3>其他组合</h3>
    <ul>
      <li><strong>高股息低波动</strong>：独立港股选股模型，专注港股高股息率 + 低Beta标的，以季度分红现金流为核心收益来源</li>
      <li><strong>SPY 基准</strong>：买入持有标普500 ETF，作为被动投资基准对照</li>
    </ul>

    <p style="margin-top:16px;padding:12px;background:var(--bg);border-radius:6px;border-left:3px solid #f59e0b;font-size:.8rem;color:var(--muted)">
      ⚠️ <strong style="color:#f59e0b">风险提示</strong>：本页面所有组合均为模拟账户（Paper Trading），
      使用历史价格数据计算净值，不代表真实投资收益。量化策略的历史表现不保证未来结果。
      投资决策请结合个人风险承受能力，本内容仅供研究参考。
    </p>
  </div>

  <footer data-i18n="footer">
    数据由 QuantEdge 量化投资组合优化系统生成 &nbsp;|&nbsp;
    模拟账户不代表真实收益 &nbsp;|&nbsp; 投资须知风险
  </footer>

  <script>
    const ctx = document.getElementById('navChart').getContext('2d');
    const _mob = window.innerWidth < 640;
    new Chart(ctx, {{
      type: 'line',
      data: {{
        labels: {labels_js},
        datasets: {datasets_js}
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        interaction: {{ mode: 'index', intersect: false }},
        plugins: {{
          legend: {{
            align: 'start',
            labels: {{
              color: '#e2e8f0',
              font: {{ size: _mob ? 9 : 11 }},
              boxWidth: _mob ? 10 : 16,
              padding: _mob ? 6 : 10,
            }}
          }},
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
  <script>
    const I18N = {{
      zh: {{
        nav_back:'← 返回主页', page_title:'QuantEdge — IB Paper Trading 模拟组合',
        lbl_since:'起始日期', lbl_updated:'最后更新', lbl_capital:'初始资金',
        lbl_portfolio:'组合', lbl_regime:'当前制度', lbl_todate:'至今',
        stat_count:'组合数量', stat_aum:'总模拟资产', stat_init:'初始总投入', stat_days:'运行天数',
        chart_nav:'10 组合净值曲线对比（USD）',
        tbl_title:'绩效汇总（按总收益排序）',
        tbl_note:'调仓条件：月度调仓 · 制度切换 &nbsp;|&nbsp; 不含漂移信号 &nbsp;|&nbsp; 本地模拟，非真实 IB 账户',
        th_name:'组合名称', th_nav:'当前净值', th_ret:'总收益',
        th_sharpe:'夏普比率', th_dd:'最大回撤', th_days:'运行天数', th_hold:'主要持仓',
        footer:'数据由 QuantEdge 量化投资组合优化系统生成 &nbsp;|&nbsp; 模拟账户不代表真实收益 &nbsp;|&nbsp; 投资须知风险',
      }},
      'zh-tw': {{
        nav_back:'← 返回主頁', page_title:'QuantEdge — IB Paper Trading 模擬組合',
        lbl_since:'起始日期', lbl_updated:'最後更新', lbl_capital:'初始資金',
        lbl_portfolio:'組合', lbl_regime:'當前制度', lbl_todate:'至今',
        stat_count:'組合數量', stat_aum:'總模擬資產', stat_init:'初始總投入', stat_days:'運行天數',
        chart_nav:'10 組合淨值曲線對比（USD）',
        tbl_title:'績效匯總（按總收益排序）',
        tbl_note:'調倉條件：月度調倉 · 制度切換 &nbsp;|&nbsp; 不含漂移信號 &nbsp;|&nbsp; 本地模擬，非真實 IB 賬戶',
        th_name:'組合名稱', th_nav:'當前淨值', th_ret:'總收益',
        th_sharpe:'夏普比率', th_dd:'最大回撤', th_days:'運行天數', th_hold:'主要持倉',
        footer:'數據由 QuantEdge 量化投資組合優化系統生成 &nbsp;|&nbsp; 模擬賬戶不代表真實收益 &nbsp;|&nbsp; 投資須知風險',
      }},
      en: {{
        nav_back:'← Home', page_title:'QuantEdge — IB Paper Trading Portfolios',
        lbl_since:'Since', lbl_updated:'Updated', lbl_capital:'Initial Capital',
        lbl_portfolio:'portfolio', lbl_regime:'Market Regime', lbl_todate:'to date',
        stat_count:'Portfolios', stat_aum:'Total Simulated AUM', stat_init:'Initial Investment', stat_days:'Days Running',
        chart_nav:'10 Portfolio NAV Comparison (USD)',
        tbl_title:'Performance Summary (by total return)',
        tbl_note:'Rebalance: Monthly · Regime Switch &nbsp;|&nbsp; Drift signal excluded &nbsp;|&nbsp; Paper account only',
        th_name:'Portfolio', th_nav:'Current NAV', th_ret:'Total Return',
        th_sharpe:'Sharpe', th_dd:'Max DD', th_days:'Days', th_hold:'Top Holdings',
        footer:'Generated by QuantEdge Portfolio Optimizer &nbsp;|&nbsp; Paper trading only &nbsp;|&nbsp; Past performance ≠ future results',
      }},
    }};
    const REGIME_LABELS = {{
      zh:      {{bull_lv:'牛市低波',bull_hv:'牛市高波',bear_lv:'熊市低波',bear_hv:'熊市高波'}},
      'zh-tw': {{bull_lv:'牛市低波',bull_hv:'牛市高波',bear_lv:'熊市低波',bear_hv:'熊市高波'}},
      en:      {{bull_lv:'Bull Low Vol',bull_hv:'Bull High Vol',bear_lv:'Bear Low Vol',bear_hv:'Bear High Vol'}},
    }};
    function setLang(lang) {{
      const L = I18N[lang] || I18N.zh;
      document.querySelectorAll('[data-i18n]').forEach(el => {{
        const key = el.getAttribute('data-i18n');
        if (L[key] !== undefined) el.innerHTML = L[key];
      }});
      const badge = document.querySelector('[data-regime]');
      if (badge) {{
        const regime = badge.getAttribute('data-regime');
        const RL = REGIME_LABELS[lang] || REGIME_LABELS.zh;
        badge.textContent = RL[regime] || regime;
      }}
      ['zh','zh-tw','en'].forEach(l => {{
        const btn = document.getElementById('btn-' + l.replace('-',''));
        if (btn) btn.classList.toggle('active', l === lang);
      }});
      try {{ localStorage.setItem('qe_lang', lang); }} catch(e) {{}}
    }}
    (function() {{
      const saved = (() => {{ try {{ return localStorage.getItem('qe_lang'); }} catch(e) {{ return null; }} }})();
      const nav = (navigator.language || '').toLowerCase();
      const lang = saved || (nav.startsWith('zh-tw') || nav.startsWith('zh-hk') ? 'zh-tw' : nav.startsWith('en') ? 'en' : 'zh');
      setLang(lang);
    }})();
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
    # 同步到 website/ 目录，随 Cloudflare Pages 部署对外提供 /paper-dashboard
    if os.path.isdir(os.path.dirname(WEBSITE_HTML)):
        with open(WEBSITE_HTML, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"✅  已同步 → {WEBSITE_HTML}  (随下次 wrangler 部署生效)")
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
