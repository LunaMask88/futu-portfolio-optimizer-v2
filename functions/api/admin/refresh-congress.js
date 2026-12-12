/**
 * POST /api/admin/refresh-congress
 * 从 Capitol Trades 抓取国会议员最近 120 天交易（按 pubDate）
 * 数据源：capitoltrades.com（RSC JSON 格式，无需 API Key）
 */

const BASE = 'https://www.capitoltrades.com/trades';
const UA   = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';

export async function onRequestPost(context) {
  const { request, env } = context;

  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!adminSecret || provided !== adminSecret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  try {
    const trades = await fetchCapitolTrades();
    if (!trades || trades.length === 0) {
      return Response.json({
        ok: false,
        error: 'empty_scrape_preserved_existing_kv',
        message: 'Capitol Trades returned 0 trades; existing KV data preserved.',
        total: 0,
      }, { status: 502 });
    }
    const signals = generateCongressSignals(trades);
    const today = new Date().toISOString().split('T')[0];

    await Promise.all([
      env.TIER1_KV.put('tracker:congress:latest', JSON.stringify(trades)),
      env.TIER1_KV.put('tracker:congress:date', today),
      env.TIER1_KV.put('tracker:congress:signals', JSON.stringify({ date: today, signals })),
    ]);

    return Response.json({
      ok:      true,
      total:   trades.length,
      signals: signals.length,
      topSignals: signals.slice(0, 3).map(s => `${s.ticker} ${s.direction} ${s.level}`),
      preview: trades.slice(0, 5).map(t => `${t.person}: ${t.ticker} ${t.txType} ${t.txDate}`),
    });
  } catch (e) {
    return Response.json({ ok: false, error: e.message }, { status: 500 });
  }
}

