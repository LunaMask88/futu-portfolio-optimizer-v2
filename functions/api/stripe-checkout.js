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

  // ── 2b. 检查是否已使用过免费试用 ─────────────────────────────
  const userRawForTrial = await env.TIER1_KV.get(`user:${email}`);
  const userDataForTrial = userRawForTrial ? JSON.parse(userRawForTrial) : null;
  const hadTrial = !!(userDataForTrial?.had_trial);

  // ── 2. 解析请求体 ─────────────────────────────────────────────
  let body;
  try { body = await request.json(); } catch {
    return Response.json({ ok: false, error: 'invalid_json' }, { status: 400 });
  }

  const VALID_PLANS = ['daily', 'weekly', 'monthly', 'annual'];
  const plan = VALID_PLANS.includes(body.plan) ? body.plan : 'monthly';

  // 前端可指定取消后的跳转路径（tier1 传 '/tier1'，tier2 默认 '/tier2'）
  const VALID_CANCEL_PATHS = ['/tier1', '/tier2'];
  const cancelPath = VALID_CANCEL_PATHS.includes(body.cancelPath) ? body.cancelPath : '/tier2';

  // 单日 / 7天 Pass：一次性付款；月付 / 年付：订阅
  const isPass = plan === 'daily' || plan === 'weekly';
  let priceId;
  if (plan === 'daily') {
    // 首单优惠：每位用户只能使用一次 $8.8 价格
    const isFirstDaily = !(userDataForTrial?.first_daily_used);
    priceId = isFirstDaily
      ? (env.STRIPE_PRICE_DAILY_FIRST_ID || env.STRIPE_PRICE_DAILY_ID)
      : env.STRIPE_PRICE_DAILY_ID;
  } else if (plan === 'weekly')  priceId = env.STRIPE_PRICE_WEEKLY_ID;
  else if (plan === 'annual')  priceId = env.STRIPE_PRICE_ANNUAL_ID;
  else                         priceId = env.STRIPE_PRICE_MONTHLY_ID;

  if (!priceId) {
    return Response.json({ ok: false, error: 'price_not_configured' }, { status: 500 });
  }

  // 解析客户端传来的优惠码（仅接受已知标识符，映射到真实 Coupon ID）
  const COUPON_MAP = {
    day14: env.STRIPE_COUPON_DAY14 || '',
  };
  const couponId = (body.coupon && COUPON_MAP[body.coupon]) || '';

  // ── 3. 创建 Stripe Checkout Session ──────────────────────────
  const origin = new URL(request.url).origin;

  const params = new URLSearchParams({
    mode:                      isPass ? 'payment' : 'subscription',
    'line_items[0][price]':    priceId,
    'line_items[0][quantity]': '1',
    customer_email:            email,
    success_url:               `${origin}/tier2?stripe=success&plan=${plan}&sid={CHECKOUT_SESSION_ID}`,
    cancel_url:                `${origin}${cancelPath}`,
    'metadata[email]':         email,
    'metadata[plan]':          plan,
  });

  if (!isPass) {
    // 订阅模式：subscription_data metadata + 首次免费试用
    params.set('subscription_data[metadata][email]', email);
    params.set('subscription_data[metadata][plan]',  plan);
    if (!hadTrial) {
      params.set('subscription_data[trial_period_days]', '7');
    }
  }

  // 应用折扣优惠券（仅订阅模式；Pass 价格固定不打折）
  if (!isPass && couponId) {
    params.set('discounts[0][coupon]', couponId);
  }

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
