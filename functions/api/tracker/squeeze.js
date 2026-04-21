/**
 * GET /api/tracker/squeeze
 *
 * 返回 Short Squeeze 扫描结果（tracker:squeeze:latest）
 * tier 分级：
 *   guest (未登录) → 401
 *   free           → 前 5 条 + tier:'free'
 *   pro            → 全部 20 条 + tier:'pro'
 */

function parseCookies(request) {
  const cookies = {};
  for (const part of (request.headers.get('Cookie') || '').split(';')) {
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

  // ── Session 验证 ─────────────────────────────────────────────
  const cookies = parseCookies(request);
  const token   =
    cookies['tier1_session'] ||
    (request.headers.get('Authorization') || '').replace('Bearer ', '').trim() ||
    null;

  if (!token) {
    return Response.json({ ok: false, error: 'not_authenticated' }, { status: 401 });
  }

  const session = await env.TIER1_KV.get(`session:${token}`, { type: 'json' });
  if (!session || Date.now() > session.expires) {
    return Response.json({ ok: false, error: 'session_expired' }, { status: 401 });
  }

  const userRaw = await env.TIER1_KV.get(`user:${session.email}`);
  const user    = userRaw ? JSON.parse(userRaw) : null;
  const tier    = user?.tier || 'free';

  // ── 读取 KV ─────────────────────────────────────────────────
  const raw = await env.TIER1_KV.get('tracker:squeeze:latest', { type: 'json' });
  if (!raw) {
    return Response.json({ ok: false, error: 'no_data' }, { status: 404 });
  }

  // ── Tier 分级 ────────────────────────────────────────────────
  const FREE_LIMIT = 5;
  const results    = raw.results || [];
  const sliced     = tier === 'pro' ? results : results.slice(0, FREE_LIMIT);

  return Response.json(
    {
      ok:            true,
      tier,
      date:          raw.date,
      scan_time:     raw.scan_time,
      total_scanned: raw.total_scanned,
      total_hits:    raw.total_hits,
      results:       sliced,
    },
    { headers: { 'Cache-Control': 'no-store' } }
  );
}
