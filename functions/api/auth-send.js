/**
 * POST /api/auth-send
 * Body: { email: "user@example.com", page?: "tier1" | "tier2" }
 *
 * 验证邮箱 → 生成 Magic Link Token → 存入 KV → 通过 Resend 发送邮件
 * page 参数决定 magic link 指向的页面（默认 tier1）。
 *
 * 环境变量（在 CF Pages Dashboard → Settings → Environment Variables 中设置）：
 *   RESEND_API_KEY  — Resend API Key（必填）
 *   RESEND_FROM     — 发件人地址，如 "QuantEdge <noreply@your-domain.com>"（必填）
 * KV 绑定：TIER1_KV
 */
export async function onRequestPost(context) {
  const { request, env } = context;

  let body;
  try {
    body = await request.json();
  } catch {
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

  // IP 限速：同一 IP 每小时最多 20 次请求（防止枚举爆破，对所有模式生效）
  const ip = request.headers.get('CF-Connecting-IP') || request.headers.get('X-Real-IP') || 'unknown';
  const ipKey   = `ratelimit_ip:${ip}`;
  const ipCount = parseInt(await env.TIER1_KV.get(ipKey) || '0');
  if (ipCount >= 20) {
    return Response.json({ ok: false, error: 'rate_limited' }, { status: 429 });
  }
  await env.TIER1_KV.put(ipKey, String(ipCount + 1), { expirationTtl: 3600 }); // 1 小时

  // ── 快速登录模式（instant: true）：直接返回 session，不发邮件，不消耗邮件限速 ──
  if (body.instant) {
    const sessionToken = crypto.randomUUID();
    const SESSION_TTL  = 30 * 24 * 3600;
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

  // 邮件限速：同一邮箱 5 分钟内只能发一次（instant 模式不受此限制）
  const rateLimitKey = `ratelimit:${email}`;
  const existing = await env.TIER1_KV.get(rateLimitKey);
  if (existing) {
    return Response.json({ ok: false, error: 'rate_limited' }, { status: 429 });
  }
  await env.TIER1_KV.put(rateLimitKey, '1', { expirationTtl: 300 }); // 5 分钟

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
    const adminAddr = env.ADMIN_NOTIFY_EMAIL || 'herman4326@qq.com';
    const fromAddr2 = env.RESEND_FROM || 'QuantEdge <noreply@quantarcfund.com>';
    const now = new Date().toISOString();
    if (adminAddr) try {
      await fetch('https://api.resend.com/emails', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${env.RESEND_API_KEY}` },
        body: JSON.stringify({
          from: fromAddr2,
          to:   adminAddr,
          subject: `[QuantEdge] 🆕 新用户注册 · ${email}`,
          html: `<div style="font-family:-apple-system,sans-serif;max-width:480px;margin:0 auto;
                      padding:28px 32px;background:#0D1626;color:#F1F5F9;border-radius:12px;
                      border:1px solid #1E2E45;">
            <div style="font-size:1rem;font-weight:800;margin-bottom:16px;">
              Quant<span style="color:#3B82F6">Edge</span>
              <span style="font-size:0.72rem;font-weight:400;color:#475569;margin-left:8px;">管理员通知</span>
            </div>
            <div style="background:#0C1A2C;border:1px solid #1E3A5F;border-left:4px solid #3B82F6;
                        border-radius:8px;padding:14px 18px;margin-bottom:16px;">
              <div style="font-size:0.7rem;font-weight:700;color:#3B82F6;margin-bottom:6px;">🆕 新用户注册</div>
              <div style="font-size:1rem;font-weight:700;color:#F1F5F9;">${email}</div>
            </div>
            <table style="width:100%;font-size:0.82rem;color:#94A3B8;border-collapse:collapse;">
              <tr><td style="padding:4px 0;color:#475569;">注册时间</td>
                  <td style="padding:4px 0;text-align:right;">${now.replace('T',' ').slice(0,19)} UTC</td></tr>
              <tr><td style="padding:4px 0;color:#475569;">初始 Tier</td>
                  <td style="padding:4px 0;text-align:right;">Free</td></tr>
              ${regIp ? `<tr><td style="padding:4px 0;color:#475569;">注册 IP</td>
                  <td style="padding:4px 0;text-align:right;">${regIp}</td></tr>` : ''}
              <tr><td style="padding:4px 0;color:#475569;">注册页</td>
                  <td style="padding:4px 0;text-align:right;">${body.reg_page || '-'}</td></tr>
              <tr><td style="padding:4px 0;color:#475569;">来源 Referrer</td>
                  <td style="padding:4px 0;text-align:right;word-break:break-all;">${body.reg_referrer || '直接访问'}</td></tr>
              ${body.reg_utm_source ? `<tr><td style="padding:4px 0;color:#475569;">UTM Source</td>
                  <td style="padding:4px 0;text-align:right;">${body.reg_utm_source}${body.reg_utm_medium ? ' / ' + body.reg_utm_medium : ''}${body.reg_utm_campaign ? ' / ' + body.reg_utm_campaign : ''}</td></tr>` : ''}
            </table>
          </div>`,
        }),
      });
    } catch (_) { /* 通知失败不影响主流程 */ }
  }

  // 构造 Magic Link（指向页面而非 API，防止 iOS Mail 预抓取消耗 token）
  const origin = new URL(request.url).origin;
  const magicLink = page === 'index'
    ? `${origin}/?token=${token}`
    : `${origin}/${page}?token=${token}`;
  const fromAddr = env.RESEND_FROM || 'QuantEdge <noreply@resend.dev>';

  // 邮件内容根据目标页面区分
  const tierLabel    = isPro ? '专业版仪表盘' : page === 'index' ? 'QuantEdge' : '免费版仪表盘';
  const tierDesc     = isPro
    ? '点击下方按钮，即可查看实时制度状态、完整每日仓位与调仓信号。'
    : page === 'index'
    ? '点击下方按钮，即可登录并查看您的仪表盘内容。'
    : '点击下方按钮，即可查看市场制度状态与月度前5大持仓摘要。';

  // 发送邮件（Resend）
  const resendResp = await fetch('https://api.resend.com/emails', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${(env.RESEND_API_KEY || '').trim()}`,
    },
    body: JSON.stringify({
      from:    fromAddr,
      to:      email,
      subject: `QuantEdge — 登录链接（${tierLabel}）`,
      html: `
        <div style="font-family:-apple-system,sans-serif;max-width:480px;margin:0 auto;
                    padding:36px 32px;background:#0D1626;color:#F1F5F9;border-radius:12px;
                    border:1px solid #1E2E45;">
          <div style="font-size:1.2rem;font-weight:800;margin-bottom:4px;">
            Quant<span style="color:#3B82F6">Edge</span>
          </div>
          <div style="color:#64748B;font-size:0.8rem;margin-bottom:28px;">${tierLabel}</div>
          <h2 style="font-size:1.15rem;font-weight:700;margin-bottom:10px;">您的登录链接</h2>
          <p style="color:#CBD5E1;font-size:0.9rem;line-height:1.6;margin-bottom:28px;">
            ${tierDesc}
          </p>
          <a href="${magicLink}"
             style="display:inline-block;padding:13px 28px;background:#3B82F6;color:#fff;
                    text-decoration:none;border-radius:8px;font-weight:600;font-size:0.95rem;">
            登录仪表盘
          </a>
          <div style="margin-top:28px;padding-top:20px;border-top:1px solid #1E2E45;
                      color:#64748B;font-size:0.78rem;line-height:1.7;">
            链接有效期 30 分钟，仅限单次使用。<br>
            如非本人操作，请忽略此邮件，您的账号不受影响。
          </div>
        </div>
      `,
    }),
  });

  if (!resendResp.ok) {
    const errText = await resendResp.text();
    console.error('Resend error:', resendResp.status, errText);
    return Response.json({ ok: false, error: 'email_failed' }, { status: 500 });
  }

  return Response.json({ ok: true });
}

