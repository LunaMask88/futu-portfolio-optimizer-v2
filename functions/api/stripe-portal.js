/**
 * POST /api/stripe-portal
 *
 * 为已登录的 Pro 用户创建 Stripe Customer Portal Session，
 * 返回 { ok, url } 供前端跳转。用户可在 Portal 中取消订阅、
 * 查看账单历史、更新支付方式。
 *
 * 环境变量：STRIPE_SECRET_KEY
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

  // ── 1. 鉴权 ──────────────────────────────────────────────────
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

  // ── 2. 读取用户的 Stripe Customer ID ─────────────────────────
  const userRaw  = await env.TIER1_KV.get(`user:${email}`);
  const userData = userRaw ? JSON.parse(userRaw) : null;
  let customerId = userData?.stripe_customer_id || null;

  const secretKey = env.STRIPE_SECRET_KEY || '';
  const origin    = new URL(request.url).origin;
  const returnUrl = `${origin}/tier2`;

  // ── 辅助：调用 Stripe API ──────────────────────────────────
  async function stripeJSON(method, path, body) {
    const resp = await fetch(`https://api.stripe.com/v1${path}`, {
      method,
      headers: {
        'Authorization': `Bearer ${secretKey}`,
        'Content-Type':  'application/x-www-form-urlencoded',
      },
      body: body ? new URLSearchParams(body).toString() : undefined,
    });
    const text = await resp.text();
    try { return { ok: resp.ok, data: JSON.parse(text) }; }
    catch { return { ok: false, data: { error: { message: `non-JSON: ${text.slice(0,80)}` } } }; }
  }

  // ── 3. 若 KV 里的 customerId 是测试 ID，用邮箱在 Live 模式查找 ──
  async function resolveCustomerId() {
    if (customerId) {
      // 先验证是否有效
      const check = await stripeJSON('GET', `/customers/${customerId}`);
      if (check.ok) return customerId;
      // 无效（测试 ID）→ 落到下面按邮箱查
    }
    // 按邮箱搜索 Live 模式客户
    const search = await stripeJSON('GET', `/customers?email=${encodeURIComponent(email)}&limit=1`);
    if (search.ok && search.data.data?.length > 0) {
      const liveId = search.data.data[0].id;
      // 更新 KV，方便下次直接命中
      await env.TIER1_KV.put(`user:${email}`, JSON.stringify({
        ...userData,
        stripe_customer_id: liveId,
      }));
      return liveId;
    }
    return null;
  }

  customerId = await resolveCustomerId();
  if (!customerId) {
    return Response.json({ ok: false, error: 'no_customer_id',
      detail: '未找到对应的 Stripe 客户，请先完成订阅' }, { status: 400 });
  }

  // ── 4. 创建 Stripe Customer Portal Session ───────────────────
  const { ok, data } = await stripeJSON('POST', '/billing_portal/sessions', {
    customer:   customerId,
    return_url: returnUrl,
  });

  if (!ok) {
    console.error('Stripe portal error:', data);
    return Response.json(
      { ok: false, error: 'stripe_error', detail: data?.error?.message || JSON.stringify(data) },
      { status: 502 }
    );
  }

  return Response.json({ ok: true, url: data.url });
}
