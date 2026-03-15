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
    const wasPro = !!(userData?.subscription_canceled_at || userData?.had_trial);
    return Response.json({ ok: false, error: 'upgrade_required', had_trial: !!(userData?.had_trial), was_pro: wasPro }, { status: 403 });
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

  // 读取 tier2 完整持仓数据 + HK 文件日期
  const [signalRaw, hkDateRaw] = await Promise.all([
    env.TIER1_KV.get('tier2:signal:latest'),
    env.TIER1_KV.get('tier2:meta:hk_date'),
  ]);
  // Python json.dumps 默认 allow_nan=True 会写出字面量 NaN/Infinity，
  // 不符合 JSON 规范，JS JSON.parse 会 throw。先替换为 null。
  function safeJsonParse(raw) {
    if (!raw) return null;
    try {
      return JSON.parse(raw);
    } catch {
      const fixed = raw.replace(/\bNaN\b/g, 'null').replace(/-Infinity\b/g, 'null').replace(/\bInfinity\b/g, 'null');
      return JSON.parse(fixed);
    }
  }
  const signal  = safeJsonParse(signalRaw);
  const hkMeta  = safeJsonParse(hkDateRaw);
  const hk_date = hkMeta?.date || null;

  // 数据新鲜度检查：超过 36 小时未更新则提示数据过时
  // 36h 而非 24h 是为了兼容周末（美股不开市，脚本不运行）
  if (signal?.run_date) {
    const runMs    = new Date(signal.run_date).getTime();
    const hoursOld = (Date.now() - runMs) / 3_600_000;
    if (hoursOld > 36) {
      return Response.json(
        { ok: false, error: 'data_stale', hours_old: Math.floor(hoursOld) },
        { status: 503, headers: { 'Cache-Control': 'no-store' } }
      );
    }
  }

  const has_subscription = !!(userData.stripe_subscription_id && userData.stripe_customer_id);

  return Response.json(
    { ok: true, email: sessionData.email, signal, hk_date, has_subscription, had_trial: !!(userData.had_trial) },
    { headers: { 'Cache-Control': 'no-store' } }
  );
}
