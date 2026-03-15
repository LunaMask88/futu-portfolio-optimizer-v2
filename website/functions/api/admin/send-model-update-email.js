/**
 * POST /api/admin/send-model-update-email
 *
 * 向所有 Pro 用户发送模型版本更新通知邮件
 *
 * 请求体：
 *   {
 *     version:         string,   // 版本标识，如 "v2.4 · 2026年3月"
 *     summary:         string,   // 一句话概述
 *     changes:         Array<{   // 变更项列表
 *       tag:   string,           // 参数调整 / 逻辑优化 / 新增策略 / 风险控制 / 数据更新
 *       title: string,
 *       desc:  string,
 *     }>,
 *     effective_date?: string,   // YYYY-MM-DD（可选）
 *     targets?:        string[], // 指定收件人（测试用），不传则发给全部 Pro 用户
 *   }
 *
 * 鉴权：Authorization: Bearer {ADMIN_SECRET}
 * KV 绑定：TIER1_KV
 */

// ── 标签颜色 ─────────────────────────────────────────────────────
const TAG_STYLE = {
  '参数调整': 'background:rgba(245,158,11,.12);color:#f59e0b;border:1px solid rgba(245,158,11,.3)',
  '逻辑优化': 'background:rgba(59,130,246,.12);color:#3b82f6;border:1px solid rgba(59,130,246,.3)',
  '新增策略': 'background:rgba(16,185,129,.12);color:#10b981;border:1px solid rgba(16,185,129,.3)',
  '风险控制': 'background:rgba(239,68,68,.12);color:#ef4444;border:1px solid rgba(239,68,68,.3)',
  '数据更新': 'background:rgba(139,92,246,.12);color:#8b5cf6;border:1px solid rgba(139,92,246,.3)',
};
function tagStyle(tag) {
  return TAG_STYLE[tag] || 'background:rgba(148,163,184,.1);color:#94a3b8;border:1px solid rgba(148,163,184,.25)';
}

// ── 邮件 HTML ────────────────────────────────────────────────────
function buildEmail({ email, version, summary, changes, effective_date, magicLink }) {
  const changesHtml = changes.map(c => `
    <div style="background:#0f172a;border:1px solid #1e293b;border-radius:8px;
                padding:14px 16px;margin-bottom:10px;">
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:${c.desc ? '8' : '0'}px;">
        <span style="font-size:.68rem;font-weight:700;padding:2px 8px;border-radius:20px;
                     white-space:nowrap;${tagStyle(c.tag)}">${c.tag}</span>
        <span style="font-size:.88rem;font-weight:600;color:#e2e8f0;">${c.title}</span>
      </div>
      ${c.desc ? `<div style="font-size:.82rem;color:#94a3b8;line-height:1.65;margin-top:2px;">${c.desc}</div>` : ''}
    </div>`).join('');

  const effectiveLine = effective_date
    ? `<div style="font-size:.78rem;color:#64748b;margin-top:5px;">生效日期：${effective_date}</div>`
    : '';

  const unsubLink = `https://www.quantedgefund.com/api/unsubscribe?e=${btoa(email)}`;

  return `<!DOCTYPE html>
<html lang="zh-Hans">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#0a0f1e;
             font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
  <div style="max-width:520px;margin:0 auto;padding:32px 16px;">
    <div style="background:#0D1626;border:1px solid #1e293b;border-radius:14px;padding:36px 32px;">

      <!-- Logo -->
      <div style="margin-bottom:6px;">
        <span style="font-size:1.2rem;font-weight:800;color:#e2e8f0;">Quant</span><span style="font-size:1.2rem;font-weight:800;color:#3B82F6;">Edge</span>
        <span style="margin-left:10px;font-size:.7rem;font-weight:600;padding:3px 9px;border-radius:20px;
                     background:rgba(245,158,11,.12);color:#f59e0b;border:1px solid rgba(245,158,11,.3)">Pro</span>
      </div>
      <div style="font-size:.78rem;color:#475569;margin-bottom:24px;">⚙️ 模型版本更新通知</div>

      <!-- 版本标识 -->
      <div style="background:rgba(59,130,246,.06);border:1px solid rgba(59,130,246,.2);
                  border-left:4px solid #3b82f6;border-radius:8px;padding:14px 18px;margin-bottom:20px;">
        <div style="font-size:.68rem;font-weight:700;text-transform:uppercase;
                    letter-spacing:.08em;color:#3b82f6;margin-bottom:6px;">版本更新</div>
        <div style="font-size:1rem;font-weight:700;color:#e2e8f0;">${version}</div>
        ${effectiveLine}
      </div>

      <!-- 概述 -->
      <div style="font-size:.87rem;color:#cbd5e1;line-height:1.75;margin-bottom:22px;">${summary}</div>

      <!-- 变更详情 -->
      <div style="font-size:.68rem;font-weight:700;text-transform:uppercase;
                  letter-spacing:.08em;color:#64748b;margin-bottom:12px;">本次变更详情</div>
      ${changesHtml}

      <!-- CTA -->
      <div style="text-align:center;margin:24px 0 8px;">
        <a href="${magicLink}"
           style="display:inline-block;padding:12px 32px;background:#3B82F6;color:#fff;
                  text-decoration:none;border-radius:8px;font-weight:700;font-size:.9rem;">
          查看最新仓位 →
        </a>
      </div>
      <div style="text-align:center;font-size:.73rem;color:#475569;margin-bottom:20px;">
        链接 7 天内有效，可重复点击
      </div>

      <!-- Footer -->
      <div style="padding-top:18px;border-top:1px solid #1e293b;
                  color:#475569;font-size:.73rem;line-height:1.8;">
        回测数据仅供参考，不构成投资建议。<br>
        <a href="https://www.quantedgefund.com"
           style="color:#3B82F6;text-decoration:none;">quantedgefund.com</a>
        &nbsp;·&nbsp;
        <a href="${unsubLink}" style="color:#475569;">退订邮件通知</a>
      </div>

    </div>
  </div>
</body>
</html>`;
}

