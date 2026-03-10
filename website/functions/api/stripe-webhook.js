/**
 * POST /api/stripe-webhook
 *
 * 接收 Stripe Webhook 事件，验证签名后更新 KV 用户 tier。
 * 使用 Web Crypto API 手动验签，无需 Stripe SDK。
 *
 * 处理的事件：
 *   checkout.session.completed     → tier = 'pro'（付款成功）
 *   customer.subscription.deleted  → tier = 'free'（订阅取消）
 *
 * 环境变量（CF Pages Dashboard → Settings → Environment Variables）：
 *   STRIPE_SECRET_KEY       — 用于查询 Stripe Customer 信息
 *   STRIPE_WEBHOOK_SECRET   — whsec_xxx（Webhook Signing Secret）
 * KV 绑定：TIER1_KV
 */

// ── Stripe Webhook 签名验证（HMAC-SHA256）──────────────────────
async function verifyStripeSignature(payload, sigHeader, secret) {
  if (!sigHeader || !secret) return false;

  // sigHeader 格式: "t=1234567890,v1=abc123...,v0=..."
  const parts = {};
  for (const part of sigHeader.split(',')) {
    const eq = part.indexOf('=');
    if (eq > 0) parts[part.slice(0, eq)] = part.slice(eq + 1);
  }

  const ts  = parts['t'];
  const sig = parts['v1'];
  if (!ts || !sig) return false;

  // 拒绝超过 5 分钟的请求
  if (Math.abs(Date.now() / 1000 - parseInt(ts, 10)) > 300) return false;

  const enc        = new TextEncoder();
  const keyMaterial = await crypto.subtle.importKey(
    'raw', enc.encode(secret),
    { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']
  );
  const mac      = await crypto.subtle.sign('HMAC', keyMaterial, enc.encode(`${ts}.${payload}`));
  const computed = Array.from(new Uint8Array(mac))
    .map(b => b.toString(16).padStart(2, '0')).join('');

  return computed === sig;
}

// ── 查询 Stripe Customer 邮箱 ─────────────────────────────────
async function getCustomerEmail(customerId, secretKey) {
  const resp = await fetch(`https://api.stripe.com/v1/customers/${customerId}`, {
    headers: { 'Authorization': `Bearer ${secretKey}` },
  });
  if (!resp.ok) return null;
  const customer = await resp.json();
  return customer.email || null;
}

export async function onRequestPost(context) {
  const { request, env } = context;

  // ── 1. 读取原始 body（签名验证必须用原始字节，不能解析）──────
  const body      = await request.text();
  const sigHeader = request.headers.get('Stripe-Signature') || '';

  // ── 2. 验签 ───────────────────────────────────────────────────
  const valid = await verifyStripeSignature(body, sigHeader, env.STRIPE_WEBHOOK_SECRET || '');
  if (!valid) {
    console.warn('Stripe webhook: invalid signature');
    return new Response('Invalid signature', { status: 400 });
  }

  // ── 3. 解析事件 ───────────────────────────────────────────────
  let event;
  try { event = JSON.parse(body); } catch {
    return new Response('Invalid JSON', { status: 400 });
  }

  // ── 4. 处理事件 ───────────────────────────────────────────────
  try {
    if (event.type === 'checkout.session.completed') {
      const session = event.data.object;
      const email   = session.customer_email
        || session.metadata?.email
        || null;

      if (email) {
        const userRaw = await env.TIER1_KV.get(`user:${email}`);
        const user    = userRaw ? JSON.parse(userRaw) : { email, registered: new Date().toISOString() };
        await env.TIER1_KV.put(`user:${email}`, JSON.stringify({
          ...user,
          tier:                   'pro',
          stripe_customer_id:     session.customer     || null,
          stripe_subscription_id: session.subscription || null,
          subscription_plan:      session.metadata?.plan || 'monthly',
          upgraded_at:            new Date().toISOString(),
          subscription_canceled_at: null,
        }));
        console.log(`Upgraded to pro: ${email}`);
      }

    } else if (event.type === 'customer.subscription.deleted') {
      const customerId = event.data.object.customer;
      const email      = await getCustomerEmail(customerId, env.STRIPE_SECRET_KEY || '');

      if (email) {
        const userRaw = await env.TIER1_KV.get(`user:${email}`);
        const user    = userRaw ? JSON.parse(userRaw) : null;
        if (user) {
          await env.TIER1_KV.put(`user:${email}`, JSON.stringify({
            ...user,
            tier:                     'free',
            subscription_canceled_at: new Date().toISOString(),
          }));
          console.log(`Downgraded to free: ${email}`);
        }
      }
    }
    // 其余事件忽略
  } catch (err) {
    console.error('Webhook handler error:', err);
    // 仍返回 200，避免 Stripe 重试（错误已记录，业务逻辑问题不应触发重试）
  }

  // ── 5. 始终返回 200（Stripe 需要 2xx 确认已收到）──────────────
  return new Response('ok', { status: 200 });
}
