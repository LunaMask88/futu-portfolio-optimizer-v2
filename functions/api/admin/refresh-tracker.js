/**
 * POST /api/admin/refresh-tracker
 * Body: { date?: "YYYY-MM-DD", days?: number, debug?: boolean }
 *
 * 从 SEC EDGAR 抓取最近 N 个交易日的 Form 4 内部人开放市场买入记录，
 * 聚合去重后存入 KV：tracker:insider:latest / tracker:insider:date
 *
 * 设计原则：
 *  - 默认扫描最近 5 个交易日（单日信号稀少，聚合更有价值）
 *  - 若本次扫描无结果，保留 KV 现有数据（防空值覆盖）
 *  - 按 accession 去重，避免重复记录
 *
 * 需要 Authorization: Bearer {ADMIN_SECRET}
 */

const SEC_UA    = 'QuantEdge research contact@quantedgefund.com';
const BATCH     = 5;       // 并发请求数
const DELAY     = 200;     // 批次间隔 ms（遵守 SEC 速率限制）
const DATE_DELAY= 800;     // 日期间隔 ms（避免 EDGAR 速率限制）
const LIMIT     = 100;     // 每日最多处理归档数
const MIN_VALUE = 50_000;  // 最小买入金额（美元）
const WINDOW    = 5;       // 滚动窗口：默认扫描最近 N 个交易日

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

  const debug = body.debug === true;

  // 单 filing 测试模式：testAdsh + testCik
  if (body.testAdsh) {
    const adsh = body.testAdsh;
    const cik  = body.testCik || '';
    const accNoClean = adsh.replace(/-/g, '');
    try {
      const idxUrl  = `https://www.sec.gov/Archives/edgar/data/${cik}/${accNoClean}/index.json`;
      const idxResp = await fetch(idxUrl, { headers: { 'User-Agent': SEC_UA } });
      if (!idxResp.ok) return Response.json({ ok:false, step:'index', status: idxResp.status });
      const idx   = await idxResp.json();
      const items = idx.directory?.item || [];
      const xmlItem = items.find(f => f.name.endsWith('.xml') && !f.name.includes('xsd'));
      if (!xmlItem) return Response.json({ ok:false, step:'noxml', items: items.map(i=>i.name) });
      const xmlUrl  = `https://www.sec.gov/Archives/edgar/data/${cik}/${accNoClean}/${xmlItem.name}`;
      const xmlResp = await fetch(xmlUrl, { headers: { 'User-Agent': SEC_UA } });
      if (!xmlResp.ok) return Response.json({ ok:false, step:'xmlfetch', status: xmlResp.status });
      const xml   = await xmlResp.text();
      const result = parseForm4(xml, adsh, '') ?? [];
      return Response.json({ ok:true, step:'parsed', trades: result, xmlPreview: xml.slice(0,300) });
    } catch(e) {
      return Response.json({ ok:false, step:'exception', error: e.message });
    }
  }

  // 单日扫描（Worker 子请求上限约束，多日请从本机 Python 脚本执行）
  const date = body.date || getLastNBusinessDays(1)[0];

  try {
    const result = await fetchInsiderTrades(date, debug);
    const newTrades = result.trades;

    // 与现有 KV 数据合并：保留最近 WINDOW 个交易日的历史，用 accession 去重
    const cutoff   = getLastNBusinessDays(WINDOW + 1).slice(-1)[0]; // 最早保留日期
    const existing = JSON.parse(await env.TIER1_KV.get('tracker:insider:latest') || '[]');
    const existingFiltered = existing.filter(t => (t.fileDate || t.txDate || '') >= cutoff);
    const existingAccessions = new Set(existingFiltered.map(t => t.accession).filter(Boolean));
    const merged = [
      ...existingFiltered,
      ...newTrades.filter(t => !t.accession || !existingAccessions.has(t.accession)),
    ].sort((a, b) => b.signalScore - a.signalScore || b.value - a.value).slice(0, 60);

    const trades = merged;

    // 只在有数据时写入
    if (trades.length > 0) {
      await env.TIER1_KV.put('tracker:insider:latest', JSON.stringify(trades));
      await env.TIER1_KV.put('tracker:insider:date',   date);
    }

    return Response.json({
      ok:      true,
      date,
      total:   trades.length,
      new:     newTrades.length,
      updated: trades.length > 0,
      preview: trades.slice(0, 5).map(t => `${t.ticker} $${fmt(t.value)}`),
      ...(debug ? { _debug: result.debug } : {}),
    });
  } catch (e) {
    return Response.json({ ok: false, error: e.message }, { status: 500 });
  }
}

// ── 工具函数 ──────────────────────────────────────────────────

/** 返回最近 n 个交易日的日期数组（从最近到最早），跳过周末 */
function getLastNBusinessDays(n) {
  const dates = [];
  const d = new Date();
  // 使用美东时间（UTC-4/UTC-5），SEC 归档按美东日期
  d.setUTCHours(d.getUTCHours() - 5);
  while (dates.length < n) {
    const dow = d.getUTCDay();
    if (dow !== 0 && dow !== 6) {
      dates.push(d.toISOString().split('T')[0]);
    }
    d.setUTCDate(d.getUTCDate() - 1);
  }
  return dates;
}

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