// ── 核心抓取：Capitol Trades RSC 格式 ─────────────────────────────
async function fetchCapitolTrades() {
  const cutoff = cutoffDate(120);
  const allTrades = [];
  const BATCH = 5;   // 每批并发请求数
  const PAGE_SIZE = 100;
  const MAX_PAGES = 35;

  for (let batchStart = 1; batchStart <= MAX_PAGES; batchStart += BATCH) {
    const pages = [];
    for (let p = batchStart; p < batchStart + BATCH && p <= MAX_PAGES; p++) {
      pages.push(p);
    }

    // 并发抓取一批页面
    const results = await Promise.all(pages.map(p => fetchPage(p, PAGE_SIZE)));

    let hitCutoff = false;
    for (const raw of results) {
      if (!raw || raw.length === 0) { hitCutoff = true; break; }

      for (const t of raw) {
        const pubDate = (t.pubDate || '').slice(0, 10);
        if (pubDate && pubDate < cutoff) { hitCutoff = true; break; }

        // 只保留近 120 天内实际发生的交易
        const txDate = t.txDate || '';
        if (!txDate || txDate < cutoff) continue;

        // 解析 ticker（格式如 "GOOGL:US"）
        const rawTicker = (t.issuer?.issuerTicker || '').split(':')[0].trim().toUpperCase();
        if (!rawTicker || rawTicker.length > 6 || /[^A-Z.]/.test(rawTicker)) continue;

        const txType = t.txType === 'buy' ? 'buy' : t.txType === 'sell' ? 'sell' : null;
        if (!txType) continue;

        const pol    = t.politician || {};
        const person = `${pol.firstName || ''} ${pol.lastName || ''}`.trim();
        if (!person) continue;

        allTrades.push({
          ticker:         rawTicker,
          asset:          t.issuer?.issuerName || '',
          person,
          party:          shortParty(pol.party || ''),
          state:          (pol._stateId || '').toUpperCase(),
          amount:         fmtValue(t.value),
          shares:         null,
          price:          t.price ?? null,
          total:          t.value ?? null,
          txType,
          txDate,
          disclosureDate: (t.pubDate || '').slice(0, 10),
          chamber:        t.chamber === 'senate' ? 'senate' : 'house',
        });
      }
      if (hitCutoff) break;
    }
    if (hitCutoff) break;
  }

  // 去重（同一人同一 ticker 同一天可能有多条）
  const seen = new Set();
  const unique = allTrades.filter(t => {
    const key = `${t.person}|${t.ticker}|${t.txDate}|${t.txType}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });

  return unique.sort((a, b) => b.txDate.localeCompare(a.txDate));
}

async function fetchPage(page, pageSize) {
  try {
    const resp = await fetch(
      `${BASE}?page=${page}&pageSize=${pageSize}&sort=-pubDate`,
      {
        headers: {
          'User-Agent': UA,
          'RSC':        '1',
          'Accept':     'text/x-component',
        },
      }
    );
    if (!resp.ok) return null;
    const text = await resp.text();
    return extractTradesFromRSC(text);
  } catch {
    return null;
  }
}

// ── RSC 格式解析：提取 data 数组 ──────────────────────────────────
function extractTradesFromRSC(text) {
  const marker = '"data":[{"_issuerId"';
  const idx = text.indexOf(marker);
  if (idx === -1) return [];

  const arrayStart = text.indexOf('[', idx + '"data":'.length);
  if (arrayStart === -1) return [];

  let depth = 0, i = arrayStart;
  while (i < text.length) {
    if (text[i] === '[') depth++;
    else if (text[i] === ']') { depth--; if (depth === 0) break; }
    i++;
  }

  try {
    return JSON.parse(text.slice(arrayStart, i + 1));
  } catch {
    return [];
  }
}

// ── 国会交易信号生成（近30天，按 ticker 聚合）────────────────────────
function generateCongressSignals(trades) {
  const cutoff = new Date(Date.now() - 30 * 86400000).toISOString().split('T')[0];
  const recent = trades.filter(t => t.txDate >= cutoff);

  const byTicker = {};
  recent.forEach(t => {
    if (!t.ticker) return;
    if (!byTicker[t.ticker]) byTicker[t.ticker] = { ticker: t.ticker, asset: t.asset, buys: [], sells: [] };
    if (t.txType === 'buy') byTicker[t.ticker].buys.push(t);
    else                    byTicker[t.ticker].sells.push(t);
  });

  const signals = [];

  for (const { ticker, asset, buys, sells } of Object.values(byTicker)) {
    const total = buys.length + sells.length;

    // ── 买入信号 ──
    if (buys.length > 0) {
      const uniqueBuyers = [...new Set(buys.map(t => t.person))];
      const parties      = new Set(buys.map(t => t.party));
      const hasSenator   = buys.some(t => t.chamber === 'senate');
      const hasLarge     = buys.some(t => (t.total || 0) >= 500_000);
      const buyRatio     = total > 0 ? buys.length / total : 1;

      let score = 0;
      score += Math.min(uniqueBuyers.length, 4);          // 最多+4（人数）
      if (parties.has('R') && parties.has('D')) score += 2; // 两党共识
      if (hasSenator)   score += 1;                         // 参议员参与
      if (hasLarge)     score += 2;                         // 大额买入
      if (buys.length >= 3) score += 1;                     // 集中爆发
      if (buyRatio >= 0.8)  score += 1;                     // 净买入比高

      const level = score >= 8 ? '★★★' : score >= 5 ? '★★' : score >= 3 ? '★' : null;
      if (level) {
        signals.push({
          ticker, asset, direction: 'buy', score, level,
          buyCount:   uniqueBuyers.length,
          bipartisan: parties.has('R') && parties.has('D'),
          hasSenator, hasLarge,
          clusterBuy: buys.length >= 3,
          buyers: buys.slice(0, 5).map(t => ({
            person: t.person, party: t.party, chamber: t.chamber,
            amount: t.amount, txDate: t.txDate,
          })),
          lastDate: buys[0].txDate,
        });
      }
    }

    // ── 卖出警告（≥3 位不同议员卖出）──
    if (sells.length > 0) {
      const uniqueSellers = [...new Set(sells.map(t => t.person))];
      if (uniqueSellers.length >= 3) {
        const parties = new Set(sells.map(t => t.party));
        signals.push({
          ticker, asset, direction: 'sell',
          score: uniqueSellers.length,
          level: uniqueSellers.length >= 5 ? '★★★' : '★★',
          sellCount: uniqueSellers.length,
          bipartisan: parties.has('R') && parties.has('D'),
          sellers: sells.slice(0, 5).map(t => ({
            person: t.person, party: t.party, chamber: t.chamber,
            amount: t.amount, txDate: t.txDate,
          })),
          lastDate: sells[0].txDate,
        });
      }
    }
  }

  // 按信号级别排序，同级按分数排
  const lvRank = { '★★★': 3, '★★': 2, '★': 1 };
  return signals.sort((a, b) => {
    if (lvRank[b.level] !== lvRank[a.level]) return lvRank[b.level] - lvRank[a.level];
    return b.score - a.score;
  });
}

// ── 工具函数 ──────────────────────────────────────────────────────
function cutoffDate(days) {
  return new Date(Date.now() - days * 86400000).toISOString().split('T')[0];
}

function shortParty(raw) {
  const s = (raw || '').toLowerCase();
  if (s.startsWith('r')) return 'R';
  if (s.startsWith('d')) return 'D';
  return 'I';
}

function fmtValue(v) {
  if (!v) return '';
  if (v >= 1_000_000) return `$${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000)     return `$${(v / 1_000).toFixed(0)}K`;
  return `$${v}`;
}
