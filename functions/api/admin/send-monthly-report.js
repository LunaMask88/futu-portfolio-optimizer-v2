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

function buildEmail({ magicLink, monthLabel, monthReturns, ytdReturns,
                      regimeSummary, spyMonthRet, spyYtdRet, runDate, email }) {
  const today = runDate || new Date().toISOString().split('T')[0];

  // 策略排行（按月收益降序，排除 SPY 和高股息低波动）
  const ranked = Object.entries(monthReturns)
    .filter(([k]) => k !== 'SPY基准' && k !== '高股息低波动')
    .sort(([, a], [, b]) => (b ?? -Infinity) - (a ?? -Infinity));

  // 亮点 / 暗点
  const { highlights, lowlights } = buildHighlights({ monthReturns, spyMonthRet, regimeSummary });

  // 计算超额收益
  const alpha = spyMonthRet != null && monthReturns['制度集成'] != null
    ? monthReturns['制度集成'] - spyMonthRet : null;

  const regimeKey   = regimeSummary?.dominant_regime || 'neutral';
  const regimeLabel = REGIME_LABELS[regimeKey] || regimeKey;
  const regimeColor = REGIME_COLOR[regimeKey]  || '#6366F1';

  // 月收益行
  const tableRows = ranked.map(([name, ret]) => {
    const ytd  = ytdReturns[name];
    const color = ret == null ? '#475569' : ret >= 0 ? '#10B981' : '#EF4444';
    const ytdColor = ytd == null ? '#475569' : ytd >= 0 ? '#10B981' : '#EF4444';
    return `
    <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
      <td style="padding:8px 10px;color:#CBD5E1;font-size:0.8rem;">${name}</td>
      <td style="padding:8px 10px;text-align:right;color:${color};font-weight:700;font-size:0.82rem;">${fmtPct(ret)}</td>
      <td style="padding:8px 10px;text-align:right;color:${ytdColor};font-size:0.8rem;">${fmtPct(ytd)}</td>
    </tr>`;
  }).join('');

  // SPY 行
  const spyColor    = spyMonthRet  == null ? '#475569' : spyMonthRet  >= 0 ? '#64748B' : '#EF4444';
  const spyYtdColor = spyYtdRet == null ? '#475569' : spyYtdRet >= 0 ? '#64748B' : '#EF4444';
  const spyRow = `
    <tr>
      <td style="padding:8px 10px;color:#64748B;font-size:0.8rem;">SPY 基准</td>
      <td style="padding:8px 10px;text-align:right;color:${spyColor};font-size:0.82rem;">${fmtPct(spyMonthRet)}</td>
      <td style="padding:8px 10px;text-align:right;color:${spyYtdColor};font-size:0.8rem;">${fmtPct(spyYtdRet)}</td>
    </tr>`;

  // 超额收益卡（仅在有数据时显示）
  const alphaBlock = alpha != null ? `
    <div style="background:#0C1A0C;border:1px solid #166534;border-left:4px solid #22C55E;
                border-radius:8px;padding:12px 18px;margin-bottom:18px;">
      <span style="font-size:0.72rem;color:#22C55E;font-weight:700;">制度集成本月超额 SPY：</span>
      <span style="font-size:1rem;font-weight:800;color:${alpha >= 0 ? '#10B981' : '#EF4444'};margin-left:8px;">
        ${fmtPct(alpha)} ppt
      </span>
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
        策略实盘收益
      </div>
      <table style="width:100%;border-collapse:collapse;">
        <thead>
          <tr style="border-bottom:1px solid #1E2E45;background:rgba(255,255,255,.02);">
            <th style="text-align:left;padding:8px 10px;color:#475569;
                       font-size:0.68rem;font-weight:500;">策略</th>
            <th style="text-align:right;padding:8px 10px;color:#475569;
                       font-size:0.68rem;font-weight:500;">本月</th>
            <th style="text-align:right;padding:8px 10px;color:#475569;
                       font-size:0.68rem;font-weight:500;">YTD</th>
          </tr>
        </thead>
        <tbody>
          ${tableRows}
          ${spyRow}
        </tbody>
      </table>
    </div>

    <!-- 制度回顾 -->
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;
                padding:14px 18px;margin-bottom:22px;">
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

  // 并发读取 KV 数据
  const [ibStateRaw, tier2Raw, weekSummaryRaw] = await Promise.all([
    env.TIER1_KV.get('ib:paper:state'),
    env.TIER1_KV.get('tier2:signal:latest'),
    env.TIER1_KV.get('week:summary:latest'),
  ]);

  const ibState    = safeJsonParse(ibStateRaw);
  const tier2      = safeJsonParse(tier2Raw)   || {};
  const weekSummary = safeJsonParse(weekSummaryRaw) || {};

  // 计算各组合月度收益 + YTD
  const monthReturns = {};
  const ytdReturns   = {};
  const portfolios   = ibState?.portfolios || {};

  for (const [name, pdata] of Object.entries(portfolios)) {
    const navHist = pdata?.nav_history || [];
    monthReturns[name] = calcMonthReturn(navHist, reportYear, reportMonth);
    ytdReturns[name]   = calcYTDReturn(navHist, reportYear);
  }

  // SPY：从 tier2 signal 的 spy_monthly_ret 字段读，或从 nav_history 计算
  const spyNavHist = ibState?.spy_nav_history || portfolios['SPY基准']?.nav_history || [];
  const spyMonthRet = calcMonthReturn(spyNavHist, reportYear, reportMonth);
  const spyYtdRet   = calcYTDReturn(spyNavHist, reportYear);

  // 制度摘要（从 week:summary 或 tier2 signal 提取）
  const regimeSummary = {
    dominant_regime:  weekSummary.dominant_regime || tier2.regime || 'neutral',
    regime_switches:  weekSummary.regime_switches ?? null,
    signal_events:    weekSummary.signal_events   || [],
    vix_last:         weekSummary.vix_last || tier2.vix?.toFixed(1) || null,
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
      magicLink, monthLabel, monthReturns, ytdReturns,
      regimeSummary, spyMonthRet, spyYtdRet, runDate: today,
      email,
    });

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

  return Response.json({
    ok: true, sent, failed,
    total: users.length,
    unsubscribed: proUsers.length - users.length,
    month: monthLabel,
    ...(errors.length ? { errors } : {}),
  });
}
