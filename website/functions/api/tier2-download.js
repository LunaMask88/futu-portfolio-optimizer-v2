/**
 * GET /api/tier2-download?file=positions
 * GET /api/tier2-download?file=hk
 *
 * 验证 session + tier='pro' → 从 KV 读取 base64 编码的 Excel 文件 → 返回二进制下载。
 * KV 绑定：TIER1_KV
 *
 * KV Keys：
 *   tier2:file:positions_latest  — 每日仓位报告 Excel
 *   tier2:file:hk_review_latest  — 高股息低波动模型 Excel
 */
function parseCookies(request) {
  const header  = request.headers.get('Cookie') || '';
  const cookies = {};
  for (const part of header.split(';')) {
    const idx = part.indexOf('=');
    if (idx < 0) continue;
    const k = part.slice(0, idx).trim();
    const v = part.slice(idx + 1).trim();
    if (k) cookies[k] = v;
  }
  return cookies;
}

const FILE_MAP = {
  positions: 'tier2:file:positions_latest',
  hk:        'tier2:file:hk_review_latest',
};

export async function onRequestGet(context) {
  const { request, env } = context;

  // ── 1. 鉴权 ──────────────────────────────────────────────────────
  const cookies      = parseCookies(request);
  const sessionToken = cookies['tier1_session']
    || (request.headers.get('Authorization') || '').replace('Bearer ', '').trim() || null;

  if (!sessionToken) {
    return Response.json({ ok: false, error: 'not_authenticated' }, { status: 401 });
  }

  const sessionData = await env.TIER1_KV.get(`session:${sessionToken}`, { type: 'json' });
  if (!sessionData || Date.now() > sessionData.expires) {
    return Response.json({ ok: false, error: 'session_expired' }, { status: 401 });
  }

  const userRaw  = await env.TIER1_KV.get(`user:${sessionData.email}`);
  const userData = userRaw ? JSON.parse(userRaw) : null;
  if (!userData || userData.tier !== 'pro') {
    return Response.json({ ok: false, error: 'upgrade_required' }, { status: 403 });
  }

  // ── 2. 参数校验 ────────────────────────────────────────────────
  const fileKey = new URL(request.url).searchParams.get('file') || '';
  const kvKey   = FILE_MAP[fileKey];
  if (!kvKey) {
    return Response.json({ ok: false, error: 'invalid_file' }, { status: 400 });
  }

  // ── 3. 读取 KV ────────────────────────────────────────────────
  const raw = await env.TIER1_KV.get(kvKey);
  if (!raw) {
    return Response.json({ ok: false, error: 'file_not_ready' }, { status: 404 });
  }

  let fileData;
  try {
    fileData = JSON.parse(raw);
  } catch {
    return Response.json({ ok: false, error: 'file_corrupt' }, { status: 500 });
  }

  // ── 4. base64 → 二进制 ────────────────────────────────────────
  let bytes;
  try {
    const binaryStr = atob(fileData.data_b64);
    bytes = new Uint8Array(binaryStr.length);
    for (let i = 0; i < binaryStr.length; i++) {
      bytes[i] = binaryStr.charCodeAt(i);
    }
  } catch {
    return Response.json({ ok: false, error: 'decode_failed' }, { status: 500 });
  }

  return new Response(bytes, {
    headers: {
      'Content-Type':        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      'Content-Disposition': `attachment; filename="${fileData.filename || fileKey + '.xlsx'}"`,
      'Cache-Control':       'no-store',
      'X-Updated':           fileData.updated || '',
    },
  });
}