function fmt(n) {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + 'M';
  if (n >= 1_000)     return Math.round(n / 1_000) + 'K';
  return n.toString();
}

// ── 主流程：搜索 + 解析 ───────────────────────────────────────
async function fetchInsiderTrades(date, debugMode = false) {
  const searchUrl =
    `https://efts.sec.gov/LATEST/search-index?forms=4` +
    `&dateRange=custom&startdt=${date}&enddt=${date}&_size=100`;

  const resp = await fetch(searchUrl, { headers: { 'User-Agent': SEC_UA } });
  if (!resp.ok) throw new Error(`EDGAR search HTTP ${resp.status}`);

  const data     = await resp.json();
  const filings  = (data.hits?.hits || []).slice(0, LIMIT);
  // 快速探测：直接尝试第一个 filing 的 index.json 看是否可达
  let probeStatus = 0;
  if (filings.length > 0 && debugMode) {
    const f0 = filings[0]._source;
    const adsh0 = f0?.adsh || '';
    const ciks0 = (f0?.ciks || []).map(c => parseInt(c).toString());
    const acc0 = adsh0.replace(/-/g, '');
    for (const cik of [parseInt(adsh0.split('-')[0]).toString(), ...ciks0]) {
      try {
        const pr = await fetch(`https://www.sec.gov/Archives/edgar/data/${cik}/${acc0}/index.json`,
          { headers: { 'User-Agent': SEC_UA } });
        probeStatus = pr.status;
        if (pr.ok) { probeStatus = 200; break; }
      } catch (e) { probeStatus = -1; break; }
    }
  }

  const dbg = {
    searchHitsTotal: data.hits?.total?.value ?? 0,
    filingsProcessed: filings.length,
    probeStatus,
    errors: 0,
    pTxFound: 0,
    noIdx: 0,
    gotXml: 0,
    parseEmpty: 0,
  };

  if (!filings.length) return { trades: [], debug: dbg };

  const allTrades = [];

  for (let i = 0; i < filings.length; i += BATCH) {
    const batch   = filings.slice(i, i + BATCH);
    const results = await Promise.allSettled(
      batch.map(hit => processOneFiling(hit._source, hit._id, dbg))
    );

    for (const r of results) {
      if (r.status === 'fulfilled' && Array.isArray(r.value)) {
        allTrades.push(...r.value);
        dbg.pTxFound += r.value.length;
      } else if (r.status === 'rejected') {
        dbg.errors++;
      }
    }

    if (i + BATCH < filings.length) await sleep(DELAY);
  }

  const trades = allTrades.filter(t => t.value >= MIN_VALUE);

  return { trades, debug: dbg };
}

// ── 处理单条 Form 4 归档 ──────────────────────────────────────
async function processOneFiling(source, hitId, dbg = null) {
  const accession = (source?.adsh || hitId.split(':')[0] || '').trim();
  if (!accession) return [];

  const accNoClean = accession.replace(/-/g, '');

  // Form 4 存档路径使用发行公司的 CIK，而非 accession 前缀（可能是代理商 CIK）
  // 构建候选 CIK 列表：先尝试 accession 前缀，再尝试 source.ciks 里的所有 CIK
  const accessionCik = parseInt(accession.split('-')[0] || '0').toString();
  const sourceCiks   = (source?.ciks || []).map(c => parseInt(c).toString());
  const candidateCiks = [accessionCik, ...sourceCiks.filter(c => c !== accessionCik)];

  let idx = null;
  let resolvedCik = null;
  let lastIdxStatus = 0;

  for (const cik of candidateCiks) {
    try {
      const idxUrl  = `https://www.sec.gov/Archives/edgar/data/${cik}/${accNoClean}/index.json`;
      const idxResp = await fetch(idxUrl, { headers: { 'User-Agent': SEC_UA } });
      lastIdxStatus = idxResp.status;
      if (idxResp.ok) {
        idx = await idxResp.json();
        resolvedCik = cik;
        break;
      }
    } catch { /* try next CIK */ }
  }

  if (!idx) { if (dbg) dbg.noIdx++; return []; }

  const items = idx.directory?.item || [];

  // 找 Form 4 XML（优先 type=4，备选 .xml 非 xsd）
  const xmlItem =
    items.find(f => f.type === '4' && f.name.endsWith('.xml')) ||
    items.find(f => f.name.endsWith('.xml') && !f.name.includes('xsd') && !f.name.startsWith('R'));

  if (!xmlItem) { if (dbg) dbg.noIdx++; return []; }

  try {
    const xmlUrl  = `https://www.sec.gov/Archives/edgar/data/${resolvedCik}/${accNoClean}/${xmlItem.name}`;
    const xmlResp = await fetch(xmlUrl, { headers: { 'User-Agent': SEC_UA } });
    if (!xmlResp.ok) { if (dbg) dbg.noIdx++; return []; }
    if (dbg) dbg.gotXml++;
    const xml = await xmlResp.text();
    const result = parseForm4(xml, accession, source?.file_date || '') ?? [];
    if (dbg && result.length === 0) dbg.parseEmpty++;
    return result;
  } catch {
    if (dbg) dbg.noIdx++;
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
