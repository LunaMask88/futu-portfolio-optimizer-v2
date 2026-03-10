/**
 * POST /api/stripe-checkout
 * Body: { plan: "monthly" | "annual" }
 *
 * 验证 session → 创建 Stripe Checkout Session → 返回 { ok, url }
 * 无需 Stripe SDK，直接调用 Stripe REST API。
 *
 * 环境变量（CF Pages Dashboard → Settings → Environment Variables）：
 *   STRIPE_SECRET_KEY        — sk_test_xxx 或 sk_live_xxx
 *   STRIPE_PRICE_MONTHLY_ID  — price_xxx（月付）
 *   STRIPE_PRICE_ANNUAL_ID   — price_xxx（年付）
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

  // ── 2. 解析请求体 ─────────────────────────────────────────────
  let body;
  try { body = await request.json(); } catch {
    return Response.json({ ok: false, error: 'invalid_json' }, { status: 400 });
  }

  const plan    = body.plan === 'annual' ? 'annual' : 'monthly';
  const priceId = plan === 'annual'
    ? env.STRIPE_PRICE_ANNUAL_ID
    : env.STRIPE_PRICE_MONTHLY_ID;

  if (!priceId) {
    return Response.json({ ok: false, error: 'price_not_configured' }, { status: 500 });
  }

  // ── 3. 创建 Stripe Checkout Session ──────────────────────────
  const origin = new URL(request.url).origin;

  const params = new URLSearchParams({
    mode:                              'subscription',
    'line_items[0][price]':            priceId,
    'line_items[0][quantity]':         '1',
    customer_email:                    email,
    success_url:                       `${origin}/tier2?stripe=success&plan=${plan}`,
    cancel_url:                        `${origin}/tier2`,
    'metadata[email]':                 email,
    'metadata[plan]':                  plan,
    'subscription_data[metadata][email]': email,
    'subscription_data[metadata][plan]':  plan,
  });

  const stripeResp = await fetch('https://api.stripe.com/v1/checkout/sessions', {
    method:  'POST',
    headers: {
      'Authorization':  `Bearer ${env.STRIPE_SECRET_KEY}`,
      'Content-Type':   'application/x-www-form-urlencoded',
    },
    body: params.toString(),
  });

  if (!stripeResp.ok) {
    const err = await stripeResp.json().catch(() => ({}));
    console.error('Stripe checkout error:', err);
    return Response.json({ ok: false, error: 'stripe_error', detail: err?.error?.message }, { status: 500 });
  }

  const session = await stripeResp.json();
  return Response.json({ ok: true, url: session.url });
}
