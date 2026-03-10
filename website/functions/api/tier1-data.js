/**
 * GET /api/tier1-data
 *
 * 检查 Session Cookie → 返回 tier1 KV 数据（regime + top5）
 * 未认证返回 401。
 * KV 绑定：TIER1_KV
 */
function parseCookies(request) {
  const header  = request.headers.get('Cookie') || '';
  const cookies = {};
  for (const part of header.split(';')) {
    const idx = part.indexOf('=');
    if (idx < 0) continue;
    const k = part.slice(0, idx).trim();
    const v = part.slice(idx + 1).trim();
    if (k) cookies[k] = v;
  }
  return cookies;
}

export async function onRequestGet(context) {
  const { request, env } = context;

  const cookies = parseCookies(request);
  // 优先 Cookie，回退到 Authorization Bearer（手机 WKWebView 兜底）
  const sessionToken = cookies['tier1_session']
    || (request.headers.get('Authorization') || '').replace('Bearer ', '').trim() || null;

  if (!sessionToken) {
    return Response.json({ ok: false, error: 'not_authenticated' }, { status: 401 });
  }

  const sessionData = await env.TIER1_KV.get(`session:${sessionToken}`, { type: 'json' });

  if (!sessionData || Date.now() > sessionData.expires) {
    return Response.json({ ok: false, error: 'session_expired' }, { status: 401 });
  }

  // 并发读取 tier1 数据
  const [regimeRaw, top5Raw] = await Promise.all([
    env.TIER1_KV.get('tier1:regime:latest'),
    env.TIER1_KV.get('tier1:top5:latest'),
  ]);

  const regime = regimeRaw ? JSON.parse(regimeRaw) : null;
  const top5   = top5Raw   ? JSON.parse(top5Raw)   : null;

  return Response.json(
    { ok: true, email: sessionData.email, regime, top5 },
    { headers: { 'Cache-Control': 'no-store' } }
  );
}
