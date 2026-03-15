/**
 * POST /api/stripe-verify
 * Body: { session_id: "cs_live_xxx" }
 *
 * 支付成功回调时，服务端直接验证 Checkout Session 并即时升级用户 tier。
 * 无需等待 Webhook，让用户立即进入 Pro 仪表盘。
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

  // ── 2. 解析请求体 ─────────────────────────────────────────────
  let body;
  try { body = await request.json(); } catch {
    return Response.json({ ok: false, error: 'invalid_json' }, { status: 400 });
  }

  const stripeSessionId = body.session_id;
  if (!stripeSessionId || !stripeSessionId.startsWith('cs_')) {
    return Response.json({ ok: false, error: 'invalid_session_id' }, { status: 400 });
  }

  // ── 3. 向 Stripe 验证 Checkout Session ───────────────────────
  const stripeResp = await fetch(
    `https://api.stripe.com/v1/checkout/sessions/${stripeSessionId}`,
    { headers: { 'Authorization': `Bearer ${env.STRIPE_SECRET_KEY}` } }
  );

  if (!stripeResp.ok) {
    const err = await stripeResp.json().catch(() => ({}));
    return Response.json({ ok: false, error: 'stripe_error', detail: err?.error?.message }, { status: 502 });
  }

  const stripe = await stripeResp.json();

  // ── 4. 检查支付状态 ───────────────────────────────────────────
  if (stripe.payment_status !== 'paid') {
    return Response.json({ ok: false, error: 'not_paid', status: stripe.payment_status }, { status: 402 });
  }

  // 防止邮箱伪造：确保 Session 对应的邮箱与登录账号一致
  const sessionEmail = stripe.customer_email || stripe.metadata?.email || null;
  if (sessionEmail && sessionEmail.toLowerCase() !== email.toLowerCase()) {
    return Response.json({ ok: false, error: 'email_mismatch' }, { status: 403 });
  }

  // ── 5. 即时升级 KV 用户 tier ─────────────────────────────────
  const userRaw = await env.TIER1_KV.get(`user:${email}`);
  const user    = userRaw ? JSON.parse(userRaw) : { email, registered: new Date().toISOString() };

  const isPass = stripe.mode === 'payment';
  const plan   = stripe.metadata?.plan || (isPass ? 'daily' : 'monthly');

  // Pass 按 plan 设置到期时间，订阅不设
  let proExpiresAt = null;
  if (isPass) {
    const durationMs = plan === 'daily'
      ? 24 * 60 * 60 * 1000
      : 7  * 24 * 60 * 60 * 1000;
    proExpiresAt = new Date(Date.now() + durationMs).toISOString();
  }

  await env.TIER1_KV.put(`user:${email}`, JSON.stringify({
    ...user,
    tier:                   'pro',
    had_trial:              isPass ? (user.had_trial || false) : true,
    trial_started_at:       user.trial_started_at || new Date().toISOString(),
    stripe_customer_id:     stripe.customer     || null,
    stripe_subscription_id: isPass ? (user.stripe_subscription_id || null) : (stripe.subscription || null),
    subscription_plan:      plan,
    upgraded_at:            new Date().toISOString(),
    subscription_canceled_at: null,
    pro_expires_at:         proExpiresAt,
    first_daily_used:       (plan === 'daily') ? true : (user.first_daily_used || false),
  }));

  console.log(`[stripe-verify] Upgraded to pro: ${email}`);
  return Response.json({ ok: true });
}
