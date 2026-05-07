/**
 * POST /api/auth-send
 * Body: { email: "user@example.com", page?: "tier1" | "tier2", instant?: boolean }
 *
 * 验证邮箱 → 生成 Magic Link Token → 存入 KV → 通过 Resend 发送邮件
 * instant: true → 直接返回 session，不发邮件（首页快速登录）
 *
 * KV 绑定：TIER1_KV
 */
export async function onRequestPost(context) {
  const { request, env } = context;

  let body;
  try { body = await request.json(); } catch {
    return Response.json({ ok: false, error: 'invalid_json' }, { status: 400 });
  }

  const email = (body.email || '').trim().toLowerCase();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return Response.json({ ok: false, error: 'invalid_email' }, { status: 400 });
  }

  // 目标页面（白名单校验，防止 open redirect）
  const rawPage = (body.page || 'tier1').trim().toLowerCase();
  const page = /^[a-z0-9-]+$/.test(rawPage) ? rawPage : 'tier1';
  const isPro = page === 'tier2';

  // ── 快速登录模式（instant: true）：直接返回 session，不发邮件 ──
  if (body.instant) {
    const sessionToken = crypto.randomUUID();
    const SESSION_TTL  = 7 * 24 * 3600;

    // 注册用户（若未存在）
    const userKey = `user:${email}`;
    const existingUser = await env.TIER1_KV.get(userKey);
    if (!existingUser) {
      const regIp = request.headers.get('CF-Connecting-IP') || null;
      const regData = {
        email,
        registered: new Date().toISOString(),
        tier: 'free',
        ...(regIp ? { reg_ip: regIp } : {}),
        reg_page: body.reg_page || 'index',
      };
      await env.TIER1_KV.put(userKey, JSON.stringify(regData));
    }

    await env.TIER1_KV.put(
      `session:${sessionToken}`,
      JSON.stringify({ email, expires: Date.now() + SESSION_TTL * 1000 }),
      { expirationTtl: SESSION_TTL }
    );
    return Response.json(
      { ok: true, session: sessionToken },
      {
        headers: {
          'Set-Cookie': `tier1_session=${sessionToken}; HttpOnly; Secure; Path=/; Max-Age=${SESSION_TTL}; SameSite=Lax; Domain=quantedgefund.com`,
        },
      }
    );
  }

  // 限速：同一邮箱 5 分钟内只能发一次
  const rateLimitKey = `ratelimit:${email}`;
  const existing = await env.TIER1_KV.get(rateLimitKey);
  if (existing) {
    return Response.json({ ok: false, error: 'rate_limited' }, { status: 429 });
  }
  await env.TIER1_KV.put(rateLimitKey, '1', { expirationTtl: 300 });

  // 生成 Magic Link Token
  const token = crypto.randomUUID();
  const expires = Date.now() + 30 * 60 * 1000; // 30 分钟

  // 存入 KV
  await env.TIER1_KV.put(
    `token:${token}`,
    JSON.stringify({ email, expires, page }),
    { expirationTtl: 1800 }
  );

  // 注册用户（若未存在）
  const userKey = `user:${email}`;
  const existingUser = await env.TIER1_KV.get(userKey);
  const isNewUser = !existingUser;
  if (isNewUser) {
    const regData = { email, registered: new Date().toISOString(), tier: 'free' };
    const regIp = request.headers.get('CF-Connecting-IP') || null;
    if (regIp)                 regData.reg_ip            = regIp;
    if (body.reg_page)         regData.reg_page         = body.reg_page;
    if (body.reg_referrer)     regData.reg_referrer     = body.reg_referrer;
    if (body.reg_utm_source)   regData.reg_utm_source   = body.reg_utm_source;
    if (body.reg_utm_medium)   regData.reg_utm_medium   = body.reg_utm_medium;
    if (body.reg_utm_campaign) regData.reg_utm_campaign = body.reg_utm_campaign;
    await env.TIER1_KV.put(userKey, JSON.stringify(regData));
  }

  // 新用户注册通知管理员
  if (isNewUser) {
    const adminAddr = env.ADMIN_NOTIFY_EMAIL || 'herman426@qq.com';
    const fromAddr2 = env.RESEND_FROM || 'QuantEdge <noreply@quantedgefund.com>';
    const now = new Date().toISOString();
    const regIp2 = request.headers.get('CF-Connecting-IP') || null;
    try {
      await fetch('https://api.resend.com/emails', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${env.RESEND_API_KEY}` },
        body: JSON.stringify({
          from: fromAddr2, to: adminAddr,
          subject: `[QuantEdge] 🆕 新用户注册 · ${email}`,
          html: `<div style="font-family:-apple-system,sans-serif;padding:28px 32px;background:#0D1626;color:#F1F5F9;border-radius:12px;">
            <div style="font-size:1rem;font-weight:800;margin-bottom:16px;">Quant<span style="color:#3B82F6">Edge</span></div>
            <div style="font-size:1rem;font-weight:700;">${email}</div>
            <div style="color:#94A3B8;font-size:.82rem;margin-top:8px;">注册时间: ${now.replace('T',' ').slice(0,19)} UTC${regIp2 ? ' · IP: '+regIp2 : ''}</div>
          </div>`,
        }),
      });
    } catch (_) { /* 通知失败不影响主流程 */ }
  }

  // 构造 Magic Link
  const origin = new URL(request.url).origin;
  const magicLink = page === 'index'
    ? `${origin}/?token=${token}`
    : `${origin}/${page}?token=${token}`;
  const fromAddr = env.RESEND_FROM || 'QuantEdge <noreply@resend.dev>';
  const tierLabel = isPro ? '专业版仪表盘' : page === 'index' ? 'QuantEdge' : '免费版仪表盘';

  const resendResp = await fetch('https://api.resend.com/emails', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${env.RESEND_API_KEY}` },
    body: JSON.stringify({
      from: fromAddr, to: email,
      subject: `QuantEdge — 登录链接（${tierLabel}）`,
      html: `<div style="font-family:-apple-system,sans-serif;max-width:480px;margin:0 auto;padding:36px 32px;background:#0D1626;color:#F1F5F9;border-radius:12px;border:1px solid #1E2E45;">
        <div style="font-size:1.2rem;font-weight:800;margin-bottom:24px;">Quant<span style="color:#3B82F6">Edge</span></div>
        <h2 style="font-size:1.15rem;font-weight:700;margin-bottom:10px;">您的登录链接</h2>
        <p style="color:#CBD5E1;font-size:.9rem;line-height:1.6;margin-bottom:28px;">点击下方按钮即可登录，链接 30 分钟内有效。</p>
        <a href="${magicLink}" style="display:inline-block;padding:13px 28px;background:#3B82F6;color:#fff;text-decoration:none;border-radius:8px;font-weight:600;">登录仪表盘</a>
        <div style="margin-top:28px;padding-top:20px;border-top:1px solid #1E2E45;color:#64748B;font-size:.78rem;">如非本人操作，请忽略此邮件。</div>
      </div>`,
    }),
  });

  if (!resendResp.ok) {
    return Response.json({ ok: false, error: 'email_failed' }, { status: 500 });
  }
  return Response.json({ ok: true });
}
