/**
 * POST /api/admin/send-weekly-emails
 *
 * 周六发送周度复盘邮件，内容按 tier 区分：
 *   Free：制度总结 + VIX区间 + IB Paper Top3 → 升级诱导
 *   Pro ：完整制度时间线 + 策略权重 + 持仓 + IB Paper全排名
 *
 * 数据源：KV week:summary:latest（由 weekly_summary.py 写入）
 * 环境变量：ADMIN_SECRET, RESEND_API_KEY, RESEND_FROM
 * KV 绑定：TIER1_KV
 */

const REGIME_LABEL = {
  bull:     '🟢 牛市',
  bull_lv:  '🟢 牛市低波动',
  bull_hv:  '🟡 牛市高波动',
  neutral:  '⚪ 中性',
  bear:     '🔴 熊市',
  bear_lv:  '🔴 熊市低波动',
  bear_hv:  '🔴 熊市高波动',
};

const REGIME_COLOR = {
  bull: '#22c55e', bull_lv: '#22c55e', bull_hv: '#f59e0b',
  neutral: '#94a3b8', bear: '#ef4444', bear_lv: '#ef4444', bear_hv: '#ef4444',
};

const SIGNAL_LABEL = {
  hold:          '📊 持仓不变',
  watch:         '⏸ 观望',
  drift:         '↔️  轻微漂移',
  rebalance:     '🔄 调仓',
  regime_switch: '⚡ 制度切换',
};

// ── 格式化日期 03/10 ─────────────────────────────────────────────────
function fmtDate(d) {
  if (!d) return '?';
  const parts = d.split('-');
  return parts.length === 3 ? `${parts[1]}/${parts[2]}` : d;
}

// ── Block：制度概览（Free + Pro 共用）────────────────────────────────
function blockRegime({ dominantRegime, regimeSwitches, vixLow, vixHigh, vixLast, weekStart, weekEnd }) {
  const color     = REGIME_COLOR[dominantRegime] || '#94a3b8';
  const label     = REGIME_LABEL[dominantRegime] || dominantRegime || '—';
  const switchTxt = regimeSwitches === 0
    ? '本周制度稳定，未发生切换'
    : `本周发生 <strong style="color:#f59e0b">${regimeSwitches}</strong> 次制度切换`;
  const vixRange  = (vixLow != null && vixHigh != null)
    ? `${vixLow} ~ ${vixHigh}（周末 ${vixLast ?? '?'}）`
    : '—';

  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">
      本周市场制度 · ${fmtDate(weekStart)} – ${fmtDate(weekEnd)}
    </div>
    <table style="width:100%;border-collapse:collapse;">
      <tr>
        <td style="padding:5px 0;color:#94a3b8;font-size:.82rem;">主要制度</td>
        <td style="padding:5px 0;font-weight:700;font-size:.9rem;color:${color};">${label}</td>
      </tr>
      <tr>
        <td style="padding:5px 0;color:#94a3b8;font-size:.82rem;">制度切换</td>
        <td style="padding:5px 0;font-size:.85rem;color:#e2e8f0;">${switchTxt}</td>
      </tr>
      <tr>
        <td style="padding:5px 0;color:#94a3b8;font-size:.82rem;">VIX 区间</td>
        <td style="padding:5px 0;font-size:.85rem;color:#e2e8f0;">${vixRange}</td>
      </tr>
    </table>
  </div>`;
}

// ── Block：信号摘要（Free 简版）──────────────────────────────────────
function blockSignalFree({ signalEvents }) {
  let content;
  if (!signalEvents || signalEvents.length === 0) {
    content = `<span style="color:#94a3b8">本周无调仓，持仓保持稳定</span>`;
  } else {
    const rows = signalEvents.map(e => {
      const sigLabel = SIGNAL_LABEL[e.signal] || e.signal;
      const rColor   = REGIME_COLOR[e.regime] || '#94a3b8';
      return `<tr>
        <td style="padding:4px 0;color:#94a3b8;font-size:.8rem;">${fmtDate(e.date)}</td>
        <td style="padding:4px 0;font-size:.83rem;">${sigLabel}</td>
        <td style="padding:4px 0;font-size:.8rem;color:${rColor};">${REGIME_LABEL[e.regime] || e.regime}</td>
      </tr>`;
    }).join('');
    content = `<table style="width:100%;border-collapse:collapse;">${rows}</table>`;
  }
  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">本周调仓信号</div>
    ${content}
  </div>`;
}

