// GET /api/health
// 健康检查：验证 KV 可读，返回系统状态

export async function onRequestGet(context) {
  const { env } = context;
  const t0 = Date.now();
  try {
    await env.TIER1_KV.get('__health__');
    return Response.json({
      ok:      true,
      ts:      new Date().toISOString(),
      latency: Date.now() - t0,
    }, {
      headers: { 'Cache-Control': 'no-store' },
    });
  } catch (e) {
    return Response.json({
      ok:    false,
      error: e.message,
      ts:    new Date().toISOString(),
    }, { status: 503, headers: { 'Cache-Control': 'no-store' } });
  }
}
