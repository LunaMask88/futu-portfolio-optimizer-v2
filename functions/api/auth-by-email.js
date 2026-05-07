/**
 * POST /api/auth-login
 * Body: { email: "user@example.com" }
 *
 * 无需邮件验证——直接为该邮箱创建 Session 并返回 token。
 * 仅供主页登录弹窗使用（已知用户快速登录）。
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
      reg_page: 'index',
    };
    await env.TIER1_KV.put(userKey, JSON.stringify(regData));
  }

  // 创建 Session（7天）
  const sessionToken = crypto.randomUUID();
  const SESSION_TTL  = 7 * 24 * 3600;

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
