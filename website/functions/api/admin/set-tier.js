/**
 * POST /api/admin/set-tier
 * Body: { email, tier, expires_at? }
 *
 * 手动设置用户 tier（free/pro），可指定到期时间。
 * 需要 Authorization: Bearer {ADMIN_SECRET}
 *
 * 环境变量：ADMIN_SECRET
 * KV 绑定：TIER1_KV
 */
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
  const expires_at = body.expires_at || null; // ISO 字符串，如 "2026-06-01" 或 null 表示永久

  if (!email) {
    return Response.json({ ok: false, error: 'missing_email' }, { status: 400 });
  }

  // ── 读取 / 创建用户记录 ───────────────────────────────────────
  const key    = `user:${email}`;
  const raw    = await env.TIER1_KV.get(key);
  const user   = raw ? JSON.parse(raw) : { email, registered: new Date().toISOString() };

  const update = {
    ...user,
    tier,
    pro_expires_at:           tier === 'pro' ? (expires_at || null) : null,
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

  return Response.json({
    ok: true,
    email,
    tier,
    pro_expires_at: update.pro_expires_at,
  });
}
