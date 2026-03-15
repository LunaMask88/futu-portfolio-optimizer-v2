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
              color:#22C55E;margin-bottom:8px;">⚡ 制度切换通知</div>
  <div style="font-size:0.95rem;">
    <span style="color:#94A3B8;">${oldLabel}</span>
    <span style="color:#475569;margin:0 10px;">→</span>
    <span style="color:${newColor};font-weight:700;">${newLabel}</span>
  </div>
  <p style="color:#86EFAC;font-size:0.8rem;margin:8px 0 0;line-height:1.6;">
    系统已自动调整策略权重以应对新制度。
  </p>
</div>`;
}

/** Block B（Free）：制度摘要 + 软性升级提示 */
function blockFreeSummary(regime) {
  const key   = regime?.regime || 'neutral';
  const label = REGIME_LABELS[key] || key;
  const color = REGIME_COLOR[key]  || '#6366F1';
  const vix   = regime?.vix != null ? regime.vix.toFixed(1) : '—';
  return `
<div style="margin-bottom:16px;">
  <div style="font-size:0.7rem;font-weight:700;letter-spacing:1.5px;text-transform:uppercase;
              color:#475569;margin-bottom:8px;">今日制度状态</div>
  <div style="background:#121F35;border:1px solid #1E2E45;border-left:3px solid ${color};
              border-radius:8px;padding:14px 18px;margin-bottom:12px;">
    <span style="font-size:1.05rem;font-weight:700;color:${color};">${label}</span>
    <span style="margin-left:14px;font-size:0.85rem;color:#64748B;">VIX ${vix}</span>
  </div>
  <a href="https://www.quantedgefund.com/tier1"
     style="display:inline-block;padding:11px 22px;background:#3B82F6;color:#fff;
            text-decoration:none;border-radius:8px;font-weight:600;font-size:0.88rem;">
    查看免费仪表盘 →
  </a>
</div>
<div style="background:rgba(59,130,246,0.06);border:1px solid rgba(59,130,246,0.15);
            border-radius:8px;padding:14px 18px;margin-bottom:0;">
  <div style="font-size:0.78rem;font-weight:600;color:#3B82F6;margin-bottom:5px;">
    🔒 专业版今日已更新
  </div>
  <div style="font-size:0.78rem;color:#475569;line-height:1.6;">
    完整每日仓位 · 调仓信号 · 高股息复盘
  </div>
</div>`;
}

/** Block B（Pro）：完整信号 + 前3持仓 */
function blockProSummary(tier2) {
  const key      = tier2?.regime   || 'neutral';
  const label    = REGIME_LABELS[key] || key;
  const color    = REGIME_COLOR[key]  || '#6366F1';
  const signal   = SIGNAL_LABELS[tier2?.signal] || tier2?.signal || '—';
  const vix      = tier2?.vix      != null ? tier2.vix.toFixed(1)                 : '—';
  const volScale = tier2?.vol_scale != null ? (tier2.vol_scale * 100).toFixed(0) + '%' : '—';
  const top3     = Object.entries(tier2?.positions || {})
    .sort(([, a], [, b]) => b - a).slice(0, 3);

  return `
<div style="margin-bottom:16px;">
  <div style="font-size:0.8rem;font-weight:700;color:#F1F5F9;margin-bottom:12px;">${signal}</div>
  <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-bottom:14px;">
    <div style="background:#121F35;border:1px solid #1E2E45;border-left:3px solid ${color};
                border-radius:8px;padding:11px 13px;">
      <div style="font-size:0.62rem;color:#475569;margin-bottom:3px;letter-spacing:1px;">制度</div>
      <div style="font-size:0.82rem;font-weight:700;color:${color};">${label}</div>
    </div>
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;padding:11px 13px;">
      <div style="font-size:0.62rem;color:#475569;margin-bottom:3px;letter-spacing:1px;">VIX</div>
      <div style="font-size:0.82rem;font-weight:700;color:#F1F5F9;">${vix}</div>
    </div>
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;padding:11px 13px;">
      <div style="font-size:0.62rem;color:#475569;margin-bottom:3px;letter-spacing:1px;">波动缩放</div>
      <div style="font-size:0.82rem;font-weight:700;color:#F1F5F9;">${volScale}</div>
    </div>
  </div>
  ${top3.length ? `
  <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;
              padding:4px 14px;margin-bottom:14px;">
    ${top3.map(([t, w]) => `
    <div style="display:flex;justify-content:space-between;align-items:center;
                padding:8px 0;border-bottom:1px solid #1E2E45;">
      <span style="color:#CBD5E1;font-weight:600;font-size:0.88rem;">${t}</span>
      <span style="color:#10B981;font-weight:700;font-size:0.88rem;">${fmtPct(w)}</span>
    </div>`).join('')}
  </div>` : ''}
  <a href="https://www.quantedgefund.com/tier2"
     style="display:inline-block;padding:11px 22px;background:#3B82F6;color:#fff;
            text-decoration:none;border-radius:8px;font-weight:600;font-size:0.88rem;">
    查看完整仪表盘 →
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

