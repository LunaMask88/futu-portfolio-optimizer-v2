/**
 * GET /api/tracker/ma200-signal
 * 返回 S&P500 MA200 入场信号（公开数据，无需登录）
 */
export async function onRequestGet(context) {
  const { env } = context;
  try {
    const raw = await env.TIER1_KV.get('signal:ma200:latest');
    const signal = raw ? JSON.parse(raw) : null;
    return Response.json({ ok: true, signal });
  } catch (e) {
    return Response.json({ ok: false, error: e.message }, { status: 500 });
  }
}
