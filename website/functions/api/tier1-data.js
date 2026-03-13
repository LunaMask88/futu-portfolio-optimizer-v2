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

  // 并发读取 tier1 数据 + paper portfolios + 用户记录
  const [regimeRaw, top5Raw, paperRaw, userRaw] = await Promise.all([
    env.TIER1_KV.get('tier1:regime:latest'),
    env.TIER1_KV.get('tier1:top5:latest'),
    env.TIER1_KV.get('paper:portfolios:latest'),
    env.TIER1_KV.get(`user:${sessionData.email}`),
  ]);

  const regime = regimeRaw ? JSON.parse(regimeRaw) : null;
  const top5   = top5Raw   ? JSON.parse(top5Raw)   : null;

  // 提取组合排名（名称 + 累计收益率），按收益降序排列
  let portfolio_ranks = null;
  if (paperRaw) {
    try {
      const paper = JSON.parse(paperRaw);
      const portfolios = paper?.portfolios || {};
      portfolio_ranks = Object.entries(portfolios)
        .map(([name, p]) => ({
          name,
          total_return: p.total_return ?? null,
          nav: p.nav ?? null,
        }))
        .filter(p => p.total_return != null)
        .sort((a, b) => b.total_return - a.total_return);
      if (portfolio_ranks.length === 0) portfolio_ranks = null;
    } catch {}
  }

  const userData = userRaw ? JSON.parse(userRaw) : null;
  const first_daily_used = !!(userData?.first_daily_used);

  return Response.json(
    { ok: true, email: sessionData.email, regime, top5, portfolio_ranks, first_daily_used },
    { headers: { 'Cache-Control': 'no-store' } }
  );
}
