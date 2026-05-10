/**
 * GET /api/admin/users
 *
 * 返回所有注册用户列表（仅管理员可用）。
 * 需要 Authorization: Bearer {ADMIN_SECRET} 请求头。
 *
 * 环境变量：ADMIN_SECRET
 * KV 绑定：TIER1_KV
 */

const ADMIN_RATE_MAX  = 10;          // 每个 IP 最多连续失败次数
const ADMIN_RATE_TTL  = 30 * 60;    // 30 分钟窗口（秒）

export async function onRequestGet(context) {
  const { request, env } = context;

  // ── 服务端限速：防止暴力破解 ──────────────────────────────────
  const ip       = request.headers.get('CF-Connecting-IP') || 'unknown';
  const rateKey  = `admin_fail:${ip}`;
  const fails    = parseInt(await env.TIER1_KV.get(rateKey) || '0', 10);
  if (fails >= ADMIN_RATE_MAX) {
    return Response.json({ ok: false, error: 'rate_limited' }, { status: 429 });
  }

  // ── 鉴权：Bearer token 必须匹配 ADMIN_SECRET ──────────────────
  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();

  if (!adminSecret || provided !== adminSecret) {
    // 记录失败次数，TTL = 30 分钟
    await env.TIER1_KV.put(rateKey, String(fails + 1), { expirationTtl: ADMIN_RATE_TTL });
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  // 登录成功：清除失败计数
  if (fails > 0) await env.TIER1_KV.delete(rateKey);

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
