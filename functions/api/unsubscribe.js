// GET /api/unsubscribe?e=BASE64(email)
// 公开端点，无需 auth。写入 KV unsubscribed:{email}=true，重定向到确认页。

export async function onRequestGet(context) {
  const { request, env } = context;
  const url   = new URL(request.url);
  const raw   = url.searchParams.get('e') || '';

  let email;
  try {
    email = atob(raw.replace(/-/g,'+').replace(/_/g,'/')).trim().toLowerCase();
  } catch {
    return Response.redirect(new URL('/unsubscribe?status=invalid', url.origin).href, 302);
  }

  if (!email || !email.includes('@')) {
    return Response.redirect(new URL('/unsubscribe?status=invalid', url.origin).href, 302);
  }

  try {
    await env.TIER1_KV.put(`unsubscribed:${email}`, 'true');
  } catch {
    // KV 写入失败：重定向到错误页，不让用户误以为退订成功
    return Response.redirect(new URL('/unsubscribe?status=error', url.origin).href, 302);
  }

  return Response.redirect(
    new URL(`/unsubscribe?status=ok&e=${encodeURIComponent(btoa(email))}`, url.origin).href,
    302
  );
}
