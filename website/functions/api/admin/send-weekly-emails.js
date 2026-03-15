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

// ── Block：本周策略收益 vs SPY（Pro = 全表，Free = 仅制度集成+SPY）────
function blockWeeklyPerf({ weeklyPerf, tradingDays, isPro }) {
  if (!weeklyPerf || weeklyPerf.length === 0) return '';

  const spy    = weeklyPerf.find(p => p.name === 'SPY基准');
  const main   = weeklyPerf.find(p => p.name === '制度集成');
  const ibDays = weeklyPerf.length > 0 ? (weeklyPerf[0].days || tradingDays) : tradingDays;
  const daysNote = (ibDays && ibDays < 5)
    ? ` · ${ibDays}/${tradingDays || 5} 个交易日`
    : '';

  // 双列指标卡：制度集成 vs SPY
  let headerHtml = '';
  if (main && spy) {
    const mc  = main.return_pct >= 0 ? '#22c55e' : '#ef4444';
    const sc  = spy.return_pct  >= 0 ? '#22c55e' : '#ef4444';
    const ms  = (main.return_pct >= 0 ? '+' : '') + main.return_pct.toFixed(2) + '%';
    const ss  = (spy.return_pct  >= 0 ? '+' : '') + spy.return_pct.toFixed(2)  + '%';
    const alpha = main.return_pct - spy.return_pct;
    const ac  = alpha >= 0 ? '#22c55e' : '#ef4444';
    const as_ = (alpha >= 0 ? '+' : '') + alpha.toFixed(2) + '%';
    headerHtml = `
    <div style="display:flex;gap:10px;margin-bottom:14px;">
      <div style="flex:1;background:#0D1626;border:1px solid #1e293b;border-radius:8px;padding:10px;text-align:center;">
        <div style="font-size:.68rem;color:#64748b;margin-bottom:3px;">制度集成</div>
        <div style="font-size:1.3rem;font-weight:800;color:${mc};">${ms}</div>
      </div>
      <div style="flex:1;background:#0D1626;border:1px solid #1e293b;border-radius:8px;padding:10px;text-align:center;">
        <div style="font-size:.68rem;color:#64748b;margin-bottom:3px;">SPY 基准</div>
        <div style="font-size:1.3rem;font-weight:800;color:${sc};">${ss}</div>
      </div>
      <div style="flex:1;background:#0D1626;border:1px solid #1e293b;border-radius:8px;padding:10px;text-align:center;">
        <div style="font-size:.68rem;color:#64748b;margin-bottom:3px;">超额收益</div>
        <div style="font-size:1.3rem;font-weight:800;color:${ac};">${as_}</div>
      </div>
    </div>`;
  }

  // Free：只显示双列 + 升级提示
  if (!isPro) {
    if (!main && !spy) return '';
    return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">
      本周策略收益${daysNote}
    </div>
    ${headerHtml}
    <div style="font-size:.75rem;color:#475569;text-align:center;">
      升级专业版查看全部 10 个策略本周收益排名 →
    </div>
  </div>`;
  }

  // Pro：全榜
  const rows = weeklyPerf.map((p, i) => {
    const rc = p.return_pct >= 0 ? '#22c55e' : '#ef4444';
    const rs = (p.return_pct >= 0 ? '+' : '') + p.return_pct.toFixed(2) + '%';
    return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42' : ''}">
      <td style="padding:5px 0;color:#e2e8f0;font-size:.82rem;">${p.name}</td>
      <td style="padding:5px 0;text-align:right;font-weight:700;font-size:.85rem;color:${rc};">${rs}</td>
    </tr>`;
  }).join('');

  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">
      本周策略收益${daysNote}（IB Paper 实盘模拟）
    </div>
    ${headerHtml}
    <table style="width:100%;border-collapse:collapse;">${rows}</table>
  </div>`;
}

// ── Block：IB Paper 收益（Free = Top3 + 锁定提示，Pro = 全榜）────────
function blockIBPaper({ ibReturns, isPro }) {
  if (!ibReturns || ibReturns.length === 0) return '';

  const displayRows = isPro ? ibReturns : ibReturns.slice(0, 3);
  const rows = displayRows.map((p, i) => {
    const retColor = p.return_pct >= 0 ? '#22c55e' : '#ef4444';
    const retStr   = (p.return_pct >= 0 ? '+' : '') + p.return_pct.toFixed(2) + '%';
    return `<tr style="${i > 0 ? 'border-top:1px solid #1e2d42' : ''}">
      <td style="padding:6px 0;color:#e2e8f0;font-size:.83rem;">${isPro ? `#${i+1} ` : ''}${p.name}</td>
      <td style="padding:6px 0;text-align:right;font-weight:700;font-size:.88rem;color:${retColor};">${retStr}</td>
    </tr>`;
  }).join('');

  const lockedRows = !isPro ? `
    <tr style="border-top:1px solid #1e2d42">
      <td colspan="2" style="padding:10px 0;text-align:center;color:#475569;font-size:.78rem;">
        另有 ${ibReturns.length - 3} 个策略 · 升级专业版查看全部 →
      </td>
    </tr>` : '';

  const titleSuffix = isPro ? `（本周累计，自 ${ibReturns[0]?.name ? '' : ''}起始）` : ' Top 3';

  return `
  <div style="background:#0f172a;border:1px solid #1e293b;border-radius:10px;
              padding:16px 20px;margin-bottom:16px;">
    <div style="font-size:.7rem;font-weight:700;text-transform:uppercase;
                letter-spacing:.08em;color:#64748b;margin-bottom:10px;">
      IB Paper 模拟组合收益${titleSuffix}
    </div>
    <table style="width:100%;border-collapse:collapse;">
      ${rows}${lockedRows}
    </table>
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

  // 读取周报摘要
  const summaryRaw = await env.TIER1_KV.get('week:summary:latest');
  if (!summaryRaw) {
    return Response.json({ ok: false, error: 'week:summary:latest not found in KV' }, { status: 404 });
  }
  const s = JSON.parse(summaryRaw);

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

  // 分页加载退订名单（需 cursor 循环，上限 1000 条）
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

  // 逐用户发送
  let sent = 0, failed = 0;
  const errors = [];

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
        blockWeeklyPerf({ weeklyPerf: s.weekly_perf, tradingDays: s.trading_days, isPro: true }),
        blockTimelinePro({ regimeTimeline: s.regime_timeline }),
        blockStrategyPro({ top3Strategies: s.top3_strategies }),
        blockHoldingsPro({ top5End: s.top5_end }),
        blockIBPaper({ ibReturns: s.ib_returns, isPro: true }),
        blockCTA({ isPro: true, magicLink }),
      ].join('\n');
    } else {
      bodyHtml = [
        regimeBlock,
        blockWeeklyPerf({ weeklyPerf: s.weekly_perf, tradingDays: s.trading_days, isPro: false }),
        blockSignalFree({ signalEvents: s.signal_events }),
        blockIBPaper({ ibReturns: s.ib_returns, isPro: false }),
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
