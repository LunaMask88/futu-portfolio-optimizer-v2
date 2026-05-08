/**
 * POST /api/admin/set-tier
 * Body: { email, tier, expires_at?, notify? }
 *
 * 手动设置用户 tier（free/pro），可指定到期时间。
 * 当 free → pro 升级时，如果 notify !== false，自动发送 Pro 激活通知邮件。
 *
 * 环境变量：ADMIN_SECRET, RESEND_API_KEY, RESEND_FROM
 * KV 绑定：TIER1_KV
 */

// v3 2026-04-01
// ── 制度标签映射 ──────────────────────────────────────────────────────
const REGIME_LABEL = {
  bull: '🟢 牛市', bull_lv: '🟢 牛市低波动', bull_hv: '🟡 牛市高波动',
  neutral: '⚪ 中性', bear: '🔴 熊市', bear_lv: '🔴 熊市低波动', bear_hv: '🔴 熊市高波动',
};
const REGIME_COLOR = {
  bull: '#22c55e', bull_lv: '#22c55e', bull_hv: '#f59e0b',
  neutral: '#94a3b8', bear: '#ef4444', bear_lv: '#ef4444', bear_hv: '#ef4444',
};

// ── 续费感谢邮件 HTML ─────────────────────────────────────────────────
function buildRenewalThankYouEmail({ email, pro_expires_at, weekly }) {
  const expiryLine = pro_expires_at
    ? `有效期已延续至 <strong style="color:#f59e0b;">${pro_expires_at}</strong>`
    : `会员资格永久有效`;

  // 本周亮点卡（从 weekly summary 取制度 + 最佳策略收益）
  let highlightCard = '';
  if (weekly) {
    const regimeKey   = weekly.dominant_regime || '';
    const regimeText  = REGIME_LABEL[regimeKey] || regimeKey || '—';
    const regimeColor = REGIME_COLOR[regimeKey] || '#94a3b8';
    const perf        = (weekly.weekly_perf || []).filter(p => p.name !== 'SPY基准');
    const best        = perf.reduce((a, b) => ((b.return_pct ?? -Infinity) > (a?.return_pct ?? -Infinity) ? b : a), null);
    const spyRet      = (weekly.weekly_perf || []).find(p => p.name === 'SPY基准')?.return_pct ?? null;
    const bestLine    = best
      ? `<div style="margin-top:10px;font-size:.85rem;color:#94a3b8;">
           本周最强策略：<strong style="color:#f1f5f9;">${best.name}</strong>
           <span style="color:${best.return_pct >= 0 ? '#10b981' : '#ef4444'};font-weight:700;margin-left:6px;">
             ${best.return_pct >= 0 ? '+' : ''}${best.return_pct?.toFixed(2)}%
           </span>
           ${spyRet !== null ? `<span style="color:#64748b;font-size:.78rem;margin-left:4px;">vs SPY ${spyRet >= 0 ? '+' : ''}${spyRet?.toFixed(2)}%</span>` : ''}
         </div>`
      : '';
    highlightCard = `
    <div style="background:#0a1628;border:1px solid #1e2e45;border-left:4px solid #22c55e;
                border-radius:8px;padding:16px 20px;margin-bottom:24px;">
      <div style="font-size:.68rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;
                  color:#64748b;margin-bottom:10px;">本周市场快讯</div>
      <div style="font-size:.92rem;">
        当前制度：<strong style="color:${regimeColor};">${regimeText}</strong>
      </div>
      ${bestLine}
    </div>`;
  }

  return `<!DOCTYPE html>
<html lang="zh-Hant">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#0a0f1a;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0">
<tr><td align="center" style="padding:40px 16px;">
<table width="100%" style="max-width:560px;">

  <!-- Header -->
  <tr><td style="background:#0f172a;border:1px solid #1e293b;border-radius:12px 12px 0 0;
                  padding:28px 32px;text-align:center;">
    <div style="font-size:.7rem;font-weight:700;letter-spacing:3px;text-transform:uppercase;
                color:#64748b;margin-bottom:10px;">QUANTEDGE</div>
    <div style="font-size:1.6rem;font-weight:700;color:#fff;letter-spacing:-.02em;">
      续费成功，感谢信任 ✦
    </div>
    <div style="margin-top:8px;font-size:.82rem;color:#94a3b8;">${expiryLine}</div>
  </td></tr>

  <!-- Body -->
  <tr><td style="background:#0f172a;border:1px solid #1e293b;border-top:none;
                  border-radius:0 0 12px 12px;padding:24px 32px;">

    <p style="color:#cbd5e1;font-size:.95rem;line-height:1.7;margin:0 0 20px;">
      感谢您续费 QuantEdge Pro 会员，您的支持是我们持续研究的最大动力。
    </p>

    ${highlightCard}

    <!-- CTA -->
    <div style="text-align:center;margin-bottom:28px;">
      <a href="https://www.quantedgefund.com/tier2.html"
         style="display:inline-block;background:linear-gradient(135deg,#22c55e,#16a34a);
                color:#fff;font-size:.9rem;font-weight:700;padding:14px 36px;
                border-radius:8px;text-decoration:none;letter-spacing:.03em;">
        查看本周完整周报 →
      </a>
    </div>

    <p style="color:#475569;font-size:.82rem;line-height:1.6;margin:0;text-align:center;">
      如有任何问题，直接回复此邮件即可。
    </p>

  </td></tr>

  <!-- Footer -->
  <tr><td style="padding:20px 0;text-align:center;">
    <div style="font-size:.72rem;color:#334155;">QuantEdge · 量化策略研究</div>
    <div style="margin-top:6px;">
      <a href="https://www.quantedgefund.com/unsubscribe?email=${encodeURIComponent(email)}"
         style="font-size:.72rem;color:#475569;text-decoration:none;">退订邮件</a>
    </div>
  </td></tr>

</table>
</td></tr>
</table>
</body>
</html>`;
}

