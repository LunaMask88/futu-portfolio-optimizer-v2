/**
 * POST /api/feedback
 *
 * 接收 Pro 用户 NPS 调查提交，写入 TIER1_KV。
 *
 * 请求体（JSON）：
 *   { pain_score: 0-10, last_action: string, top_improvement: string }
 *
 * 鉴权：需有效 tier1_session cookie（free 或 pro 均可提交）
 * 去重：同一邮箱 30 天内只接受一次提交，重复返回 409
 *
 * KV key: feedback:{email}:{timestamp_ms}  TTL 365天
 */

function parseCookies(request) {
  const cookies = {};
  for (const part of (request.headers.get('Cookie') || '').split(';')) {
    const idx = part.indexOf('=');
    if (idx < 0) continue;
    const k = part.slice(0, idx).trim();
    const v = part.slice(idx + 1).trim();
    if (k) cookies[k] = v;
  }
  return cookies;
}

const DEDUP_WINDOW_MS = 30 * 24 * 60 * 60 * 1000; // 30 天

export async function onRequestPost(context) {
  const { request, env } = context;

  // ── 鉴权 ─────────────────────────────────────────────────────────
  const cookies = parseCookies(request);
  const token =
    cookies['tier1_session'] ||
    (request.headers.get('Authorization') || '').replace('Bearer ', '').trim() ||
    null;

  if (!token) {
    return Response.json({ ok: false, error: 'unauthenticated' }, { status: 401 });
  }

  const session = await env.TIER1_KV.get(`session:${token}`, { type: 'json' });
  if (!session || Date.now() >= session.expires) {
    return Response.json({ ok: false, error: 'session_expired' }, { status: 401 });
  }

  const email = session.email;
  if (!email) {
    return Response.json({ ok: false, error: 'invalid_session' }, { status: 401 });
  }

  // ── 去重检查：30 天内是否已提交过 ───────────────────────────────
  const existingKeys = await env.TIER1_KV.list({ prefix: `feedback:${email}:` });
  const now = Date.now();
  for (const k of existingKeys.keys) {
    const ts = parseInt(k.name.split(':')[2] || '0', 10);
    if (ts && (now - ts) < DEDUP_WINDOW_MS) {
      return Response.json({ ok: false, error: 'already_submitted' }, { status: 409 });
    }
  }

  // ── 解析请求体 ───────────────────────────────────────────────────
  let body;
  try {
    body = await request.json();
  } catch {
    return Response.json({ ok: false, error: 'invalid_json' }, { status: 400 });
  }

  const painScore    = body.pain_score;
  const lastAction   = String(body.last_action   || '').trim().slice(0, 500);
  const topImprove   = String(body.top_improvement || '').trim().slice(0, 500);

  // 至少一个文字字段非空
  if (!lastAction && !topImprove) {
    return Response.json({ ok: false, error: 'empty_response' }, { status: 400 });
  }

  // pain_score 合法性（可不填）
  if (painScore !== undefined && painScore !== null) {
    const score = Number(painScore);
    if (isNaN(score) || score < 0 || score > 10) {
      return Response.json({ ok: false, error: 'invalid_pain_score' }, { status: 400 });
    }
  }

  // ── 写入 KV ─────────────────────────────────────────────────────
  const kvKey = `feedback:${email}:${now}`;
  const payload = {
    email,
    pain_score:       painScore ?? null,
    last_action:      lastAction,
    top_improvement:  topImprove,
    timestamp:        new Date(now).toISOString(),
  };

  await env.TIER1_KV.put(kvKey, JSON.stringify(payload), {
    expirationTtl: 365 * 24 * 3600,
  });

  return Response.json({ ok: true });
}
