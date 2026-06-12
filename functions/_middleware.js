/**
 * 全局中间件 — 旧域名 301 重定向到新域名
 * 过渡期7天后删除此文件（2026-06-19 之后）
 */
export async function onRequest(context) {
  const url = new URL(context.request.url);
  const host = url.hostname;

  // 旧域名 → 301 永久重定向到新域名
  if (host === 'quantedgefund.com' || host === 'www.quantedgefund.com') {
    url.hostname = 'www.quantarcfund.com';
    return new Response(null, {
      status: 301,
      headers: { 'Location': url.toString() }
    });
  }

  return context.next();
}
