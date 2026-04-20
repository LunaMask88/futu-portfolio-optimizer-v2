/**
 * GET /api/tracker/ma200-backtest
 * MA200 × 情绪矩阵历史回测统计（无 tier 门控）
 * KV key: signal:ma200:backtest
 */
export async function onRequestGet(context) {
  const { env } = context;

  const raw = await env.TIER1_KV.get('signal:ma200:backtest');
  if (!raw) {
    return Response.json({ ok: false, error: 'no data' }, { status: 404 });
  }

  let data;
  try {
    data = JSON.parse(raw);
  } catch {
    return Response.json({ ok: false, error: 'parse error' }, { status: 500 });
  }

  return Response.json({ ok: true, ...data }, {
    headers: {
      'Cache-Control': 'public, max-age=86400',
      'Content-Type': 'application/json',
    },
  });
}