/** 组装完整邮件 HTML */
function buildEmail({ tier, regime, tier2, regimeChange, nurtureDay, email }) {
  const isPro       = tier === 'pro' || tier === 'institutional';
  const today       = tier2?.run_date || regime?.date || new Date().toISOString().split('T')[0];
  const tierLabel   = isPro ? '专业版' : '免费版';
  const summaryBlock = isPro ? blockProSummary(tier2) : blockFreeSummary(regime);
  const alertBlock  = regimeChange
    ? blockRegimeAlert(regimeChange.old, regimeChange.new)
    : '';
  const nurtureBlock = (!isPro && nurtureDay) ? blockNurture(nurtureDay) : '';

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
    ${summaryBlock}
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
  const [regimeRaw, tier2Raw, regimeChangedRaw] = await Promise.all([
    env.TIER1_KV.get('tier1:regime:latest'),
    env.TIER1_KV.get('tier2:signal:latest'),
    env.TIER1_KV.get('meta:regime_changed_today'),
  ]);

  const regime       = regimeRaw        ? JSON.parse(regimeRaw)        : {};
  const tier2        = tier2Raw         ? JSON.parse(tier2Raw)         : {};
  const regimeChange = regimeChangedRaw ? JSON.parse(regimeChangedRaw) : null;
  const today        = tier2.run_date || regime.date || new Date().toISOString().split('T')[0];

  // regime_changed_today 只在当天有效（防止昨日标记影响今日）
  const activeRegimeChange = regimeChange?.date === today ? regimeChange : null;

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

  // 读取所有 Free 用户的 nurture 记录（并发）
  const freeUsers    = sendableUsers.filter(u => u.tier === 'free' || !u.tier);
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
  const fromAddr      = env.RESEND_FROM || 'QuantEdge <noreply@quantedgefund.com>';
  const emailPayloads = [];
  const nurtureUpdates = [];

  for (const user of sendableUsers) {
    if (!user.email) continue;
    const isPro   = user.tier === 'pro' || user.tier === 'institutional';
    const isFree  = !isPro;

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
      regimeChange: activeRegimeChange,
      nurtureDay,
      email:       user.email,
    });

    emailPayloads.push({ from: fromAddr, to: user.email, subject, html });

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

  // 批量发送（Resend batch，每批 100 封）
  let sent = 0, failed = 0;
  for (const batch of chunkArray(emailPayloads, 100)) {
    try {
      const resp = await fetch('https://api.resend.com/emails/batch', {
        method:  'POST',
        headers: {
          'Content-Type':  'application/json',
          'Authorization': `Bearer ${env.RESEND_API_KEY}`,
        },
        body: JSON.stringify(batch),
      });
      if (resp.ok) {
        sent += batch.length;
      } else {
        const errText = await resp.text();
        console.error(`[send-daily-emails] Resend error ${resp.status}: ${errText}`);
        failed += batch.length;
      }
    } catch (e) {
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
    date:           today,
    regime_change:  !!activeRegimeChange,
    nurture_sent:   nurtureUpdates.length,
    total_users:    sendableUsers.length,
    unsubscribed:   filteredUsers.length - sendableUsers.length,
  });
}
