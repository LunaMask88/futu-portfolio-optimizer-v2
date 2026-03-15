/**
 * POST /api/admin/send-failure-email
 *
 * 每日任务失败时由 run_daily_v2.sh 调用，向管理员发送故障告警邮件。
 * Body: { exit_code, failed_step, run_date, log_tail }
 *
 * 认证：Authorization: Bearer {ADMIN_SECRET}
 * KV 绑定：TIER1_KV
 * 环境变量：ADMIN_SECRET、RESEND_API_KEY、RESEND_FROM、ADMIN_EMAIL
 */

export async function onRequestPost(context) {
  const { request, env } = context;

  // 验证 Admin Token
  const token = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!env.ADMIN_SECRET || token !== env.ADMIN_SECRET) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  let body = {};
  try { body = await request.json(); } catch { /* 忽略解析失败 */ }

  const exitCode   = body.exit_code   ?? '?';
  const failedStep = body.failed_step ?? 'unknown';
  const runDate    = body.run_date    ?? new Date().toISOString().split('T')[0];
  const logTail    = (body.log_tail   ?? '（无日志）').replace(/↵/g, '\n');

  // 目标邮箱：优先用 ADMIN_EMAIL 环境变量，回退到 RESEND_FROM 的地址部分
  const fromAddr = env.RESEND_FROM || 'QuantEdge <noreply@quantedgefund.com>';
  const toAddr   = env.ADMIN_EMAIL
    || (env.RESEND_FROM || '').replace(/^.*<(.+)>.*$/, '$1')
    || 'admin@quantedgefund.com';

  const logHtml = logTail
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .split('\n')
    .map(line => {
      const isError = /error|exception|traceback|failed|退出码:\s*[^0]/i.test(line);
      return `<span style="color:${isError ? '#F87171' : '#94A3B8'}">${line}</span>`;
    })
    .join('\n');

  const html = `
<div style="font-family:-apple-system,'PingFang SC',monospace;max-width:640px;margin:0 auto;
            background:#0D1626;color:#F1F5F9;border-radius:14px;
            border:1px solid #7F1D1D;overflow:hidden;">

  <!-- 红色警告头 -->
  <div style="padding:20px 32px;background:#450A0A;border-bottom:1px solid #7F1D1D;">
    <div style="font-size:1rem;font-weight:800;color:#FCA5A5;margin-bottom:4px;">
      ⚠️ QuantEdge 每日任务失败
    </div>
    <div style="font-size:0.78rem;color:#F87171;">
      ${runDate} · 步骤：${failedStep} · 退出码：${exitCode}
    </div>
  </div>

  <div style="padding:24px 32px;">

    <!-- 摘要信息 -->
    <div style="background:#1A0A0A;border:1px solid #7F1D1D;border-radius:8px;
                padding:16px 20px;margin-bottom:20px;">
      <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px;font-size:0.82rem;">
        <div>
          <div style="color:#6B7280;font-size:0.65rem;letter-spacing:1px;margin-bottom:3px;">运行日期</div>
          <div style="color:#F1F5F9;font-weight:600;">${runDate}</div>
        </div>
        <div>
          <div style="color:#6B7280;font-size:0.65rem;letter-spacing:1px;margin-bottom:3px;">失败步骤</div>
          <div style="color:#FCA5A5;font-weight:600;">${failedStep}</div>
        </div>
        <div>
          <div style="color:#6B7280;font-size:0.65rem;letter-spacing:1px;margin-bottom:3px;">退出码</div>
          <div style="color:#F87171;font-weight:700;">${exitCode}</div>
        </div>
      </div>
    </div>

    <!-- 日志输出 -->
    <div style="margin-bottom:20px;">
      <div style="font-size:0.7rem;font-weight:700;letter-spacing:2px;text-transform:uppercase;
                  color:#6B7280;margin-bottom:10px;">日志尾部（最后 20 行）</div>
      <pre style="background:#030712;border:1px solid #1E2E45;border-radius:8px;
                  padding:16px;font-family:'SF Mono','Fira Code',monospace;
                  font-size:0.75rem;line-height:1.7;overflow:auto;
                  white-space:pre-wrap;word-break:break-all;max-height:400px;">${logHtml}</pre>
    </div>

    <!-- 操作提示 -->
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:8px;
                padding:14px 18px;font-size:0.82rem;color:#94A3B8;line-height:1.8;">
      <strong style="color:#CBD5E1;">排查步骤：</strong><br>
      1. 检查 <code style="color:#60A5FA;">run_history_v2/run.log</code> 获取完整日志<br>
      2. 确认 yfinance 是否因市场假期返回空数据<br>
      3. 检查 Python 依赖版本 <code style="color:#60A5FA;">pip list</code><br>
      4. 手动重跑：<code style="color:#60A5FA;">bash run_daily_v2.sh</code>
    </div>
  </div>

  <div style="padding:14px 32px;border-top:1px solid #1E2E45;
              color:#374151;font-size:0.7rem;">
    QuantEdge 系统自动告警 · ${new Date().toISOString()}
  </div>
</div>`;

  try {
    const resp = await fetch('https://api.resend.com/emails', {
      method: 'POST',
      headers: {
        'Content-Type':  'application/json',
        'Authorization': `Bearer ${env.RESEND_API_KEY}`,
      },
      body: JSON.stringify({
        from:    fromAddr,
        to:      toAddr,
        subject: `🚨 QuantEdge 任务失败 — ${runDate} (步骤: ${failedStep}, 退出码: ${exitCode})`,
        html,
      }),
    });

    if (!resp.ok) {
      const errText = await resp.text();
      console.error('[send-failure-email] Resend error:', resp.status, errText);
      return Response.json({ ok: false, error: 'email_failed', detail: errText }, { status: 500 });
    }

    return Response.json({ ok: true, to: toAddr, run_date: runDate });
  } catch (e) {
    console.error('[send-failure-email] fetch error:', e);
    return Response.json({ ok: false, error: String(e) }, { status: 500 });
  }
}
