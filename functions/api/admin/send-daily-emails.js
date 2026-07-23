/**
 * POST /api/admin/send-daily-emails
 *
 * 每日唯一发件入口。每位用户最多收到一封邮件，内容按需组合：
 *
 *   Block A — Regime 切换告警（当日有制度切换时出现）
 *   Block B — 每日信号摘要（Free 简版 / Pro 完整版）
 *   Block C — Nurture 转化（Day 3 / Day 7 / Day 14，仅 Free 用户）
 *
 * 数据来源（Cloudflare KV）：
 *   tier1:regime:latest        Free 制度状态
 *   tier2:signal:latest        Pro 完整信号
 *   meta:regime_changed_today  当日制度切换标记（由 tier_delivery.py P4 写入）
 *   nurture:{email}            用户已发送的 nurture 记录
 *
 * 认证：Authorization: Bearer {ADMIN_SECRET}
 * 环境变量：ADMIN_SECRET、RESEND_API_KEY、RESEND_FROM
 */

// ── 常量 ────────────────────────────────────────────────────────────

const REGIME_LABELS = {
  bull:    '牛市·低波动',
  bull_lv: '牛市·低波动',
  bull_hv: '牛市·高波动',
  neutral: '中性',
  bear:    '熊市·防御',
  bear_lv: '熊市·低波动',
  bear_hv: '熊市·高波动',
};

const REGIME_COLOR = {
  bull_lv: '#10B981',
  bull_hv: '#F59E0B',
  bear_lv: '#F97316',
  bear_hv: '#EF4444',
  neutral: '#6366F1',
};

const SIGNAL_LABELS = {
  regime_change: '📌 制度切换 — 建议调仓',
  monthly_rebal: '📅 月度调仓',
  drift:         '🔀 持仓漂移 — 建议再平衡',
  watch:         '👁 持仓不变，持续监控',
};

// ── 工具函数 ─────────────────────────────────────────────────────────

function chunkArray(arr, size) {
  const out = [];
  for (let i = 0; i < arr.length; i += size) out.push(arr.slice(i, i + size));
  return out;
}

function daysSince(isoStr) {
  return Math.floor((Date.now() - new Date(isoStr).getTime()) / 86400000);
}

function fmtPct(v) {
  return v != null ? (v * 100).toFixed(1) + '%' : '—';
}

