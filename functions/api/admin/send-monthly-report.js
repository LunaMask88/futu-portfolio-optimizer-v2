/**
 * POST /api/admin/send-monthly-report
 *
 * 月度绩效报告（仅 Pro 用户）
 * - 本月策略 vs SPY 实盘收益
 * - 月内制度切换回顾
 * - YTD 累计收益
 * - 每人生成 24h magic link 直达仪表盘
 *
 * 支持 { targets: [...] } 精准投递；否则发全部 Pro 用户
 * 认证：Authorization: Bearer {ADMIN_SECRET}
 */

const TOKEN_TTL = 86400; // 24h

// ── 工具 ──────────────────────────────────────────────────────────────

const REGIME_LABELS = {
  bull_lv: '牛市·低波动', bull_hv: '牛市·高波动',
  bear_lv: '熊市·低波动', bear_hv: '熊市·高波动',
  neutral: '中性',
  bull: '牛市·低波动', bear: '熊市·防御',
};
const REGIME_COLOR = {
  bull_lv: '#10B981', bull_hv: '#F59E0B',
  bear_lv: '#F97316', bear_hv: '#EF4444',
  neutral: '#6366F1', bull: '#10B981', bear: '#EF4444',
};

function fmtPct(v, digits = 1) {
  if (v == null || isNaN(v)) return '—';
  return (v >= 0 ? '+' : '') + v.toFixed(digits) + '%';
}

function fmtVal(v) {
  if (!v) return '—';
  return v >= 1e6 ? `$${(v/1e6).toFixed(1)}M` : v >= 1e3 ? `$${Math.round(v/1e3)}K` : `$${v}`;
}

