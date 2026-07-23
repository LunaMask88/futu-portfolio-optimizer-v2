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

  // 滑动窗口：session 剩余不足 3 天时自动续期 30 天
  const SESSION_TTL = 30 * 24 * 3600;
  const REFRESH_THRESHOLD = 3 * 24 * 3600 * 1000;
  let refreshedCookie = null;
  if (sessionData.expires - Date.now() < REFRESH_THRESHOLD) {
    const newExpires = Date.now() + SESSION_TTL * 1000;
    await env.TIER1_KV.put(
      `session:${sessionToken}`,
      JSON.stringify({ ...sessionData, expires: newExpires }),
      { expirationTtl: SESSION_TTL }
    );
    const host = (request.headers.get('Host') || '').replace(/^www\./, '');
    const cookieDomain = host.includes('quantedgefund') ? 'quantedgefund.com' : 'quantarcfund.com';
    refreshedCookie = `tier1_session=${sessionToken}; HttpOnly; Secure; Path=/; Max-Age=${SESSION_TTL}; SameSite=Lax; Domain=${cookieDomain}`;
  }

  // 检查用户 tier
  const userRaw = await env.TIER1_KV.get(`user:${sessionData.email}`);
  const userData = userRaw ? JSON.parse(userRaw) : null;

  if (!userData || userData.tier !== 'pro') {
    return Response.json({ ok: false, error: 'upgrade_required', had_trial: !!(userData?.had_trial) }, { status: 403 });
  }

  // 检查手动设置的到期时间，到期自动降级
  if (userData.pro_expires_at && Date.now() > new Date(userData.pro_expires_at).getTime()) {
    await env.TIER1_KV.put(`user:${sessionData.email}`, JSON.stringify({
      ...userData,
      tier: 'free',
      subscription_canceled_at: new Date().toISOString(),
    }));
    return Response.json({ ok: false, error: 'upgrade_required' }, { status: 403 });
  }

  // 读取 tier2 完整持仓数据 + HK 文件日期 + MA200 信号
  const [signalRaw, hkDateRaw, ma200Raw] = await Promise.all([
    env.TIER1_KV.get('tier2:signal:latest'),
    env.TIER1_KV.get('tier2:meta:hk_date'),
    env.TIER1_KV.get('signal:ma200:latest'),
  ]);
  const signal    = signalRaw  ? JSON.parse(signalRaw)  : null;
  const hkMeta    = hkDateRaw  ? JSON.parse(hkDateRaw)  : null;
  const hk_date   = hkMeta?.date || null;
  const ma200     = ma200Raw   ? JSON.parse(ma200Raw)   : null;

  const has_subscription = !!(userData.stripe_subscription_id && userData.stripe_customer_id);

  const headers = { 'Cache-Control': 'no-store' };
  if (refreshedCookie) headers['Set-Cookie'] = refreshedCookie;

  return Response.json(
    { ok: true, email: sessionData.email, signal, hk_date, has_subscription, had_trial: !!(userData.had_trial), ma200 },
    { headers }
  );
}