export async function onRequestPost(context) {
  try {
    const { request, env } = context;

    // ── 鉴权 ─────────────────────────────────────────────────────
    const adminSecret = env.ADMIN_SECRET || '';
    const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
    if (!adminSecret || provided !== adminSecret) {
      return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
    }

    // ── 解析请求体 ───────────────────────────────────────────────
    let body = {};
    try { body = await request.json(); } catch {}

    const { version, summary, changes, effective_date } = body;
    const targets = Array.isArray(body.targets) && body.targets.length > 0
      ? new Set(body.targets.map(e => e.toLowerCase()))
      : null;

    // ── 参数校验 ─────────────────────────────────────────────────
    if (!version || typeof version !== 'string') {
      return Response.json({ ok: false, error: 'missing_version' }, { status: 400 });
    }
    if (!summary || typeof summary !== 'string') {
      return Response.json({ ok: false, error: 'missing_summary' }, { status: 400 });
    }
    if (!Array.isArray(changes) || !changes.some(c => c.title)) {
      return Response.json({ ok: false, error: 'missing_changes' }, { status: 400 });
    }

    // ── 分页拉取用户列表（仅 Pro）───────────────────────────────
    const allUserKeys = [];
    let userCursor;
    do {
      const page = await env.TIER1_KV.list({ prefix: 'user:', cursor: userCursor });
      allUserKeys.push(...page.keys);
      userCursor = page.list_complete ? undefined : page.cursor;
    } while (userCursor);

    let proUsers = [];
    for (let i = 0; i < allUserKeys.length; i += 50) {
      const batch   = allUserKeys.slice(i, i + 50);
      const results = await Promise.all(batch.map(k => env.TIER1_KV.get(k.name, { type: 'json' })));
      for (const u of results) {
        if (!u?.email || u.email === 'test@example.com') continue;
        if (u.tier !== 'pro') continue;
        proUsers.push(u);
      }
    }

    // targets 模式：按名单精准过滤；不在用户库的地址也加入（管理员测试）
    let filteredUsers;
    if (targets) {
      filteredUsers = proUsers.filter(u => targets.has(u.email.toLowerCase()));
      const seen = new Set(filteredUsers.map(u => u.email.toLowerCase()));
      for (const addr of targets) {
        if (!seen.has(addr)) filteredUsers.push({ email: addr, tier: 'pro' });
      }
    } else {
      filteredUsers = proUsers;
    }

    // ── 分页加载退订名单 ─────────────────────────────────────────
    const allUnsubKeys = [];
    let unsubCursor;
    do {
      const page = await env.TIER1_KV.list({ prefix: 'unsubscribed:', cursor: unsubCursor });
      allUnsubKeys.push(...page.keys);
      unsubCursor = page.list_complete ? undefined : page.cursor;
    } while (unsubCursor);
    const unsubSet = new Set(allUnsubKeys.map(k => k.name.replace('unsubscribed:', '').toLowerCase()));

    const sendableUsers = filteredUsers.filter(u => !unsubSet.has(u.email.toLowerCase()));

    // ── 逐用户发送 ───────────────────────────────────────────────
    const origin    = new URL(request.url).origin;
    const fromAddr  = env.RESEND_FROM || 'QuantEdge <noreply@quantedgefund.com>';
    const TOKEN_TTL = 7 * 24 * 3600;
    const now       = Date.now();

    let sent = 0, failed = 0;
    for (const user of sendableUsers) {
      // 生成专属 magic link
      const token = crypto.randomUUID();
      await env.TIER1_KV.put(
        `token:${token}`,
        JSON.stringify({ email: user.email, expires: now + TOKEN_TTL * 1000, page: 'tier2' }),
        { expirationTtl: TOKEN_TTL }
      );
      const magicLink = `${origin}/tier2?token=${token}`;

      const html = buildEmail({ email: user.email, version, summary, changes, effective_date, magicLink });

      try {
        const resp = await fetch('https://api.resend.com/emails', {
          method:  'POST',
          headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${env.RESEND_API_KEY}` },
          body:    JSON.stringify({
            from:    fromAddr,
            to:      user.email,
            subject: `QuantEdge 模型更新 · ${version}`,
            html,
          }),
        });
        if (resp.ok) { sent++; } else {
          failed++;
          console.warn(`send-model-update: failed for ${user.email}, status=${resp.status}`);
        }
      } catch (e) {
        failed++;
        console.error(`send-model-update: error for ${user.email}:`, e);
      }
    }

    // ── 记录发送历史 ─────────────────────────────────────────────
    try {
      const histKey = `send_history:model_update:${new Date().toISOString().replace(/[:.]/g, '-')}`;
      await env.TIER1_KV.put(histKey, JSON.stringify({
        type: 'model_update', version, sent, failed,
        total: sendableUsers.length,
        timestamp: new Date().toISOString(),
      }), { expirationTtl: 90 * 24 * 3600 });
    } catch {}

    return Response.json({ ok: true, sent, failed, total: sendableUsers.length });

  } catch (err) {
    console.error('send-model-update-email unhandled error:', err);
    return Response.json({ ok: false, error: 'internal_error', detail: err?.message }, { status: 500 });
  }
}
