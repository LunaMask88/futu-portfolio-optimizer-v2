// GET /api/admin/send-history
// 返回最近 20 条群发记录（存储于 KV admin:send_history）

export async function onRequestGet(context) {
  const { request, env } = context;
  const token = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!env.ADMIN_SECRET || token !== env.ADMIN_SECRET) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }
  const history = (await env.TIER1_KV.get('admin:send_history', { type: 'json' })) || [];
  return Response.json({ ok: true, history });
}