// ── Block：制度时间线（Pro 完整版）────────────────────────────────────
function blockTimelinePro({ regimeTimeline }) {
  const rows = (regimeTimeline || []).map(r => {
    const color    = REGIME_COLOR[r.regime] || '#94a3b8';
    const label    = REGIME_LABEL[r.regime] || r.regime;
    const sigLabel = SIGNAL_LABEL[r.signal] || r.signal || '—';
    const vixStr   = r.vix != null ? r.vix.toFixed(1) : '—';
    return `<tr style="border-top:1px solid #1e2d42">
      <td style="padding:6px 0;color:#94a3b8;font-size:.8rem;">${fmtDate(r.date)}</td>
      <td style="padding:6px 0;font-size:.82rem;color:${color};font-weight:600;">${label}</td>
      <td style="padding:6px 0;font-size:.8rem;color:#64748b;">VIX ${vixStr}</td>
      <td style="padding:6px 0;font-size:.8rem;color:#94a3b8;">${sigLabel}</td>
    </tr>`;
  }).join('');

  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">每日制度时间线</div>
    <table style="width:100%;border-collapse:collapse;">
      <tr>
        <td style="padding:3px 0;color:#475569;font-size:.72rem;">日期</td>
        <td style="padding:3px 0;color:#475569;font-size:.72rem;">制度</td>
        <td style="padding:3px 0;color:#475569;font-size:.72rem;">波动率</td>
        <td style="padding:3px 0;color:#475569;font-size:.72rem;">信号</td>
      </tr>
      ${rows}
    </table>
  </div>`;
}

// ── Block：周末持仓 top5（Pro）──────────────────────────────────────
function blockHoldingsPro({ top5End }) {
  if (!top5End || top5End.length === 0) return '';
  const rows = top5End.map((h, i) => `
    <tr style="${i > 0 ? 'border-top:1px solid #1e2d42' : ''}">
      <td style="padding:6px 0;color:#e2e8f0;font-size:.85rem;">${h.ticker}</td>
      <td style="padding:6px 0;text-align:right;font-weight:600;font-size:.85rem;color:#94a3b8;">${h.weight}%</td>
    </tr>`).join('');

  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">周末持仓 Top 5</div>
    <table style="width:100%;border-collapse:collapse;">${rows}</table>
    <div style="font-size:.75rem;color:#475569;margin-top:10px;">完整 20 只持仓权重见仪表盘</div>
  </div>`;
}

