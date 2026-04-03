/**
 * GET /api/admin/users
 *
 * 返回所有注册用户列表（仅管理员可用）。
 * 需要 Authorization: Bearer {ADMIN_SECRET} 请求头。
 *
 * 环境变量：ADMIN_SECRET
 * KV 绑定：TIER1_KV
 */
export async function onRequestGet(context) {
  const { request, env } = context;

  // ── 鉴权：Bearer token 必须匹配 ADMIN_SECRET ──────────────────
  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();

  if (!adminSecret || provided !== adminSecret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  // ── 加载退订名单 ──────────────────────────────────────────────
  const unsubKeys = await env.TIER1_KV.list({ prefix: 'unsubscribed:' });
  const unsubSet  = new Set(unsubKeys.keys.map(k => k.name.replace('unsubscribed:', '').toLowerCase()));

  // ── 列出所有 user: key ────────────────────────────────────────
  let cursor = null;
  const users = [];

  do {
    const listResp = await env.TIER1_KV.list({
      prefix: 'user:',
      ...(cursor ? { cursor } : {}),
    });

    for (const key of listResp.keys) {
      const raw = await env.TIER1_KV.get(key.name);
      if (!raw) continue;
      try {
        const u = JSON.parse(raw);
        users.push({
          email:              u.email || key.name.replace('user:', ''),
          tier:               u.tier || 'free',
          subscription_plan:  u.subscription_plan || null,
          registered:         u.registered || null,
          upgraded_at:        u.upgraded_at || null,
          subscription_canceled_at: u.subscription_canceled_at || null,
          pro_expires_at:     u.pro_expires_at || null,
          has_subscription:    !!(u.stripe_subscription_id && u.stripe_customer_id),
          stripe_customer_id:  u.stripe_customer_id || null,
          unsubscribed:        unsubSet.has((u.email || '').toLowerCase()),
          daily_email_enabled: u.daily_email_opt_out !== true,
          reg_source:          u.reg_source || null,
          reg_page:            u.reg_page || null,
          reg_referrer:        u.reg_referrer || null,
          reg_utm_source:      u.reg_utm_source || null,
          reg_utm_medium:      u.reg_utm_medium || null,
          reg_utm_campaign:    u.reg_utm_campaign || null,
          reg_ip:              u.reg_ip || null,
        });
      } catch { /* skip corrupt records */ }
    }

    cursor = listResp.list_complete ? null : listResp.cursor;
  } while (cursor);

  // 按注册时间倒序排列
  users.sort((a, b) => (b.registered || '').localeCompare(a.registered || ''));

  return Response.json({ ok: true, total: users.length, users });
}
