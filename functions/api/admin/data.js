/**
 * GET /api/tracker/data
 *
 * 返回 KV 缓存的内部人开放市场买入信号。
 * 数量按 tier 分级：
 *   guest (未登录) → 前 3 条（预览）
 *   free            → 前 5 条 + 总数
 *   pro             → 全部
 */

export async function onRequestGet(context) {
  const { request, env } = context;

  // ── 解析 session ──────────────────────────────────────────────
  const cookies = parseCookies(request);
  const token   =
    cookies['tier1_session'] ||
    (request.headers.get('Authorization') || '').replace('Bearer ', '').trim() ||
    null;

  let tier  = 'guest';
  let email = null;

  if (token) {
    const session = await env.TIER1_KV.get(`session:${token}`, { type: 'json' });
    if (session && Date.now() < session.expires) {
      email = session.email;
      const raw = await env.TIER1_KV.get(`user:${email}`);
      if (raw) {
        const u = JSON.parse(raw);
        tier = u.tier || 'free';
      } else {
        tier = 'free';
      }
    }
  }

  // ── 读取缓存 ─────────────────────────────────────────────────
  const [raw, lastDate] = await Promise.all([
    env.TIER1_KV.get('tracker:insider:latest'),
    env.TIER1_KV.get('tracker:insider:date'),
  ]);

  if (!raw) {
    return Response.json({
      ok:          true,
      trades:      [],
      total:       0,
      lastUpdated: null,
      tier,
    });
  }

  const all   = JSON.parse(raw);
  const total = all.length;
  const limit = tier === 'pro' ? total : tier === 'free' ? 5 : 3;
  const trades = all.slice(0, limit);

  return Response.json({
    ok:          true,
    trades,
    total,
    lastUpdated: lastDate,
    tier,
  });
}

// ── Cookie 解析 ───────────────────────────────────────────────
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