// ── Block：策略权重（Pro）────────────────────────────────────────────
function blockStrategyPro({ top3Strategies }) {
  if (!top3Strategies || top3Strategies.length === 0) return '';
  const rows = top3Strategies.map((s, i) => `
    <tr style="${i > 0 ? 'border-top:1px solid #1e2d42' : ''}">
      <td style="padding:6px 0;color:#e2e8f0;font-size:.85rem;">${s.name}</td>
      <td style="padding:6px 0;text-align:right;font-weight:700;font-size:.9rem;color:#3B82F6;">${s.weight}%</td>
    </tr>`).join('');

  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">本周最强策略权重 Top 3</div>
    <table style="width:100%;border-collapse:collapse;">${rows}</table>
  </div>`;
}

// ── Block：IB Paper 合并表（本周 + 超额 + 累计，替代原两个独立 block）──
function blockIBPaperMerged({ weeklyPerf, ibReturns, tradingDays, isPro }) {
  if (!weeklyPerf?.length && !ibReturns?.length) return '';

  // 以 weeklyPerf 为基准，join ibReturns 的累计数据
  const cumMap  = Object.fromEntries((ibReturns || []).map(p => [p.name, p]));
  const spyWeek = weeklyPerf.find(p => p.name === 'SPY基准')?.return_pct ?? null;
  const spyCum  = cumMap['SPY基准']?.return_pct ?? null;

  // 顶部摘要卡（制度集成 vs SPY，本周超额）
  const main    = weeklyPerf.find(p => p.name === '制度集成');
  const spyW    = weeklyPerf.find(p => p.name === 'SPY基准');
  const ibDays  = weeklyPerf[0]?.days || tradingDays;
  const daysNote = ibDays && ibDays < 5 ? ` · ${ibDays}/${tradingDays || 5}日` : '';

  let headerHtml = '';
  if (main && spyW) {
    const alpha   = main.return_pct - spyW.return_pct;
    const fmt     = v => (v >= 0 ? '+' : '') + v.toFixed(2) + '%';
    const clr     = v => v >= 0 ? '#22c55e' : '#ef4444';
    headerHtml = `
    <div style="display:flex;gap:8px;margin-bottom:14px;">
      <div style="flex:1;background:#0D1626;border:1px solid #1e293b;border-radius:8px;padding:10px;text-align:center;">
        <div style="font-size:.62rem;color:#64748b;margin-bottom:3px;">制度集成 本周</div>
        <div style="font-size:1.25rem;font-weight:800;color:${clr(main.return_pct)};">${fmt(main.return_pct)}</div>
      </div>
      <div style="flex:1;background:#0D1626;border:1px solid #1e293b;border-radius:8px;padding:10px;text-align:center;">
        <div style="font-size:.62rem;color:#64748b;margin-bottom:3px;">SPY 本周</div>
        <div style="font-size:1.25rem;font-weight:800;color:${clr(spyW.return_pct)};">${fmt(spyW.return_pct)}</div>
      </div>
      <div style="flex:1;background:#0D1626;border:1px solid #1e293b;border-radius:8px;padding:10px;text-align:center;">
        <div style="font-size:.62rem;color:#64748b;margin-bottom:3px;">本周超额</div>
        <div style="font-size:1.25rem;font-weight:800;color:${clr(alpha)};">${fmt(alpha)}</div>
      </div>
    </div>`;
  }

  // Free：只显示摘要卡 + 升级提示
  if (!isPro) {
    return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">
      IB Paper 模拟收益${daysNote}
    </div>
    ${headerHtml}
    <div style="font-size:.75rem;color:#475569;text-align:center;">
      升级专业版查看全部策略本周收益、超额与累计排名 →
    </div>
  </div>`;
  }

  // Pro：完整五列表（策略 | 本周 | 本周超额 | 累计 | 累计超额），SPY 置底
  const strategies = weeklyPerf.filter(p => p.name !== 'SPY基准');
  const fmt  = v => (v >= 0 ? '+' : '') + v.toFixed(2) + '%';
  const clr  = v => v >= 0 ? '#22c55e' : '#ef4444';

  const rows = strategies.map((p, i) => {
    const wRet      = p.return_pct;
    const wExcess   = spyWeek != null ? wRet - spyWeek : null;
    const cumRet    = cumMap[p.name]?.return_pct ?? null;
    const cumExcess = (cumRet != null && spyCum != null) ? cumRet - spyCum : null;
    const isMain    = p.name === '制度集成';
    const nameFw    = isMain ? '700' : '400';
    const nameClr   = isMain ? '#93c5fd' : '#e2e8f0';
    return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42' : ''}${isMain ? ';background:rgba(59,130,246,.04)' : ''}">
      <td style="padding:5px 0;font-size:.78rem;font-weight:${nameFw};color:${nameClr};white-space:nowrap;">${isMain ? '★ ' : ''}${p.name}</td>
      <td style="padding:5px 0;text-align:right;font-size:.78rem;font-weight:600;color:${clr(wRet)};">${fmt(wRet)}</td>
      <td style="padding:5px 0;text-align:right;font-size:.75rem;color:${wExcess!=null ? clr(wExcess) : '#475569'};">${wExcess!=null ? fmt(wExcess) : '—'}</td>
      <td style="padding:5px 0;text-align:right;font-size:.78rem;color:${cumRet!=null ? clr(cumRet) : '#475569'};">${cumRet!=null ? fmt(cumRet) : '—'}</td>
      <td style="padding:5px 0;text-align:right;font-size:.75rem;color:${cumExcess!=null ? clr(cumExcess) : '#475569'};">${cumExcess!=null ? fmt(cumExcess) : '—'}</td>
    </tr>`;
  }).join('');

  const spyRow = `
    <tr style="border-top:1px solid #1e293b;">
      <td style="padding:5px 0;font-size:.75rem;color:#475569;">SPY 基准</td>
      <td style="padding:5px 0;text-align:right;font-size:.75rem;color:#475569;">${spyWeek!=null ? fmt(spyWeek) : '—'}</td>
      <td style="padding:5px 0;text-align:right;font-size:.75rem;color:#475569;">—</td>
      <td style="padding:5px 0;text-align:right;font-size:.75rem;color:#475569;">${spyCum!=null ? fmt(spyCum) : '—'}</td>
      <td style="padding:5px 0;text-align:right;font-size:.75rem;color:#475569;">—</td>
    </tr>`;

  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">
      IB Paper 模拟收益${daysNote}
    </div>
    ${headerHtml}
    <table style="width:100%;border-collapse:collapse;">
      <tr>
        <td style="padding:2px 0;font-size:.6rem;color:#334155;">策略</td>
        <td style="padding:2px 0;font-size:.6rem;color:#334155;text-align:right;">本周</td>
        <td style="padding:2px 0;font-size:.6rem;color:#334155;text-align:right;">周超额</td>
        <td style="padding:2px 0;font-size:.6rem;color:#334155;text-align:right;">累计</td>
        <td style="padding:2px 0;font-size:.6rem;color:#334155;text-align:right;">累计超额</td>
      </tr>
      ${rows}${spyRow}
    </table>
  </div>`;
}

// ── Block：聪明钱本周收益榜 ────────────────────────────────────────────
function blockSmartMoneyPerf(perfData, isPro) {
  if (!perfData || perfData.length === 0) return '';

  const limit   = isPro ? perfData.length : 3;
  const display = perfData.slice(0, limit);

  const isConsensus = s => (s || []).includes('insider') && (s || []).includes('congress');

  const sourceLabel = s => {
    if (isConsensus(s)) return '🔥 内+国';
    if ((s || []).includes('congress')) return '国会';
    return '内部人';
  };

  const rows = display.map((p, i) => {
    const isPos      = p.ret >= 0;
    const retColor   = isPos ? '#22c55e' : '#ef4444';
    const retStr     = (isPos ? '+' : '') + p.retPct.toFixed(2) + '%';
    const arrow      = isPos ? '↑' : '↓';
    const srcLabel   = sourceLabel(p.sources);
    const consensus  = isConsensus(p.sources);
    const rowBg      = consensus ? 'background:rgba(251,191,36,.06);' : '';
    return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42;' : ''}${rowBg}">
      <td style="padding:5px 6px;font-size:.82rem;font-weight:700;color:#e2e8f0;">${p.ticker}</td>
      <td style="padding:5px 0;font-size:.72rem;color:${consensus ? '#fbbf24' : '#475569'};">${srcLabel}</td>
      <td style="padding:5px 0;font-size:.8rem;color:#64748b;text-align:right;">$${p.price}</td>
      <td style="padding:5px 6px;font-size:.85rem;font-weight:700;color:${retColor};text-align:right;">${retStr} ${arrow}</td>
    </tr>`;
  }).join('');

  const lockedRow = (!isPro && perfData.length > 3) ? `
    <tr style="border-top:1px solid #1e2d42">
      <td colspan="4" style="padding:8px 0;text-align:center;color:#475569;font-size:.75rem;">
        另有 ${perfData.length - 3} 只 · <a href="https://www.quantedgefund.com/#pricing" style="color:#3B82F6;text-decoration:none;">升级专业版查看完整榜单 →</a>
      </td>
    </tr>` : '';

  // Free 版数字诱饵：显示总数和最强表现，刺激升级
  const best      = perfData[0];
  const teaserStr = (!isPro && best && perfData.length > 3)
    ? `<div style="font-size:.75rem;color:#64748b;margin-bottom:10px;">
         本周共追踪 <strong style="color:#94a3b8;">${perfData.length}</strong> 只聪明钱标的，
         最强表现 <strong style="color:${best.ret >= 0 ? '#22c55e' : '#ef4444'};">
           ${best.ret >= 0 ? '+' : ''}${best.retPct.toFixed(2)}%
         </strong>
         · <a href="https://www.quantedgefund.com/#pricing" style="color:#3B82F6;text-decoration:none;">Pro 查看完整榜单 →</a>
       </div>`
    : '';

  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:#64748b;margin-bottom:10px;">
      📈 聪明钱买入 · 本周表现
    </div>
    ${teaserStr}
    <table style="width:100%;border-collapse:collapse;">
      <tr>
        <td style="padding:2px 6px;font-size:.65rem;color:#334155;">标的</td>
        <td style="padding:2px 0;font-size:.65rem;color:#334155;">来源</td>
        <td style="padding:2px 0;font-size:.65rem;color:#334155;text-align:right;">现价</td>
        <td style="padding:2px 6px;font-size:.65rem;color:#334155;text-align:right;">本周</td>
      </tr>
      ${rows}${lockedRow}
    </table>
  </div>`;
}

// ── Block：聪明钱动向（内部人 + 国会议员）──────────────────────────────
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
    const sigColor = t.signalScore >= 6 ? '#22c55e' : t.signalScore >= 4 ? '#f59e0b' : '#94a3b8';
    const shortTitle = (t.title || '').replace(/Chief\s+/i,'C').replace(/Executive\s+Officer/i,'EO').replace(/Officer/i,'O') || t.owner?.split(' ').slice(-1)[0] || '';
    return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42' : ''}">
      <td style="padding:5px 0;font-size:.82rem;font-weight:700;color:#e2e8f0;">${t.ticker}</td>
      <td style="padding:5px 0;font-size:.75rem;color:#64748b;">${shortTitle}</td>
      <td style="padding:5px 0;font-size:.8rem;font-weight:600;color:#22c55e;text-align:right;">${fmtVal(t.value)}</td>
      <td style="padding:5px 0;font-size:.72rem;font-weight:700;color:${sigColor};text-align:right;">${t.signal || ''}</td>
    </tr>`;
  }).join('');

  const congressRows = recentCongress.map((t, i) => {
    const isBuy      = t.txType === 'buy';
    const typeColor  = isBuy ? '#22c55e' : '#ef4444';
    const partyColor = t.party === 'D' ? '#60a5fa' : t.party === 'R' ? '#f87171' : '#94a3b8';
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
    <div style="font-size:.72rem;color:#475569;margin-top:10px;text-align:center;">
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

// ── Block：市场情绪（周报版，无 MA200 交叉建议，展示周内走势）────────
function blockSentimentWeekly(sentiment) {
  if (!sentiment || !sentiment.ok) return '';
  const { score, label, label_cn, components, history, date } = sentiment;

  const sentColors = {
    extreme_fear:  { border: '#dc2626', bg: 'rgba(220,38,38,.06)',  badge: '#fca5a5', badgeBg: 'rgba(220,38,38,.12)' },
    fear:          { border: '#ef4444', bg: 'rgba(239,68,68,.06)',  badge: '#fca5a5', badgeBg: 'rgba(239,68,68,.12)' },
    neutral:       { border: '#6b7280', bg: 'rgba(107,114,128,.06)', badge: '#9ca3af', badgeBg: 'rgba(107,114,128,.12)' },
    greed:         { border: '#22c55e', bg: 'rgba(34,197,94,.06)',  badge: '#86efac', badgeBg: 'rgba(34,197,94,.12)' },
    extreme_greed: { border: '#16a34a', bg: 'rgba(22,163,74,.06)', badge: '#86efac', badgeBg: 'rgba(22,163,74,.12)' },
  };
  const clr = sentColors[label] || sentColors.neutral;

  const compNames = {
    vix_level: 'VIX水平', vix_term: 'VIX期限', risk_appetite: '风险偏好',
    safe_haven: '避险需求', momentum: '市场动量', breadth: '市场广度',
  };

  // 分项进度条（2列×3行）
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
  let compRows = '';
  for (let i = 0; i < comps.length; i += 2) {
    compRows += `<tr>${comps[i]}${comps[i + 1] || '<td></td>'}</tr>`;
  }

  // 周内情绪走势：取 history 最近 7 条
  let trendHtml = '';
  const recent = (history || []).slice(0, 7).reverse(); // history 是倒序（最新在前）
  if (recent.length >= 3) {
    const scores  = recent.map(h => h.score);
    const minScore = Math.min(...scores);
    const maxScore = Math.max(...scores);
    const avgScore = Math.round(scores.reduce((a, b) => a + b, 0) / scores.length);
    const trendColor = avgScore >= 60 ? '#22c55e' : avgScore >= 40 ? '#eab308' : '#ef4444';
    trendHtml = `
    <div style="margin-top:10px;padding-top:8px;border-top:1px solid #1e2d42;">
      <div style="font-size:.6rem;font-weight:700;letter-spacing:.08em;color:#475569;margin-bottom:6px;">
        📅 本周情绪走势
      </div>
      <div style="display:flex;gap:6px;justify-content:space-between;">
        <div style="flex:1;background:#0D1626;border:1px solid #1e293b;border-radius:6px;padding:6px;text-align:center;">
          <div style="font-size:.58rem;color:#475569;margin-bottom:2px;">均值</div>
          <div style="font-size:.9rem;font-weight:700;color:${trendColor};">${avgScore}</div>
        </div>
        <div style="flex:1;background:#0D1626;border:1px solid #1e293b;border-radius:6px;padding:6px;text-align:center;">
          <div style="font-size:.58rem;color:#475569;margin-bottom:2px;">最低</div>
          <div style="font-size:.9rem;font-weight:700;color:#ef4444;">${Math.round(minScore)}</div>
        </div>
        <div style="flex:1;background:#0D1626;border:1px solid #1e293b;border-radius:6px;padding:6px;text-align:center;">
          <div style="font-size:.58rem;color:#475569;margin-bottom:2px;">最高</div>
          <div style="font-size:.9rem;font-weight:700;color:#22c55e;">${Math.round(maxScore)}</div>
        </div>
      </div>
    </div>`;
  }

  return `
  <div style="background:${clr.bg};border:1px solid #1e2d42;border-left:4px solid ${clr.border};
              border-radius:10px;padding:14px 18px;margin-bottom:16px;">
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
    ${trendHtml}
  </div>`;
}

// ── Block：信号事后追踪（MA200 历史 + Squeeze 胜率统计）─────────────────────
function blockSignalPerformance(perfData, isPro) {
  if (!perfData) return '';

  const ma200History   = perfData.ma200_history   || [];
  const squeezeStats   = perfData.squeeze_30d_stats || {};
  const squeezeRecent  = perfData.squeeze_recent_perf || [];

  // Squeeze 整体胜率摘要行
  const hasSqueezeStats = squeezeStats.total > 0;
  const winRateColor = hasSqueezeStats
    ? (squeezeStats.win_rate >= 55 ? '#10B981' : squeezeStats.win_rate >= 45 ? '#F59E0B' : '#EF4444')
    : '#64748b';

  const squeezeStatHtml = hasSqueezeStats ? `
    <div style="display:flex;gap:10px;margin-top:10px;">
      <div style="flex:1;text-align:center;background:#0a1628;border:1px solid #1e2d42;border-radius:8px;padding:8px 4px;">
        <div style="font-size:.95rem;font-weight:800;color:${winRateColor};">${squeezeStats.win_rate}%</div>
        <div style="font-size:.6rem;color:#475569;margin-top:2px;">${squeezeStats.hold_days || 45}日胜率</div>
      </div>
      <div style="flex:1;text-align:center;background:#0a1628;border:1px solid #1e2d42;border-radius:8px;padding:8px 4px;">
        <div style="font-size:.95rem;font-weight:800;color:${squeezeStats.avg_ret >= 0 ? '#10B981' : '#EF4444'};">${squeezeStats.avg_ret >= 0 ? '+' : ''}${squeezeStats.avg_ret}%</div>
        <div style="font-size:.6rem;color:#475569;margin-top:2px;">平均收益</div>
      </div>
      <div style="flex:1;text-align:center;background:#0a1628;border:1px solid #1e2d42;border-radius:8px;padding:8px 4px;">
        <div style="font-size:.95rem;font-weight:800;color:#94a3b8;">${squeezeStats.winners}/${squeezeStats.total}</div>
        <div style="font-size:.6rem;color:#475569;margin-top:2px;">胜/总场数</div>
      </div>
    </div>` : '<div style="font-size:.7rem;color:#334155;margin-top:6px;">数据积累中（需45天历史）</div>';

  // 最近信号个股明细（Pro 才显示）
  let detailHtml = '';
  if (isPro && squeezeRecent.length > 0) {
    const rows = squeezeRecent.slice(0, 5).map((r, i) => {
      const retClr = r.ret_pct >= 0 ? '#10B981' : '#EF4444';
      return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42;' : ''}">
        <td style="padding:5px 0;font-size:.8rem;font-weight:700;color:#e2e8f0;">${r.ticker}</td>
        <td style="padding:5px 0;font-size:.68rem;color:#64748b;">${r.signal_date}</td>
        <td style="padding:5px 0;font-size:.72rem;color:#94a3b8;text-align:right;">$${r.entry_price}</td>
        <td style="padding:5px 0;font-size:.78rem;font-weight:700;color:${retClr};text-align:right;">${r.ret_pct >= 0 ? '+' : ''}${r.ret_pct}%</td>
      </tr>`;
    }).join('');
    detailHtml = `
    <div style="margin-top:12px;padding-top:10px;border-top:1px solid #1e2d42;">
      <div style="font-size:.62rem;color:#475569;margin-bottom:6px;">近期信号个股追踪（${squeezeStats.hold_days || 45}日持有）</div>
      <table style="width:100%;border-collapse:collapse;">
        <thead><tr>
          <th style="font-size:.6rem;color:#475569;font-weight:400;text-align:left;padding:2px 0;">代码</th>
          <th style="font-size:.6rem;color:#475569;font-weight:400;text-align:left;padding:2px 0;">入场日</th>
          <th style="font-size:.6rem;color:#475569;font-weight:400;text-align:right;padding:2px 0;">入场价</th>
          <th style="font-size:.6rem;color:#475569;font-weight:400;text-align:right;padding:2px 0;">实现收益</th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
  }

  // MA200 信号最近3条（Pro 显示，Free 只显示摘要）
  let ma200Html = '';
  if (ma200History.length > 0) {
    const recent3 = ma200History.slice(-3).reverse();
    if (isPro) {
      const ma200Rows = recent3.map((e, i) => {
        const levelClr = e.score >= 6 ? '#22c55e' : e.score >= 4 ? '#f59e0b' : '#94a3b8';
        return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42;' : ''}">
          <td style="padding:4px 0;font-size:.72rem;color:#64748b;">${e.date}</td>
          <td style="padding:4px 0;font-size:.78rem;color:${levelClr};font-weight:600;">${e.level || '—'}</td>
          <td style="padding:4px 0;font-size:.72rem;color:#94a3b8;text-align:right;">${e.score ?? '—'}/${e.score_max ?? '—'}</td>
        </tr>`;
      }).join('');
      ma200Html = `
      <div style="margin-top:12px;padding-top:10px;border-top:1px solid #1e2d42;">
        <div style="font-size:.62rem;color:#475569;margin-bottom:6px;">MA200 近期信号记录</div>
        <table style="width:100%;border-collapse:collapse;">${ma200Rows}</table>
      </div>`;
    }
  }

  const freeNote = !isPro ? `
    <div style="font-size:.7rem;color:#334155;margin-top:10px;text-align:center;">
      <a href="https://www.quantedgefund.com/#pricing" style="color:#3B82F6;text-decoration:none;">
        升级专业版查看个股追踪明细 →
      </a>
    </div>` : '';

  if (!hasSqueezeStats && !ma200History.length) return '';

  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:8px;">
      📊 信号历史表现追踪
    </div>
    <div style="font-size:.72rem;color:#94A3B8;margin-bottom:4px;">
      轧空扫描 · ${squeezeStats.hold_days || 45}日持有回测
    </div>
    ${squeezeStatHtml}
    ${detailHtml}
    ${ma200Html}
    ${freeNote}
  </div>`;
}

// ── Block：十倍股雷达 ─────────────────────────────────────────────────
function blockTenx(tenxData, isPro) {
  if (!tenxData || !tenxData.candidates || tenxData.candidates.length === 0) return '';

  const all  = tenxData.candidates;
  const list = isPro ? all.slice(0, 6) : all.slice(0, 3);
  const scanDate = tenxData.scan_date || tenxData.generated_at?.slice(0, 10) || '';

  const SCORE_COLOR = s => s >= 8.5 ? '#22c55e' : s >= 7.0 ? '#3B82F6' : '#f59e0b';
  const SCORE_LABEL = s => s >= 8.5 ? '极强' : s >= 7.0 ? '买入' : '观察';

  const rows = list.map((c, i) => {
    const score    = typeof c.overall_score === 'number' ? c.overall_score.toFixed(1) : '—';
    const sc       = parseFloat(score) || 0;
    const color    = SCORE_COLOR(sc);
    const label    = SCORE_LABEL(sc);
    const industry = c.industry_cn || c.industry_profile || '';
    const reason   = (c.buy_reason || '').slice(0, 60) + ((c.buy_reason || '').length > 60 ? '…' : '');
    const smart    = Array.isArray(c.smart_money) && c.smart_money.length > 0
      ? `<span style="color:#f59e0b;font-size:.68rem;">🏦 ${c.smart_money.slice(0,2).join(', ')}</span>`
      : '';
    const cycle    = c.cycle_stage === 'bottom_recovery' ? '底部反转' :
                     c.cycle_stage === 'acceleration'    ? '加速成长' :
                     c.cycle_stage === 'deceleration'    ? '营收下滑' : '';
    const cycleHtml = cycle ? `<span style="color:#94a3b8;font-size:.68rem;margin-left:6px;">· ${cycle}</span>` : '';

    return `
    <div style="padding:10px 0;${i > 0 ? 'border-top:1px solid #1e2d42' : ''}">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:4px;">
        <div>
          <span style="font-size:.9rem;font-weight:700;color:#e2e8f0;">${c.ticker}</span>
          <span style="font-size:.72rem;color:#64748b;margin-left:6px;">${(c.name || '').slice(0,20)}</span>
        </div>
        <div style="text-align:right;">
          <span style="font-size:.9rem;font-weight:800;color:${color};">${score}</span>
          <span style="font-size:.65rem;color:${color};margin-left:3px;">${label}</span>
        </div>
      </div>
      <div style="font-size:.7rem;color:#64748b;margin-bottom:3px;">
        ${industry}${cycleHtml}
      </div>
      ${reason ? `<div style="font-size:.75rem;color:#94a3b8;line-height:1.4;">${reason}</div>` : ''}
      ${smart}
    </div>`;
  }).join('');

  const lockHtml = !isPro && all.length > 3 ? `
    <div style="margin-top:10px;padding:10px;background:#0D1626;border-radius:8px;text-align:center;">
      <div style="font-size:.75rem;color:#475569;margin-bottom:6px;">还有 ${all.length - 3} 只候选，升级查看完整评审</div>
      <a href="https://www.quantedgefund.com/#pricing"
         style="font-size:.8rem;color:#3B82F6;text-decoration:none;font-weight:600;">升级专业版 →</a>
    </div>` : '';

  const scanNote = scanDate ? `<span style="float:right;font-size:.68rem;font-weight:400;color:#475569;">扫描于 ${scanDate}</span>` : '';

  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">
      🚀 十倍股雷达 · 本周候选${scanNote}
    </div>
    ${rows}
    ${lockHtml}
  </div>`;
}

