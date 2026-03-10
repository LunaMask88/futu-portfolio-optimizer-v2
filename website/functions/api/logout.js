/**
 * POST /api/logout
 *
 * 删除 KV 中的 Session → 清除 Cookie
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

export async function onRequestPost(context) {
  const { request, env } = context;

  const cookies      = parseCookies(request);
  const sessionToken = cookies['tier1_session']
    || (request.headers.get('Authorization') || '').replace('Bearer ', '').trim() || null;

  if (sessionToken) {
    await env.TIER1_KV.delete(`session:${sessionToken}`);
  }

  return new Response(JSON.stringify({ ok: true }), {
    status: 200,
    headers: {
      'Content-Type': 'application/json',
      'Set-Cookie':   'tier1_session=; HttpOnly; Secure; Path=/; Max-Age=0; SameSite=Lax; Domain=quantedgefund.com',
    },
  });
}
