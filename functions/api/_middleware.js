/**
 * CORS 中间件 — 适用于 /api/* 所有端点
 *
 * 允许来源：
 *   - https://www.quantarcfund.com（生产）
 *   - https://quantarcfund.com（裸域）
 *   - null（本地 file:// 打开 admin.html 时）
 * 其他来源：不附加 CORS 头（浏览器会拦截跨域请求）
 */

const ALLOWED_ORIGINS = new Set([
  'https://www.quantarcfund.com',
  'https://quantarcfund.com',
  'https://www.quantedgefund.com',   // 过渡期保留，2026-06-19 后删除
  'https://quantedgefund.com',       // 过渡期保留，2026-06-19 后删除
]);

function corsHeaders(origin) {
  // null origin = 本地文件访问（admin panel 直接打开时），允许
  const allow = ALLOWED_ORIGINS.has(origin) ? origin
    : origin === 'null' || !origin          ? '*'
    : null;
  if (!allow) return {};
  return {
    'Access-Control-Allow-Origin':      allow,
    'Access-Control-Allow-Methods':     'GET, POST, OPTIONS',
    'Access-Control-Allow-Headers':     'Authorization, Content-Type',
    'Access-Control-Allow-Credentials': allow !== '*' ? 'true' : 'false',
    'Access-Control-Max-Age':           '86400',
  };
}

export async function onRequest(context) {
  const origin = context.request.headers.get('Origin') || '';

  // OPTIONS 预检请求直接返回
  if (context.request.method === 'OPTIONS') {
    return new Response(null, { status: 204, headers: corsHeaders(origin) });
  }

  const response = await context.next();

  // 将 CORS 头合并进响应
  const headers = new Headers(response.headers);
  for (const [k, v] of Object.entries(corsHeaders(origin))) {
    headers.set(k, v);
  }
  return new Response(response.body, { status: response.status, headers });
}