// ── CTA 按钮 ─────────────────────────────────────────────────────────
function blockCTA({ isPro, magicLink }) {
  if (isPro) {
    return `
    <a href="${magicLink}"
       style="display:block;text-align:center;padding:14px 28px;background:#3B82F6;color:#fff;
              text-decoration:none;border-radius:9px;font-weight:700;font-size:.95rem;margin-top:4px;">
      查看本周完整仪表盘 →
    </a>`;
  }
  return `
  <div style="margin-top:4px;">
    <a href="${magicLink}"
       style="display:block;text-align:center;padding:13px 28px;background:transparent;
              border:1px solid #3B82F6;color:#3B82F6;text-decoration:none;border-radius:9px;
              font-weight:600;font-size:.9rem;margin-bottom:10px;">
      查看本周制度摘要 →
    </a>
    <a href="https://www.quantedgefund.com/#pricing"
       style="display:block;text-align:center;padding:13px 28px;background:#3B82F6;color:#fff;
              text-decoration:none;border-radius:9px;font-weight:700;font-size:.9rem;">
      升级专业版，解锁完整持仓 →
    </a>
  </div>`;
}

// ── 完整邮件 HTML ─────────────────────────────────────────────────────
function buildWeeklyEmail({ tier, tierLabel, bodyHtml, weekStart, weekEnd, email }) {
  const badgeStyle = tier === 'pro'
    ? 'background:rgba(245,158,11,.12);color:#f59e0b;border:1px solid rgba(245,158,11,.3)'
    : 'background:rgba(59,130,246,.12);color:#3B82F6;border:1px solid rgba(59,130,246,.3)';

  return `<!DOCTYPE html>
<html lang="zh-Hans">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#0a0f1e;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
  <div style="max-width:520px;margin:0 auto;padding:32px 16px;">
    <div style="background:#0D1626;border:1px solid #1e293b;border-radius:14px;padding:36px 32px;">

      <!-- Header -->
      <div style="margin-bottom:6px;">
        <span style="font-size:1.25rem;font-weight:800;color:#e2e8f0;">Quant</span><span style="font-size:1.25rem;font-weight:800;color:#3B82F6;">Edge</span>
        <span style="margin-left:10px;font-size:.72rem;font-weight:600;padding:3px 9px;border-radius:20px;${badgeStyle}">${tierLabel}</span>
      </div>
      <div style="font-size:.8rem;color:#475569;margin-bottom:24px;">
        📊 周度复盘 · ${fmtDate(weekStart)} – ${fmtDate(weekEnd)}
      </div>

      ${bodyHtml}

      <!-- Footer -->
      <div style="margin-top:24px;padding-top:20px;border-top:1px solid #1e293b;color:#475569;font-size:.75rem;line-height:1.8;">
        此链接 24 小时内有效，可重复点击。<br>
        如非本人订阅，请忽略此邮件。
        <br><br>
        <a href="https://www.quantedgefund.com" style="color:#3B82F6;text-decoration:none;">quantedgefund.com</a>
        <br>
        如不想再收到此类邮件，请<a href="https://www.quantedgefund.com/api/unsubscribe?e=${btoa(email)}" style="color:#475569;">点击退订</a>。
      </div>
    </div>
  </div>
</body>
</html>`;
}

