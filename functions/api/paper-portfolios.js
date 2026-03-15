/**
 * GET /api/paper-portfolios
 *
 * 返回 IB Paper Trading 10 组合持仓数据，按 tier 过滤：
 *   free → 每组合仅返回前 5 只持仓（positions[0..4]），附 positions_total 字段
 *   pro  → 返回全部持仓
 *
 * 未登录 → 401 not_authenticated
 * KV: paper:portfolios:latest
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

  // ── 1. 鉴权 ──────────────────────────────────────────────────────
  const cookies      = parseCookies(request);
  const sessionToken = cookies['tier1_session']
    || (request.headers.get('Authorization') || '').replace('Bearer ', '').trim() || null;

  if (!sessionToken) {
    return Response.json({ ok: false, error: 'not_authenticated' }, { status: 401 });
  }

  const sessionData = await env.TIER1_KV.get(`session:${sessionToken}`, { type: 'json' });
  if (!sessionData || Date.now() > sessionData.expires) {
    return Response.json({ ok: false, error: 'session_expired' }, { status: 401 });
  }

  const email = sessionData.email;

  // ── 2. 读取用户 tier ────────────────────────────────────────────
  const userRaw  = await env.TIER1_KV.get(`user:${email}`);
  const userData = userRaw ? JSON.parse(userRaw) : null;
  const tier     = userData?.tier || 'free';

  // ── 3. 读取 KV 数据 ─────────────────────────────────────────────
  const raw = await env.TIER1_KV.get('paper:portfolios:latest');
  if (!raw) {
    return Response.json({ ok: false, error: 'data_not_ready' }, { status: 404 });
  }

  let data;
  try {
    data = JSON.parse(raw);
  } catch {
    return Response.json({ ok: false, error: 'data_corrupt' }, { status: 500 });
  }

  // ── 4. 按 tier 过滤持仓数量 ─────────────────────────────────────
  if (tier !== 'pro') {
    const filtered = {};
    for (const [name, port] of Object.entries(data.portfolios || {})) {
      const allPositions = port.positions || [];
      filtered[name] = {
        ...port,
        positions:       allPositions.slice(0, 5),
        positions_total: allPositions.length,
      };
    }
    data = { ...data, portfolios: filtered };
  }

  return Response.json({ ok: true, tier, email, ...data });
}
