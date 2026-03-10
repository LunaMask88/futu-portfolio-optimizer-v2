/**
 * GET /api/tier2-data
 *
 * 检查 Session Cookie → 验证 tier='pro' → 返回 tier2 KV 完整持仓数据
 * 未认证返回 401，非 pro 用户返回 403。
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

  // 检查用户 tier
  const userRaw = await env.TIER1_KV.get(`user:${sessionData.email}`);
  const userData = userRaw ? JSON.parse(userRaw) : null;

  if (!userData || userData.tier !== 'pro') {
    return Response.json({ ok: false, error: 'upgrade_required' }, { status: 403 });
  }

  // 读取 tier2 完整持仓数据
  const signalRaw = await env.TIER1_KV.get('tier2:signal:latest');
  const signal = signalRaw ? JSON.parse(signalRaw) : null;

  return Response.json(
    { ok: true, email: sessionData.email, signal },
    { headers: { 'Cache-Control': 'no-store' } }
  );
}
