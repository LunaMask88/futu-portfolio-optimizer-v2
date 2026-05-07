/**
 * POST /api/admin/refresh-tracker
 * Body: { date?: "YYYY-MM-DD" }
 *
 * 从 SEC EDGAR 抓取指定日期的 Form 4 内部人开放市场买入记录，
 * 解析后存入 KV：tracker:insider:latest / tracker:insider:date
 *
 * 需要 Authorization: Bearer {ADMIN_SECRET}
 */

const SEC_UA = 'QuantEdge research contact@quantedgefund.com';
const BATCH  = 5;    // 并发请求数
const DELAY  = 200;  // 批次间隔 ms（遵守 SEC 速率限制）
const LIMIT  = 100;  // 最多处理多少条归档（EDGAR 单次最多返回 100 条）
const MIN_VALUE = 50_000; // 最小买入金额（美元）

// ── 鉴权入口 ──────────────────────────────────────────────────
export async function onRequestPost(context) {
  const { request, env } = context;

  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!adminSecret || provided !== adminSecret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  let body = {};
  try { body = await request.json(); } catch {}

  const date = body.date || getLastBusinessDay();

  try {
    const trades = await fetchInsiderTrades(date);

    await env.TIER1_KV.put('tracker:insider:latest', JSON.stringify(trades));
    await env.TIER1_KV.put('tracker:insider:date',   date);

    return Response.json({
      ok:      true,
      date,
      total:   trades.length,
      preview: trades.slice(0, 5).map(t => `${t.ticker} $${fmt(t.value)}`),
    });
  } catch (e) {
    return Response.json({ ok: false, error: e.message }, { status: 500 });
  }
}

// ── 工具函数 ──────────────────────────────────────────────────
function getLastBusinessDay() {
  const d = new Date();
  const day = d.getUTCDay();               // 0=Sun 6=Sat
  d.setUTCDate(d.getUTCDate() - (day === 0 ? 2 : day === 6 ? 1 : 0));
  return d.toISOString().split('T')[0];
}

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

function fmt(n) {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + 'M';
  if (n >= 1_000)     return Math.round(n / 1_000) + 'K';
  return n.toString();
}

// ── 主流程：搜索 + 解析 ───────────────────────────────────────
async function fetchInsiderTrades(date) {
  const searchUrl =
    `https://efts.sec.gov/LATEST/search-index?forms=4` +
    `&dateRange=custom&startdt=${date}&enddt=${date}&_size=100`;

  const resp = await fetch(searchUrl, { headers: { 'User-Agent': SEC_UA } });
  if (!resp.ok) throw new Error(`EDGAR search HTTP ${resp.status}`);

  const data     = await resp.json();
  const filings  = (data.hits?.hits || []).slice(0, LIMIT);
  if (!filings.length) return [];

  const allTrades = [];

  for (let i = 0; i < filings.length; i += BATCH) {
    const batch   = filings.slice(i, i + BATCH);
    const results = await Promise.allSettled(
      batch.map(hit => processOneFiling(hit._source, hit._id))
    );

    for (const r of results) {
      if (r.status === 'fulfilled' && Array.isArray(r.value)) {
        allTrades.push(...r.value);
      }
    }

    if (i + BATCH < filings.length) await sleep(DELAY);
  }

  return allTrades
    .filter(t => t.value >= MIN_VALUE)
    .sort((a, b) => b.signalScore - a.signalScore || b.value - a.value)
    .slice(0, 60);
}

// ── 处理单条 Form 4 归档 ──────────────────────────────────────
async function processOneFiling(source, hitId) {
  const accession = (source?.adsh || hitId.split(':')[0] || '').trim();
  if (!accession) return null;

  const accNoClean = accession.replace(/-/g, '');

  // Form 4 存档路径使用发行公司的 CIK，而非 accession 前缀（可能是代理商 CIK）
  // 构建候选 CIK 列表：先尝试 accession 前缀，再尝试 source.ciks 里的所有 CIK
  const accessionCik = parseInt(accession.split('-')[0] || '0').toString();
  const sourceCiks   = (source?.ciks || []).map(c => parseInt(c).toString());
  const candidateCiks = [accessionCik, ...sourceCiks.filter(c => c !== accessionCik)];

  let idx = null;
  let resolvedCik = null;

  for (const cik of candidateCiks) {
    try {
      const idxUrl  = `https://www.sec.gov/Archives/edgar/data/${cik}/${accNoClean}/index.json`;
      const idxResp = await fetch(idxUrl, { headers: { 'User-Agent': SEC_UA } });
      if (idxResp.ok) {
        idx = await idxResp.json();
        resolvedCik = cik;
        break;
      }
    } catch { /* try next CIK */ }
  }

  if (!idx) return [];

  const items = idx.directory?.item || [];

  // 找 Form 4 XML（优先 type=4，备选 .xml 非 xsd）
  const xmlItem =
    items.find(f => f.type === '4' && f.name.endsWith('.xml')) ||
    items.find(f => f.name.endsWith('.xml') && !f.name.includes('xsd') && !f.name.startsWith('R'));

  if (!xmlItem) return [];

  try {
    const xmlUrl  = `https://www.sec.gov/Archives/edgar/data/${resolvedCik}/${accNoClean}/${xmlItem.name}`;
    const xmlResp = await fetch(xmlUrl, { headers: { 'User-Agent': SEC_UA } });
    if (!xmlResp.ok) return [];
    const xml = await xmlResp.text();
    return parseForm4(xml, accession, source?.file_date || '') ?? [];
  } catch {
    return [];
  }
}

