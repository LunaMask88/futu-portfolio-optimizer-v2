/**
 * GET /api/tracker/tenx
 *
 * 返回十倍股雷达筛选结果（tracker:tenx:latest）
 * tier 分级：
 *   guest (未登录) → 401
 *   free           → 前 3 条，隐藏 buy_reason / key_risks
 *   pro            → 全部 15 条，完整字段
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
  const raw = await env.TIER1_KV.get('tracker:tenx:latest', { type: 'json' });
  if (!raw) {
    return Response.json({ ok: false, error: 'no_data' }, { status: 404 });
  }

  // ── Tier 分级 ────────────────────────────────────────────────
  const FREE_LIMIT = 3;
  const results    = raw.results || [];
  const sliced     = tier === 'pro' ? results : results.slice(0, FREE_LIMIT);

  // Free 用户隐藏核心观点字段
  const sanitized = sliced.map(s => {
    if (tier !== 'pro') {
      const { buy_reason, key_risks, ...rest } = s;
      return { ...rest, buy_reason: null, key_risks: null };
    }
    return s;
  });

  return Response.json(
    {
      ok:              true,
      tier,
      date:            raw.date,
      total_screened:  raw.total_screened,
      total_qualified: raw.total_qualified,
      total_reviewed:  raw.total_reviewed,
      results:         sanitized,
    },
    { headers: { 'Cache-Control': 'max-age=3600, s-maxage=3600' } }
  );
}
