/**
 * POST /api/admin/set-daily-email
 * Body: { email, enabled: true|false }
 *
 * 控制某用户是否接收每日自动日报。
 * enabled=false 时写入 daily_email_opt_out=true，send-daily-emails 会跳过该用户。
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

  const email   = (body.email || '').trim().toLowerCase();
  const enabled = body.enabled !== false; // 默认 true

  if (!email) {
    return Response.json({ ok: false, error: 'missing_email' }, { status: 400 });
  }

  const key = `user:${email}`;
  const raw = await env.TIER1_KV.get(key);
  if (!raw) {
    return Response.json({ ok: false, error: 'user_not_found' }, { status: 404 });
  }

  const user = JSON.parse(raw);
  user.daily_email_opt_out = !enabled;
  user.admin_updated_at    = new Date().toISOString();

  await env.TIER1_KV.put(key, JSON.stringify(user));

  return Response.json({ ok: true, email, daily_email_enabled: enabled });
}
