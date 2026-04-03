/**
 * POST /api/admin/delete-user
 * Body: { email }
 *
 * 彻底删除用户及其关联 KV 记录（nurture、unsubscribed）。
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

  const email = (body.email || '').trim().toLowerCase();
  if (!email) {
    return Response.json({ ok: false, error: 'missing_email' }, { status: 400 });
  }

  const keysToDelete = [
    `user:${email}`,
    `nurture:${email}`,
    `unsubscribed:${email}`,
  ];

  const deleted = [];
  for (const key of keysToDelete) {
    const exists = await env.TIER1_KV.get(key);
    if (exists !== null) {
      await env.TIER1_KV.delete(key);
      deleted.push(key);
    }
  }

  if (!deleted.includes(`user:${email}`)) {
    return Response.json({ ok: false, error: 'user_not_found' }, { status: 404 });
  }

  return Response.json({ ok: true, email, deleted_keys: deleted });
}