// ── 解析 Form 4 XML ───────────────────────────────────────────
function parseForm4(xml, accession, fileDate) {
  // 提取字段：支持直接值和 <value>XXX</value> 两种格式
  // 两步提取：先提取整个标签块内容，再检查是否有 <value> 子标签
  function get(tag, scope) {
    const s = scope || xml;
    const block = s.match(new RegExp(`<${tag}[^>]*>([\\s\\S]*?)<\\/${tag}>`, 'i'));
    if (!block) return '';
    const inner = block[1];
    const valueMatch = inner.match(/<value>\s*([^<]*)\s*<\/value>/i);
    if (valueMatch) return valueMatch[1].trim();
    return inner.replace(/<[^>]*>/g, '').trim();
  }

  const ticker    = get('issuerTradingSymbol').toUpperCase();
  const company   = get('issuerName');
  const ownerName = get('rptOwnerName');
  const isOfficer = /<isOfficer>\s*(1|true)\s*<\/isOfficer>/i.test(xml);
  const isDirector= /<isDirector>\s*(1|true)\s*<\/isDirector>/i.test(xml);
  const title     = get('officerTitle') || (isDirector ? 'Director' : 'Insider');

  if (!ticker || !company || ticker.length > 6) return null;

  // 遍历所有 nonDerivativeTransaction 块
  const txBlocks = [...xml.matchAll(
    /<nonDerivativeTransaction>([\s\S]*?)<\/nonDerivativeTransaction>/g
  )];

  const trades = [];

  for (const block of txBlocks) {
    const tx    = block[1];
    const txGet = (tag) => get(tag, tx);

    // 只要开放市场买入（transactionCode = P）
    if (txGet('transactionCode') !== 'P') continue;
    // 排除处置
    if (txGet('transactionAcquiredDisposedCode') === 'D') continue;

    const shares = parseFloat(txGet('transactionShares').replace(/,/g, '') || '0');
    const price  = parseFloat(txGet('transactionPricePerShare').replace(/,/g, '') || '0');
    if (!shares || !price) continue;

    const value       = Math.round(shares * price);
    const txDate      = txGet('transactionDate') || fileDate;
    const signalScore = calcScore(value, title, isOfficer, isDirector);

    trades.push({
      ticker,
      company,
      owner:       ownerName,
      title,
      isOfficer,
      isDirector,
      shares:      Math.round(shares),
      price:       parseFloat(price.toFixed(2)),
      value,
      txDate,
      fileDate,
      signal:      scoreLabel(signalScore),
      signalScore,
      accession,
    });
  }

  return trades.length ? trades : null;
}

// ── 信号评分逻辑 ──────────────────────────────────────────────
function calcScore(value, title, isOfficer, isDirector) {
  let s = 0;

  if      (value >= 1_000_000) s += 4;
  else if (value >= 500_000)   s += 3;
  else if (value >= 100_000)   s += 2;
  else if (value >= 50_000)    s += 1;

  const t = (title || '').toLowerCase();
  if      (t.includes('chief executive') || t.includes(' ceo') || t === 'ceo') s += 3;
  else if (t.includes('chief financial') || t.includes(' cfo') || t === 'cfo') s += 2;
  else if (t.includes('president') || t.includes('chief operating') || t.includes(' coo')) s += 2;
  else if (isOfficer)  s += 1;
  else if (isDirector) s += 0.5;

  return s;
}

function scoreLabel(score) {
  if (score >= 6) return '极强';
  if (score >= 4) return '强';
  if (score >= 2) return '中';
  return '弱';
}
