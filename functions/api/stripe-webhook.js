/**
 * POST /api/stripe-webhook
 *
 * 接收 Stripe Webhook 事件，验证签名后更新 KV 用户 tier。
 * 使用 Web Crypto API 手动验签，无需 Stripe SDK。
 *
 * 处理的事件：
 *   checkout.session.completed (mode=subscription) → tier='pro', had_trial=true
 *   checkout.session.completed (mode=payment)      → tier='pro', pro_expires_at=+1d/+7d（单日/7天Pass）
 *   customer.subscription.deleted                  → tier='free'（订阅取消）
 *   customer.subscription.updated                  → 同步 subscription_plan / trial 状态
 *   invoice.payment_failed                         → 记录 payment_failed_at，保留 tier（Stripe 自动重试）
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

  // ── 3.5 幂等去重：同一 event ID 只处理一次 ────────────────────
  const dedupKey = `webhook:processed:${event.id}`;
  const alreadyDone = await env.TIER1_KV.get(dedupKey);
  if (alreadyDone) {
    console.log(`Webhook dedup: ${event.id} already processed`);
    return new Response('ok', { status: 200 });
  }

  // ── 4. 处理事件 ───────────────────────────────────────────────
  try {
    if (event.type === 'checkout.session.completed') {
      const session = event.data.object;
      const email   = session.customer_email
        || session.metadata?.email
        || null;
      const plan    = session.metadata?.plan || 'monthly';
      const isPass  = session.mode === 'payment';

      if (email) {
        const userRaw = await env.TIER1_KV.get(`user:${email}`);
        const user    = userRaw ? JSON.parse(userRaw) : { email, registered: new Date().toISOString() };

        // 按次 Pass：设置 pro_expires_at（单日 +24h，7天 +7d）
        // 订阅：清除 pro_expires_at，设置 had_trial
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
          stripe_customer_id:     session.customer     || null,
          stripe_subscription_id: isPass ? (user.stripe_subscription_id || null) : (session.subscription || null),
          subscription_plan:      plan,
          upgraded_at:            new Date().toISOString(),
          subscription_canceled_at: null,
          pro_expires_at:         proExpiresAt,
          // 单日 Pass 首单标记：首次购买后设为 true，后续按 $18.8 计
          first_daily_used:       (plan === 'daily') ? true : (user.first_daily_used || false),
        }));
        console.log(`Upgraded to pro (${isPass ? 'pass:' + plan : 'subscription'}): ${email}`);

        // 付款/升级通知管理员
        const adminAddr2 = env.ADMIN_NOTIFY_EMAIL || 'herman4326@qq.com';
        const fromAddr2  = env.RESEND_FROM || 'QuantEdge <noreply@quantedgefund.com>';
        const isRenewal  = !!userRaw && user.tier === 'pro';
        const actionLabel = isRenewal ? '🔄 续费' : '🎉 新用户付费';
        const planLabels = { daily: '单日 Pass', '7day': '7天 Pass', monthly: '月付订阅', annual: '年付订阅' };
        const planLabel  = planLabels[plan] || plan;
        const amountYuan = session.amount_total
          ? `${(session.amount_total / 100).toFixed(2)} ${(session.currency || 'usd').toUpperCase()}`
          : '—';
        const nowStr = new Date().toISOString().replace('T', ' ').slice(0, 19);
        try {
          await fetch('https://api.resend.com/emails', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${env.RESEND_API_KEY}` },
            body: JSON.stringify({
              from: fromAddr2,
              to:   adminAddr2,
              subject: `[QuantEdge] ${actionLabel} · ${email}`,
              html: `<div style="font-family:-apple-system,sans-serif;max-width:480px;margin:0 auto;
                          padding:28px 32px;background:#0D1626;color:#F1F5F9;border-radius:12px;
                          border:1px solid #1E2E45;">
                <div style="font-size:1rem;font-weight:800;margin-bottom:16px;">
                  Quant<span style="color:#3B82F6">Edge</span>
                  <span style="font-size:0.72rem;font-weight:400;color:#475569;margin-left:8px;">管理员通知</span>
                </div>
                <div style="background:#0C1A0C;border:1px solid #166534;border-left:4px solid #22C55E;
                            border-radius:8px;padding:14px 18px;margin-bottom:16px;">
                  <div style="font-size:0.7rem;font-weight:700;color:#22C55E;margin-bottom:6px;">${actionLabel}</div>
                  <div style="font-size:1rem;font-weight:700;color:#F1F5F9;">${email}</div>
                </div>
                <table style="width:100%;font-size:0.82rem;color:#94A3B8;border-collapse:collapse;">
                  <tr><td style="padding:4px 0;color:#475569;">套餐</td>
                      <td style="padding:4px 0;text-align:right;color:#F1F5F9;">${planLabel}</td></tr>
                  <tr><td style="padding:4px 0;color:#475569;">类型</td>
                      <td style="padding:4px 0;text-align:right;">${isPass ? '按次购买' : '订阅'}</td></tr>
                  <tr><td style="padding:4px 0;color:#475569;">金额</td>
                      <td style="padding:4px 0;text-align:right;color:#22C55E;font-weight:700;">${amountYuan}</td></tr>
                  <tr><td style="padding:4px 0;color:#475569;">时间</td>
                      <td style="padding:4px 0;text-align:right;">${nowStr} UTC</td></tr>
                </table>
              </div>`,
            }),
          });
        } catch (_) { /* 通知失败不影响主流程 */ }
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
    } else if (event.type === 'customer.subscription.updated') {
      // 订阅变更：同步 plan 和 trial 状态（升降级、免费期结束等）
      const sub        = event.data.object;
      const customerId = sub.customer;
      const email      = await getCustomerEmail(customerId, env.STRIPE_SECRET_KEY || '');

      if (email) {
        const userRaw = await env.TIER1_KV.get(`user:${email}`);
        const user    = userRaw ? JSON.parse(userRaw) : null;
        if (user) {
          const planMeta = sub.metadata?.plan || user.subscription_plan || 'monthly';
          const inTrial  = sub.status === 'trialing';
          const isActive = sub.status === 'active' || inTrial;
          await env.TIER1_KV.put(`user:${email}`, JSON.stringify({
            ...user,
            subscription_plan:      planMeta,
            stripe_subscription_id: sub.id,
            had_trial:              user.had_trial || inTrial,
            // 仅在订阅仍有效时保持 pro；已取消/过期由 deleted 事件处理
            tier: isActive ? 'pro' : user.tier,
          }));
          console.log(`Subscription updated (${sub.status}, plan=${planMeta}): ${email}`);
        }
      }

    } else if (event.type === 'invoice.payment_failed') {
      // 付款失败：记录时间戳 + 失败次数，保留 tier（Stripe 会自动重试）
      // 若 Stripe 最终放弃（attempt_count >= 4），将触发 subscription.deleted
      const invoice    = event.data.object;
      const customerId = invoice.customer;
      const email      = await getCustomerEmail(customerId, env.STRIPE_SECRET_KEY || '');

      if (email) {
        const userRaw = await env.TIER1_KV.get(`user:${email}`);
        const user    = userRaw ? JSON.parse(userRaw) : null;
        if (user) {
          const failCount = (user.payment_fail_count || 0) + 1;
          await env.TIER1_KV.put(`user:${email}`, JSON.stringify({
            ...user,
            payment_failed_at:    new Date().toISOString(),
            payment_fail_count:   failCount,
            payment_fail_attempt: invoice.attempt_count || failCount,
          }));
          console.warn(`Payment failed (attempt ${invoice.attempt_count}): ${email}`);

          // 通知用户付款失败，引导更新支付方式
          const fromAddr   = env.RESEND_FROM || 'QuantEdge <noreply@quantedgefund.com>';
          const portalLink = 'https://www.quantedgefund.com/api/stripe-portal';
          const attemptNum = invoice.attempt_count || failCount;
          const maxAttempts = 4;
          try {
            await fetch('https://api.resend.com/emails', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${env.RESEND_API_KEY}` },
              body: JSON.stringify({
                from: fromAddr,
                to:   email,
                subject: `QuantEdge — 续费付款失败，请更新支付方式`,
                html: `
<div style="font-family:-apple-system,'PingFang SC',sans-serif;max-width:480px;margin:0 auto;
            padding:32px;background:#0D1626;color:#F1F5F9;border-radius:12px;border:1px solid #1E2E45;">
  <div style="font-size:1.1rem;font-weight:800;margin-bottom:20px;">
    Quant<span style="color:#3B82F6">Edge</span>
  </div>
  <div style="background:#1A0C0C;border:1px solid #7F1D1D;border-left:4px solid #EF4444;
              border-radius:8px;padding:14px 18px;margin-bottom:20px;">
    <div style="font-size:0.75rem;font-weight:700;color:#EF4444;margin-bottom:6px;">⚠️ 付款失败</div>
    <div style="font-size:0.9rem;color:#FCA5A5;line-height:1.6;">
      您的 Pro 订阅续费付款失败（第 ${attemptNum}/${maxAttempts} 次尝试）。<br>
      Stripe 将自动重试，您目前仍可正常使用 Pro 功能。
    </div>
  </div>
  <p style="font-size:0.85rem;color:#94A3B8;line-height:1.7;margin-bottom:24px;">
    为避免服务中断，请尽快更新您的支付方式。
    若 ${maxAttempts} 次重试均失败，您的账户将自动降级为免费版。
  </p>
  <div style="text-align:center;margin-bottom:20px;">
    <a href="${portalLink}"
       style="display:inline-block;padding:12px 28px;background:#3B82F6;color:#fff;
              text-decoration:none;border-radius:8px;font-weight:600;font-size:0.9rem;">
      更新支付方式 →
    </a>
  </div>
  <div style="font-size:0.72rem;color:#475569;line-height:1.7;border-top:1px solid #1E2E45;padding-top:16px;">
    如有疑问请回复此邮件联系我们。<br>
    回测数据仅供参考，不构成投资建议。
  </div>
</div>`,
              }),
            });
          } catch (_) { /* 通知失败不影响主流程 */ }
        }
      }
    }
    // 其余事件忽略
  } catch (err) {
    console.error('Webhook handler error:', err);
    // 仍返回 200，避免 Stripe 重试（错误已记录，业务逻辑问题不应触发重试）
  }

  // ── 5. 标记已处理（24h TTL，防止重放）────────────────────────
  await env.TIER1_KV.put(dedupKey, '1', { expirationTtl: 86400 }).catch(() => {});

  // ── 6. 始终返回 200（Stripe 需要 2xx 确认已收到）──────────────
  return new Response('ok', { status: 200 });
}