function escHtmlEmail(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

// ── HTML Block 构造器 ────────────────────────────────────────────────

/** Block A：Regime 切换告警横幅 */
function blockRegimeAlert(oldRegime, newRegime) {
  const oldLabel = REGIME_LABELS[oldRegime] || oldRegime;
  const newLabel = REGIME_LABELS[newRegime] || newRegime;
  const newColor = REGIME_COLOR[newRegime]  || '#6366F1';
  return `
<div style="background:#0C1A0C;border:1px solid #166534;border-left:4px solid #22C55E;
            border-radius:10px;padding:16px 20px;margin-bottom:16px;">
  <div style="font-size:0.7rem;font-weight:700;letter-spacing:2px;text-transform:uppercase;
              color:#22C55E;margin-bottom:10px;">⚡ 制度切换通知</div>
  <div style="font-size:0.78rem;color:#64748B;margin-bottom:4px;">当前制度已切换至</div>
  <div style="font-size:1.1rem;font-weight:700;color:${newColor};margin-bottom:6px;">${newLabel}</div>
  <div style="font-size:0.75rem;color:#475569;">原制度：${oldLabel}</div>
  <p style="color:#86EFAC;font-size:0.8rem;margin:10px 0 0;line-height:1.6;">
    系统已自动调整策略权重以应对新制度。
  </p>
</div>`;
}


/** Block B（Pro）：市场状态 + IB Paper 实盘模拟 vs SPY */
function blockProSummary(tier2, paper, isPro = true, magicLink = '') {
  const key      = tier2?.regime || 'neutral';
  const label    = REGIME_LABELS[key] || key;
  const color    = REGIME_COLOR[key]  || '#6366F1';
  const signal   = SIGNAL_LABELS[tier2?.signal] || tier2?.signal || '—';
  const vix      = tier2?.vix       != null ? tier2.vix.toFixed(1)                   : '—';
  const volScale = tier2?.vol_scale != null ? (tier2.vol_scale * 100).toFixed(0) + '%' : '—';

  const signalBg = {
    regime_change: { bg: 'rgba(239,68,68,.08)',   border: '#EF4444', text: '#FCA5A5' },
    monthly_rebal: { bg: 'rgba(59,130,246,.08)',  border: '#3B82F6', text: '#93C5FD' },
    drift:         { bg: 'rgba(245,158,11,.08)',  border: '#F59E0B', text: '#FCD34D' },
    watch:         { bg: 'rgba(100,116,139,.08)', border: '#475569', text: '#94A3B8' },
  }[tier2?.signal] || { bg: 'rgba(99,102,241,.08)', border: '#6366F1', text: '#C4B5FD' };

  // ── IB Paper 实盘模拟对比表 ──────────────────────────────────────
  const STRATEGY_ORDER = [
    '最大分散化','收缩最大分散','HRP层次RP','风险平价',
    '最小波动','反转分散化','横截面动量','制度集成','高股息低波动',
  ];
  const ports       = paper?.portfolios || {};
  const spyRet      = ports['SPY基准']?.total_return ?? null;
  const inception   = paper?.inception_date || '';
  const daysRunning = paper?.days_running   ?? 0;
  const initial     = 30000;

  const paperRows = STRATEGY_ORDER.map(name => {
    const p   = ports[name];
    if (!p) return '';
    const ret    = p.total_return;
    const nav    = p.nav;
    const retPct = (ret * 100).toFixed(1);
    const excess = spyRet != null ? ((ret - spyRet) * 100).toFixed(1) : null;
    const isEnsemble = name === '制度集成';
    const retColor   = ret >= 0 ? '#10B981' : ret > (spyRet ?? -999) ? '#F59E0B' : '#EF4444';
    const excessStr  = excess != null ? (excess >= 0 ? `+${excess}%` : `${excess}%`) : '';
    const excessClr  = excess != null ? (parseFloat(excess) >= 0 ? '#10B981' : '#EF4444') : '#94A3B8';
    const rowBg      = isEnsemble ? 'rgba(59,130,246,.06)' : 'transparent';
    const nameFw     = isEnsemble ? '700' : '400';
    const nameClr    = isEnsemble ? '#93C5FD' : '#CBD5E1';
    return `
    <tr style="background:${rowBg};">
      <td style="padding:6px 10px;font-size:0.78rem;font-weight:${nameFw};
                 color:${nameClr};white-space:nowrap;">${isEnsemble ? '★ ' : ''}${name}</td>
      <td style="padding:6px 10px;font-size:0.78rem;color:#94A3B8;text-align:right;">
        $${Math.round(nav).toLocaleString()}</td>
      <td style="padding:6px 10px;font-size:0.78rem;font-weight:600;
                 color:${retColor};text-align:right;">${ret >= 0 ? '+' : ''}${retPct}%</td>
      <td style="padding:6px 10px;font-size:0.78rem;font-weight:600;
                 color:${excessClr};text-align:right;">${excessStr}</td>
    </tr>`;
  }).join('');

  const spyNav = ports['SPY基准']?.nav;
  const spyRetPct = spyRet != null ? (spyRet * 100).toFixed(1) : '—';
  const spyRow = `
    <tr style="border-top:1px solid #1E2E45;">
      <td style="padding:6px 10px;font-size:0.75rem;color:#475569;">SPY 基准</td>
      <td style="padding:6px 10px;font-size:0.75rem;color:#475569;text-align:right;">
        ${spyNav ? '$' + Math.round(spyNav).toLocaleString() : '—'}</td>
      <td style="padding:6px 10px;font-size:0.75rem;color:#475569;text-align:right;">
        ${spyRet != null ? (spyRet >= 0 ? '+' : '') + spyRetPct + '%' : '—'}</td>
      <td style="padding:6px 10px;font-size:0.75rem;color:#475569;text-align:right;">基准</td>
    </tr>`;

  return `
<div style="margin-bottom:16px;">

  <!-- 调仓信号 -->
  <div style="background:${signalBg.bg};border:1px solid ${signalBg.border};
              border-radius:8px;padding:12px 16px;margin-bottom:12px;">
    <div style="font-size:0.6rem;color:#475569;letter-spacing:1.5px;
                text-transform:uppercase;margin-bottom:4px;">今日调仓信号</div>
    <div style="font-size:0.92rem;font-weight:700;color:${signalBg.text};">${signal}</div>
  </div>

  <!-- 市场状态：3格 -->
  <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;margin-bottom:16px;">
    <div style="background:#121F35;border:1px solid #1E2E45;border-top:2px solid ${color};
                border-radius:8px;padding:10px 12px;">
      <div style="font-size:0.58rem;color:#475569;letter-spacing:1px;margin-bottom:4px;">制度</div>
      <div style="font-size:0.8rem;font-weight:700;color:${color};">${label}</div>
    </div>
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;padding:10px 12px;">
      <div style="font-size:0.58rem;color:#475569;letter-spacing:1px;margin-bottom:4px;">VIX</div>
      <div style="font-size:0.8rem;font-weight:700;color:#F1F5F9;">${vix}</div>
    </div>
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;padding:10px 12px;">
      <div style="font-size:0.58rem;color:#475569;letter-spacing:1px;margin-bottom:4px;">波动缩放</div>
      <div style="font-size:0.8rem;font-weight:700;color:#F1F5F9;">${volScale}</div>
    </div>
  </div>

  <!-- IB Paper 实盘模拟 -->
  <div style="background:#0A1628;border:1px solid #1E2E45;border-radius:8px;
              overflow:hidden;margin-bottom:14px;">
    <div style="padding:10px 14px;border-bottom:1px solid #1E2E45;
                display:flex;justify-content:space-between;align-items:center;">
      <div style="font-size:0.72rem;font-weight:700;color:#F1F5F9;">
        📊 $${initial.toLocaleString()} 实盘模拟
      </div>
      <div style="font-size:0.65rem;color:#475569;">
        自 ${inception} 起 · ${daysRunning} 天
      </div>
    </div>
    <table style="width:100%;border-collapse:collapse;">
      <thead>
        <tr style="background:#0D1626;">
          <th style="padding:5px 10px;font-size:0.6rem;color:#475569;
                     font-weight:600;text-align:left;letter-spacing:1px;">策略</th>
          <th style="padding:5px 10px;font-size:0.6rem;color:#475569;
                     font-weight:600;text-align:right;letter-spacing:1px;">NAV</th>
          <th style="padding:5px 10px;font-size:0.6rem;color:#475569;
                     font-weight:600;text-align:right;letter-spacing:1px;">收益</th>
          <th style="padding:5px 10px;font-size:0.6rem;color:#475569;
                     font-weight:600;text-align:right;letter-spacing:1px;">超额</th>
        </tr>
      </thead>
      <tbody>${paperRows}${spyRow}</tbody>
    </table>
  </div>
  <div style="font-size:0.62rem;color:#334155;margin:6px 0 12px;padding:0 2px;line-height:1.6;">
    调仓条件：月度调仓 · 制度切换 &nbsp;|&nbsp; 不含漂移信号 &nbsp;|&nbsp; 本地模拟，非真实 IB 账户
  </div>

  <!-- CTA -->
  <a href="${magicLink || (isPro ? 'https://www.quantedgefund.com/tier2' : 'https://www.quantedgefund.com/#pricing')}"
     style="display:block;text-align:center;padding:12px 22px;
            background:${isPro ? '#3B82F6' : 'linear-gradient(90deg,#6366F1,#3B82F6)'};
            color:#fff;text-decoration:none;border-radius:8px;
            font-weight:600;font-size:0.88rem;">
    ${isPro ? '查看完整仓位 →' : '解锁完整仓位（专业版）→'}
  </a>

</div>`;
}

/** Block C：Nurture 转化块（Day 3 / 7 / 14） */
function blockNurture(dayKey) {
  if (dayKey === 'd3') return `
<div style="background:#121F35;border:1px solid #1E2E45;border-radius:10px;
            padding:18px 20px;margin-top:16px;">
  <div style="font-size:0.75rem;font-weight:700;color:#A78BFA;margin-bottom:10px;">
    💡 Pro 用户今日还收到了…
  </div>
  <div style="font-size:0.8rem;color:#64748B;line-height:1.7;margin-bottom:12px;">
    完整仓位列表（15–20 个持仓）· 调仓信号原因说明 · 高股息低波动复盘
  </div>
  <a href="https://www.quantedgefund.com/#pricing"
     style="font-size:0.8rem;color:#3B82F6;font-weight:600;text-decoration:none;">
    查看专业版方案 →
  </a>
</div>`;

  if (dayKey === 'd7') return `
<div style="background:#121F35;border:1px solid #1E2E45;border-radius:10px;
            padding:18px 20px;margin-top:16px;">
  <div style="font-size:0.75rem;font-weight:700;color:#A78BFA;margin-bottom:10px;">
    📊 加入 7 天 · 系统表现回顾
  </div>
  <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:12px;">
    <div style="text-align:center;">
      <div style="font-size:1.4rem;font-weight:800;color:#10B981;">213%</div>
      <div style="font-size:0.7rem;color:#475569;">累计回报</div>
    </div>
    <div style="text-align:center;">
      <div style="font-size:1.4rem;font-weight:800;color:#3B82F6;">1.52</div>
      <div style="font-size:0.7rem;color:#475569;">夏普比率</div>
    </div>
  </div>
  <a href="https://www.quantedgefund.com/#pricing"
     style="font-size:0.8rem;color:#3B82F6;font-weight:600;text-decoration:none;">
    升级专业版（7 天免费试用）→
  </a>
</div>`;

  if (dayKey === 'd14') return `
<div style="background:linear-gradient(135deg,#1C0A00,#1A0800);
            border:1px solid #92400E;border-radius:10px;
            padding:18px 20px;margin-top:16px;">
  <div style="font-size:0.7rem;font-weight:700;letter-spacing:2px;text-transform:uppercase;
              color:#FCD34D;margin-bottom:6px;">限时专属优惠</div>
  <div style="font-size:1.1rem;font-weight:800;color:#FFF;margin-bottom:4px;">
    首月 8 折 · HK$158
  </div>
  <div style="font-size:0.8rem;color:#FCD34D;margin-bottom:12px;">随时取消 · 无承诺期</div>
  <a href="https://www.quantedgefund.com/tier2"
     style="display:inline-block;padding:10px 22px;
            background:linear-gradient(90deg,#F59E0B,#EF4444);
            color:#fff;text-decoration:none;border-radius:8px;
            font-weight:700;font-size:0.88rem;">
    立即升级 →
  </a>
</div>`;

  return '';
}

/** Block：国会交易信号（★★★/★★ 买入信号，最多展示3条） */
function blockCongressSignal(signals) {
  if (!signals?.length) return '';
  const topBuys = signals.filter(s => s.direction === 'buy' && (s.level === '★★★' || s.level === '★★')).slice(0, 3);
  if (!topBuys.length) return '';

  const partySpan = p => p === 'R'
    ? `<span style="font-size:.62rem;color:#f87171;font-weight:700;">R</span>`
    : p === 'D'
    ? `<span style="font-size:.62rem;color:#60a5fa;font-weight:700;">D</span>`
    : `<span style="font-size:.62rem;color:#64748b;">I</span>`;

  const rows = topBuys.map(s => {
    const lvColor = s.level === '★★★' ? '#22c55e' : '#86efac';
    const tags = [
      s.bipartisan ? '两党' : '',
      s.hasSenator ? '参议员' : '',
      s.hasLarge   ? '$500K+' : '',
    ].filter(Boolean).join(' · ');
    const buyerNames = (s.buyers || []).slice(0, 3)
      .map(b => `${partySpan(b.party)}&nbsp;${(b.person || '').split(' ').slice(-1)[0]}`)
      .join('&ensp;');
    return `
    <tr>
      <td style="padding:6px 0 6px 14px;font-size:.85rem;font-weight:800;color:${lvColor};white-space:nowrap;">${escHtmlEmail(s.ticker)}</td>
      <td style="padding:6px 8px;font-size:.72rem;font-weight:700;color:${lvColor};text-align:center;white-space:nowrap;">${s.level}</td>
      <td style="padding:6px 0;font-size:.7rem;color:#94a3b8;">${buyerNames}</td>
      <td style="padding:6px 14px 6px 8px;font-size:.62rem;color:#64748b;text-align:right;white-space:nowrap;">${tags}</td>
    </tr>`;
  }).join('');

  return `
<div style="background:#0a1628;border:1px solid #1e2d42;border-left:4px solid #3b82f6;
            border-radius:10px;padding:14px 0 8px;margin-bottom:14px;">
  <div style="font-size:.65rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;
              color:#475569;margin-bottom:8px;padding:0 14px;">🏛 国会交易信号 · 近30天</div>
  <table style="width:100%;border-collapse:collapse;">${rows}</table>
</div>`;
}

/** Block：MA200 综合入场信号（含宏观事件预警） */
function blockMA200Signal(data, macroData) {
  if (!data) return '';
  const { level, level_key, score, score_max,
          dev_score, vix_score, dir_score, slp_score,
          deviation, vix, ma200_slope, regime,
          hist_win_30d, hist_avg_30d, hist_annual_triggers,
          short_warning, zone_stats, date } = data;

  // 只展示有意义的信号（观望和回避不展示）
  if (!level_key && !['★★★ 极强', '★★  强', '★   中'].includes(level)) return '';

  const levelColors = {
    '★★★': { border: '#22c55e', bg: 'rgba(34,197,94,.06)', badge: '#22c55e', badgeBg: 'rgba(34,197,94,.12)' },
    '★★':  { border: '#f59e0b', bg: 'rgba(245,158,11,.06)', badge: '#f59e0b', badgeBg: 'rgba(245,158,11,.12)' },
    '★':   { border: '#6366f1', bg: 'rgba(99,102,241,.06)', badge: '#a5b4fc', badgeBg: 'rgba(99,102,241,.12)' },
  };
  const clr = levelColors[level_key] || levelColors['★'];

  const regimeLabel = {
    bull_lv: '牛市·低波动', bull_hv: '牛市·高波动',
    bear_lv: '熊市·低波动', bear_hv: '熊市·高波动',
  }[regime] || regime || '—';

  const scoreBar = (val, max, color) => {
    const pct = max > 0 ? Math.round(val / max * 100) : 0;
    return `<div style="display:flex;align-items:center;gap:6px;">
      <div style="flex:1;height:4px;background:#1e2d42;border-radius:2px;overflow:hidden;">
        <div style="width:${pct}%;height:100%;background:${color};border-radius:2px;"></div>
      </div>
      <span style="font-size:.7rem;color:${color};font-weight:700;min-width:14px;text-align:right;">${val}</span>
    </div>`;
  };

  const dimRows = [
    { label: '偏离度', val: dev_score, max: 4 },
    { label: 'VIX',   val: vix_score,  max: 3 },
    { label: '方向',  val: dir_score,  max: 3 },
    { label: 'MA斜率', val: slp_score, max: 2 },
  ].map(d => `
    <div style="margin-bottom:5px;">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:2px;">
        <span style="font-size:.68rem;color:#64748b;">${d.label}</span>
      </div>
      ${scoreBar(d.val, d.max, clr.border)}
    </div>`).join('');

  const histBlock = (hist_win_30d != null) ? `
    <div style="display:flex;gap:10px;margin-top:12px;padding-top:10px;border-top:1px solid #1e2d42;">
      <div style="flex:1;text-align:center;">
        <div style="font-size:.95rem;font-weight:800;color:#22c55e;">${hist_win_30d}%</div>
        <div style="font-size:.6rem;color:#475569;margin-top:2px;">30日胜率</div>
      </div>
      <div style="flex:1;text-align:center;">
        <div style="font-size:.95rem;font-weight:800;color:#10b981;">+${hist_avg_30d}%</div>
        <div style="font-size:.6rem;color:#475569;margin-top:2px;">30日均涨</div>
      </div>
      <div style="flex:1;text-align:center;">
        <div style="font-size:.95rem;font-weight:800;color:#94a3b8;">~${hist_annual_triggers}次/年</div>
        <div style="font-size:.6rem;color:#475569;margin-top:2px;">年均触发</div>
      </div>
    </div>` : '';

  return `
<div style="background:${clr.bg};border:1px solid #1e2d42;border-left:4px solid ${clr.border};
            border-radius:10px;padding:14px 18px;margin-bottom:14px;">
  <div style="font-size:.65rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;
              color:#475569;margin-bottom:8px;">📈 S&P 500 MA200 入场信号</div>
  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;">
    <div>
      <span style="font-size:1.05rem;font-weight:800;color:#e2e8f0;">${level}</span>
    </div>
    <div style="text-align:right;">
      <span style="font-size:.78rem;font-weight:700;color:${clr.badge};
                   background:${clr.badgeBg};padding:3px 9px;border-radius:5px;">
        ${score}/${score_max} 分
      </span>
    </div>
  </div>
  <div style="font-size:.68rem;color:#64748b;margin-bottom:10px;">
    偏离 ${deviation > 0 ? '+' : ''}${deviation}% &nbsp;·&nbsp; VIX ${vix}
    &nbsp;·&nbsp; MA斜率 ${ma200_slope > 0 ? '+' : ''}${ma200_slope}%
    &nbsp;·&nbsp; ${regimeLabel}
  </div>
  ${dimRows}
  ${histBlock}
  ${zone_stats ? `
  <div style="margin-top:12px;padding-top:10px;border-top:1px solid #1e2d42;">
    <div style="font-size:.6rem;color:#475569;margin-bottom:8px;">
      📊 历史区间统计 &nbsp;·&nbsp;
      <span style="color:#64748b;">${zone_stats.zone_label} · 30年回测（1994–2026）</span>
      ${!zone_stats.sig ? '<span style="color:#334155;"> · 不显著</span>' : ''}
    </div>
    <table style="width:100%;border-collapse:collapse;">
      <tr>
        <th style="width:38%;font-size:.6rem;font-weight:400;color:#475569;text-align:left;padding:0 0 6px;border-bottom:1px solid #1e2d42;"></th>
        <th style="font-size:.62rem;font-weight:700;color:${zone_stats.sig ? '#22c55e' : '#475569'};text-align:center;padding:0 0 6px;border-bottom:1px solid #1e2d42;">📈 多头入场</th>
        <th style="font-size:.62rem;font-weight:700;color:${zone_stats.sig ? '#ef4444' : '#475569'};text-align:center;padding:0 0 6px;border-bottom:1px solid #1e2d42;">📉 做空</th>
      </tr>
      <tr>
        <td style="font-size:.62rem;color:#64748b;padding:5px 0;">30日胜率</td>
        <td style="font-size:.88rem;font-weight:800;color:${!zone_stats.sig ? '#475569' : zone_stats.long_win > 50 ? '#22c55e' : '#ef4444'};text-align:center;padding:5px 0;">${zone_stats.long_win}%</td>
        <td style="font-size:.88rem;font-weight:800;color:${!zone_stats.sig ? '#475569' : zone_stats.short_win > 50 ? '#22c55e' : '#ef4444'};text-align:center;padding:5px 0;">${zone_stats.short_win}%</td>
      </tr>
      <tr>
        <td style="font-size:.62rem;color:#64748b;padding:5px 0;">30日均回报</td>
        <td style="font-size:.85rem;font-weight:700;color:${!zone_stats.sig ? '#475569' : zone_stats.long_avg >= 0 ? '#10b981' : '#ef4444'};text-align:center;padding:5px 0;">${zone_stats.long_avg >= 0 ? '+' : ''}${zone_stats.long_avg}%</td>
        <td style="font-size:.85rem;font-weight:700;color:${!zone_stats.sig ? '#475569' : zone_stats.short_avg >= 0 ? '#10b981' : '#ef4444'};text-align:center;padding:5px 0;">${zone_stats.short_avg >= 0 ? '+' : ''}${zone_stats.short_avg}%</td>
      </tr>
      <tr>
        <td style="font-size:.62rem;color:#64748b;padding:5px 0;">年均触发</td>
        <td colspan="2" style="font-size:.78rem;color:#475569;text-align:center;padding:5px 0;">~${zone_stats.triggers} 次/年</td>
      </tr>
    </table>
    ${!zone_stats.sig ? '<div style="margin-top:5px;font-size:.58rem;color:#334155;font-style:italic;">⚠ 此区间多空胜率接近随机，历史边际极小</div>' : ''}
  </div>` : ''}
  ${short_warning ? (() => {
    if (short_warning.is_extreme) {
      return `<div style="margin-top:10px;padding:8px 10px;background:rgba(239,68,68,.06);
                  border:1px solid rgba(239,68,68,.25);border-radius:6px;">
        <span style="font-size:.65rem;color:#ef4444;font-weight:700;">📉 极度超买 &nbsp;</span>
        <span style="font-size:.65rem;color:#94a3b8;">
          偏离 +${deviation}%，5日做空胜率
          <strong style="color:#ef4444;">${short_warning.short_win_5d}%</strong>
          （短期均值回归）· 30日胜率跌回 ${short_warning.short_win_30d}%，仅适合极短线
        </span>
      </div>`;
    }
    return `<div style="margin-top:10px;padding:8px 10px;background:rgba(245,158,11,.06);
                border:1px solid rgba(245,158,11,.2);border-radius:6px;">
      <span style="font-size:.65rem;color:#f59e0b;font-weight:700;">⚠ 空头参考 &nbsp;</span>
      <span style="font-size:.65rem;color:#94a3b8;">
        偏离 +${deviation}%，5日/30日做空胜率均低于45%，动量持续偏多（30日均涨 +${short_warning.long_avg_30d}%）
      </span>
    </div>`;
  })() : ''}
  ${(() => {
    if (!macroData?.upcoming?.length) return '';
    const ev = macroData.upcoming[0];
    if (ev.days_until === 0) {
      return `<div style="margin-top:10px;padding:8px 10px;background:rgba(239,68,68,.06);
        border:1px solid rgba(239,68,68,.2);border-radius:6px;">
        <span style="font-size:.65rem;color:#ef4444;font-weight:700;">🔔 今日${ev.type} &nbsp;</span>
        <span style="font-size:.65rem;color:#94a3b8;">${ev.name}，信号参考价值降低，建议降低仓位敞口</span>
      </div>`;
    }
    const color  = ev.impact === 'high' ? '#f59e0b' : '#94a3b8';
    const border = ev.impact === 'high' ? 'rgba(245,158,11,.2)' : 'rgba(107,114,128,.15)';
    const bg     = ev.impact === 'high' ? 'rgba(245,158,11,.05)' : 'rgba(107,114,128,.05)';
    return `<div style="margin-top:10px;padding:8px 10px;background:${bg};
      border:1px solid ${border};border-radius:6px;">
      <span style="font-size:.65rem;color:${color};font-weight:700;">📅 ${ev.days_until}天后 &nbsp;</span>
      <span style="font-size:.65rem;color:#94a3b8;">${ev.name}，建议预留现金缓冲</span>
    </div>`;
  })()}
</div>`;
}

/** Block：今日首要行动（信号仲裁行，MA200 × 情绪矩阵） */
function blockDailyAction(ma200Signal, sentiment) {
  if (!sentiment || !sentiment.ok) return '';

  // MA200 强度分层
  let maLevel = 'inactive';
  if (ma200Signal) {
    if (ma200Signal.level_key === '✗') maLevel = 'avoid';
    else if ((ma200Signal.score || 0) >= 6) maLevel = 'strong';
    else if ((ma200Signal.score || 0) >= 4) maLevel = 'active';
  }

  const sentLabel = sentiment.label || 'neutral';

  const MATRIX = {
    avoid:                  { icon:'🚫', color:'#EF4444', bg:'rgba(239,68,68,.10)',    border:'#EF4444', action:'当前处于历史暴跌中段，建议空仓等待',               hint:'避免抄底，等待市场企稳信号' },
    strong_extreme_fear:    { icon:'🔥', color:'#22C55E', bg:'rgba(34,197,94,.10)',    border:'#22C55E', action:'历史最佳买点：MA200强信号+极度恐慌，可分批建仓',    hint:'分 3-5 批快速建仓至 80%+ 仓位' },
    strong_fear:            { icon:'💪', color:'#22C55E', bg:'rgba(34,197,94,.10)',    border:'#22C55E', action:'信号强+情绪低迷，历史黄金入场区',                   hint:'逢低布局，分批加仓至 70-80%' },
    strong_neutral:         { icon:'📈', color:'#10B981', bg:'rgba(16,185,129,.08)',   border:'#10B981', action:'MA200强势，可顺势持有或适当加仓',                    hint:'维持高仓位，关注个股结构机会' },
    strong_greed:           { icon:'⚠️', color:'#F59E0B', bg:'rgba(245,158,11,.08)',  border:'#F59E0B', action:'MA200支撑较强，但情绪偏热，控制新增仓位',            hint:'收紧止损，不宜追高' },
    strong_extreme_greed:   { icon:'⚠️', color:'#F59E0B', bg:'rgba(245,158,11,.08)',  border:'#F59E0B', action:'MA200强但极度贪婪，已是拥挤交易，谨慎控制仓位',      hint:'不宜追高，严格止损（-5%）' },
    active_extreme_fear:    { icon:'💡', color:'#22C55E', bg:'rgba(34,197,94,.08)',    border:'#22C55E', action:'信号初现+市场恐慌，可小批试探性建仓',                hint:'10-20% 仓位先行，等待信号加强' },
    active_fear:            { icon:'🔶', color:'#F59E0B', bg:'rgba(245,158,11,.08)',  border:'#F59E0B', action:'中等信号+偏悲观，谨慎乐观',                          hint:'逐步建仓至 50-60%，保留子弹' },
    active_neutral:         { icon:'⚪', color:'#9CA3AF', bg:'rgba(107,114,128,.08)', border:'#6B7280', action:'信号平淡，维持现有配置',                             hint:'关注行业轮动，无需大幅调仓' },
    active_greed:           { icon:'⚠️', color:'#F59E0B', bg:'rgba(245,158,11,.08)',  border:'#F59E0B', action:'信号有限但情绪偏热，不宜追高',                        hint:'维持 55-65% 仓位，收紧止损' },
    active_extreme_greed:   { icon:'🔴', color:'#EF4444', bg:'rgba(239,68,68,.08)',    border:'#EF4444', action:'情绪过热且信号不强，建议适度减仓',                    hint:'降至 50% 仓位，增配防御资产' },
    inactive_extreme_fear:  { icon:'🔶', color:'#F59E0B', bg:'rgba(245,158,11,.08)',  border:'#F59E0B', action:'恐慌但无技术确认，耐心等待止跌信号',                  hint:'小仓位（10-20%）试探，保留子弹' },
    inactive_fear:          { icon:'🛡️', color:'#9CA3AF', bg:'rgba(107,114,128,.08)', border:'#6B7280', action:'无明确入场信号，以防守为主',                         hint:'维持 40-50% 仓位，等待 MA200 信号' },
    inactive_neutral:       { icon:'⏸️', color:'#9CA3AF', bg:'rgba(107,114,128,.08)', border:'#6B7280', action:'无明确信号，维持现状观望',                           hint:'不需要大幅操作，等待方向明朗' },
    inactive_greed:         { icon:'🔴', color:'#EF4444', bg:'rgba(239,68,68,.08)',    border:'#EF4444', action:'无入场信号+情绪偏热，提防回调',                       hint:'适度减仓至 50-60%，上移止损' },
    inactive_extreme_greed: { icon:'🔴', color:'#EF4444', bg:'rgba(239,68,68,.08)',    border:'#EF4444', action:'无入场支撑+极度贪婪，建议获利了结',                   hint:'降至 30-40% 仓位，大幅增配防御资产' },
  };

  const matKey = maLevel === 'avoid' ? 'avoid' : (maLevel + '_' + sentLabel);
  const rec = MATRIX[matKey] || MATRIX['inactive_neutral'];

  const maLabelMap  = { strong:'MA200 强', active:'MA200 中', inactive:'MA200 无信号', avoid:'MA200 死亡地带' };
  const sentLabelMap = { extreme_fear:'极度恐慌', fear:'恐惧', neutral:'中性', greed:'贪婪', extreme_greed:'极度贪婪' };
  const maStr   = maLabelMap[maLevel]  || maLevel;
  const sentStr = maLevel === 'avoid' ? '' : (sentLabelMap[sentLabel] || sentLabel);
  const scoreStr = (ma200Signal?.score != null && maLevel !== 'avoid')
    ? ' &nbsp;·&nbsp; 评分 ' + ma200Signal.score + '/' + ma200Signal.score_max : '';

  return `
<div style="background:${rec.bg};border:1px solid ${rec.border};border-radius:10px;
            padding:14px 18px;margin-bottom:14px;">
  <div style="font-size:.58rem;font-weight:700;letter-spacing:.12em;text-transform:uppercase;
              color:#475569;margin-bottom:8px;">⚡ 今日首要行动</div>
  <div style="display:flex;align-items:flex-start;gap:10px;">
    <span style="font-size:1.4rem;line-height:1.2;">${rec.icon}</span>
    <div style="flex:1;">
      <div style="font-size:.82rem;font-weight:700;color:${rec.color};line-height:1.4;margin-bottom:4px;">${rec.action}</div>
      <div style="font-size:.7rem;color:#94A3B8;">${rec.hint}</div>
    </div>
  </div>
  <div style="margin-top:8px;padding-top:8px;border-top:1px solid rgba(255,255,255,.05);
              font-size:.62rem;color:#475569;">
    ${escHtmlEmail(maStr)}${sentStr ? ' &nbsp;·&nbsp; ' + escHtmlEmail(sentStr) : ''}${scoreStr}
  </div>
</div>`;
}

/** Block：市场情绪 + 交叉投资建议（情绪 × MA200 信号，含期权摘要行） */
function blockSentiment(sentiment, ma200Signal, optionsData) {
  if (!sentiment || !sentiment.ok) return '';
  const { score, label, label_cn, components, date } = sentiment;

  // 情绪颜色
  const sentColors = {
    extreme_fear:  { border: '#dc2626', bg: 'rgba(220,38,38,.06)',  badge: '#fca5a5', badgeBg: 'rgba(220,38,38,.12)' },
    fear:          { border: '#ef4444', bg: 'rgba(239,68,68,.06)',  badge: '#fca5a5', badgeBg: 'rgba(239,68,68,.12)' },
    neutral:       { border: '#6b7280', bg: 'rgba(107,114,128,.06)', badge: '#9ca3af', badgeBg: 'rgba(107,114,128,.12)' },
    greed:         { border: '#22c55e', bg: 'rgba(34,197,94,.06)',  badge: '#86efac', badgeBg: 'rgba(34,197,94,.12)' },
    extreme_greed: { border: '#16a34a', bg: 'rgba(22,163,74,.06)', badge: '#86efac', badgeBg: 'rgba(22,163,74,.12)' },
  };
  const clr = sentColors[label] || sentColors.neutral;

  // 分项名称映射
  const compNames = {
    vix_level: 'VIX水平', vix_term: 'VIX期限', risk_appetite: '风险偏好',
    safe_haven: '避险需求', momentum: '市场动量', breadth: '市场广度',
  };

  // 分项 mini 进度条（2列×3行）
  const comps = (components || []).map(c => {
    const pct = Math.round(Math.min(100, Math.max(0, c.score)));
    const barColor = pct >= 60 ? '#22c55e' : pct >= 40 ? '#eab308' : '#ef4444';
    return `<td style="padding:3px 6px;width:50%;">
      <div style="display:flex;align-items:center;gap:4px;">
        <span style="font-size:.62rem;color:#64748b;min-width:42px;">${compNames[c.name] || c.name}</span>
        <div style="flex:1;height:3px;background:#1e2d42;border-radius:2px;overflow:hidden;">
          <div style="width:${pct}%;height:100%;background:${barColor};border-radius:2px;"></div>
        </div>
        <span style="font-size:.6rem;color:#94a3b8;min-width:16px;text-align:right;">${Math.round(c.score)}</span>
      </div>
    </td>`;
  });
  // 按2列排列
  let compRows = '';
  for (let i = 0; i < comps.length; i += 2) {
    compRows += `<tr>${comps[i]}${comps[i + 1] || '<td></td>'}</tr>`;
  }

  // ── 交叉投资建议矩阵 ──
  let maLevel = 'inactive';
  if (ma200Signal && ma200Signal.score >= 6) maLevel = 'strong';
  else if (ma200Signal && ma200Signal.score >= 4) maLevel = 'active';

  const ADVICE = {
    extreme_fear_strong: {
      title: '极度恐慌 + MA200 强信号：历史最佳买入窗口',
      color: '#22c55e',
      summary: '恐慌+超跌+反弹确认三重共振，历史上是最高胜率的抄底时机。',
      points: ['<b>果断分批重仓</b> — 分 3-5 批快速建仓至 80-90% 仓位', '<b>优先加仓龙头</b> — 恐慌中被错杀的盈利龙头反弹最快', 'MA200 信号历史 30 日胜率超 75%，但仍需设止损保护（-8%）'],
    },
    extreme_fear_active: {
      title: '极度恐慌 + MA200 中等信号：高概率买入窗口',
      color: '#22c55e',
      summary: '极端恐惧，技术面有入场信号但尚未达到最强级别。',
      points: ['<b>分批加仓</b> — 可建仓至 60-70%，保留子弹等待信号加强', '<b>关注高质量资产</b> — 优先盈利稳定、现金流充裕的标的', '设好止损位（-8%），极端行情下仍需风控保护'],
    },
    extreme_fear_inactive: {
      title: '极度恐慌但无技术确认：耐心等待信号',
      color: '#f59e0b',
      summary: '市场极度恐惧，但价格端尚未出现反弹信号，可能还在寻底过程中。',
      points: ['<b>小仓试探</b> — 10-20% 仓位试水，主力等待 MA200 确认', '恐慌伴随急跌，"接飞刀"前需技术面止跌信号', '保留 70%+ 现金，等信号出现再果断加仓'],
    },
    fear_strong: {
      title: '恐慌 + MA200 强信号：经典逢低买入',
      color: '#22c55e',
      summary: '情绪偏悲观但技术面已确认买入信号——经典逢低布局。',
      points: ['<b>积极加仓</b> — 分批建仓至 70-80%，利用恐慌折价', '<b>优化持仓结构</b> — 将弱势股换入基本面更优的标的', '设置止损（-6%），分散入场降低单点风险'],
    },
    fear_active: {
      title: '恐慌 + MA200 中等信号：谨慎乐观',
      color: '#eab308',
      summary: '市场偏悲观，技术面有一定支撑信号。',
      points: ['<b>逐步建仓</b> — 可小幅加仓至 50-60%', '关注 VIX 期限结构：contango 回归 = 恐慌可能触顶', '避免恐慌性抛售，现在卖出往往是亏损最大的时点'],
    },
    fear_inactive: {
      title: '恐慌且无技术支撑：防守为主',
      color: '#f59e0b',
      summary: '市场偏悲观且价格端未见止跌信号，建议以防守为主。',
      points: ['<b>保持防守仓位</b> — 维持 40-50% 仓位，不急于加仓', '持有现金等待 MA200 信号出现再行动', '关注防御性板块（公用事业、必需消费）'],
    },
    neutral_strong: {
      title: '中性情绪 + MA200 强信号：技术面主导加仓',
      color: '#22c55e',
      summary: '情绪中性无极端，但技术面给出强入场信号——可顺势加仓。',
      points: ['<b>顺信号加仓</b> — MA200 强信号在中性情绪下可靠度高，加仓至 65-75%', '选股偏向顺势标的（强于大盘的行业龙头）', '设好止损（-5%），中性环境下不宜过度冒险'],
    },
    neutral_active: {
      title: '中性情绪 + MA200 中等信号：维持偏多',
      color: '#9ca3af',
      summary: '情绪与技术面都偏中性，无需大幅调整。',
      points: ['<b>维持现有配置</b> — 保持目标仓位，小幅偏多即可', '关注个股基本面和行业轮动，寻找结构性机会', '密切跟踪情绪和 MA200 变化方向，提前预判转折'],
    },
    neutral_inactive: {
      title: '中性且无明确信号：观望等待',
      color: '#9ca3af',
      summary: '两个维度都没给出明确方向，维持现状即可。',
      points: ['<b>维持现有配置</b> — 不需要大幅调整仓位', '可适度降低仓位至 50% 左右，保留灵活度', '等待情绪或技术面给出明确方向后再行动'],
    },
    greed_strong: {
      title: '贪婪 + MA200 强信号：机构抄底 + 技术确认',
      color: '#22c55e',
      summary: '聪明钱在冒险，同时 MA200 给出强入场信号——两者不矛盾：聪明钱已在接盘。',
      points: ['<b>可持有甚至加仓</b> — 技术面超跌反弹 + 机构抄底 = 双确认', '贪婪由 VIX contango / 信用利差驱动（机构行为），不等于价格过热', '<b>设好止盈线</b> — 若推高到"极度贪婪"则开始减仓'],
    },
    greed_active: {
      title: '贪婪 + MA200 中等信号：谨慎乐观，控制仓位',
      color: '#eab308',
      summary: '机构偏乐观且技术面有一定支撑，但两者都不是最强级别。',
      points: ['<b>维持中等仓位</b> — 55-65%，不宜追高但也不急于减仓', '收紧止损位，保护已有利润', '增配少量防御资产（AGG、GLD）对冲尾部风险'],
    },
    greed_inactive: {
      title: '贪婪但无技术支撑：减仓信号',
      color: '#f59e0b',
      summary: '机构偏乐观但价格端没有入场信号——市场可能已涨到高位。',
      points: ['<b>适度减仓</b> — 降至 50-60%，提高现金比例', '<b>收紧止损</b> — 上移止损位，锁定利润', '增配防御性资产（AGG、GLD），为回调做准备'],
    },
    extreme_greed_strong: {
      title: '极度贪婪 + MA200 强信号：罕见矛盾信号',
      color: '#f59e0b',
      summary: '市场极度乐观但技术面同时给出强买入信号——极为罕见，需谨慎对待。',
      points: ['通常出现在急跌后的 V 型反弹中——可能是熊市反弹陷阱', '<b>不宜重仓</b> — 极度贪婪 = 拥挤交易风险极高', '保持 50-60% 仓位，<b>必须设严格止损（-5%）</b>'],
    },
    extreme_greed_active: {
      title: '极度贪婪 + 中等技术信号：获利了结',
      color: '#ef4444',
      summary: '市场过热，虽有技术支撑但不足以对抗极端乐观的回调风险。',
      points: ['<b>积极止盈</b> — 减仓至 40-50%，"别人贪婪时恐惧"', '增配债券（TLT/AGG）和黄金（GLD）', '等待情绪回落至中性后再重新加仓'],
    },
    extreme_greed_inactive: {
      title: '极度贪婪且无技术信号：最高风险',
      color: '#dc2626',
      summary: '市场过热且无技术面支撑——历史上这是最危险的组合。',
      points: ['<b>果断减仓</b> — 降至 30-40% 仓位，保留大量现金', '<b>绝对不加杠杆</b> — 极端乐观 + 无技术确认 = 见顶概率最高', '增加防御性资产比例至 20%+（TLT/AGG/GLD）'],
    },
  };

  const adviceKey = `${label}_${maLevel}`;
  const advice = ADVICE[adviceKey];

  // 投资建议 HTML
  let adviceHtml = '';
  if (advice) {
    const maLabel = ma200Signal
      ? `${ma200Signal.level} (${ma200Signal.score}/${ma200Signal.score_max}分)`
      : '无数据';
    const pointsHtml = advice.points.map(p =>
      `<div style="display:flex;gap:6px;margin-bottom:4px;">
        <span style="color:${advice.color};font-size:.7rem;">•</span>
        <span style="font-size:.68rem;color:#cbd5e1;line-height:1.5;">${p}</span>
      </div>`
    ).join('');

    adviceHtml = `
    <div style="margin-top:12px;padding-top:10px;border-top:1px solid #1e2d42;">
      <div style="font-size:.62rem;font-weight:700;letter-spacing:.08em;color:#475569;margin-bottom:6px;">
        📌 投资建议 &nbsp;·&nbsp; 情绪 × MA200 交叉分析
      </div>
      <div style="font-size:.75rem;font-weight:700;color:${advice.color};margin-bottom:4px;">${advice.title}</div>
      <div style="font-size:.66rem;color:#94a3b8;margin-bottom:8px;">${advice.summary}</div>
      ${pointsHtml}
    </div>`;
  }

  // 期权摘要行（bearish_hedge=红，bullish=绿，neutral不显示）
  let optionsHtml = '';
  if (optionsData?.signal === 'bearish_hedge') {
    optionsHtml = `
    <div style="margin-top:10px;padding:8px 10px;background:rgba(239,68,68,.06);
                border:1px solid rgba(239,68,68,.2);border-radius:6px;">
      <span style="font-size:.65rem;color:#ef4444;font-weight:700;">🛡️ 期权市场 &nbsp;</span>
      <span style="font-size:.65rem;color:#94a3b8;">机构对冲升级，建议降低风险敞口（PCR=${escHtmlEmail(optionsData.spy_pcr || '—')}）</span>
    </div>`;
  } else if (optionsData?.signal === 'bullish') {
    optionsHtml = `
    <div style="margin-top:10px;padding:8px 10px;background:rgba(34,197,94,.06);
                border:1px solid rgba(34,197,94,.2);border-radius:6px;">
      <span style="font-size:.65rem;color:#22c55e;font-weight:700;">💪 期权市场 &nbsp;</span>
      <span style="font-size:.65rem;color:#94a3b8;">看涨为主，方向确认（PCR=${escHtmlEmail(optionsData.spy_pcr || '—')}）</span>
    </div>`;
  }

  return `
<div style="background:${clr.bg};border:1px solid #1e2d42;border-left:4px solid ${clr.border};
            border-radius:10px;padding:14px 18px;margin-bottom:14px;">
  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;">
    <div style="font-size:.65rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;color:#475569;">
      🧭 市场情绪
    </div>
    <span style="font-size:.6rem;color:#475569;">${date || ''}</span>
  </div>
  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
    <div>
      <span style="font-size:1.4rem;font-weight:800;color:#e2e8f0;">${Math.round(score)}</span>
      <span style="font-size:.72rem;color:#64748b;margin-left:2px;">/100</span>
    </div>
    <span style="font-size:.75rem;font-weight:700;color:${clr.badge};
                 background:${clr.badgeBg};padding:3px 10px;border-radius:5px;">
      ${label_cn || label}
    </span>
  </div>
  <table style="width:100%;border-collapse:collapse;">${compRows}</table>
  ${adviceHtml}
  ${optionsHtml}
</div>`;
}

/** Block D：聪明钱动向（内部人 + 国会议员） */
// ── Block：今日精选信号（signalScore 最高的内部人买入）─────────────
function blockTopSignal(insider) {
  if (!insider?.length) return '';
  const top = [...insider].sort((a, b) => (b.signalScore || 0) - (a.signalScore || 0))[0];
  if (!top || (top.signalScore || 0) < 3) return '';

  const sigColor   = top.signalScore >= 6 ? '#22c55e' : top.signalScore >= 4 ? '#f59e0b' : '#94a3b8';
  const fmtVal     = v => v >= 1e6 ? `$${(v/1e6).toFixed(1)}M` : v >= 1e3 ? `$${Math.round(v/1e3)}K` : `$${v}`;
  const shortTitle = (top.title || '').replace(/Chief\s+/i, 'C').replace(/Executive\s+Officer/i, 'EO') || '内部人';

  return `
  <div style="background:#0a1628;border:1px solid #1e3a5f;border-left:4px solid ${sigColor};
              border-radius:8px;padding:12px 18px;margin-bottom:14px;">
    <div style="font-size:.68rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;
                color:#475569;margin-bottom:6px;">⚡ 今日内部人精选信号</div>
    <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
      <div>
        <span style="font-size:1.1rem;font-weight:800;color:#e2e8f0;">${top.ticker}</span>
        <span style="font-size:.78rem;color:#64748b;margin-left:6px;">${top.company || ''}</span>
      </div>
      <div style="text-align:right;">
        <span style="font-size:.92rem;font-weight:700;color:#22c55e;">${fmtVal(top.value || 0)}</span>
        <span style="font-size:.72rem;font-weight:700;color:${sigColor};margin-left:6px;
                     background:rgba(255,255,255,.05);padding:2px 7px;border-radius:4px;">
          ${top.signal || ''}
        </span>
      </div>
    </div>
    <div style="font-size:.75rem;color:#475569;margin-top:4px;">${shortTitle} · ${top.txDate || ''}</div>
  </div>`;
}

function blockSmartMoney(insider, congress, isPro) {
  if (!insider?.length && !congress?.length) return '';

  const cutoff = new Date(Date.now() - 14 * 86400000).toISOString().split('T')[0];
  const limit  = isPro ? 5 : 3;

  const recentInsider = (insider || [])
    .filter(t => t.txDate >= cutoff && t.ticker && t.ticker !== 'NONE')
    .sort((a, b) => (b.signalScore || 0) - (a.signalScore || 0))
    .slice(0, limit);

  const recentCongress = (congress || [])
    .filter(t => t.txDate >= cutoff && t.ticker)
    .slice(0, limit);

  if (!recentInsider.length && !recentCongress.length) return '';

  const fmtVal = v => v >= 1e6 ? `$${(v/1e6).toFixed(1)}M` : v >= 1000 ? `$${Math.round(v/1000)}K` : `$${v}`;

  const insiderRows = recentInsider.map((t, i) => {
    const sigColor = t.signalScore >= 6 ? '#10B981' : t.signalScore >= 4 ? '#F59E0B' : '#94A3B8';
    const shortTitle = (t.title || '').replace(/Chief\s+/i,'C').replace(/Executive\s+Officer/i,'EO').replace(/Officer/i,'O') || t.owner?.split(' ').slice(-1)[0] || '';
    return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42' : ''}">
      <td style="padding:5px 0;font-size:.82rem;font-weight:700;color:#e2e8f0;">${t.ticker}</td>
      <td style="padding:5px 0;font-size:.75rem;color:#64748b;">${shortTitle}</td>
      <td style="padding:5px 0;font-size:.8rem;font-weight:600;color:#10B981;text-align:right;">${fmtVal(t.value)}</td>
      <td style="padding:5px 0;font-size:.72rem;font-weight:700;color:${sigColor};text-align:right;">${t.signal || ''}</td>
    </tr>`;
  }).join('');

  const congressRows = recentCongress.map((t, i) => {
    const isBuy      = t.txType === 'buy';
    const typeColor  = isBuy ? '#10B981' : '#EF4444';
    const partyColor = t.party === 'D' ? '#60A5FA' : t.party === 'R' ? '#F87171' : '#94A3B8';
    const lastName   = t.person?.split(' ').slice(-1)[0] || t.person;
    return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42' : ''}">
      <td style="padding:5px 0;font-size:.82rem;font-weight:700;color:#e2e8f0;">${t.ticker}</td>
      <td style="padding:5px 0;font-size:.75rem;color:#64748b;">${lastName}</td>
      <td style="padding:5px 0;font-size:.8rem;font-weight:600;color:${typeColor};text-align:right;">${isBuy ? '买入' : '卖出'} ${t.amount || ''}</td>
      <td style="padding:5px 0;font-size:.72rem;font-weight:700;color:${partyColor};text-align:right;">${t.party || ''}</td>
    </tr>`;
  }).join('');

  const insiderSection = recentInsider.length ? `
    <div style="font-size:.65rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:#475569;margin-bottom:6px;">🏢 内部人买入</div>
    <table style="width:100%;border-collapse:collapse;">${insiderRows}</table>` : '';

  const congressSection = recentCongress.length ? `
    <div style="font-size:.65rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:#475569;margin-top:${recentInsider.length ? 12 : 2}px;margin-bottom:6px;">🏛 国会议员</div>
    <table style="width:100%;border-collapse:collapse;">${congressRows}</table>` : '';

  const freeHint = !isPro ? `
    <div style="font-size:.72rem;color:#334155;margin-top:10px;text-align:center;">
      <a href="https://www.quantedgefund.com/#pricing" style="color:#3B82F6;text-decoration:none;">升级专业版查看完整聪明钱数据库 →</a>
    </div>` : '';

  return `
<div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;padding:16px 20px;margin-bottom:16px;">
  <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:#64748b;margin-bottom:12px;">👀 聪明钱动向</div>
  ${insiderSection}
  ${congressSection}
  ${freeHint}
</div>`;
}

/** Block：板块轮动摘要（领涨+垫底，Free=排名，Pro=5日超额） */
function blockSectorRotation(sectors, isPro) {
  if (!sectors?.sectors?.length) return '';

  const all     = sectors.sectors;
  const top3    = all.slice(0, 3);
  const bottom2 = all.slice(-2).reverse();
  const rotSignal = sectors.rotation_cn || '';

  const signalColors = {
    risk_on:   { color: '#22C55E', bg: 'rgba(34,197,94,.08)',    border: '#22C55E' },
    risk_off:  { color: '#EF4444', bg: 'rgba(239,68,68,.08)',    border: '#EF4444' },
    defensive: { color: '#F59E0B', bg: 'rgba(245,158,11,.08)',   border: '#F59E0B' },
    growth:    { color: '#10B981', bg: 'rgba(16,185,129,.08)',   border: '#10B981' },
    neutral:   { color: '#9CA3AF', bg: 'rgba(107,114,128,.08)', border: '#6B7280' },
  };
  const clr = signalColors[sectors.rotation_signal] || signalColors.neutral;

  const sectorRow = (s, i, isTop) => {
    const rankColor = isTop ? '#10B981' : '#EF4444';
    const arrow     = s.momentum_arrow || '→';
    const arrowClr  = arrow.includes('↑') ? '#10B981' : arrow.includes('↓') ? '#EF4444' : '#9CA3AF';
    const excessStr = isPro
      ? `<span style="font-size:.72rem;font-weight:600;color:${isTop ? '#10B981' : '#EF4444'};">${s.excess_5d >= 0 ? '+' : ''}${s.excess_5d}%</span>`
      : `<span style="font-size:.68rem;color:#64748b;">#${s.rank}</span>`;
    return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42;' : ''}">
      <td style="padding:4px 0;font-size:.78rem;font-weight:700;color:#e2e8f0;">${escHtmlEmail(s.ticker)}</td>
      <td style="padding:4px 6px;font-size:.72rem;color:#64748b;">${escHtmlEmail(s.name)}</td>
      <td style="padding:4px 0;text-align:right;">${excessStr}</td>
      <td style="padding:4px 0;font-size:.78rem;color:${arrowClr};text-align:right;">${arrow}</td>
    </tr>`;
  };

  const topRows    = top3.map((s, i) => sectorRow(s, i, true)).join('');
  const bottomRows = bottom2.map((s, i) => sectorRow(s, i, false)).join('');

  return `
<div style="background:#0a1628;border:1px solid #1e2d42;border-left:4px solid ${clr.border};
            border-radius:10px;padding:14px 18px;margin-bottom:14px;">
  <div style="font-size:.65rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;
              color:#475569;margin-bottom:6px;">🔄 板块轮动</div>
  <div style="font-size:.7rem;font-weight:600;color:${clr.color};margin-bottom:10px;">${escHtmlEmail(rotSignal)}</div>
  <div style="display:flex;gap:12px;">
    <div style="flex:1;">
      <div style="font-size:.6rem;color:#475569;margin-bottom:4px;">领涨板块</div>
      <table style="width:100%;border-collapse:collapse;">${topRows}</table>
    </div>
    <div style="width:1px;background:#1e2d42;"></div>
    <div style="flex:1;">
      <div style="font-size:.6rem;color:#475569;margin-bottom:4px;">垫底板块</div>
      <table style="width:100%;border-collapse:collapse;">${bottomRows}</table>
    </div>
  </div>
  ${!isPro ? `<div style="font-size:.7rem;color:#334155;margin-top:10px;text-align:center;">
    <a href="https://www.quantedgefund.com/tracker" style="color:#3B82F6;text-decoration:none;">查看完整板块轮动图 →</a>
  </div>` : ''}
</div>`;
}

/** Block：聪明钱双重确认（内部人 14日 × 国会议员 30日 买入交集） */
function blockConsensus(insider, congress, isPro) {
  if (!insider?.length || !congress?.length) return '';

  const insider14  = new Date(Date.now() - 14 * 86400000).toISOString().split('T')[0];
  const congress30 = new Date(Date.now() - 30 * 86400000).toISOString().split('T')[0];

  // 内部人 14 天内买入（KV 数据已是买入记录）
  const insiderMap = {};
  for (const t of insider) {
    if (!t.ticker || t.ticker === 'NONE' || t.txDate < insider14) continue;
    if (!insiderMap[t.ticker]) insiderMap[t.ticker] = [];
    insiderMap[t.ticker].push(t);
  }

  // 国会 30 天内买入
  const congressMap = {};
  for (const t of congress) {
    if (!t.ticker || t.txDate < congress30 || t.txType !== 'buy') continue;
    if (!congressMap[t.ticker]) congressMap[t.ticker] = [];
    congressMap[t.ticker].push(t);
  }

  const crossTickers = Object.keys(insiderMap).filter(tk => congressMap[tk]);
  if (!crossTickers.length) return '';

  const limit     = isPro ? crossTickers.length : 3;
  const displayed = crossTickers.slice(0, limit);
  const fmtVal    = v => v >= 1e6 ? '$' + (v/1e6).toFixed(1) + 'M' : v >= 1000 ? '$' + Math.round(v/1000) + 'K' : '$' + v;

  const rows = displayed.map((ticker, i) => {
    const ins      = insiderMap[ticker].sort((a, b) => b.txDate.localeCompare(a.txDate));
    const cong     = congressMap[ticker].sort((a, b) => b.txDate.localeCompare(a.txDate));
    const totalVal = ins.reduce((s, t) => s + (t.value || 0), 0);
    const latestCong = cong[0];
    const dayGap     = Math.abs(Math.floor((new Date(ins[0].txDate) - new Date(latestCong.txDate)) / 86400000));
    const lastName   = (latestCong.person || '').split(' ').slice(-1)[0] || latestCong.person || '';
    const partyColor = latestCong.party === 'D' ? '#60A5FA' : latestCong.party === 'R' ? '#F87171' : '#94A3B8';
    return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42;' : ''}">
      <td style="padding:6px 0;font-size:.82rem;font-weight:700;color:#e2e8f0;">${escHtmlEmail(ticker)}</td>
      <td style="padding:6px 8px;font-size:.78rem;color:#10B981;text-align:right;">${fmtVal(totalVal)}</td>
      <td style="padding:6px 8px;font-size:.72rem;color:${partyColor};text-align:right;">${escHtmlEmail(lastName)}</td>
      <td style="padding:6px 0;font-size:.68rem;color:#64748b;text-align:right;">${dayGap}天差</td>
    </tr>`;
  }).join('');

  const freeHint = (!isPro && crossTickers.length > 3) ? `
    <div style="font-size:.72rem;color:#334155;margin-top:10px;text-align:center;">
      还有 ${crossTickers.length - 3} 个交叉信号 &nbsp;·&nbsp;
      <a href="https://www.quantedgefund.com/#pricing" style="color:#3B82F6;text-decoration:none;">升级专业版查看全部 →</a>
    </div>` : '';

  return `
<div style="background:#0a1628;border:1px solid #1e2d42;border-left:4px solid #6366F1;
            border-radius:10px;padding:14px 18px;margin-bottom:14px;">
  <div style="font-size:.65rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;
              color:#475569;margin-bottom:6px;">🎯 聪明钱双重确认</div>
  <div style="font-size:.7rem;color:#94A3B8;margin-bottom:10px;">
    内部人（14天）× 国会议员（30天）同时买入的标的
  </div>
  <table style="width:100%;border-collapse:collapse;">
    <thead>
      <tr style="border-bottom:1px solid #1e2d42;">
        <th style="padding:3px 0;font-size:.65rem;color:#475569;font-weight:500;text-align:left;">代码</th>
        <th style="padding:3px 8px;font-size:.65rem;color:#475569;font-weight:500;text-align:right;">内部人买入</th>
        <th style="padding:3px 8px;font-size:.65rem;color:#475569;font-weight:500;text-align:right;">国会议员</th>
        <th style="padding:3px 0;font-size:.65rem;color:#475569;font-weight:500;text-align:right;">时间差</th>
      </tr>
    </thead>
    <tbody>${rows}</tbody>
  </table>
  ${freeHint}
</div>`;
}