// ── Pro 激活通知邮件 HTML ──────────────────────────────────────────────
function buildProWelcomeEmail({ email, pro_expires_at }) {
  const expiryLine = pro_expires_at
    ? `<div style="margin-top:8px;font-size:.82rem;color:#94a3b8;">
         有效期至 <strong style="color:#f59e0b;">${pro_expires_at}</strong>
       </div>`
    : `<div style="margin-top:8px;font-size:.82rem;color:#94a3b8;">永久有效</div>`;

  return `<!DOCTYPE html>
<html lang="zh-Hant">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#0a0f1a;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0">
<tr><td align="center" style="padding:40px 16px;">
<table width="100%" style="max-width:560px;">

  <!-- Header -->
  <tr><td style="background:#0f172a;border:1px solid #1e293b;border-radius:12px 12px 0 0;
                  padding:28px 32px;text-align:center;">
    <div style="font-size:.7rem;font-weight:700;letter-spacing:3px;text-transform:uppercase;
                color:#64748b;margin-bottom:10px;">QUANTEDGE</div>
    <div style="font-size:1.6rem;font-weight:700;color:#fff;letter-spacing:-.02em;">
      Pro 会员已激活 ✦
    </div>
    ${expiryLine}
  </td></tr>

  <!-- Body -->
  <tr><td style="background:#0f172a;border:1px solid #1e293b;border-top:none;
                  border-radius:0 0 12px 12px;padding:24px 32px;">

    <p style="color:#cbd5e1;font-size:.95rem;line-height:1.7;margin:0 0 20px;">
      您的 Pro 权限已开通，现在可以访问完整的量化策略内容。
    </p>

    <!-- 权益列表 -->
    <div style="background:#0a0f1a;border:1px solid #1e293b;border-radius:10px;
                padding:20px 24px;margin-bottom:24px;">
      <div style="font-size:.7rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;
                  color:#64748b;margin-bottom:16px;">Pro 专属权益</div>

      ${[
        ['📊 每日策略日报', '完整持仓权重 + 调仓信号，每个交易日发送'],
        ['📋 调仓参考清单', '按您的资金生成可直接操作的建仓清单'],
        ['📈 每周深度复盘', '制度时间线 · 策略权重变化 · IB Paper 绩效'],
        ['⚡ 制度切换预警', '市场制度改变时第一时间通知'],
      ].map(([title, desc]) => `
      <div style="display:flex;align-items:flex-start;gap:12px;margin-bottom:14px;">
        <div style="font-size:.92rem;min-width:130px;color:#e2e8f0;font-weight:600;">${title}</div>
        <div style="font-size:.85rem;color:#64748b;line-height:1.5;">${desc}</div>
      </div>`).join('')}
    </div>

    <!-- CTA -->
    <div style="text-align:center;margin-bottom:28px;">
      <a href="https://www.quantedgefund.com/tier2.html"
         style="display:inline-block;background:linear-gradient(135deg,#6366f1,#8b5cf6);
                color:#fff;font-size:.9rem;font-weight:700;padding:14px 36px;
                border-radius:8px;text-decoration:none;letter-spacing:.03em;">
        进入 Pro 看板 →
      </a>
    </div>

    <p style="color:#475569;font-size:.82rem;line-height:1.6;margin:0;text-align:center;">
      如有任何问题，直接回复此邮件即可。
    </p>

  </td></tr>

  <!-- Footer -->
  <tr><td style="padding:20px 0;text-align:center;">
    <div style="font-size:.72rem;color:#334155;">
      QuantEdge · 量化策略研究
    </div>
    <div style="margin-top:6px;">
      <a href="https://www.quantedgefund.com/unsubscribe?email=${encodeURIComponent(email)}"
         style="font-size:.72rem;color:#475569;text-decoration:none;">退订邮件</a>
    </div>
  </td></tr>

</table>
</td></tr>
</table>
</body>
</html>`;
}

