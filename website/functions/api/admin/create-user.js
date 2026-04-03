/**
 * POST /api/admin/create-user
 * Body: { email, tier?, expires_at? }
 *
 * 手动创建新用户，若已存在则返回错误。
 * 需要 Authorization: Bearer {ADMIN_SECRET}
 */
export async function onRequestPost(context) {
  const { request, env } = context;

  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!adminSecret || provided !== adminSecret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  let body;
  try { body = await request.json(); } catch {
    return Response.json({ ok: false, error: 'invalid_json' }, { status: 400 });
  }

  const email      = (body.email || '').trim().toLowerCase();
  const tier       = body.tier === 'pro' ? 'pro' : 'free';
  const expires_at = body.expires_at || null;

  // 邮箱格式校验
  if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return Response.json({ ok: false, error: 'invalid_email' }, { status: 400 });
  }

  const key = `user:${email}`;

  // 检查是否已存在
  const existing = await env.TIER1_KV.get(key);
  if (existing) {
    return Response.json({ ok: false, error: 'already_exists' }, { status: 409 });
  }

  const now  = new Date().toISOString();
  const user = {
    email,
    tier,
    registered:            now,
    pro_expires_at:        tier === 'pro' ? (expires_at || null) : null,
    upgraded_at:           tier === 'pro' ? now : null,
    manually_set_by_admin: true,
    admin_updated_at:      now,
    reg_source:            'admin',
  };

  await env.TIER1_KV.put(key, JSON.stringify(user));

  return Response.json({ ok: true, email, tier, pro_expires_at: user.pro_expires_at });
}
