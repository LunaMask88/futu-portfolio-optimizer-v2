/**
 * GET /api/tracker/guru
 * 返回 Guru 13F 持仓数据，按 Tier 限制每个基金显示的持仓数量
 */

export async function onRequestGet(context) {
  const { request, env } = context;

  const tier = await resolveTier(request, env);

  const all  = await env.TIER1_KV.get('tracker:guru:latest', { type: 'json' }) || [];
  const date = await env.TIER1_KV.get('tracker:guru:date') || '';

  // 持仓数量限制
  const holdingLimits = { guest: 3, free: 8, pro: 15 };
  const limit = holdingLimits[tier] ?? 3;

  const funds = all.map(g => ({
    ...g,
    holdings: (g.holdings || []).slice(0, limit),
  }));

  return Response.json({ ok: true, funds, lastUpdated: date, tier });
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
