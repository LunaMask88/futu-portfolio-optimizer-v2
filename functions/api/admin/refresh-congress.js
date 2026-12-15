/**
 * POST /api/admin/refresh-congress
 * 抓取美国国会议员最近 120 天 STOCK Act 披露交易
 * 3 级容错数据源：
 *   1. Capitol Trades BFF JSON API（bff.capitoltrades.com/trades）
 *   2. Capitol Trades RSC / Next.js flight stream（兼容转义与未转义 JSON）
 *   3. Bargo Free Congress Trades REST API（bargo.ai/free-apis/congress/v1/trades，免 Key / 可选 BARGO_API_KEY）
 */

const CAPITOL_BFF  = 'https://bff.capitoltrades.com/trades';
const CAPITOL_WEB  = 'https://www.capitoltrades.com/trades';
const BARGO_TRADES = 'https://www.bargo.ai/free-apis/congress/v1/trades';
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';

export async function onRequestPost(context) {
  const { request, env } = context;

  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!adminSecret || provided !== adminSecret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  try {
    const { trades, source, attempts } = await fetchCongressTradesWithFallback(env);
    if (!trades || trades.length === 0) {
      return Response.json({
        ok: false,
        error: 'empty_scrape_preserved_existing_kv',
        message: 'All congress trade sources returned 0 trades; existing KV data preserved.',
        attempts,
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
      source,
      total:   trades.length,
      signals: signals.length,
      topSignals: signals.slice(0, 3).map(s => `${s.ticker} ${s.direction} ${s.level}`),
      preview: trades.slice(0, 5).map(t => `${t.person}: ${t.ticker} ${t.txType} ${t.txDate}`),
    });
  } catch (e) {
    return Response.json({ ok: false, error: e.message }, { status: 500 });
  }
}

// ── 3 级数据源容错调度 ─────────────────────────────────────────────
async function fetchCongressTradesWithFallback(env) {
  const attempts = [];

  // Tier 1: Capitol Trades BFF JSON
  try {
    const bffTrades = await fetchCapitolTradesBFF();
    attempts.push({ source: 'capitoltrades_bff', count: bffTrades.length });
    if (bffTrades.length > 0) {
      return { trades: bffTrades, source: 'capitoltrades_bff', attempts };
    }
  } catch (e) {
    attempts.push({ source: 'capitoltrades_bff', error: e.message });
  }

  // Tier 2: Capitol Trades RSC / Next.js flight stream
  try {
    const rscTrades = await fetchCapitolTradesRSC();
    attempts.push({ source: 'capitoltrades_rsc', count: rscTrades.length });
    if (rscTrades.length > 0) {
      return { trades: rscTrades, source: 'capitoltrades_rsc', attempts };
    }
  } catch (e) {
    attempts.push({ source: 'capitoltrades_rsc', error: e.message });
  }

  // Tier 3: Bargo Free Congress Trades API（无需 Key 即可读取，配 BARGO_API_KEY 提升配额）
  try {
    const bargoTrades = await fetchBargoTrades(env.BARGO_API_KEY || '');
    attempts.push({ source: 'bargo_api', count: bargoTrades.length });
    if (bargoTrades.length > 0) {
      return { trades: bargoTrades, source: 'bargo_api', attempts };
    }
  } catch (e) {
    attempts.push({ source: 'bargo_api', error: e.message });
  }

  return { trades: [], source: 'none', attempts };
}

// ── Tier 1: Capitol Trades BFF JSON API ────────────────────────────
async function fetchCapitolTradesBFF() {
  const cutoff = cutoffDate(120);
  const allTrades = [];
  const BATCH = 4;
  const PAGE_SIZE = 100;
  const MAX_PAGES = 20;

  for (let batchStart = 1; batchStart <= MAX_PAGES; batchStart += BATCH) {
    const pages = [];
    for (let p = batchStart; p < batchStart + BATCH && p <= MAX_PAGES; p++) {
      pages.push(p);
    }

    const results = await Promise.all(pages.map(p => fetchBFFPage(p, PAGE_SIZE)));
    let hitCutoff = false;

    for (const raw of results) {
      if (!raw || raw.length === 0) { hitCutoff = true; break; }
      for (const t of raw) {
        const pubDate = (t.pubDate || '').slice(0, 10);
        if (pubDate && pubDate < cutoff) { hitCutoff = true; break; }
        const normalized = normalizeCapitolTrade(t, cutoff);
        if (normalized) allTrades.push(normalized);
      }
      if (hitCutoff) break;
    }
    if (hitCutoff) break;
  }

  return dedupeAndSort(allTrades);
}

async function fetchBFFPage(page, pageSize) {
  try {
    const resp = await fetch(
      `${CAPITOL_BFF}?page=${page}&pageSize=${pageSize}&per_page=${pageSize}&sort=-pubDate`,
      {
        headers: {
          'User-Agent': UA,
          'Accept':     'application/json',
          'Origin':     'https://www.capitoltrades.com',
          'Referer':    'https://www.capitoltrades.com/',
        },
      }
    );
    if (!resp.ok) return null;
    const json = await resp.json();
    return Array.isArray(json?.data) ? json.data : null;
  } catch {
    return null;
  }
}

// ── Tier 2: Capitol Trades RSC / HTML Flight Stream ────────────────
async function fetchCapitolTradesRSC() {
  const cutoff = cutoffDate(120);
  const allTrades = [];
  const BATCH = 4;
  const PAGE_SIZE = 100;
  const MAX_PAGES = 20;

  for (let batchStart = 1; batchStart <= MAX_PAGES; batchStart += BATCH) {
    const pages = [];
    for (let p = batchStart; p < batchStart + BATCH && p <= MAX_PAGES; p++) {
      pages.push(p);
    }

    const results = await Promise.all(pages.map(p => fetchRSCPage(p, PAGE_SIZE)));
    let hitCutoff = false;

    for (const raw of results) {
      if (!raw || raw.length === 0) { hitCutoff = true; break; }
      for (const t of raw) {
        const pubDate = (t.pubDate || '').slice(0, 10);
        if (pubDate && pubDate < cutoff) { hitCutoff = true; break; }
        const normalized = normalizeCapitolTrade(t, cutoff);
        if (normalized) allTrades.push(normalized);
      }
      if (hitCutoff) break;
    }
    if (hitCutoff) break;
  }

  return dedupeAndSort(allTrades);
}

async function fetchRSCPage(page, pageSize) {
  // 先尝试 RSC 请求，若解析为空再回退普通 HTML（解析 self.__next_f.push）
  for (const mode of ['rsc', 'html']) {
    try {
      const headers = mode === 'rsc'
        ? { 'User-Agent': UA, 'RSC': '1', 'Accept': 'text/x-component' }
        : { 'User-Agent': UA, 'Accept': 'text/html,application/xhtml+xml' };
      const resp = await fetch(`${CAPITOL_WEB}?page=${page}&pageSize=${pageSize}&sort=-pubDate`, { headers });
      if (!resp.ok) continue;
      const text = await resp.text();
      const parsed = extractTradesFromText(text);
      if (parsed.length > 0) return parsed;
    } catch {
      // try next mode
    }
  }
  return null;
}

function extractTradesFromText(text) {
  // 兼容未转义 RSC 与 HTML 内转义的 Next.js flight stream（\"data\":[{...）
  const variants = [text];
  if (text.includes('\\"data\\":[{') || text.includes('\\"issuerTicker\\"')) {
    variants.push(text.replace(/\\"/g, '"'));
  }

  for (const src of variants) {
    for (const marker of ['"data":[{"_issuerId"', '"data":[{"_txId"', '"data":[{"txDate"']) {
      const idx = src.indexOf(marker);
      if (idx === -1) continue;
      const arrayStart = src.indexOf('[', idx + '"data":'.length);
      if (arrayStart === -1) continue;
      const arr = extractBalancedJsonArray(src, arrayStart);
      if (arr && arr.length > 0) return arr;
    }
  }
  return [];
}

function extractBalancedJsonArray(text, startIdx) {
  let depth = 0;
  let inStr = false;
  let escaped = false;
  for (let i = startIdx; i < text.length; i++) {
    const ch = text[i];
    if (inStr) {
      if (escaped) escaped = false;
      else if (ch === '\\') escaped = true;
      else if (ch === '"') inStr = false;
      continue;
    }
    if (ch === '"') { inStr = true; continue; }
    if (ch === '[') depth++;
    else if (ch === ']') {
      depth--;
      if (depth === 0) {
        try {
          return JSON.parse(text.slice(startIdx, i + 1));
        } catch {
          return [];
        }
      }
    }
  }
  return [];
}

function normalizeCapitolTrade(t, cutoff) {
  const txDate = (t.txDate || '').slice(0, 10);
  if (!txDate || txDate < cutoff) return null;

  const rawTicker = (t.issuer?.issuerTicker || '').split(':')[0].trim().toUpperCase();
  if (!rawTicker || rawTicker.length > 6 || /[^A-Z.]/.test(rawTicker)) return null;

  const txType = normalizeTxType(t.txType);
  if (!txType) return null;

  const pol    = t.politician || {};
  const person = `${pol.firstName || ''} ${pol.lastName || ''}`.trim();
  if (!person) return null;

  return {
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
  };
}

// ── Tier 3: Bargo Free Congress Trades REST API ────────────────────
async function fetchBargoTrades(apiKey) {
  const cutoff = cutoffDate(120);
  const headers = { 'User-Agent': UA, 'Accept': 'application/json' };
  const limit = apiKey ? 250 : 100;
  const maxPages = apiKey ? 4 : 1; // 无 Key 每日 100 行配额，单次取满 100 条最新披露
  if (apiKey) headers['X-Api-Key'] = apiKey;

  const allTrades = [];
  for (let page = 1; page <= maxPages; page++) {
    const offset = (page - 1) * limit;
    const url = `${BARGO_TRADES}?limit=${limit}&offset=${offset}`;
    const resp = await fetch(url, { headers });
    if (!resp.ok) break;
    const data = await resp.json();
    const rows = Array.isArray(data?.trades) ? data.trades
               : Array.isArray(data?.data)   ? data.data
               : Array.isArray(data)         ? data
               : [];
    if (rows.length === 0) break;

    for (const r of rows) {
      const txDate = (r.transaction_date || r.tx_date || r.txDate || '').slice(0, 10);
      if (!txDate || txDate < cutoff) continue;

      const rawTicker = String(r.ticker || r.symbol || '').split(':')[0].trim().toUpperCase();
      if (!rawTicker || rawTicker.length > 6 || /[^A-Z.]/.test(rawTicker)) continue;

      const txType = normalizeTxType(r.type || r.transaction_type || r.txType);
      if (!txType) continue;

      const person = String(r.member || r.member_name || r.politician || '').trim();
      if (!person) continue;

      const amtStr = String(r.amount_range || r.amount || '').trim();
      const estTotal = parseAmountMidpoint(amtStr, r.amount_min, r.amount_max);

      allTrades.push({
        ticker:         rawTicker,
        asset:          r.asset_description || r.asset || r.company || '',
        person,
        party:          shortParty(r.party || ''),
        state:          String(r.state || '').toUpperCase().slice(0, 2),
        amount:         amtStr || fmtValue(estTotal),
        shares:         null,
        price:          r.price_at_trade ?? r.price ?? null,
        total:          estTotal,
        txType,
        txDate,
        disclosureDate: (r.disclosure_date || r.filed_date || r.pubDate || '').slice(0, 10),
        chamber:        String(r.chamber || '').toLowerCase().includes('senate') ? 'senate' : 'house',
      });
    }

    if (rows.length < limit) break;
  }

  return dedupeAndSort(allTrades);
}

function dedupeAndSort(trades) {
  const seen = new Set();
  const unique = trades.filter(t => {
    const key = `${t.person}|${t.ticker}|${t.txDate}|${t.txType}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  return unique.sort((a, b) => b.txDate.localeCompare(a.txDate));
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

    if (buys.length > 0) {
      const uniqueBuyers = [...new Set(buys.map(t => t.person))];
      const parties      = new Set(buys.map(t => t.party));
      const hasSenator   = buys.some(t => t.chamber === 'senate');
      const hasLarge     = buys.some(t => (t.total || 0) >= 500_000);
      const buyRatio     = total > 0 ? buys.length / total : 1;

      let score = 0;
      score += Math.min(uniqueBuyers.length, 4);
      if (parties.has('R') && parties.has('D')) score += 2;
      if (hasSenator)   score += 1;
      if (hasLarge)     score += 2;
      if (buys.length >= 3) score += 1;
      if (buyRatio >= 0.8)  score += 1;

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

function normalizeTxType(raw) {
  const s = String(raw || '').toLowerCase();
  if (s.includes('buy') || s.includes('purchase')) return 'buy';
  if (s.includes('sell') || s.includes('sale'))    return 'sell';
  return null;
}

function shortParty(raw) {
  const s = (raw || '').toLowerCase();
  if (s.startsWith('r')) return 'R';
  if (s.startsWith('d')) return 'D';
  return 'I';
}

function parseAmountMidpoint(rangeStr, minVal, maxVal) {
  if (typeof minVal === 'number' && typeof maxVal === 'number') {
    return Math.round((minVal + maxVal) / 2);
  }
  const nums = (rangeStr || '').match(/[\d,]+/g);
  if (!nums || nums.length === 0) return null;
  const parsed = nums.map(n => Number(n.replace(/,/g, ''))).filter(n => !Number.isNaN(n));
  if (parsed.length >= 2) return Math.round((parsed[0] + parsed[1]) / 2);
  return parsed[0] ?? null;
}

function fmtValue(v) {
  if (!v) return '';
  if (v >= 1_000_000) return `$${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000)     return `$${(v / 1_000).toFixed(0)}K`;
  return `$${v}`;
}
