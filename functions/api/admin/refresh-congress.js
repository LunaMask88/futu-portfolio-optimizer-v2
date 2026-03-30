/**
 * POST /api/admin/refresh-congress
 * 从 Quiver Quant 抓取国会议员最近 120 天交易
 *
 * 需要环境变量:
 *   QUIVER_API_KEY  — 在 https://www.quiverquant.com/quiveredge/ 免费注册后获取
 *                     添加到 CF Pages → Settings → Environment Variables
 *   ADMIN_SECRET    — 本接口鉴权
 */

const QUIVER_URL = 'https://api.quiverquant.com/beta/live/congresstrading';
const UA         = 'Mozilla/5.0 (compatible; research-bot/1.0)';

export async function onRequestPost(context) {
  const { request, env } = context;

  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!adminSecret || provided !== adminSecret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  const quiverKey = env.QUIVER_API_KEY || '';
  if (!quiverKey) {
    return Response.json({
      ok: false,
      error: 'QUIVER_API_KEY 未配置。请在 quiverquant.com 免费注册后获取 API Key，并在 CF Pages → Settings → Environment Variables 中添加 QUIVER_API_KEY',
    }, { status: 500 });
  }

  try {
    const trades = await fetchQuiverTrades(quiverKey);
    await env.TIER1_KV.put('tracker:congress:latest', JSON.stringify(trades));
    await env.TIER1_KV.put('tracker:congress:date', new Date().toISOString().split('T')[0]);

    return Response.json({
      ok:      true,
      total:   trades.length,
      preview: trades.slice(0, 5).map(t => `${t.person}: ${t.ticker} ${t.txType} ${t.txDate}`),
    });
  } catch (e) {
    return Response.json({ ok: false, error: e.message }, { status: 500 });
  }
}

async function fetchQuiverTrades(apiKey) {
  const resp = await fetch(QUIVER_URL, {
    headers: {
      'User-Agent':    UA,
      'Accept':        'application/json',
      'Authorization': `Token ${apiKey}`,
    },
  });
  if (!resp.ok) throw new Error(`Quiver Quant HTTP ${resp.status}`);

  const raw    = await resp.json();
  if (!Array.isArray(raw)) throw new Error('unexpected response format');

  const cutoff = cutoffDate(120);
  const trades = [];

  for (const t of raw) {
    const txRaw = (t.Transaction || '').toLowerCase();
    const txType = txRaw.includes('purchase') || txRaw.includes('buy') ? 'buy'
                 : txRaw.includes('sale')     || txRaw.includes('sell') ? 'sell'
                 : null;
    if (!txType) continue;

    const ticker = (t.Ticker || '').trim().toUpperCase();
    if (!ticker || ticker.length > 6 || /[^A-Z.]/.test(ticker)) continue;

    const txDate = (t.TransactionDate || '').slice(0, 10);
    if (!txDate || txDate < cutoff) continue;

    trades.push({
      ticker,
      asset:          '',
      person:         t.Representative || '',
      party:          shortParty(t.Party || ''),
      state:          '',
      amount:         t.Range || '',
      shares:         null,
      price:          null,
      total:          null,
      txType,
      txDate,
      disclosureDate: (t.ReportDate || '').slice(0, 10),
      chamber:        (t.House || '').toLowerCase().includes('senate') ? 'senate' : 'house',
    });
  }

  return trades.sort((a, b) => b.txDate.localeCompare(a.txDate));
}

// ── 工具函数 ──────────────────────────────────────────────────
function cutoffDate(days) {
  return new Date(Date.now() - days * 86400000).toISOString().split('T')[0];
}

function normalizeDate(raw) {
  if (!raw) return null;
  // "10/08/2023" → "2023-10-08"  or  "2023-10-08" → unchanged
  const s = String(raw).trim();
  const m = s.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
  if (m) return `${m[3]}-${m[1].padStart(2,'0')}-${m[2].padStart(2,'0')}`;
  if (/^\d{4}-\d{2}-\d{2}/.test(s)) return s.slice(0, 10);
  return null;
}

function classifyType(raw) {
  const s = raw.toLowerCase();
  if (s.includes('purchase') || s.includes('buy') || s === 'buy')  return 'buy';
  if (s.includes('sale') || s.includes('sell') || s === 'sell')     return 'sell';
  return null;
}

function shortParty(raw) {
  const s = raw.toLowerCase();
  if (s.startsWith('r')) return 'R';
  if (s.startsWith('d')) return 'D';
  return 'I';
}
