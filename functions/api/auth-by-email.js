/**
 * POST /api/auth-by-email
 * Body: { email }
 *
 * 免邮件登录：输入邮箱直接建立 session。
 * - 若用户不存在，自动注册 free 账号
 * - 创建 7 天 session 并返回 token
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

  // 限速：同一 IP 每小时最多 30 次
  const ip = request.headers.get('CF-Connecting-IP') || request.headers.get('X-Real-IP') || 'unknown';
  const ipKey   = `ratelimit_ip:${ip}`;
  const ipCount = parseInt(await env.TIER1_KV.get(ipKey) || '0');
  if (ipCount >= 30) {
    return Response.json({ ok: false, error: 'rate_limited' }, { status: 429 });
  }
  await env.TIER1_KV.put(ipKey, String(ipCount + 1), { expirationTtl: 3600 });

  // 查找或自动注册用户
  const userKey = `user:${email}`;
  let user = await env.TIER1_KV.get(userKey, { type: 'json' });
  const isNewUser = !user;

  if (isNewUser) {
    user = { email, registered: new Date().toISOString(), tier: 'free' };
    await env.TIER1_KV.put(userKey, JSON.stringify(user));

    // 通知管理员（fire-and-forget）
    const adminAddr = env.ADMIN_NOTIFY_EMAIL || '';
    const fromAddr  = env.RESEND_FROM || 'QuantEdge <noreply@quantedgefund.com>';
    if (adminAddr && env.RESEND_API_KEY) {
      fetch('https://api.resend.com/emails', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${env.RESEND_API_KEY}` },
        body: JSON.stringify({
          from: fromAddr,
          to:   adminAddr,
          subject: `[QuantEdge] 🆕 新用户注册 · ${email}`,
          html: `<p>新用户通过追踪页免邮件登录注册：<strong>${email}</strong></p>`,
        }),
      }).catch(() => {});
    }
  }

  // 创建 session
  const sessionToken = crypto.randomUUID();
  const SESSION_TTL  = 7 * 24 * 3600; // 7 天
  await env.TIER1_KV.put(
    `session:${sessionToken}`,
    JSON.stringify({ email, expires: Date.now() + SESSION_TTL * 1000 }),
    { expirationTtl: SESSION_TTL }
  );

  return Response.json(
    { ok: true, session: sessionToken, tier: user.tier || 'free', isNewUser },
    {
      headers: {
        'Set-Cookie': `tier1_session=${sessionToken}; HttpOnly; Secure; Path=/; Max-Age=${SESSION_TTL}; SameSite=Lax; Domain=quantedgefund.com`,
      },
    }
  );
}
