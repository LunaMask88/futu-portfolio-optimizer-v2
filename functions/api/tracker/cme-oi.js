/**
 * GET /api/tracker/cme-oi
 * CME 期货每日未平仓量（无 tier 门控）
 * KV key: tracker:cme_oi:latest
 */
export async function onRequestGet(context) {
  const { env } = context;

  const raw = await env.TIER1_KV.get('tracker:cme_oi:latest');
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
      'Cache-Control': 'public, max-age=1800',
      'Content-Type': 'application/json',
    },
  });
}