export async function onRequestPost(context) {
  const { request, env } = context;

  // ── 鉴权 ──────────────────────────────────────────────────────
  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!adminSecret || provided !== adminSecret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  // ── 解析请求 ──────────────────────────────────────────────────
  let body;
  try { body = await request.json(); } catch {
    return Response.json({ ok: false, error: 'invalid_json' }, { status: 400 });
  }

  const email      = (body.email || '').trim().toLowerCase();
  const tier       = body.tier === 'pro' ? 'pro' : 'free';
  // expires_at 三种情况：传了日期 = 用该日期；传了 null = 永久；没传 = 保留现有值
  const expires_at_provided = 'expires_at' in body;
  const expires_at = expires_at_provided ? (body.expires_at || null) : undefined;
  const notify     = body.notify !== false; // 默认 true

  if (!email) {
    return Response.json({ ok: false, error: 'missing_email' }, { status: 400 });
  }

  // ── 读取 / 创建用户记录 ───────────────────────────────────────
  const key    = `user:${email}`;
  const raw    = await env.TIER1_KV.get(key);
  const user   = raw ? JSON.parse(raw) : { email, registered: new Date().toISOString() };

  const prevTier = user.tier || 'free';

  const update = {
    ...user,
    tier,
    pro_expires_at:           tier === 'pro' ? (expires_at !== undefined ? expires_at : (user.pro_expires_at || null)) : null,
    manually_set_by_admin:    true,
    admin_updated_at:         new Date().toISOString(),
  };

  if (tier === 'pro') {
    update.upgraded_at = update.upgraded_at || new Date().toISOString();
    update.subscription_canceled_at = null;
  } else {
    update.subscription_canceled_at = new Date().toISOString();
  }

  await env.TIER1_KV.put(key, JSON.stringify(update));

  // ── 发送通知邮件（tier 为 pro 且 notify=true 时发送）────────────
  let email_sent = false;
  let email_error = null;

  if (tier === 'pro' && notify) {
    if (!env.RESEND_API_KEY) {
      email_error = 'RESEND_API_KEY not set';
    } else {
      const fromAddr = env.RESEND_FROM || 'QuantEdge <noreply@resend.dev>';
      let html, subject;

      if (prevTier === 'pro') {
        // 续费：发感谢邮件 + 本周亮点
        const weekly = await env.TIER1_KV.get('week:summary:latest', { type: 'json' }).catch(() => null);
        html    = buildRenewalThankYouEmail({ email, pro_expires_at: update.pro_expires_at, weekly });
        subject = '续费成功！感谢您对 QuantEdge 的支持 ✦';
      } else {
        // 新激活：发 Pro 激活欢迎邮件
        html    = buildProWelcomeEmail({ email, pro_expires_at: update.pro_expires_at });
        subject = '您的 QuantEdge Pro 已激活 ✦';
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
          email_sent = true;
        } else {
          email_error = `Resend ${resp.status}: ${await resp.text()}`;
        }
      } catch (e) {
        email_error = e.message;
      }
    }
  }

  return Response.json({
    ok: true,
    email,
    tier,
    prev_tier:      prevTier,
    email_type:     tier === 'pro' ? (prevTier === 'pro' ? 'renewal' : 'activation') : 'none',
    pro_expires_at: update.pro_expires_at,
    email_sent,
    email_error,
    _v: 4,
  });
}
