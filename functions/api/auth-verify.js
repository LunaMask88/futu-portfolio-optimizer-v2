/**
 * POST /api/auth-verify
 * Body: { token: "magic-link-token" }
 *
 * 验证 token → 返回 JSON { ok: true, session: "SESSION_TOKEN" }
 *
 * 使用 POST 而非 GET，避免 iOS Mail 预抓取链接时消耗单次 token。
 * KV 绑定：TIER1_KV
 */
export async function onRequestPost(context) {
  const { request, env } = context;

  let body;
  try { body = await request.json(); } catch {
    return Response.json({ ok: false, error: 'invalid_json' }, { status: 400 });
  }

  const token = (body.token || '').trim();
  if (!token) {
    return Response.json({ ok: false, error: 'missing_token' }, { status: 400 });
  }

  // 从 KV 读取 Magic Link Token
  const tokenData = await env.TIER1_KV.get(`token:${token}`, { type: 'json' });

  if (!tokenData) {
    return Response.json({ ok: false, error: 'invalid_token' }, { status: 401 });
  }
  if (Date.now() > tokenData.expires) {
    await env.TIER1_KV.delete(`token:${token}`);
    return Response.json({ ok: false, error: 'expired_token' }, { status: 401 });
  }

  // 生成 Session Token
  const sessionToken = crypto.randomUUID();
  const SESSION_TTL  = 30 * 24 * 3600; // 30 天

  await env.TIER1_KV.put(
    `session:${sessionToken}`,
    JSON.stringify({ email: tokenData.email, expires: Date.now() + SESSION_TTL * 1000 }),
    { expirationTtl: SESSION_TTL }
  );

  // 删除 Magic Link Token（单次使用）
  await env.TIER1_KV.delete(`token:${token}`);

  // PostHog 服务端埋点：magic_link_verified（fire-and-forget，不阻塞响应）
  const phKey = env.POSTHOG_KEY || '';
  if (phKey) {
    fetch('https://us.i.posthog.com/capture/', {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        api_key:     phKey,
        event:       'magic_link_verified',
        distinct_id: tokenData.email,
        properties:  {
          page: tokenData.page || 'tier1',
          $set: { email: tokenData.email, last_login: new Date().toISOString() },
        },
      }),
    }).catch(() => {});
  }

  // 根据请求域名动态设置 cookie domain
  const host = (request.headers.get('Host') || '').replace(/^www\./, '');
  const cookieDomain = host.includes('quantedgefund') ? 'quantedgefund.com' : 'quantarcfund.com';

  // 返回 session token，由前端存入 localStorage
  return Response.json(
    { ok: true, session: sessionToken },
    {
      headers: {
        // 同时设置 Cookie（桌面浏览器额外受益）
        'Set-Cookie': `tier1_session=${sessionToken}; HttpOnly; Secure; Path=/; Max-Age=${SESSION_TTL}; SameSite=Lax; Domain=${cookieDomain}`,
      },
    }
  );
}
