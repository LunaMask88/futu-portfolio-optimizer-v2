/**
 * GET /api/download-orders?capital=500000&currency=HKD&strategy=制度集成
 *
 * Pro 专属：按指定策略目标权重 × 用户资金，计算每只股票建议股数，
 * 生成 CSV 文件下载，供用户在富途对照手动下单。
 *
 * strategy 可选值（默认"制度集成"）：
 *   制度集成 / 最大分散化 / 收缩最大分散 / HRP层次RP /
 *   风险平价 / 最小波动 / 反转分散化 / 横截面动量
 *
 * 数据来源：
 *   KV tier2:signal:latest       → 目标权重 (all_strategies[strategy])
 *   KV paper:portfolios:latest   → 参考价格 (value_usd/shares 兜底)
 *
 * 环境变量：TIER1_KV
 */

const USD_HKD = 7.78; // 联系汇率固定近似值

// 策略名 → ASCII slug（用于文件名，避免中文乱码）
const STRATEGY_SLUG = {
  '制度集成':   'ensemble',
  '最大分散化':  'maxdiv',
  '收缩最大分散': 'shrinkage',
  'HRP层次RP':  'hrp',
  '风险平价':   'riskparity',
  '最小波动':   'minvol',
  '反转分散化':  'reversal',
  '横截面动量':  'momentum',
  '聪明钱精选':  'invest_pool',
};

// 港股常见手数（股/手），默认 100
const HK_LOT_SIZES = {
  '0005.HK': 100, '0823.HK': 100,
  '0941.HK': 500, '1088.HK': 500,
  '0778.HK': 1000,'6823.HK': 1000,
  '1361.HK': 2000,
};