function escHtmlEmail(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

function safeJsonParse(raw) {
  if (!raw) return null;
  try { return JSON.parse(raw); } catch {
    return JSON.parse(raw.replace(/\bNaN\b/g, 'null').replace(/\bInfinity\b/g, 'null'));
  }
}

// ── 从 nav_history 计算指定月份收益 ───────────────────────────────────

function calcMonthReturn(navHistory, year, month) {
  // 筛出该月的记录，按日期排序
  const entries = navHistory
    .filter(e => {
      const d = new Date(e.date);
      return d.getFullYear() === year && d.getMonth() + 1 === month;
    })
    .sort((a, b) => a.date.localeCompare(b.date));

  if (entries.length < 2) return null;
  const first = entries[0].nav;
  const last  = entries[entries.length - 1].nav;
  return (last / first - 1) * 100;
}

function calcYTDReturn(navHistory, year) {
  const entries = navHistory
    .filter(e => new Date(e.date).getFullYear() === year)
    .sort((a, b) => a.date.localeCompare(b.date));
  if (entries.length < 2) return null;
  return (entries[entries.length - 1].nav / entries[0].nav - 1) * 100;
}

// ── 近 N 月超额收益序列 ────────────────────────────────────────────────

function calcMonthlyAlphaSeries(ibState, numMonths, endYear, endMonth) {
  const portfolios  = ibState?.portfolios || {};
  const spyNavHist  = ibState?.spy_nav_history || portfolios['SPY基准']?.nav_history || [];
  const integNavHist = portfolios['制度集成']?.nav_history || [];

  const series = [];
  let y = endYear, m = endMonth;

  for (let i = 0; i < numMonths; i++) {
    const integRet = calcMonthReturn(integNavHist, y, m);
    const spyRet   = calcMonthReturn(spyNavHist,   y, m);
    if (integRet !== null || spyRet !== null) {
      series.unshift({
        label:    `${m}月`,
        integRet, spyRet,
        alpha: integRet != null && spyRet != null ? integRet - spyRet : null,
      });
    }
    m--; if (m === 0) { m = 12; y--; }
  }
  return series;
}

function blockAlphaTrend(series) {
  if (!series.length) return '';
  const rows = series.map(s => {
    const aColor = s.alpha    == null ? '#475569' : s.alpha    >= 0 ? '#10B981' : '#EF4444';
    const iColor = s.integRet == null ? '#475569' : s.integRet >= 0 ? '#10B981' : '#EF4444';
    const sColor = s.spyRet   == null ? '#475569' : s.spyRet   >= 0 ? '#64748B' : '#EF4444';
    const alphaPpt = s.alpha != null ? (s.alpha >= 0 ? '+' : '') + s.alpha.toFixed(1) + ' ppt' : '—';
    return `
    <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
      <td style="padding:7px 10px;color:#94A3B8;font-size:0.78rem;">${s.label}</td>
      <td style="padding:7px 10px;text-align:right;color:${iColor};font-weight:700;font-size:0.78rem;">${fmtPct(s.integRet)}</td>
      <td style="padding:7px 10px;text-align:right;color:${sColor};font-size:0.78rem;">${fmtPct(s.spyRet)}</td>
      <td style="padding:7px 10px;text-align:right;color:${aColor};font-weight:700;font-size:0.78rem;">${alphaPpt}</td>
    </tr>`;
  }).join('');
  const beatCount = series.filter(s => s.alpha != null && s.alpha > 0).length;
  const streak = (() => {
    let n = 0;
    for (let i = series.length - 1; i >= 0; i--) {
      if (series[i].alpha != null && series[i].alpha > 0) n++;
      else break;
    }
    return n;
  })();
  const streakNote = streak >= 2
    ? `<div style="font-size:0.72rem;color:#10B981;margin-top:8px;">连续 ${streak} 月跑赢 SPY 🔥</div>`
    : beatCount === 0 && series.length >= 2
      ? `<div style="font-size:0.72rem;color:#EF4444;margin-top:8px;">近期持续跑输基准，请留意</div>`
      : '';
  return `
  <div style="margin-bottom:20px;">
    <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                text-transform:uppercase;color:#475569;margin-bottom:10px;">
      📈 近期超额收益趋势（制度集成 vs SPY）
    </div>
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;overflow:hidden;">
      <table style="width:100%;border-collapse:collapse;">
        <thead>
          <tr style="background:rgba(255,255,255,.02);border-bottom:1px solid #1E2E45;">
            <th style="text-align:left;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">月份</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">制度集成</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">SPY</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">超额</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
    ${streakNote}
  </div>`;
}

// ── 聪明钱月度精选 ────────────────────────────────────────────────────

function blockSmartMoneyMonthly(insider, congress, reportYear, reportMonth) {
  const monthStr = `${reportYear}-${String(reportMonth).padStart(2,'0')}`;
  const trades = [];

  if (Array.isArray(insider)) {
    insider
      .filter(t => t.txDate && t.txDate.startsWith(monthStr) && !(t.signal||'').includes('卖'))
      .forEach(t => trades.push({ ...t, _src: 'insider' }));
  }
  if (Array.isArray(congress)) {
    congress
      .filter(t => t.txDate && t.txDate.startsWith(monthStr)
        && t.type !== 'sell' && !(t.signal||'').toLowerCase().includes('sell'))
      .forEach(t => trades.push({ ...t, _src: 'congress' }));
  }
  if (!trades.length) return '';

  const top = trades.sort((a, b) => (b.value||0) - (a.value||0)).slice(0, 5);
  const rows = top.map(t => {
    const srcLabel = t._src === 'congress' ? '国会' : '内部人';
    const srcColor = t._src === 'congress' ? '#6366F1' : '#F59E0B';
    const who = (t.owner || t.name || '').slice(0, 18);
    return `
    <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
      <td style="padding:7px 10px;">
        <span style="color:#E2E8F0;font-weight:700;font-size:0.82rem;">${escHtmlEmail(t.ticker)}</span>
        <span style="color:#475569;font-size:0.7rem;margin-left:5px;">${escHtmlEmail((t.company||'').slice(0,14))}</span>
      </td>
      <td style="padding:7px 10px;color:#94A3B8;font-size:0.73rem;">${escHtmlEmail(who)}</td>
      <td style="padding:7px 10px;text-align:right;color:#22C55E;font-weight:700;font-size:0.78rem;">${fmtVal(t.value)}</td>
      <td style="padding:7px 10px;text-align:right;">
        <span style="font-size:0.68rem;font-weight:700;color:${srcColor};
                     background:rgba(255,255,255,.05);padding:2px 6px;border-radius:3px;">
          ${srcLabel}
        </span>
      </td>
    </tr>`;
  }).join('');

  return `
  <div style="margin-bottom:20px;">
    <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                text-transform:uppercase;color:#475569;margin-bottom:10px;">
      🏛️ 本月聪明钱精选（按金额排序）
    </div>
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;overflow:hidden;">
      <table style="width:100%;border-collapse:collapse;">
        <thead>
          <tr style="background:rgba(255,255,255,.02);border-bottom:1px solid #1E2E45;">
            <th style="text-align:left;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">标的</th>
            <th style="text-align:left;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">交易者</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">金额</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">来源</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
  </div>`;
}

// ── 制度时间线 ────────────────────────────────────────────────────────

function blockRegimeTimeline(weekSummary, reportYear, reportMonth) {
  const timeline = weekSummary?.regime_timeline;
  if (!Array.isArray(timeline) || !timeline.length) return '';
  const monthStr = `${reportYear}-${String(reportMonth).padStart(2,'0')}`;
  const events = timeline.filter(e => e.date && e.date.startsWith(monthStr));
  if (!events.length) return '';

  const items = events.map(e => {
    const label = REGIME_LABELS[e.regime] || e.regime;
    const color = REGIME_COLOR[e.regime]  || '#6366F1';
    return `
    <div style="display:flex;align-items:center;gap:10px;padding:6px 0;
                border-bottom:1px solid rgba(255,255,255,.04);">
      <div style="width:3px;height:18px;background:${color};border-radius:2px;flex-shrink:0;"></div>
      <div style="font-size:0.72rem;color:#64748B;flex-shrink:0;min-width:48px;">${e.date.slice(5)}</div>
      <div style="font-size:0.78rem;color:${color};font-weight:700;">${label}</div>
      ${e.note ? `<div style="font-size:0.7rem;color:#475569;margin-left:auto;">${escHtmlEmail(e.note)}</div>` : ''}
    </div>`;
  }).join('');

  return `
  <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;
              padding:14px 18px;margin-bottom:20px;">
    <div style="font-size:0.7rem;font-weight:700;color:#3B82F6;margin-bottom:10px;">
      📅 本月制度切换记录
    </div>
    ${items}
  </div>`;
}

// ── 下月展望 ──────────────────────────────────────────────────────────

function blockOutlook(regimeSummary) {
  const regime = regimeSummary?.dominant_regime || 'neutral';
  const outlooks = {
    bull_lv: '当前处于牛市低波动阶段，趋势策略占优，建议维持进攻性配置，重点关注动量因子。VIX 低位意味着市场对未来预期较为乐观。',
    bull_hv: '牛市叠加高波动，趋势依然向上但颠簸加剧。建议保持仓位同时适当提高止损保护，可配置部分低相关资产对冲尾部风险。',
    bear_lv: '熊市进入低波动阶段，市场悲观预期趋于稳定。防御策略（高股息、低波动）相对稳健，等待新的催化剂出现。',
    bear_hv: '熊市叠加高波动，市场不确定性最大。系统建议显著降低整体仓位，优先保护本金，避免追空。',
    neutral: '市场制度中性，多空力量均衡，建议均衡配置并保持灵活性，方向明朗前控制仓位规模。',
    bull:    '当前处于牛市阶段，趋势策略占优，建议维持进攻性配置，关注动量因子。',
    bear:    '熊市防御阶段，建议降低仓位，优先保护本金，关注防御性资产。',
  };
  const text  = outlooks[regime] || outlooks.neutral;
  const color = REGIME_COLOR[regime]  || '#6366F1';
  const label = REGIME_LABELS[regime] || regime;

  return `
  <div style="background:#0D1626;border:1px solid #1E2E45;border-left:3px solid ${color};
              border-radius:8px;padding:14px 18px;margin-bottom:22px;">
    <div style="font-size:0.7rem;font-weight:700;color:#475569;margin-bottom:8px;">
      🔭 制度展望 · 操作建议
    </div>
    <div style="font-size:0.82rem;color:#94A3B8;line-height:1.8;">${text}</div>
    <div style="margin-top:8px;font-size:0.72rem;color:${color};font-weight:600;">
      当前制度：${label}
    </div>
  </div>`;
}

// ── Ticker 描述表（方便月报中解释各持仓）────────────────────────────

const TICKER_DESC = {
  BHP:'铁矿/矿业', MARUY:'日本贸易商（三菱商事）', SAN:'桑坦德银行', UNCRY:'联合信贷（意大利）',
  MRK:'默克制药', NFLX:'奈飞流媒体', NVS:'诺华制药', WMT:'沃尔玛零售',
  ITOCY:'伊藤忠商事', GLD:'黄金ETF', CRM:'Salesforce云', CVX:'雪佛龙能源',
  V:'Visa支付', UBER:'优步出行', CAT:'卡特彼勒工业', GEV:'GE Vernova能源',
  MA:'万事达卡', CMWAY:'科摩威', RHHBY:'罗氏制药', ALIZY:'安联保险',
  CSGP:'CoStar地产数据', NSRGY:'雀巢食品', TTE:'道达尔能源',
  '1330.HK':'恒生H股ETF', '6823.HK':'电讯盈科', '0823.HK':'领展房托',
  '0778.HK':'置富产业信托', '0005.HK':'汇丰控股',
};

// ── 好的标的 / 差的标的 block ────────────────────────────────────────

function blockHoldingsAnalysis(positionPerf) {
  if (!positionPerf || Object.keys(positionPerf).length === 0) return '';

  const all = Object.entries(positionPerf)
    .filter(([, v]) => v.return_pct != null)
    .map(([ticker, v]) => ({ ticker, ...v, desc: TICKER_DESC[ticker] || '' }))
    .sort((a, b) => b.return_pct - a.return_pct);

  if (!all.length) return '';

  const gainers = all.filter(p => p.return_pct > 0).slice(0, 5);
  const losers  = all.filter(p => p.return_pct < 0).sort((a,b) => a.return_pct - b.return_pct).slice(0, 5);

  const row = (p, isGood) => {
    const color     = isGood ? '#10B981' : '#EF4444';
    const bgColor   = isGood ? 'rgba(16,185,129,.06)' : 'rgba(239,68,68,.06)';
    const sign      = p.return_pct >= 0 ? '+' : '';
    return `
    <tr style="border-bottom:1px solid rgba(255,255,255,.04);background:${bgColor};">
      <td style="padding:7px 10px;">
        <span style="color:#E2E8F0;font-weight:700;font-size:0.82rem;">${escHtmlEmail(p.ticker)}</span>
        ${p.desc ? `<span style="color:#475569;font-size:0.7rem;margin-left:5px;">${escHtmlEmail(p.desc)}</span>` : ''}
      </td>
      <td style="padding:7px 10px;text-align:right;color:${color};font-weight:700;font-size:0.82rem;">
        ${sign}${p.return_pct.toFixed(1)}%
      </td>
      <td style="padding:7px 10px;text-align:right;color:#64748B;font-size:0.75rem;">
        $${p.avg_cost?.toFixed(2) || '—'} → $${p.cur_price?.toFixed(2) || '—'}
      </td>
    </tr>`;
  };

  const gainerSection = gainers.length ? `
    <div style="font-size:0.65rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:#10B981;margin-bottom:6px;">✅ 贡献最大标的</div>
    <table style="width:100%;border-collapse:collapse;margin-bottom:14px;">
      <thead><tr style="background:rgba(255,255,255,.02);border-bottom:1px solid #1E2E45;">
        <th style="text-align:left;padding:5px 10px;color:#475569;font-size:0.62rem;font-weight:500;">标的</th>
        <th style="text-align:right;padding:5px 10px;color:#475569;font-size:0.62rem;font-weight:500;">涨幅</th>
        <th style="text-align:right;padding:5px 10px;color:#475569;font-size:0.62rem;font-weight:500;">成本 → 现价</th>
      </tr></thead>
      <tbody>${gainers.map(p => row(p, true)).join('')}</tbody>
    </table>` : '';

  const loserSection = losers.length ? `
    <div style="font-size:0.65rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:#EF4444;margin-bottom:6px;">⚠️ 拖累最大标的</div>
    <table style="width:100%;border-collapse:collapse;">
      <thead><tr style="background:rgba(255,255,255,.02);border-bottom:1px solid #1E2E45;">
        <th style="text-align:left;padding:5px 10px;color:#475569;font-size:0.62rem;font-weight:500;">标的</th>
        <th style="text-align:right;padding:5px 10px;color:#475569;font-size:0.62rem;font-weight:500;">跌幅</th>
        <th style="text-align:right;padding:5px 10px;color:#475569;font-size:0.62rem;font-weight:500;">成本 → 现价</th>
      </tr></thead>
      <tbody>${losers.map(p => row(p, false)).join('')}</tbody>
    </table>` : '';

  return `
  <div style="margin-bottom:20px;">
    <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                text-transform:uppercase;color:#475569;margin-bottom:10px;">
      📊 持仓表现分析
    </div>
    <div style="background:#0A1628;border:1px solid #1E2E45;border-radius:8px;padding:14px 16px;">
      ${gainerSection}
      ${loserSection}
    </div>
    <div style="font-size:0.65rem;color:#334155;margin-top:6px;padding:0 2px;">
      涨跌幅基于月初价格（月初快照可用时）或持仓成本（兜底）
    </div>
  </div>`;
}

// ── 亮点 / 暗点自动生成 ────────────────────────────────────────────────

function buildHighlights({ monthReturns, spyMonthRet, regimeSummary }) {
  const strategies = Object.entries(monthReturns)
    .filter(([k]) => k !== 'SPY基准' && k !== '高股息低波动')
    .map(([name, ret]) => ({
      name, ret,
      alpha: ret != null && spyMonthRet != null ? ret - spyMonthRet : null,
    }))
    .filter(s => s.ret != null)
    .sort((a, b) => b.ret - a.ret);

  if (strategies.length === 0) return { highlights: [], lowlights: [] };

  const best      = strategies[0];
  const worst     = strategies[strategies.length - 1];
  const beatCount = strategies.filter(s => s.alpha != null && s.alpha > 0).length;
  const total     = strategies.length;

  const highlights = [];
  const lowlights  = [];

  // 最佳策略超额
  if (best.alpha != null && best.alpha > 0) {
    highlights.push(`<b>${best.name}</b> 以 ${fmtPct(best.ret)} 领跑，超越 SPY <b>${fmtPct(best.alpha)} ppt</b>`);
  }
  // 跑赢 SPY 数量
  if (beatCount === total && total > 0) {
    highlights.push(`全部 ${total} 个策略均跑赢 SPY（${fmtPct(spyMonthRet)}）`);
  } else if (beatCount > total / 2) {
    highlights.push(`${beatCount}/${total} 个策略跑赢 SPY`);
  }
  // 制度稳定
  if (regimeSummary?.regime_switches === 0) {
    highlights.push('月末制度保持稳定，近期无切换事件');
  }

  // 最差策略（落后 SPY 超 2ppt 才提示）
  if (worst.alpha != null && worst.alpha < -2) {
    lowlights.push(`<b>${worst.name}</b> 本月 ${fmtPct(worst.ret)}，落后 SPY ${fmtPct(Math.abs(worst.alpha))} ppt`);
  }
  // 多数策略跑输
  if (beatCount < total / 2) {
    lowlights.push(`仅 ${beatCount}/${total} 个策略跑赢 SPY（${fmtPct(spyMonthRet)}）`);
  }
  // 制度波动
  if (regimeSummary?.regime_switches > 1) {
    lowlights.push(`月末记录 ${regimeSummary.regime_switches} 次制度切换，波动较大`);
  }

  return { highlights, lowlights };
}

// ── 邮件 HTML ─────────────────────────────────────────────────────────

function buildEmail({ magicLink, monthLabel, monthReturns, cumulativeReturns,
                      regimeSummary, spyMonthRet, spyCumulRet, runDate, email,
                      insider, congress, alphaSeries, reportYear, reportMonth, weekSummary,
                      inceptionDate, topPositions, positionPerf }) {
  const today = runDate || new Date().toISOString().split('T')[0];

  // 策略排行（按月收益降序，排除 SPY 和高股息低波动）
  const ranked = Object.entries(monthReturns)
    .filter(([k]) => k !== 'SPY基准' && k !== '高股息低波动')
    .sort(([, a], [, b]) => (b ?? -Infinity) - (a ?? -Infinity));

  // 亮点 / 暗点
  const { highlights, lowlights } = buildHighlights({ monthReturns, spyMonthRet, regimeSummary });

  // 月度超额（制度集成 vs SPY 本月）
  const alpha = spyMonthRet != null && monthReturns['制度集成'] != null
    ? monthReturns['制度集成'] - spyMonthRet : null;

  // Blocks
  const alphaTrendBlock     = blockAlphaTrend(alphaSeries || []);
  const holdingsBlock       = blockHoldingsAnalysis(positionPerf);
  const smartMoneyBlock     = blockSmartMoneyMonthly(insider, congress, reportYear, reportMonth);
  const regimeTimelineBlock = blockRegimeTimeline(weekSummary, reportYear, reportMonth);
  const outlookBlock        = blockOutlook(regimeSummary);

  const regimeKey   = regimeSummary?.dominant_regime || 'neutral';
  const regimeLabel = REGIME_LABELS[regimeKey] || regimeKey;
  const regimeColor = REGIME_COLOR[regimeKey]  || '#6366F1';

  // 表格：第一列=本月收益，第二列=vs SPY 超额，第三列=累计收益
  const inceptionShort = inceptionDate ? inceptionDate.slice(5).replace('-', '/') : '';
  const col3Label = inceptionShort ? `累计（${inceptionShort}起）` : '累计';

  const tableRows = ranked.map(([name, ret]) => {
    const cumul   = cumulativeReturns[name];
    const exc     = ret != null && spyMonthRet != null ? ret - spyMonthRet : null;
    const isEns   = name === '制度集成';
    const nameFw  = isEns ? '700' : '400';
    const nameClr = isEns ? '#93C5FD' : '#CBD5E1';
    const retColor  = ret  == null ? '#475569' : ret  >= 0 ? '#10B981' : '#EF4444';
    const excColor  = exc  == null ? '#475569' : exc  >= 0 ? '#10B981' : '#EF4444';
    const cumColor  = cumul == null ? '#475569' : cumul >= 0 ? '#64748B' : '#EF4444';
    const excStr    = exc  != null ? (exc >= 0 ? '+' : '') + exc.toFixed(1) + ' ppt' : '—';
    return `
    <tr style="border-bottom:1px solid rgba(255,255,255,.04);${isEns ? 'background:rgba(59,130,246,.05);' : ''}">
      <td style="padding:8px 10px;color:${nameClr};font-size:0.8rem;font-weight:${nameFw};">
        ${isEns ? '★ ' : ''}${name}</td>
      <td style="padding:8px 10px;text-align:right;color:${retColor};font-weight:700;font-size:0.82rem;">
        ${fmtPct(ret)}</td>
      <td style="padding:8px 10px;text-align:right;color:${excColor};font-weight:700;font-size:0.78rem;">
        ${excStr}</td>
      <td style="padding:8px 10px;text-align:right;color:${cumColor};font-size:0.75rem;">
        ${fmtPct(cumul)}</td>
    </tr>`;
  }).join('');

  // SPY 行
  const spyColor = spyMonthRet == null ? '#475569' : spyMonthRet >= 0 ? '#64748B' : '#EF4444';
  const spyCumColor = spyCumulRet == null ? '#475569' : spyCumulRet >= 0 ? '#64748B' : '#EF4444';
  const spyRow = `
    <tr style="border-top:1px solid #1E2E45;">
      <td style="padding:8px 10px;color:#64748B;font-size:0.8rem;">SPY 基准</td>
      <td style="padding:8px 10px;text-align:right;color:${spyColor};font-size:0.82rem;">${fmtPct(spyMonthRet)}</td>
      <td style="padding:8px 10px;text-align:right;color:#475569;font-size:0.78rem;">基准</td>
      <td style="padding:8px 10px;text-align:right;color:${spyCumColor};font-size:0.75rem;">${fmtPct(spyCumulRet)}</td>
    </tr>`;

  // 超额收益卡
  const alphaBlock = alpha != null ? `
    <div style="background:#0C1A0C;border:1px solid #166534;border-left:4px solid #22C55E;
                border-radius:8px;padding:12px 18px;margin-bottom:18px;">
      <span style="font-size:0.72rem;color:#22C55E;font-weight:700;">制度集成超额 SPY（本月）：</span>
      <span style="font-size:1rem;font-weight:800;color:${alpha >= 0 ? '#10B981' : '#EF4444'};margin-left:8px;">
        ${fmtPct(alpha)} ppt
      </span>
    </div>` : '';

  // 持仓快照（制度集成 Top5）
  const posBlock = (topPositions || []).length > 0 ? `
  <div style="margin-bottom:20px;">
    <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                text-transform:uppercase;color:#475569;margin-bottom:10px;">
      📊 制度集成 · 当前持仓 Top 5
    </div>
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;overflow:hidden;">
      <table style="width:100%;border-collapse:collapse;">
        <thead>
          <tr style="background:rgba(255,255,255,.02);border-bottom:1px solid #1E2E45;">
            <th style="text-align:left;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">标的</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">权重</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-size:0.65rem;font-weight:500;">市值</th>
          </tr>
        </thead>
        <tbody>
          ${(topPositions || []).map(p => `
          <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
            <td style="padding:7px 10px;color:#E2E8F0;font-weight:700;font-size:0.82rem;">${escHtmlEmail(p.ticker)}</td>
            <td style="padding:7px 10px;text-align:right;color:#94A3B8;font-size:0.78rem;">${((p.weight||0)*100).toFixed(1)}%</td>
            <td style="padding:7px 10px;text-align:right;color:#64748B;font-size:0.78rem;">${fmtVal(p.value_usd)}</td>
          </tr>`).join('')}
        </tbody>
      </table>
    </div>
  </div>` : '';

  // 制度回顾
  const switchNote = regimeSummary?.regime_switches > 0
    ? `月末近期发生 <strong style="color:#F59E0B;">${regimeSummary.regime_switches} 次</strong>制度切换（最近一周快照）。`
    : '月末制度保持稳定，近期无切换事件。';

  return `
<div style="font-family:-apple-system,'PingFang SC','Helvetica Neue',sans-serif;
            max-width:580px;margin:0 auto;background:#0D1626;color:#F1F5F9;
            border-radius:14px;border:1px solid #1E2E45;overflow:hidden;">

  <!-- 顶部品牌栏 -->
  <div style="padding:22px 32px 16px;border-bottom:1px solid #1E2E45;">
    <div style="font-size:1.15rem;font-weight:800;margin-bottom:2px;">
      Quant<span style="color:#3B82F6">Edge</span>
      <span style="font-size:0.72rem;font-weight:400;color:#475569;margin-left:8px;">
        专业版 · 月度绩效报告
      </span>
    </div>
    <div style="color:#475569;font-size:0.72rem;">${monthLabel} · 生成于 ${today}</div>
  </div>

  <div style="padding:24px 32px 28px;">

    <!-- 月度标题 -->
    <div style="margin-bottom:20px;">
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:2px;
                  text-transform:uppercase;color:#3B82F6;margin-bottom:6px;">
        月度绩效总结
      </div>
      <h1 style="font-size:1.2rem;font-weight:800;color:#F1F5F9;line-height:1.4;margin:0;">
        ${monthLabel} 策略实盘收益报告
      </h1>
    </div>

    <!-- 当前制度 -->
    <div style="background:#121F35;border:1px solid #1E2E45;
                border-left:3px solid ${regimeColor};
                border-radius:8px;padding:12px 16px;margin-bottom:18px;
                display:flex;align-items:center;gap:12px;">
      <div>
        <div style="font-size:0.65rem;color:#475569;margin-bottom:2px;">月末制度</div>
        <div style="font-size:0.95rem;font-weight:700;color:${regimeColor};">${regimeLabel}</div>
      </div>
      <div style="margin-left:auto;text-align:right;">
        <div style="font-size:0.65rem;color:#475569;margin-bottom:2px;">VIX</div>
        <div style="font-size:0.95rem;font-weight:700;color:#F1F5F9;">
          ${regimeSummary?.vix_last ?? '—'}
        </div>
      </div>
      <div style="text-align:right;">
        <div style="font-size:0.65rem;color:#475569;margin-bottom:2px;">月内切换</div>
        <div style="font-size:0.95rem;font-weight:700;color:#F1F5F9;">
          ${regimeSummary?.regime_switches ?? '—'} 次
        </div>
      </div>
    </div>

    <!-- 超额收益 -->
    ${alphaBlock}

    <!-- 近期超额趋势 -->
    ${alphaTrendBlock}

    <!-- 亮点 / 暗点 -->
    <div style="margin-bottom:20px;">
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                  text-transform:uppercase;color:#475569;margin-bottom:10px;">
        本月亮点 / 暗点
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
        <div style="background:#0C1A0C;border:1px solid #166534;border-radius:8px;padding:12px 14px;">
          <div style="font-size:0.65rem;font-weight:700;color:#22C55E;margin-bottom:8px;">✅ 亮点</div>
          ${highlights.length > 0
            ? highlights.map(h => `<div style="font-size:0.78rem;color:#86EFAC;line-height:1.7;margin-bottom:3px;">· ${h}</div>`).join('')
            : '<div style="font-size:0.78rem;color:#475569;">暂无突出亮点</div>'}
        </div>
        <div style="background:#1A0808;border:1px solid #7F1D1D;border-radius:8px;padding:12px 14px;">
          <div style="font-size:0.65rem;font-weight:700;color:#EF4444;margin-bottom:8px;">⚠️ 暗点</div>
          ${lowlights.length > 0
            ? lowlights.map(l => `<div style="font-size:0.78rem;color:#FCA5A5;line-height:1.7;margin-bottom:3px;">· ${l}</div>`).join('')
            : '<div style="font-size:0.78rem;color:#475569;">无明显不足</div>'}
        </div>
      </div>
    </div>

    <!-- 收益表格 -->
    <div style="margin-bottom:20px;">
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                  text-transform:uppercase;color:#475569;margin-bottom:10px;">
        策略实盘月度收益
      </div>
      <div style="background:#0A1628;border:1px solid #1E2E45;border-radius:8px;overflow:hidden;">
        <table style="width:100%;border-collapse:collapse;">
          <thead>
            <tr style="border-bottom:1px solid #1E2E45;background:rgba(255,255,255,.02);">
              <th style="text-align:left;padding:7px 10px;color:#475569;
                         font-size:0.62rem;font-weight:500;">策略</th>
              <th style="text-align:right;padding:7px 10px;color:#475569;
                         font-size:0.62rem;font-weight:500;">本月</th>
              <th style="text-align:right;padding:7px 10px;color:#475569;
                         font-size:0.62rem;font-weight:500;">vs SPY</th>
              <th style="text-align:right;padding:7px 10px;color:#475569;
                         font-size:0.62rem;font-weight:500;">${col3Label}</th>
            </tr>
          </thead>
          <tbody>
            ${tableRows}
            ${spyRow}
          </tbody>
        </table>
      </div>
    </div>

    <!-- 持仓表现分析 -->
    ${holdingsBlock}

    <!-- 持仓快照 -->
    ${posBlock}

    <!-- 聪明钱精选 -->
    ${smartMoneyBlock}

    <!-- 制度时间线 -->
    ${regimeTimelineBlock}

    <!-- 月末制度状态（兜底）-->
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;
                padding:14px 18px;margin-bottom:20px;">
      <div style="font-size:0.7rem;font-weight:700;color:#3B82F6;margin-bottom:6px;">
        📅 月末制度状态
      </div>
      <div style="font-size:0.82rem;color:#94A3B8;line-height:1.7;">
        ${switchNote}
        ${regimeSummary?.signal_events?.length > 0
          ? `共 ${regimeSummary.signal_events.length} 次调仓/信号事件。`
          : ''}
      </div>
    </div>

    <!-- 制度展望 -->
    ${outlookBlock}

    <!-- CTA -->
    <div style="text-align:center;">
      <a href="${magicLink}"
         style="display:inline-block;padding:13px 32px;
                background:linear-gradient(90deg,#3B82F6,#6366F1);
                color:#fff;text-decoration:none;border-radius:10px;
                font-weight:700;font-size:0.95rem;">
        查看完整仪表盘 →
      </a>
      <div style="font-size:0.7rem;color:#334155;margin-top:8px;">
        链接 24 小时内有效
      </div>
    </div>

  </div>

  <!-- 底部 -->
  <div style="padding:14px 32px;border-top:1px solid #1E2E45;
              color:#334155;font-size:0.68rem;line-height:1.8;">
    <a href="https://www.quantedgefund.com" style="color:#475569;text-decoration:none;">
      quantedgefund.com
    </a>
    &nbsp;·&nbsp;实盘数据来自 IB Paper Trading，仅供参考，不构成投资建议。
    <br>
    如不想再收到此类邮件，请<a href="https://www.quantedgefund.com/api/unsubscribe?e=${btoa(email)}" style="color:#475569;">点击退订</a>。
  </div>
</div>`;
}

// ── 主处理函数 ─────────────────────────────────────────────────────────

export async function onRequestPost(context) {
  const { request, env } = context;

  // 验证 Admin Token
  const token = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!env.ADMIN_SECRET || token !== env.ADMIN_SECRET) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  // 解析请求体
  let body = {};
  try { body = await request.json(); } catch {}
  const targets = Array.isArray(body.targets) && body.targets.length > 0
    ? new Set(body.targets.map(e => e.toLowerCase())) : null;
  // 支持指定月份：{ year: 2026, month: 2 }，默认上个月
  const now = new Date();
  let reportYear  = body.year  || (now.getMonth() === 0 ? now.getFullYear() - 1 : now.getFullYear());
  let reportMonth = body.month || (now.getMonth() === 0 ? 12 : now.getMonth());
  const monthLabel = `${reportYear}年${reportMonth}月`;

  // 幂等检查：同一月份只发一次（除非 body.force=true 强制重发）
  const idempotencyKey = `monthly:sent:${reportYear}-${String(reportMonth).padStart(2, '0')}`;
  if (!body.force) {
    const alreadySent = await env.TIER1_KV.get(idempotencyKey);
    if (alreadySent) {
      return Response.json({
        ok: true, sent: 0, failed: 0,
        note: 'already_sent',
        month: monthLabel,
        previous_send: alreadySent,
      });
    }
  }

  // 并发读取 KV 数据
  const reportYm = `${reportYear}-${String(reportMonth).padStart(2,'0')}`;
  const [paperRaw, weekSummaryRaw, insiderRaw, congressRaw, monthSnapRaw, monthPricesRaw] = await Promise.all([
    env.TIER1_KV.get('paper:portfolios:latest'),
    env.TIER1_KV.get('week:summary:latest'),
    env.TIER1_KV.get('tracker:insider:latest'),
    env.TIER1_KV.get('tracker:congress:latest'),
    env.TIER1_KV.get(`paper:month:${reportYm}`),
    env.TIER1_KV.get(`paper:month_prices_start:${reportYm}`),  // 月初价格快照
  ]);

  const paper        = safeJsonParse(paperRaw)        || {};
  const weekSummary  = safeJsonParse(weekSummaryRaw)  || {};
  const insider      = safeJsonParse(insiderRaw)      || [];
  const congress     = safeJsonParse(congressRaw)     || [];
  const monthSnap    = safeJsonParse(monthSnapRaw)    || {};
  const monthPrices  = safeJsonParse(monthPricesRaw)  || {};

  const portfolios    = paper.portfolios || {};
  const inceptionDate = paper.inception_date || '';

  // 本月收益（来自 paper:month:{YYYY-MM}，Python 计算好的）
  const snapReturns = monthSnap.returns || {};

  // 持仓月度真实涨跌：优先用月初价格快照计算，回退到 avg_cost
  // startPrices = paper:month_prices_start:{YYYY-MM}.prices
  const startPrices = monthPrices.prices || {};
  const positionPerf = (() => {
    const perf = {};
    for (const [, pdata] of Object.entries(portfolios)) {
      for (const pos of (pdata.positions || [])) {
        const tk = pos.ticker;
        if (!tk || perf[tk]) continue;
        const startP = startPrices[tk];
        const curP   = pos.cur_price ?? pos.avg_cost;
        if (startP && curP && startP > 0) {
          // 真正的月度涨跌（月初价格 vs 现价）
          perf[tk] = {
            return_pct: parseFloat(((curP / startP - 1) * 100).toFixed(2)),
            cur_price:  curP,
            avg_cost:   startP,   // 此时 avg_cost 语义改为"月初价"
          };
        } else if (pos.return_pct != null) {
          // 无月初快照时回退到持仓成本收益
          perf[tk] = { return_pct: pos.return_pct, cur_price: pos.cur_price, avg_cost: pos.avg_cost };
        }
      }
    }
    return perf;
  })();

  const monthReturns = {};
  for (const [name, pdata] of Object.entries(portfolios)) {
    if (snapReturns[name] != null) {
      monthReturns[name] = snapReturns[name] * 100;
    } else {
      monthReturns[name] = pdata.month_return != null
        ? pdata.month_return * 100
        : (pdata.total_return != null ? pdata.total_return * 100 : null);
    }
  }

  // 累计收益（since inception，作为第三列参考）
  const cumulativeReturns = {};
  for (const [name, pdata] of Object.entries(portfolios)) {
    cumulativeReturns[name] = pdata.total_return != null ? pdata.total_return * 100 : null;
  }

  // SPY
  const spyMonthRet = monthReturns['SPY基准'] ?? null;
  const spyCumulRet = cumulativeReturns['SPY基准'] ?? null;

  // 制度集成 Top5 持仓
  const topPositions = (portfolios['制度集成']?.positions || [])
    .sort((a, b) => (b.weight || 0) - (a.weight || 0))
    .slice(0, 5);

  // alphaSeries 暂无历史 nav，留空
  const alphaSeries = [];

  // 制度摘要
  const regimeSummary = {
    dominant_regime: weekSummary.dominant_regime || 'neutral',
    regime_switches: weekSummary.regime_switches ?? null,
    signal_events:   weekSummary.signal_events   || [],
    vix_last:        weekSummary.vix_last         || null,
  };

  // 加载 Pro 用户
  let cursor = null;
  const allUsers = [];
  do {
    const listResp = await env.TIER1_KV.list({ prefix: 'user:', ...(cursor ? { cursor } : {}) });
    for (const key of listResp.keys) {
      const raw = await env.TIER1_KV.get(key.name);
      if (!raw) continue;
      try {
        const u = JSON.parse(raw);
        if (!u.email) continue;
        allUsers.push(u);
      } catch {}
    }
    cursor = listResp.list_complete ? null : listResp.cursor;
  } while (cursor);

  const proUsers = allUsers.filter(u => {
    const isPro = u.tier === 'pro' || u.tier === 'institutional';
    if (!isPro) return false;
    if (targets) return targets.has(u.email.toLowerCase());
    return true;
  });

  // 加载退订名单（KV prefix: unsubscribed:）
  const unsubKeys = await env.TIER1_KV.list({ prefix: 'unsubscribed:' });
  const unsubSet  = new Set(unsubKeys.keys.map(k => k.name.replace('unsubscribed:', '').toLowerCase()));

  // 过滤已退订用户
  const users = proUsers.filter(u => !unsubSet.has(u.email.toLowerCase()));

  if (!users.length) {
    return Response.json({ ok: true, sent: 0, failed: 0, note: 'no_pro_users' });
  }

  const fromAddr = env.RESEND_FROM || 'QuantEdge <noreply@quantedgefund.com>';
  const origin   = 'https://www.quantedgefund.com';
  const nowTs    = Date.now();
  const today    = now.toISOString().split('T')[0];
  const subject  = `QuantEdge 专业版 · ${monthLabel}月度绩效报告`;

  let sent = 0, failed = 0;
  const errors = [];
  let previewSaved = false;

  for (const user of users) {
    const { email } = user;

    const magicToken = crypto.randomUUID();
    await env.TIER1_KV.put(
      `token:${magicToken}`,
      JSON.stringify({ email, expires: nowTs + TOKEN_TTL * 1000, page: 'tier2' }),
      { expirationTtl: TOKEN_TTL }
    );
    const magicLink = `${origin}/tier2?token=${magicToken}`;

    const html = buildEmail({
      magicLink, monthLabel, monthReturns,
      cumulativeReturns,
      regimeSummary, spyMonthRet, spyCumulRet, runDate: today,
      email, insider, congress, alphaSeries,
      reportYear, reportMonth, weekSummary,
      inceptionDate, topPositions, positionPerf,
    });

    // 存预览快照（只存第一封）
    if (!previewSaved) {
      const previewHtml = html.replace(/\?token=[a-f0-9-]{36}/g, '?token=preview');
      env.TIER1_KV.put('preview:monthly:pro', previewHtml, { expirationTtl: 35 * 86400 }).catch(() => {});
      previewSaved = true;
    }

    try {
      const resp = await fetch('https://api.resend.com/emails', {
        method:  'POST',
        headers: {
          'Content-Type':  'application/json',
          'Authorization': `Bearer ${env.RESEND_API_KEY}`,
        },
        body: JSON.stringify({ from: fromAddr, to: email, subject, html }),
      });
      if (resp.ok) {
        sent++;
      } else {
        failed++;
        const errText = await resp.text().catch(() => '');
        errors.push({ email, error: errText.slice(0, 100) });
      }
    } catch (e) {
      failed++;
      errors.push({ email, error: e.message });
    }

    await new Promise(r => setTimeout(r, 600));
  }

  // 记录发送历史
  try {
    const histKey = 'admin:send_history';
    const existing = (await env.TIER1_KV.get(histKey, { type: 'json' })) || [];
    const entry = {
      type: 'monthly',
      sent: sent,
      skipped: 0,
      date: new Date().toISOString().slice(0, 16).replace('T', ' '),
    };
    await env.TIER1_KV.put(histKey, JSON.stringify([entry, ...existing].slice(0, 20)));
  } catch {}

  // 写入幂等标记（35天过期，覆盖下月）
  if (sent > 0) {
    await env.TIER1_KV.put(idempotencyKey,
      new Date().toISOString().slice(0, 16).replace('T', ' '),
      { expirationTtl: 35 * 86400 });
  }

  return Response.json({
    ok: true, sent, failed,
    total: users.length,
    unsubscribed: proUsers.length - users.length,
    month: monthLabel,
    ...(errors.length ? { errors } : {}),
  });
}
