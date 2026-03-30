/**
 * GET /api/tracker/congress
 * 返回国会议员交易数据，按 Tier 限制条数
 */

export async function onRequestGet(context) {
  const { request, env } = context;

  const tier = await resolveTier(request, env);

  const all  = await env.TIER1_KV.get('tracker:congress:latest', { type: 'json' }) || [];
  const date = await env.TIER1_KV.get('tracker:congress:date') || '';

  const limits = { guest: 5, free: 25, pro: Infinity };
  const trades = all.slice(0, limits[tier] ?? 5);

  return Response.json({ ok: true, trades, total: all.length, lastUpdated: date, tier });
}

async function resolveTier(request, env) {
  const cookie  = request.headers.get('Cookie') || '';
  const session = cookie.match(/tier1_session=([^;]*)/)?.[1] || '';
  if (!session) return 'guest';
  try {
    const sd = await env.TIER1_KV.get(`session:${session}`, { type: 'json' });
    if (!sd || Date.now() > sd.expires) return 'guest';
    const user = await env.TIER1_KV.get(`user:${sd.email}`, { type: 'json' });
    return user?.tier || 'free';
  } catch { return 'guest'; }
}
