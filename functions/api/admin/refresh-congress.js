/**
 * POST /api/admin/refresh-congress
 * 从 House/Senate Stock Watcher 抓取国会议员最近 120 天买入交易
 * 需要 Authorization: Bearer {ADMIN_SECRET}
 */

const SEC_UA = 'QuantEdge research contact@quantedgefund.com';

export async function onRequestPost(context) {
  const { request, env } = context;

  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!adminSecret || provided !== adminSecret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  try {
    const trades = await fetchCongressTrades();
    await env.TIER1_KV.put('tracker:congress:latest', JSON.stringify(trades));
    await env.TIER1_KV.put('tracker:congress:date', new Date().toISOString().split('T')[0]);

    return Response.json({
      ok: true,
      total: trades.length,
      preview: trades.slice(0, 3).map(t => `${t.person}: ${t.ticker} ${t.amount}`),
    });
  } catch (e) {
    return Response.json({ ok: false, error: e.message }, { status: 500 });
  }
}

async function fetchCongressTrades() {
  // Quiver Quant 公开端点（每日限额，Worker 轮转 IP 可正常使用）
  const resp = await fetch(
    'https://api.quiverquant.com/beta/live/congresstrading',
    {
      headers: {
        'User-Agent': 'Mozilla/5.0 (compatible; research-bot/1.0)',
        'Accept':     'application/json',
      },
    }
  );
  if (!resp.ok) throw new Error(`Quiver Quant HTTP ${resp.status}`);

  const raw = await resp.json();
  if (!Array.isArray(raw)) throw new Error('unexpected response format');

  const cutoff = new Date(Date.now() - 120 * 24 * 60 * 60 * 1000)
    .toISOString().split('T')[0];

  const trades = [];
  for (const t of raw) {
    const txRaw = (t.Transaction || '').toLowerCase();
    // 只保留买入和卖出，跳过 Exchange、Unknown 等
    const txType = txRaw.includes('purchase') || txRaw.includes('buy') ? 'buy'
                 : txRaw.includes('sale') || txRaw.includes('sell')    ? 'sell'
                 : null;
    if (!txType) continue;

    const ticker = (t.Ticker || '').trim().toUpperCase();
    if (!ticker || ticker.length > 6 || /[^A-Z.]/.test(ticker)) continue;

    const txDate = (t.TransactionDate || '').slice(0, 10);
    if (!txDate || txDate < cutoff) continue;

    // 从 Description 解析价格："SOLD 75 SHARES AT $72.22 FOR A TOTAL OF $5,416.50."
    const desc   = t.Description || '';
    const mShares = desc.match(/(\d[\d,]*)\s+SHARES/i);
    const mPrice  = desc.match(/AT\s+\$([0-9,]+\.?\d*)/i);
    const mTotal  = desc.match(/TOTAL\s+OF\s+\$([0-9,]+\.?\d*)/i);
    const shares  = mShares ? parseInt(mShares[1].replace(/,/g, ''))   : null;
    const price   = mPrice  ? parseFloat(mPrice[1].replace(/,/g, ''))  : null;
    const total   = mTotal  ? parseFloat(mTotal[1].replace(/,/g, ''))  : null;

    trades.push({
      ticker,
      asset:          '',
      person:         t.Representative || '',
      party:          t.Party || '',
      state:          '',
      amount:         t.Range || '',
      shares,
      price,
      total,
      txType,
      txDate,
      disclosureDate: (t.ReportDate || '').slice(0, 10),
      chamber:        (t.House || '').toLowerCase().includes('senate') ? 'senate' : 'house',
    });
  }

  return trades
    .sort((a, b) => b.txDate.localeCompare(a.txDate))
    .slice(0, 120);
}
