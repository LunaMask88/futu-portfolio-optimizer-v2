/**
 * POST /api/admin/send-trial-emails
 *
 * Nurture 序列现已合并到 send-daily-emails.js 统一处理。
 * 此端点保留以兼容 tier_delivery.py 的调用，直接返回成功。
 */
export async function onRequestPost(context) {
  const { request, env } = context;
  const token = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!env.ADMIN_SECRET || token !== env.ADMIN_SECRET) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }
  return Response.json({ ok: true, sent: 0, skipped: 0, note: 'handled_by_send-daily-emails' });
}
