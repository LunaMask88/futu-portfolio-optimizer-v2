/**
 * GET /api/tracker/sentiment
 * 返回市场情绪综合评分 (0-100) 及各分项指标
 * 无 tier 门控，所有用户可见
 */
export async function onRequestGet({ env }) {
  const data = await env.TIER1_KV.get('tracker:sentiment:latest', { type: 'json' });
  if (!data) {
    return Response.json({ ok: false, error: 'no_data' }, { status: 404 });
  }
  return Response.json(data, {
    headers: { 'Cache-Control': 'public, max-age=1800' },
  });
}
