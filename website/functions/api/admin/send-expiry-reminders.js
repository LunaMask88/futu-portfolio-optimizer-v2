// /api/admin/send-expiry-reminders
// 每日由 run_daily_v2.sh 调用。
// 查找 pro_expires_at 在 1 / 3 / 7 天内的 Pro 用户，
// 每个时间窗口只发一次（KV 去重），到期后停止。

export async function onRequestPost(context) {
  const { request, env } = context;

  // ── Auth ────────────────────────────────────────────────────────
  const token = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!env.ADMIN_SECRET || token !== env.ADMIN_SECRET) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  const now  = Date.now();
  const DAY  = 1000 * 60 * 60 * 24;
  const from = env.RESEND_FROM || 'QuantEdge <noreply@quantedgefund.com>';
  let sent = 0, skipped = 0;

  // ── 遍历所有用户，筛选即将到期的 Pro ────────────────────────────
  let cursor = null;
  const candidates = [];

  do {
    const listResp = await env.TIER1_KV.list({
      prefix: 'user:',
      ...(cursor ? { cursor } : {}),
    });
    for (const key of listResp.keys) {
      const u = await env.TIER1_KV.get(key.name, { type: 'json' });
      if (!u?.email || u.tier !== 'pro' || !u.pro_expires_at) continue;
      const expiresMs = new Date(u.pro_expires_at).getTime();
      const daysLeft  = Math.ceil((expiresMs - now) / DAY);
      if (daysLeft < 0 || daysLeft > 8) continue; // 已过期或距到期 >8 天
      candidates.push({ email: u.email, daysLeft, expDateStr: new Date(expiresMs).toISOString().slice(0, 10) });
    }
    cursor = listResp.list_complete ? null : listResp.cursor;
  } while (cursor);

  // ── 逐个发送，按窗口去重 ────────────────────────────────────────
  for (const { email, daysLeft, expDateStr } of candidates) {
    // 判断落入哪个提醒窗口
    let bucket = null;
    if (daysLeft >= 6 && daysLeft <= 8) bucket = 'w7';  // ~7 天
    else if (daysLeft >= 2 && daysLeft <= 4) bucket = 'w3'; // ~3 天
    else if (daysLeft >= 0 && daysLeft <= 1) bucket = 'w1'; // ~1 天
    if (!bucket) { skipped++; continue; }

    // KV 去重：同一窗口已发送则跳过
    const dedupKey = `expiry_reminder:${email}`;
    const existing = (await env.TIER1_KV.get(dedupKey, { type: 'json' })) || {};
    if (existing[bucket]) { skipped++; continue; }

    // 构建邮件
    const isUrgent  = daysLeft <= 1;
    const isMid     = daysLeft <= 3;
    const daysText  = daysLeft <= 1 ? '明天' : `${daysLeft} 天`;
    const urgency   = isUrgent ? '🚨 最后提醒' : isMid ? '⚠️ 即将到期' : '📢 续费提醒';
    const subject   = `${urgency}：您的 QuantEdge Pro 将在 ${daysText} 到期`;
    const html      = buildExpiryEmail({ email, daysLeft, expDateStr });

    // 发送
    try {
      const resp = await fetch('https://api.resend.com/emails', {
        method:  'POST',
        headers: {
          'Content-Type':  'application/json',
          'Authorization': `Bearer ${env.RESEND_API_KEY}`,
        },
        body: JSON.stringify({ from, to: email, subject, html }),
      });
      if (resp.ok) {
        // 标记此窗口已发送，30 天后过期（到时订阅已续费或彻底过期）
        await env.TIER1_KV.put(
          dedupKey,
          JSON.stringify({ ...existing, [bucket]: true }),
          { expirationTtl: 86400 * 30 },
        );
        sent++;
      } else {
        skipped++;
      }
    } catch {
      skipped++;
    }

    // 限速：避免触发 Resend 频率限制
    await new Promise(r => setTimeout(r, 300));
  }

  // 记录发送历史
  try {
    const histKey = 'admin:send_history';
    const existing = (await env.TIER1_KV.get(histKey, { type: 'json' })) || [];
    const entry = {
      type: 'expiry',
      sent: sent,
      skipped: skipped,
      date: new Date().toISOString().slice(0, 16).replace('T', ' '),
    };
    await env.TIER1_KV.put(histKey, JSON.stringify([entry, ...existing].slice(0, 20)));
  } catch {}

  return Response.json({ ok: true, sent, skipped, candidates: candidates.length });
}

