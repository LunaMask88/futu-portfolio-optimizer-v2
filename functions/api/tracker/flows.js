/**
 * GET /api/tracker/flows
 *
 * 返回跨资产资金流向数据（ETF 日频净流量 + CFTC COT 周频大户持仓）
 * KV key: tracker:flows:latest
 * 无 tier 门控 — 对所有用户开放（产品吸引力）
 */
export async function onRequestGet({ env }) {
  const data = await env.TIER1_KV.get('tracker:flows:latest', { type: 'json' });
  if (!data) {
    return Response.json({ ok: false, error: 'no_data' }, { status: 404 });
  }
  return Response.json(
    { ok: true, ...data },
    { headers: { 'Cache-Control': 'public, max-age=300' } },  // 5分钟浏览器缓存
  );
}