/** Block: 轧空扫描精选（Free=前3，Pro=前5） */
function blockSqueeze(squeezeData, isPro) {
  if (!squeezeData?.results?.length) return '';
  const limit   = isPro ? 5 : 3;
  const results = (squeezeData.results || []).slice(0, limit);
  if (!results.length) return '';

  function sqClr(s) {
    if (s >= 75) return '#10B981';
    if (s >= 60) return '#F59E0B';
    return '#EF4444';
  }

  const rows = results.map((r, i) => {
    const sc      = sqClr(r.score);
    const chgClr  = r.px_chg_pct >= 0 ? '#10B981' : '#EF4444';
    const chgStr  = (r.px_chg_pct >= 0 ? '+' : '') + escHtmlEmail(r.px_chg_pct) + '%';
    const sig     = escHtmlEmail((r.signals || [])[0] || '');
    return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42' : ''}">
      <td style="padding:5px 0;font-size:.82rem;font-weight:700;color:#e2e8f0;">${escHtmlEmail(r.ticker)}</td>
      <td style="padding:5px 0;text-align:center;">
        <span style="font-size:.72rem;font-weight:700;color:${sc};background:rgba(255,255,255,.05);padding:1px 6px;border-radius:3px;">${escHtmlEmail(r.score)}</span>
      </td>
      <td style="padding:5px 0;font-size:.78rem;color:#94a3b8;text-align:right;">空${escHtmlEmail(r.short_float)}%</td>
      <td style="padding:5px 0;font-size:.78rem;color:#94a3b8;text-align:right;">${escHtmlEmail(r.days_cover)}d</td>
      <td style="padding:5px 0;font-size:.78rem;color:${r.vol_sweet ? '#F59E0B' : '#94a3b8'};text-align:right;">${r.vol_sweet ? '🎯' : ''}${escHtmlEmail(r.vol_ratio)}x</td>
      <td style="padding:5px 0;font-size:.78rem;color:${chgClr};text-align:right;">${chgStr}</td>
      <td style="padding:5px 0;font-size:.72rem;color:#64748b;text-align:right;max-width:100px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${sig}</td>
    </tr>`;
  }).join('');

  const meta     = `命中 ${escHtmlEmail(squeezeData.total_hits || 0)} / 扫描 ${escHtmlEmail(squeezeData.total_scanned || 0)} 只`;
  const freeHint = !isPro
    ? `<div style="font-size:.72rem;color:#334155;margin-top:10px;text-align:center;">
        <a href="https://www.quantedgefund.com/tracker" style="color:#3B82F6;text-decoration:none;">升级专业版查看完整轧空扫描列表 →</a>
       </div>`
    : '';

  return `
<div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;padding:16px 20px;margin-bottom:16px;">
  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:#64748b;">💥 轧空扫描精选</div>
    <div style="font-size:.68rem;color:#475569;">${meta}</div>
  </div>
  <table style="width:100%;border-collapse:collapse;">
    <thead>
      <tr style="border-bottom:1px solid #1e2d42;">
        <th style="padding:3px 0;font-size:.68rem;color:#475569;font-weight:500;text-align:left;">代码</th>
        <th style="padding:3px 0;font-size:.68rem;color:#475569;font-weight:500;text-align:center;">评分</th>
        <th style="padding:3px 0;font-size:.68rem;color:#475569;font-weight:500;text-align:right;">做空比</th>
        <th style="padding:3px 0;font-size:.68rem;color:#475569;font-weight:500;text-align:right;">DtC</th>
        <th style="padding:3px 0;font-size:.68rem;color:#475569;font-weight:500;text-align:right;">量比</th>
        <th style="padding:3px 0;font-size:.68rem;color:#475569;font-weight:500;text-align:right;">今日</th>
        <th style="padding:3px 0;font-size:.68rem;color:#475569;font-weight:500;text-align:right;">信号</th>
      </tr>
    </thead>
    <tbody>${rows}</tbody>
  </table>
  ${freeHint}
</div>`;
}

/** 组装完整邮件 HTML */
function buildEmail({ tier, regime, tier2, paper, regimeChange, nurtureDay, email, magicLink, insider, congress, ma200Signal, congressSignals, sentiment, squeeze, macroData, sectorsData, optionsData }) {
  const isPro       = tier === 'pro' || tier === 'institutional';
  const today       = tier2?.run_date || regime?.date || new Date().toISOString().split('T')[0];
  const tierLabel   = isPro ? '专业版' : '免费版';
  const summaryBlock      = blockProSummary(tier2, paper, isPro, magicLink);
  const alertBlock        = regimeChange ? blockRegimeAlert(regimeChange.old, regimeChange.new) : '';
  const dailyActionBlock  = blockDailyAction(ma200Signal, sentiment);
  const topSignalBlock    = blockTopSignal(insider);
  const ma200Block        = blockMA200Signal(ma200Signal, macroData);
  const sentimentBlock    = blockSentiment(sentiment, ma200Signal, optionsData);
  const congressSigBlock  = blockCongressSignal(congressSignals);
  const smartMoneyBlock   = blockSmartMoney(insider, congress, isPro);
  const consensusBlock    = blockConsensus(insider, congress, isPro);
  const sectorBlock       = blockSectorRotation(sectorsData, isPro);
  const squeezeBlock      = blockSqueeze(squeeze, isPro);
  const nurtureBlock      = (!isPro && nurtureDay) ? blockNurture(nurtureDay) : '';

  return `
<div style="font-family:-apple-system,'PingFang SC',sans-serif;max-width:520px;margin:0 auto;
            background:#0D1626;color:#F1F5F9;border-radius:14px;
            border:1px solid #1E2E45;overflow:hidden;">
  <div style="padding:24px 32px 18px;border-bottom:1px solid #1E2E45;">
    <div style="font-size:1.15rem;font-weight:800;margin-bottom:2px;">
      Quant<span style="color:#3B82F6">Edge</span>
    </div>
    <div style="color:#475569;font-size:0.73rem;">${tierLabel} · ${today}</div>
  </div>
  <div style="padding:22px 32px 24px;">
    ${alertBlock}
    ${dailyActionBlock}
    ${ma200Block}
    ${sentimentBlock}
    ${congressSigBlock}
    ${topSignalBlock}
    ${summaryBlock}
    ${smartMoneyBlock}
    ${consensusBlock}
    ${sectorBlock}
    ${squeezeBlock}
    ${nurtureBlock}
  </div>
  <div style="padding:14px 32px;border-top:1px solid #1E2E45;
              color:#334155;font-size:0.7rem;line-height:1.8;">
    <a href="https://www.quantedgefund.com" style="color:#475569;">quantedgefund.com</a>
    <br>
    如不想再收到此类邮件，请<a href="https://www.quantedgefund.com/api/unsubscribe?e=${btoa(email)}" style="color:#475569;">点击退订</a>。
  </div>
</div>`;
}

/** 决定邮件主题行（regime 切换 > nurture Day14 > 正常） */
function buildSubject({ today, regimeChange, nurtureDay, isPro }) {
  if (regimeChange) {
    const newLabel = REGIME_LABELS[regimeChange.new] || regimeChange.new;
    return `🔔 QuantEdge — 制度切换：${newLabel} · ${today}`;
  }
  if (nurtureDay === 'd14') return `🎁 QuantEdge — 早期用户专属折扣 · ${today}`;
  if (isPro) return `QuantEdge 专业版 — ${today} 每日信号`;
  return `QuantEdge — ${today} 市场简报`;
}

// ── 主处理函数 ───────────────────────────────────────────────────────

export async function onRequestPost(context) {
  const { request, env } = context;

  // 验证 Admin Token
  const token = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!env.ADMIN_SECRET || token !== env.ADMIN_SECRET) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  // 解析请求体，支持 targets 过滤
  let body = {};
  try { body = await request.json(); } catch {}
  const targets = Array.isArray(body.targets) && body.targets.length > 0
    ? new Set(body.targets.map(e => e.toLowerCase()))
    : null;

  // 并发读取全局数据
  const [regimeRaw, tier2Raw, regimeChangedRaw, paperRaw, insiderRaw, congressRaw, ma200Raw, congSigRaw, sentimentRaw, squeezeRaw, macroRaw, sectorsRaw, optionsRaw] = await Promise.all([
    env.TIER1_KV.get('tier1:regime:latest'),
    env.TIER1_KV.get('tier2:signal:latest'),
    env.TIER1_KV.get('meta:regime_changed_today'),
    env.TIER1_KV.get('paper:portfolios:latest'),
    env.TIER1_KV.get('tracker:insider:latest'),
    env.TIER1_KV.get('tracker:congress:latest'),
    env.TIER1_KV.get('signal:ma200:latest'),
    env.TIER1_KV.get('tracker:congress:signals'),
    env.TIER1_KV.get('tracker:sentiment:latest'),
    env.TIER1_KV.get('tracker:squeeze:latest'),
    env.TIER1_KV.get('signal:macro:latest'),
    env.TIER1_KV.get('tracker:sectors:latest'),
    env.TIER1_KV.get('signal:options:latest'),
  ]);

  const regime         = regimeRaw        ? JSON.parse(regimeRaw)        : {};
  const tier2          = tier2Raw         ? JSON.parse(tier2Raw)         : {};
  const regimeChange   = regimeChangedRaw ? JSON.parse(regimeChangedRaw) : null;
  const paper          = paperRaw         ? JSON.parse(paperRaw)         : {};
  const insider        = insiderRaw       ? JSON.parse(insiderRaw)       : [];
  const congress       = congressRaw      ? JSON.parse(congressRaw)      : [];
  const ma200Signal    = ma200Raw         ? JSON.parse(ma200Raw)         : null;
  const congressSignals = congSigRaw      ? (JSON.parse(congSigRaw).signals || []) : [];
  const sentiment      = sentimentRaw     ? JSON.parse(sentimentRaw)     : null;
  const squeeze        = squeezeRaw       ? JSON.parse(squeezeRaw)       : null;
  const macroData      = macroRaw         ? JSON.parse(macroRaw)         : null;
  const sectorsData    = sectorsRaw       ? JSON.parse(sectorsRaw)       : null;
  const optionsData    = optionsRaw       ? JSON.parse(optionsRaw)       : null;
  // 若 run_date 超过2天则用今日日期，防止邮件显示陈旧日期
  const _runDate = tier2?.run_date || regime?.date || '';
  const _runAge  = _runDate ? Math.floor((Date.now() - new Date(_runDate).getTime()) / 86400000) : 999;
  const today    = (_runDate && _runAge <= 2) ? _runDate : new Date().toISOString().split('T')[0];

  // regime_changed_today 只在当天有效（防止昨日标记影响今日）
  const activeRegimeChange = regimeChange?.date === today ? regimeChange : null;

  // 服务端去重：防止同一天被调用多次（如 curl 超时后 12:00 补跑）
  const sentFlagKey = `sent:daily:${today}`;
  const alreadySent = await env.TIER1_KV.get(sentFlagKey);
  if (alreadySent) {
    return Response.json({ ok: true, sent: 0, skipped: 0, failed: 0, note: 'already_sent_today', date: today });
  }
  // 先写标记（TTL 26h），即使后续出错也不会重发
  await env.TIER1_KV.put(sentFlagKey, '1', { expirationTtl: 26 * 3600 });

  // 分页列出所有用户（CF KV list 默认上限 1000，用 cursor 循环取完整列表）
  const allUserKeys = [];
  let userCursor;
  do {
    const page = await env.TIER1_KV.list({ prefix: 'user:', cursor: userCursor });
    allUserKeys.push(...page.keys);
    userCursor = page.list_complete ? undefined : page.cursor;
  } while (userCursor);
  const keys = allUserKeys;
  if (!keys.length) {
    return Response.json({ ok: true, sent: 0, skipped: 0, failed: 0 });
  }

  const users = [];
  for (const batch of chunkArray(keys, 50)) {
    const results = await Promise.all(
      batch.map(k => env.TIER1_KV.get(k.name, { type: 'json' }))
    );
    users.push(...results.filter(u => u?.email));
  }

  // 若指定了 targets，只保留目标用户
  const filteredUsers = targets
    ? users.filter(u => targets.has(u.email.toLowerCase()))
    : users;

  // 分页加载退订名单（同样需要 cursor 循环）
  const allUnsubKeys = [];
  let unsubCursor;
  do {
    const page = await env.TIER1_KV.list({ prefix: 'unsubscribed:', cursor: unsubCursor });
    allUnsubKeys.push(...page.keys);
    unsubCursor = page.list_complete ? undefined : page.cursor;
  } while (unsubCursor);
  const unsubSet = new Set(allUnsubKeys.map(k => k.name.replace('unsubscribed:', '').toLowerCase()));

  // 过滤已退订用户
  const sendableUsers = filteredUsers.filter(u => !unsubSet.has(u.email.toLowerCase()));

  // 跳过管理员手动关闭日报的用户
  const activeUsers = sendableUsers.filter(u => u.daily_email_opt_out !== true);

  // 读取所有 Free 用户的 nurture 记录（并发）
  const freeUsers    = activeUsers.filter(u => u.tier === 'free' || !u.tier);
  const nurtureKeys  = freeUsers.map(u => `nurture:${u.email}`);
  const nurtureMap   = {};  // email → nurture record

  for (const batch of chunkArray(nurtureKeys, 50)) {
    const results = await Promise.all(
      batch.map(k => env.TIER1_KV.get(k, { type: 'json' }))
    );
    batch.forEach((k, i) => {
      const email = k.replace('nurture:', '');
      nurtureMap[email] = results[i] || {};
    });
  }

  // 组装每位用户的邮件
  const fromAddr      = env.RESEND_FROM || 'QuantEdge <noreply@quantarcfund.com>';
  const ORIGIN        = 'https://www.quantedgefund.com';
  const MAGIC_TTL     = 48 * 3600; // 48 小时（日报可能次日才看）
  const emailPayloads = [];
  const nurtureUpdates = [];
  const tokenWrites   = [];
  let   previewSavedFree = false, previewSavedPro = false;

  for (const user of activeUsers) {
    if (!user.email) continue;
    // 过滤不可投递地址（example.com 等保留域会导致 Resend batch 整批 422）
    if (/@example\.com$/i.test(user.email)) continue;
    const isPro   = user.tier === 'pro' || user.tier === 'institutional';
    const isFree  = !isPro;

    // 为每位用户生成一次性 magic token（48h TTL）
    const magicToken = crypto.randomUUID();
    const magicPage  = isPro ? 'tier2' : 'tier1';
    const magicLink  = `${ORIGIN}/${magicPage}?token=${magicToken}`;
    tokenWrites.push({
      key:  `token:${magicToken}`,
      val:  JSON.stringify({ email: user.email, expires: Date.now() + MAGIC_TTL * 1000, page: magicPage }),
      ttl:  MAGIC_TTL,
    });

    // 确定 nurture 块（仅 Free 用户）
    let nurtureDay = null;
    if (isFree && user.registered) {
      const days    = daysSince(user.registered);
      const nurture = nurtureMap[user.email] || {};
      if      (days >= 14 && !nurture.d14) nurtureDay = 'd14';
      else if (days >= 7  && !nurture.d7)  nurtureDay = 'd7';
      else if (days >= 3  && !nurture.d3)  nurtureDay = 'd3';
    }

    const subject = buildSubject({
      today,
      regimeChange: activeRegimeChange,
      nurtureDay,
      isPro,
    });

    const html = buildEmail({
      tier:        user.tier || 'free',
      regime,
      tier2,
      paper,
      regimeChange: activeRegimeChange,
      nurtureDay,
      email:       user.email,
      magicLink,
      insider,
      congress,
      ma200Signal,
      congressSignals,
      sentiment,
      squeeze,
      macroData,
      sectorsData,
      optionsData,
    });

    emailPayloads.push({ from: fromAddr, to: user.email, subject, html });

    // 存预览快照（每种 tier 只存第一封，magic link 替换为占位符）
    if (isPro && !previewSavedPro) {
      const previewHtml = html.replace(/\?token=[a-f0-9-]{36}/g, '?token=preview');
      env.TIER1_KV.put('preview:daily:pro',  previewHtml, { expirationTtl: 8 * 86400 }).catch(() => {});
      previewSavedPro = true;
    } else if (isFree && !previewSavedFree) {
      const previewHtml = html.replace(/\?token=[a-f0-9-]{36}/g, '?token=preview');
      env.TIER1_KV.put('preview:daily:free', previewHtml, { expirationTtl: 8 * 86400 }).catch(() => {});
      previewSavedFree = true;
    }

    // 记录本次发送的 nurture 状态（待邮件成功后更新）
    if (nurtureDay) {
      const existing = nurtureMap[user.email] || {};
      nurtureUpdates.push({
        key:  `nurture:${user.email}`,
        data: { ...existing, [nurtureDay]: true,
                [`${nurtureDay}_sent_at`]: new Date().toISOString() },
      });
    }
  }

  // 批量写入 magic tokens（先于发邮件，确保链接可用）
  for (const batch of chunkArray(tokenWrites, 25)) {
    await Promise.all(
      batch.map(t => env.TIER1_KV.put(t.key, t.val, { expirationTtl: t.ttl }))
    );
  }

  // 批量发送（Resend batch，每批 100 封）
  const apiKey = (env.RESEND_API_KEY || '').trim();
  console.log(`[send-daily-emails] API key length=${apiKey.length}, prefix=${apiKey.slice(0,6)}`);
  let sent = 0, failed = 0;
  let lastError = '';
  for (const batch of chunkArray(emailPayloads, 100)) {
    try {
      const resp = await fetch('https://api.resend.com/emails/batch', {
        method:  'POST',
        headers: {
          'Content-Type':  'application/json',
          'Authorization': `Bearer ${apiKey}`,
        },
        body: JSON.stringify(batch),
      });
      if (resp.ok) {
        sent += batch.length;
      } else {
        const errText = await resp.text();
        lastError = `${resp.status}: ${errText.slice(0, 200)}`;
        console.error(`[send-daily-emails] Resend error ${lastError}`);
        failed += batch.length;
      }
    } catch (e) {
      lastError = `fetch: ${String(e).slice(0, 200)}`;
      console.error('[send-daily-emails] fetch error:', e);
      failed += batch.length;
    }
  }

  // 发送成功后更新 nurture 记录
  if (sent > 0 && nurtureUpdates.length > 0) {
    await Promise.all(
      nurtureUpdates.map(u => env.TIER1_KV.put(u.key, JSON.stringify(u.data)))
    );
  }

  // 记录发送历史
  try {
    const histKey = 'admin:send_history';
    const existing = (await env.TIER1_KV.get(histKey, { type: 'json' })) || [];
    const entry = {
      type: 'daily',
      sent: sent,
      skipped: failed,
      date: new Date().toISOString().slice(0, 16).replace('T', ' '),
    };
    await env.TIER1_KV.put(histKey, JSON.stringify([entry, ...existing].slice(0, 20)));
  } catch {}

  return Response.json({
    ok: true,
    sent,
    skipped: 0,
    failed,
    ...(lastError && { error: lastError }),
    date:           today,
    regime_change:  !!activeRegimeChange,
    nurture_sent:   nurtureUpdates.length,
    total_users:    activeUsers.length,
    unsubscribed:   filteredUsers.length - sendableUsers.length,
    daily_opt_out:  sendableUsers.length - activeUsers.length,
  });
}