// ── 邮件模板 ─────────────────────────────────────────────────────
function buildExpiryEmail({ email, daysLeft, expDateStr }) {
  const isUrgent    = daysLeft <= 1;
  const isMid       = daysLeft <= 3;
  const accentColor = isUrgent ? '#EF4444' : isMid ? '#F59E0B' : '#3B82F6';
  const emoji       = isUrgent ? '🚨' : isMid ? '⚠️' : '📢';
  const daysText    = daysLeft <= 1 ? '明天' : `${daysLeft} 天`;
  const renewUrl    = 'https://www.quantedgefund.com/tier1';

  const benefits = [
    ['📊', '每日 Pro 完整信号报告（持仓权重 + 风险指标）'],
    ['🎯', '8大核心策略 + 元策略组合信号'],
    ['📈', '月度绩效报告（基准对比分析）'],
    ['🔔', '制度切换实时提醒'],
  ];

  const benefitsHtml = benefits.map(([icon, text]) => `
    <tr>
      <td style="padding:6px 0;font-size:1.1rem;vertical-align:top;width:28px;">${icon}</td>
      <td style="padding:6px 0;font-size:.84rem;color:#94A3B8;line-height:1.5;">${text}</td>
    </tr>`).join('');

  return `<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>QuantEdge Pro 续费提醒</title>
</head>
<body style="margin:0;padding:0;background:#070D1A;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
<div style="max-width:600px;margin:0 auto;padding:40px 24px;">

  <!-- Logo -->
  <div style="text-align:center;margin-bottom:32px;">
    <div style="font-size:1.6rem;font-weight:800;letter-spacing:-0.5px;color:#F1F5F9;">
      Quant<span style="color:#00D4AA;">Edge</span>
    </div>
    <div style="font-size:.75rem;color:#64748B;margin-top:4px;letter-spacing:.1em;text-transform:uppercase;">
      Pro Member Notice
    </div>
  </div>

  <!-- Alert card -->
  <div style="background:#0D1626;border:1px solid ${accentColor}50;border-radius:12px;padding:28px;margin-bottom:20px;text-align:center;">
    <div style="font-size:2.4rem;margin-bottom:12px;">${emoji}</div>
    <div style="font-size:1.15rem;font-weight:700;color:#F1F5F9;margin-bottom:8px;">
      您的 Pro 会员将在 <span style="color:${accentColor};">${daysText}</span> 后到期
    </div>
    <div style="font-size:.85rem;color:#94A3B8;">
      到期日期：<strong style="color:#CBD5E1;">${expDateStr}</strong>
    </div>
  </div>

  <!-- Benefits -->
  <div style="background:#0D1626;border:1px solid #1E2E45;border-radius:12px;padding:22px 24px;margin-bottom:24px;">
    <div style="font-size:.82rem;font-weight:600;color:#CBD5E1;margin-bottom:12px;">续费后继续享有：</div>
    <table style="border-collapse:collapse;width:100%;">
      ${benefitsHtml}
    </table>
  </div>

  <!-- CTA -->
  <div style="text-align:center;margin-bottom:32px;">
    <a href="${renewUrl}"
       style="display:inline-block;padding:14px 40px;background:#00D4AA;color:#000;font-size:.95rem;font-weight:700;border-radius:8px;text-decoration:none;">
      立即续费 →
    </a>
    <div style="font-size:.75rem;color:#475569;margin-top:10px;">
      到期后账户自动降级为 Free，历史数据保留不删除
    </div>
  </div>

  <!-- Footer -->
  <div style="border-top:1px solid #1E2E45;padding-top:20px;text-align:center;">
    <div style="font-size:.73rem;color:#475569;line-height:2;">
      此邮件发送至 ${email}<br>
      QuantEdge · 量化驱动，理性投资<br>
      <a href="https://www.quantedgefund.com" style="color:#00D4AA;text-decoration:none;">quantedgefund.com</a>
    </div>
  </div>

</div>
</body>
</html>`;
}