// ── XML Spreadsheet 2003 生成工具 ──────────────────────────────────
function escXml(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function cell(v, type='String', styleId='') {
  const sid = styleId ? ` ss:StyleID="${styleId}"` : '';
  return `<Cell${sid}><Data ss:Type="${escXml(type)}">${escXml(v)}</Data></Cell>`;
}
function numCell(v, styleId='') {
  const sid = styleId ? ` ss:StyleID="${styleId}"` : '';
  return `<Cell${sid}><Data ss:Type="Number">${Number(v)}</Data></Cell>`;
}
function row(...cells) { return `<Row>${cells.join('')}</Row>`; }
function emptyRow() { return '<Row/>'; }

function parseCookies(request) {
  const header = request.headers.get('Cookie') || '';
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

export async function onRequestGet(context) {
  const { request, env } = context;

  // ── 1. 鉴权 ────────────────────────────────────────────────────
  const cookies      = parseCookies(request);
  // Bearer 优先（tier2 前端用 localStorage qe_tier2_token，与 tier1_session cookie 隔离）
  // Cookie 作为 WKWebView 等 localStorage 不可用场景的兜底
  const sessionToken = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim()
    || cookies['tier1_session'] || null;

  if (!sessionToken) {
    return Response.json({ ok: false, error: 'not_authenticated' }, { status: 401 });
  }

  const sessionData = await env.TIER1_KV.get(`session:${sessionToken}`, { type: 'json' });
  if (!sessionData || Date.now() > sessionData.expires) {
    return Response.json({ ok: false, error: 'session_expired' }, { status: 401 });
  }

  const email    = sessionData.email;
  const userRaw  = await env.TIER1_KV.get(`user:${email}`);
  const userData = userRaw ? JSON.parse(userRaw) : null;
  const tier     = userData?.tier || 'free';

  if (tier !== 'pro') {
    return Response.json({ ok: false, error: 'upgrade_required' }, { status: 403 });
  }

  // 检查按次 Pass 到期时间（与 tier2-data.js 保持一致）
  if (userData.pro_expires_at && Date.now() > new Date(userData.pro_expires_at).getTime()) {
    await env.TIER1_KV.put(`user:${email}`, JSON.stringify({
      ...userData,
      tier: 'free',
      subscription_canceled_at: new Date().toISOString(),
    }));
    return Response.json({ ok: false, error: 'upgrade_required' }, { status: 403 });
  }

  // ── 2. 解析参数 ─────────────────────────────────────────────────
  const url      = new URL(request.url);
  const capital  = parseFloat(url.searchParams.get('capital') || '0');
  const currency = (url.searchParams.get('currency') || 'HKD').toUpperCase();
  const strategy = url.searchParams.get('strategy') || '制度集成';

  const VALID_STRATEGIES = ['制度集成','最大分散化','收缩最大分散','HRP层次RP','风险平价','最小波动','反转分散化','横截面动量','聪明钱精选'];
  if (!VALID_STRATEGIES.includes(strategy)) {
    return Response.json({ ok: false, error: 'invalid_strategy' }, { status: 400 });
  }

  if (!capital || capital <= 0) {
    return Response.json({ ok: false, error: 'invalid_capital' }, { status: 400 });
  }

  const capitalUsd = currency === 'HKD' ? capital / USD_HKD : capital;

  // ── 3. 读取目标权重 ─────────────────────────────────────────────
  let weights = {};
  let runDate = new Date().toISOString().slice(0, 10);
  let signal = null;

  if (strategy === '聪明钱精选') {
    // 聪明钱精选权重来自 tracker:invest_pool:latest（每周六更新）
    const poolRaw = await env.TIER1_KV.get('tracker:invest_pool:latest');
    if (!poolRaw) {
      return Response.json({ ok: false, error: 'invest_pool_not_ready' }, { status: 404 });
    }
    let pool;
    try { pool = JSON.parse(poolRaw); }
    catch { return Response.json({ ok: false, error: 'invest_pool_corrupt' }, { status: 500 }); }
    runDate = pool.date || runDate;
    weights = pool.positions || {};
    // 同时读取 signal.prices 作为价格来源（含当日所有标的收盘价）
    const signalRaw = await env.TIER1_KV.get('tier2:signal:latest');
    if (signalRaw) {
      try { signal = JSON.parse(signalRaw); } catch {}
    }
  } else {
    const signalRaw = await env.TIER1_KV.get('tier2:signal:latest');
    if (!signalRaw) {
      return Response.json({ ok: false, error: 'signal_not_ready' }, { status: 404 });
    }
    try { signal = JSON.parse(signalRaw); }
    catch { return Response.json({ ok: false, error: 'signal_corrupt' }, { status: 500 }); }
    runDate = signal.run_date || runDate;
    const allStrats = signal.all_strategies || {};
    weights = allStrats[strategy] || signal.positions || {};
  }

  // 过滤掉 CASH（不参与下单）和权重 ≤ 0 的条目
  weights = Object.fromEntries(Object.entries(weights).filter(([t, w]) => t !== 'CASH' && w > 0));

  // ── 4. 读取参考价格（优先 signal.prices，其次 paper 持仓兜底） ──────────────────
  const priceMap = {};   // ticker → price_usd

  // 4a. 优先用 signal.prices（当日最新收盘价，由 daily_record.py 注入）
  if (signal?.prices) {
    for (const [ticker, price] of Object.entries(signal.prices)) {
      if (price > 0) priceMap[ticker] = price;
    }
  }

  // 4b. 兜底：从 paper:portfolios:latest 所有组合持仓反推价格
  const paperRaw = await env.TIER1_KV.get('paper:portfolios:latest');
  if (paperRaw) {
    try {
      const paper = JSON.parse(paperRaw);
      for (const port of Object.values(paper?.portfolios || {})) {
        for (const pos of port.positions || []) {
          if (pos.ticker && pos.shares > 0 && pos.value_usd > 0 && !priceMap[pos.ticker]) {
            priceMap[pos.ticker] = pos.value_usd / pos.shares;
          }
        }
      }
    } catch {}
  }

  // ── 5. 计算每只股票建议股数 ─────────────────────────────────────
  const rows = [];
  let totalUsd = 0;
  let totalHkd = 0;

  // 按权重降序排列
  const sorted = Object.entries(weights)
    .filter(([, w]) => w > 0)
    .sort(([, a], [, b]) => b - a);

  for (const [ticker, weight] of sorted) {
    const priceUsd = priceMap[ticker];
    if (!priceUsd || priceUsd <= 0) continue;

    const isHk  = ticker.endsWith('.HK');
    const lot   = isHk ? (HK_LOT_SIZES[ticker] ?? 100) : 1;
    const raw   = Math.floor(capitalUsd * weight / priceUsd);
    const shares = Math.floor(raw / lot) * lot;
    if (shares <= 0) continue;

    const valueUsd = shares * priceUsd;
    const priceHkd = isHk ? priceUsd * USD_HKD : null;
    const valueHkd = isHk ? shares * priceHkd  : null;

    rows.push({ ticker, isHk, weight, priceUsd, priceHkd, shares, valueUsd, valueHkd });

    if (isHk) totalHkd += valueHkd;
    else      totalUsd += valueUsd;
  }

  // ── 6. 汇总统计 ─────────────────────────────────────────────────
  const totalSignalPositions = sorted.length;
  const droppedCount   = totalSignalPositions - rows.length;
  const deployedUsd    = totalUsd + totalHkd / USD_HKD;
  const remainingUsd   = Math.max(capitalUsd - deployedUsd, 0);
  const remainingHkd   = remainingUsd * USD_HKD;
  const cashWeight     = capitalUsd > 0 ? remainingUsd / capitalUsd : 0;
  const utilization    = capitalUsd > 0 ? (deployedUsd / capitalUsd * 100).toFixed(1) : '0';

  const capitalStr = currency === 'HKD' ? `HK$${capital.toLocaleString()}` : `US$${capital.toLocaleString()}`;
  const nowStr     = new Date().toISOString().slice(0, 16).replace('T', ' ');

  // ── 7. 生成 Excel XML Spreadsheet 2003 ──────────────────────────
  const HDR = 'hdr';   // 表头样式
  const CSH = 'csh';   // 现金行样式
  const TTL = 'ttl';   // 合计行样式
  const NTE = 'nte';   // 备注样式
  const INFO= 'inf';   // 信息行标签样式

  const xmlRows = [];

  // 信息头（4行）
  xmlRows.push(row(cell('QuantEdge ' + strategy + ' · 调仓参考清单', 'String', HDR), cell('','String',HDR), cell('','String',HDR), cell('','String',HDR), cell('','String',HDR), cell('','String',HDR), cell('','String',HDR), cell('','String',HDR), cell('','String',HDR)));
  xmlRows.push(row(cell('数据日期', 'String', INFO), cell(runDate)));
  xmlRows.push(row(cell('总资金',   'String', INFO), cell(capitalStr)));
  xmlRows.push(row(cell('生成时间', 'String', INFO), cell(nowStr)));
  xmlRows.push(emptyRow());

  // 列标题
  xmlRows.push(row(
    cell('股票代码','String',HDR), cell('市场','String',HDR), cell('方向','String',HDR),
    cell('目标权重','String',HDR), cell('参考价格(USD)','String',HDR), cell('参考价格(HKD)','String',HDR),
    cell('建议股数','String',HDR), cell('估算市值(USD)','String',HDR), cell('估算市值(HKD)','String',HDR),
  ));

  // 数据行
  for (const r of rows) {
    const pUsd = r.isHk ? '-' : `$${r.priceUsd.toFixed(2)}`;
    const pHkd = r.isHk ? `HK$${r.priceHkd.toFixed(3)}` : '-';
    const vUsd = r.isHk ? '-' : `$${r.valueUsd.toFixed(0)}`;
    const vHkd = r.isHk ? `HK$${r.valueHkd.toFixed(0)}` : '-';
    const mkt  = r.isHk ? '港股' : '美股';
    const wPct = (r.weight * 100).toFixed(2) + '%';
    xmlRows.push(row(
      cell(r.ticker), cell(mkt), cell('买入'), cell(wPct),
      cell(pUsd), cell(pHkd), numCell(r.shares), cell(vUsd), cell(vHkd),
    ));
  }

  // CASH 行（剩余现金）
  const cashWPct = (cashWeight * 100).toFixed(2) + '%';
  const cashUsdStr = `$${remainingUsd.toFixed(0)}`;
  const cashHkdStr = `HK$${remainingHkd.toFixed(0)}`;
  xmlRows.push(row(
    cell('CASH', 'String', CSH), cell('-', 'String', CSH), cell('持有', 'String', CSH),
    cell(cashWPct, 'String', CSH), cell('-', 'String', CSH), cell('-', 'String', CSH),
    cell('-', 'String', CSH), cell(cashUsdStr, 'String', CSH), cell(cashHkdStr, 'String', CSH),
  ));

  xmlRows.push(emptyRow());

  // 合计行
  const sumUsdStr = totalUsd > 0 ? `$${totalUsd.toFixed(0)}` : '-';
  const sumHkdStr = totalHkd > 0 ? `HK$${totalHkd.toFixed(0)}` : '-';
  xmlRows.push(row(
    cell('股票合计', 'String', TTL), cell(''), cell(''), cell(''),
    cell(''), cell(''), cell(''), cell(sumUsdStr, 'String', TTL), cell(sumHkdStr, 'String', TTL),
  ));

  const deployedInInput = currency === 'HKD' ? totalUsd * USD_HKD + totalHkd : totalUsd + totalHkd / USD_HKD;
  const deployedStr = currency === 'HKD' ? `HK$${deployedInInput.toFixed(0)}` : `$${deployedInInput.toFixed(0)}`;
  xmlRows.push(row(cell(`已部署合计 (${currency})`, 'String', TTL), cell(deployedStr, 'String', TTL), cell(`总资金 ${capitalStr}`, 'String', TTL)));
  xmlRows.push(row(cell('资金利用率', 'String', TTL), cell(`${utilization}%`, 'String', TTL)));

  if (droppedCount > 0) {
    xmlRows.push(row(cell(`⚠️ ${droppedCount} 个仓位因资金不足已跳过，建议增加总资金`, 'String', NTE)));
  }

  xmlRows.push(emptyRow());
  xmlRows.push(row(cell('* 价格为前一交易日收盘价参考，实际成交价以富途为准', 'String', NTE)));
  xmlRows.push(row(cell('* 港股按手数取整，美股按1股取整', 'String', NTE)));
  xmlRows.push(row(cell('* 本文件仅供参考，不构成投资建议', 'String', NTE)));

  const colWidths = [80, 60, 50, 70, 110, 110, 80, 110, 110];
  const colDefs = colWidths.map(w => `<Column ss:Width="${w}"/>`).join('');

  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<?mso-application progid="Excel.Sheet"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet" xmlns:x="urn:schemas-microsoft-com:office:excel">
 <Styles>
  <Style ss:ID="${HDR}"><Font ss:Bold="1" ss:Color="#FFFFFF"/><Interior ss:Color="#1E3A5F" ss:Pattern="Solid"/></Style>
  <Style ss:ID="${CSH}"><Font ss:Bold="1" ss:Color="#57534E"/><Interior ss:Color="#F5F5F4" ss:Pattern="Solid"/></Style>
  <Style ss:ID="${TTL}"><Font ss:Bold="1"/></Style>
  <Style ss:ID="${NTE}"><Font ss:Color="#9CA3AF" ss:Italic="1"/></Style>
  <Style ss:ID="${INFO}"><Font ss:Bold="1" ss:Color="#6B7280"/></Style>
 </Styles>
 <Worksheet ss:Name="调仓清单">
  <Table>${colDefs}
${xmlRows.join('\n')}
  </Table>
 </Worksheet>
</Workbook>`;

  const slug = STRATEGY_SLUG[strategy] || 'orders';
  const filename = `orders_${slug}_${runDate}.xls`;

  return new Response(xml, {
    headers: {
      'Content-Type':        'application/vnd.ms-excel; charset=utf-8',
      'Content-Disposition': `attachment; filename="${filename}"`,
      'Cache-Control':       'no-store',
    },
  });
}
