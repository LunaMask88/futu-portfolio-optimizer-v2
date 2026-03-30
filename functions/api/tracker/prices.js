/**
 * GET /api/tracker/prices?symbols=AAPL,MSFT,GOOGL
 * 代理 Yahoo Finance Spark API 获取最新收盘价
 * 返回: { "AAPL": 248.8, "MSFT": 415.2, ... }
 */
export async function onRequestGet(context) {
  const url     = new URL(context.request.url);
  const symbols = (url.searchParams.get('symbols') || '').trim();
  if (!symbols) return Response.json({});

  try {
    const yhResp = await fetch(
      `https://query1.finance.yahoo.com/v8/finance/spark?symbols=${encodeURIComponent(symbols)}&range=1d&interval=1d`,
      {
        headers: {
          'User-Agent':      'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
          'Accept':          'application/json',
          'Accept-Language': 'en-US,en;q=0.9',
        },
      }
    );
    if (!yhResp.ok) return Response.json({});

    const data   = await yhResp.json();
    const prices = {};
    for (const [sym, info] of Object.entries(data || {})) {
      const closes = info?.close;
      if (Array.isArray(closes) && closes.length) {
        const price = closes[closes.length - 1];
        if (price != null) prices[sym] = price;
      }
    }
    return Response.json(prices, {
      headers: { 'Cache-Control': 'public, max-age=300' },
    });
  } catch {
    return Response.json({});
  }
}