// ── 主处理函数 ────────────────────────────────────────────────────────
export async function onRequestPost(context) {
  const { request, env } = context;

  // 鉴权
  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!adminSecret || provided !== adminSecret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  // 读取周报摘要 + 聪明钱数据 + 市场情绪 + 信号追踪 + 十倍股
  const [summaryRaw, insiderRaw, congressRaw, smartPerfRaw, sentimentRaw, sigPerfRaw, tenxRaw] = await Promise.all([
    env.TIER1_KV.get('week:summary:latest'),
    env.TIER1_KV.get('tracker:insider:latest'),
    env.TIER1_KV.get('tracker:congress:latest'),
    env.TIER1_KV.get('tracker:smartmoney:weekly_perf'),
    env.TIER1_KV.get('tracker:sentiment:latest'),
    env.TIER1_KV.get('tracker:signal_perf:latest'),
    env.TIER1_KV.get('tracker:tenx:latest'),
  ]);
  if (!summaryRaw) {
    return Response.json({ ok: false, error: 'week:summary:latest not found in KV' }, { status: 404 });
  }
  const s         = JSON.parse(summaryRaw);
  const insider   = insiderRaw    ? JSON.parse(insiderRaw)    : [];
  const congress  = congressRaw   ? JSON.parse(congressRaw)   : [];
  const perfData  = smartPerfRaw  ? JSON.parse(smartPerfRaw)  : [];
  const sentiment = sentimentRaw  ? JSON.parse(sentimentRaw)  : null;
  const sigPerf   = sigPerfRaw    ? JSON.parse(sigPerfRaw)    : null;
  const tenxData  = tenxRaw       ? JSON.parse(tenxRaw)       : null;

  const origin   = new URL(request.url).origin;
  const fromAddr = env.RESEND_FROM || 'QuantEdge <noreply@resend.dev>';
  const TOKEN_TTL = 24 * 3600;
  const now       = Date.now();

  // 解析请求体，支持测试模式 { test_email, test_tier } 和精准投递 { targets }
  let body = {};
  try { body = await request.json(); } catch {}
  const testEmail = body.test_email || null;
  const testTier  = body.test_tier  || 'free';
  const targets   = Array.isArray(body.targets) && body.targets.length > 0
    ? new Set(body.targets.map(e => e.toLowerCase()))
    : null;

  // 列出用户（测试模式只发给指定邮箱）
  let cursor = null;
  const users = [];
  if (testEmail) {
    users.push({ email: testEmail, tier: testTier });
  } else {
    do {
      const listResp = await env.TIER1_KV.list({ prefix: 'user:', ...(cursor ? { cursor } : {}) });
      for (const key of listResp.keys) {
        const raw = await env.TIER1_KV.get(key.name);
        if (!raw) continue;
        try {
          const u = JSON.parse(raw);
          if (!u.email || u.email === 'test@example.com') continue;
          users.push({ email: u.email, tier: u.tier || 'free' });
        } catch {}
      }
      cursor = listResp.list_complete ? null : listResp.cursor;
    } while (cursor);
  }

  // 若指定了 targets，只保留目标用户（test_email 优先级更高，不受 targets 影响）
  const filteredUsers = (targets && !testEmail)
    ? users.filter(u => targets.has(u.email.toLowerCase()))
    : users;

  // 加载退订名单（KV prefix: unsubscribed:）
  const unsubKeys = await env.TIER1_KV.list({ prefix: 'unsubscribed:' });
  const unsubSet  = new Set(unsubKeys.keys.map(k => k.name.replace('unsubscribed:', '').toLowerCase()));

  // 过滤已退订用户
  const sendableUsers = filteredUsers.filter(u => !unsubSet.has(u.email.toLowerCase()));

  // 逐用户发送
  let sent = 0, failed = 0;
  const errors = [];
  let previewSavedFree = false, previewSavedPro = false;

  for (const user of sendableUsers) {
    const { email, tier } = user;
    const isPro     = tier === 'pro';
    const tierLabel = isPro ? '专业版' : '免费版';
    const page      = isPro ? 'tier2' : 'tier1';

    // 生成 24h magic token
    const token = crypto.randomUUID();
    await env.TIER1_KV.put(
      `token:${token}`,
      JSON.stringify({ email, expires: now + TOKEN_TTL * 1000, page }),
      { expirationTtl: TOKEN_TTL }
    );
    const magicLink = `${origin}/${page}?token=${token}`;

    // 组装邮件正文
    const regimeBlock = blockRegime({
      dominantRegime: s.dominant_regime,
      regimeSwitches: s.regime_switches,
      vixLow:         s.vix_low,
      vixHigh:        s.vix_high,
      vixLast:        s.vix_last,
      weekStart:      s.week_start,
      weekEnd:        s.week_end,
    });

    let bodyHtml;
    if (isPro) {
      bodyHtml = [
        regimeBlock,
        blockIBPaperMerged({ weeklyPerf: s.weekly_perf, ibReturns: s.ib_returns, tradingDays: s.trading_days, isPro: true }),
        blockTimelinePro({ regimeTimeline: s.regime_timeline }),
        blockStrategyPro({ top3Strategies: s.top3_strategies }),
        blockHoldingsPro({ top5End: s.top5_end }),
        blockTenx(tenxData, true),
        blockSentimentWeekly(sentiment),
        blockSmartMoneyPerf(perfData, true),
        blockSmartMoney(insider, congress, true),
        blockSignalPerformance(sigPerf, true),
        blockCTA({ isPro: true, magicLink }),
      ].join('\n');
    } else {
      bodyHtml = [
        regimeBlock,
        blockIBPaperMerged({ weeklyPerf: s.weekly_perf, ibReturns: s.ib_returns, tradingDays: s.trading_days, isPro: false }),
        blockSignalFree({ signalEvents: s.signal_events }),
        blockTenx(tenxData, false),
        blockSentimentWeekly(sentiment),
        blockSmartMoneyPerf(perfData, false),
        blockSmartMoney(insider, congress, false),
        blockSignalPerformance(sigPerf, false),
        blockCTA({ isPro: false, magicLink }),
      ].join('\n');
    }

    const html = buildWeeklyEmail({
      tier, tierLabel, bodyHtml,
      weekStart: s.week_start,
      weekEnd:   s.week_end,
      email,
    });

    const weekRange = `${fmtDate(s.week_start)}–${fmtDate(s.week_end)}`;
    const domLabel  = REGIME_LABEL[s.dominant_regime] || s.dominant_regime || '';
    const subj      = `QuantEdge 周度复盘 · ${weekRange}${domLabel ? ' | ' + domLabel : ''}`;

    // 存预览快照
    if (isPro && !previewSavedPro) {
      const previewHtml = html.replace(/\?token=[a-f0-9-]{36}/g, '?token=preview');
      env.TIER1_KV.put('preview:weekly:pro',  previewHtml, { expirationTtl: 8 * 86400 }).catch(() => {});
      previewSavedPro = true;
    } else if (!isPro && !previewSavedFree) {
      const previewHtml = html.replace(/\?token=[a-f0-9-]{36}/g, '?token=preview');
      env.TIER1_KV.put('preview:weekly:free', previewHtml, { expirationTtl: 8 * 86400 }).catch(() => {});
      previewSavedFree = true;
    }

    const resp = await fetch('https://api.resend.com/emails', {
      method:  'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${env.RESEND_API_KEY}` },
      body:    JSON.stringify({ from: fromAddr, to: email, subject: subj, html }),
    });

    if (resp.ok) {
      sent++;
    } else {
      failed++;
      const errText = await resp.text().catch(() => '');
      errors.push({ email, error: errText.slice(0, 100) });
      console.error(`Weekly email failed for ${email}:`, errText.slice(0, 200));
    }

    // 限速：Resend 每秒最多 2 请求
    await new Promise(r => setTimeout(r, 600));
  }

  // 记录发送历史
  try {
    const histKey = 'admin:send_history';
    const existing = (await env.TIER1_KV.get(histKey, { type: 'json' })) || [];
    const entry = {
      type: 'weekly',
      sent: sent,
      skipped: failed,
      date: new Date().toISOString().slice(0, 16).replace('T', ' '),
    };
    await env.TIER1_KV.put(histKey, JSON.stringify([entry, ...existing].slice(0, 20)));
  } catch {}

  return Response.json({ ok: true, total: sendableUsers.length, unsubscribed: filteredUsers.length - sendableUsers.length, sent, failed, errors });
}
