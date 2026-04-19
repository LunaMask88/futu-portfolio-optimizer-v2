/**
 * GET /api/tracker/macro
 * 宏观事件日历（无 tier 门控）
 * KV key: signal:macro:latest
 */
export async function onRequestGet(context) {
  const { env } = context;

  const raw = await env.TIER1_KV.get('signal:macro:latest');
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
      'Cache-Control': 'public, max-age=3600',
      'Content-Type': 'application/json',
    },
  });
}
