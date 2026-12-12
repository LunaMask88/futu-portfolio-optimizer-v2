/**
 * POST /api/admin/refresh-guru
 * 从 SEC EDGAR 抓取知名机构最新 13F-HR 持仓前 15 大
 * 需要 Authorization: Bearer {ADMIN_SECRET}
 */

const SEC_UA = 'QuantArc research contact@quantarcfund.com';

const GURUS = [
  { name: 'Warren Buffett',   fund: 'Berkshire Hathaway', cik: '1067983' },
  { name: 'Bill Ackman',      fund: 'Pershing Square',    cik: '1336528' },
  { name: 'David Tepper',          fund: 'Appaloosa',              cik: '1656456' },
  { name: 'Stanley Druckenmiller', fund: 'Duquesne Family Office',  cik: '1536411' },
  { name: 'Chase Coleman',    fund: 'Tiger Global',       cik: '1167483' },
  { name: 'Philippe Laffont', fund: 'Coatue Mgmt',        cik: '1135730' },
  { name: 'Michael Burry',    fund: 'Scion Asset Mgmt',   cik: '1649339' },
];

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

export async function onRequestPost(context) {
  const { request, env } = context;

  const adminSecret = env.ADMIN_SECRET || '';
  const provided    = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!adminSecret || provided !== adminSecret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  const results = [];
  const errors  = [];

  // 一次性获取 EDGAR 全量公司 ticker 映射（公司名 → ticker）
  const tickerMap = await buildEdgarTickerMap();

  for (const guru of GURUS) {
    try {
      const data = await fetchGuruHoldings(guru, tickerMap);
      if (data) results.push(data);
    } catch (e) {
      errors.push(`${guru.name}: ${e.message}`);
    }
    await sleep(350);
  }

  await env.TIER1_KV.put('tracker:guru:latest', JSON.stringify(results));
  await env.TIER1_KV.put('tracker:guru:date',   new Date().toISOString().split('T')[0]);

  return Response.json({
    ok: true,
    total:  results.length,
    funds:  results.map(r => r.fund),
    errors,
  });
}

async function fetchGuruHoldings(guru, tickerMap = {}) {
  // 1. 获取 submissions → 找最新 13F-HR
  const cikPadded = guru.cik.padStart(10, '0');
  const subResp = await fetch(
    `https://data.sec.gov/submissions/CIK${cikPadded}.json`,
    { headers: { 'User-Agent': SEC_UA } }
  );
  if (!subResp.ok) return null;
  const subs = await subResp.json();

  const recent   = subs.filings?.recent || {};
  const forms       = recent.form            || [];
  const dates       = recent.filingDate      || [];
  const reportDates = recent.reportDate      || [];
  const accessions  = recent.accessionNumber || [];

  let latestAccession  = null;
  let latestDate       = null;
  let latestReportDate = null;
  for (let i = 0; i < forms.length; i++) {
    if (forms[i] === '13F-HR') {
      latestAccession  = accessions[i];
      latestDate       = dates[i];
      latestReportDate = reportDates[i] || null;
      break;
    }
  }
  if (!latestAccession) return null;

  // 2. 获取 filing index.json
  const accNoClean = latestAccession.replace(/-/g, '');
  const cikInt     = parseInt(guru.cik).toString();
  const idxResp    = await fetch(
    `https://www.sec.gov/Archives/edgar/data/${cikInt}/${accNoClean}/index.json`,
    { headers: { 'User-Agent': SEC_UA } }
  );
  if (!idxResp.ok) return null;
  const idx = await idxResp.json();

  // 3. 找 infotable XML 文件
  const items = idx.directory?.item || [];
  const infoItem =
    items.find(f => /infotable/i.test(f.name) && f.name.endsWith('.xml')) ||
    items.find(f => f.name.endsWith('.xml') && !/xsd|primary/i.test(f.name) && !f.name.startsWith('R'));

  if (!infoItem) return null;

  // 4. 抓取并解析 infotable XML
  const xmlResp = await fetch(
    `https://www.sec.gov/Archives/edgar/data/${cikInt}/${accNoClean}/${infoItem.name}`,
    { headers: { 'User-Agent': SEC_UA } }
  );
  if (!xmlResp.ok) return null;
  const xml = await xmlResp.text();

  const holdings  = parseInfoTable(xml);
  const totalValue = holdings.reduce((s, h) => s + h.value, 0);
  const top15      = holdings.slice(0, 15);

  // 从 EDGAR 全量映射中查找 ticker（本地查找，无额外 subrequest）
  top15.forEach(h => {
    h.ticker = tickerMap[h.name.toUpperCase().trim()] || null;
  });

  return {
    name:        guru.name,
    fund:        guru.fund,
    cik:         guru.cik,
    filingDate:  latestDate,
    reportDate:  latestReportDate,
    accession:   latestAccession,
    totalValue,
    holdings:    top15,
  };
}

// ── 一次性获取 EDGAR 全量公司 ticker 映射 ─────────────────────────
// 文件格式：{ fields: ["cik","name","ticker","exchange"], data: [[cik,name,ticker,exchange],...] }
// 名称规范化：去除标点、统一缩写（HOLDING→HLDG），再大小写不敏感匹配
async function buildEdgarTickerMap() {
  try {
    const resp = await fetch(
      'https://www.sec.gov/files/company_tickers_exchange.json',
      { headers: { 'User-Agent': SEC_UA } }
    );
    if (!resp.ok) return {};
    const json = await resp.json();
    const rows = json.data || [];          // 每行: [cik, name, ticker, exchange]
    const map  = {};
    for (const row of rows) {
      const name   = row[1];
      const ticker = row[2];
      if (name && ticker) map[normEdgarName(name)] = ticker;
    }
    return map;
  } catch { return {}; }
}

// 名称规范化：去标点、统一 HOLDING→HLDG、大写、合并空格
function normEdgarName(n) {
  return (n || '')
    .toUpperCase()
    .replace(/[.,]/g, '')
    .replace(/\bHOLDINGS?\b/g, 'HLDG')
    .replace(/\s+/g, ' ')
    .trim();
}

function parseInfoTable(xml) {
  const entries = [...xml.matchAll(/<infoTable>([\s\S]*?)<\/infoTable>/gi)];
  const raws = [];

  for (const entry of entries) {
    const tx  = entry[1];
    const get = tag => {
      const m = tx.match(new RegExp(`<${tag}[^>]*>\\s*([^<]*)\\s*<\\/${tag}>`, 'i'));
      return m ? m[1].trim() : '';
    };

    const name    = get('nameOfIssuer');
    const rawVal  = parseInt(get('value')    || '0');
    const shares  = parseInt(get('sshPrnamt') || '0');
    const putCall = get('putCall');
    if (!name || !rawVal) continue;

    raws.push({ name, rawVal, shares, putCall: putCall || null });
  }

  // 自动检测 value 单位：SEC 规范要求千美元，但部分申报方写原始美元。
  // 用 rawVal/shares 的中位数来判断：< 1 说明是 thousands（需 ×1000），≥ 1 是 raw dollars。
  const ratios = raws.filter(h => h.shares > 0).map(h => h.rawVal / h.shares);
  ratios.sort((a, b) => a - b);
  const medianRatio = ratios.length ? ratios[Math.floor(ratios.length / 2)] : 1;
  const multiplier  = medianRatio < 1 ? 1000 : 1;

  const holdings = raws
    .map(h => ({ name: h.name, value: h.rawVal * multiplier, shares: h.shares, putCall: h.putCall || null }))
    .filter(h => h.value);

  return holdings.sort((a, b) => b.value - a.value);
}
