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

// 港股常见手数（股/手），默认 100
const HK_LOT_SIZES = {
  '0005.HK': 100, '0823.HK': 100,
  '0941.HK': 500, '1088.HK': 500,
  '0778.HK': 1000,'6823.HK': 1000,
  '1361.HK': 2000,
};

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

  // ── 2. 解析参数 ─────────────────────────────────────────────────
  const url      = new URL(request.url);
  const capital  = parseFloat(url.searchParams.get('capital') || '0');
  const currency = (url.searchParams.get('currency') || 'HKD').toUpperCase();
  const strategy = url.searchParams.get('strategy') || '制度集成';

  const VALID_STRATEGIES = ['制度集成','最大分散化','收缩最大分散','HRP层次RP','风险平价','最小波动','反转分散化','横截面动量'];
  if (!VALID_STRATEGIES.includes(strategy)) {
    return Response.json({ ok: false, error: 'invalid_strategy' }, { status: 400 });
  }

  if (!capital || capital <= 0) {
    return Response.json({ ok: false, error: 'invalid_capital' }, { status: 400 });
  }

  const capitalUsd = currency === 'HKD' ? capital / USD_HKD : capital;

  // ── 3. 读取目标权重 ─────────────────────────────────────────────
  const signalRaw = await env.TIER1_KV.get('tier2:signal:latest');
  if (!signalRaw) {
    return Response.json({ ok: false, error: 'signal_not_ready' }, { status: 404 });
  }
  let signal;
  try { signal = JSON.parse(signalRaw); }
  catch { return Response.json({ ok: false, error: 'signal_corrupt' }, { status: 500 }); }
  const runDate = signal.run_date || new Date().toISOString().slice(0, 10);

  // 优先从 all_strategies 取选定策略权重，不含 CASH
  const allStrats = signal.all_strategies || {};
  let weights = allStrats[strategy] || signal.positions || {};
  // 过滤掉 CASH（不参与下单）和权重 ≤ 0 的条目
  weights = Object.fromEntries(Object.entries(weights).filter(([t, w]) => t !== 'CASH' && w > 0));

  // ── 4. 读取参考价格（优先 signal.prices，其次 paper 持仓兜底） ──────────────────
  const priceMap = {};   // ticker → price_usd

  // 4a. 优先用 signal.prices（当日最新收盘价，由 daily_record.py 注入）
  if (signal.prices) {
    for (const [ticker, price] of Object.entries(signal.prices)) {
      if (price > 0) priceMap[ticker] = price;
    }
  }

  // 4b. 兜底：从 paper:portfolios:latest 补充缺失价格
  const paperRaw = await env.TIER1_KV.get('paper:portfolios:latest');
  if (paperRaw) {
    try {
      const paper = JSON.parse(paperRaw);
      const ensemble = paper?.portfolios?.['制度集成'];
      if (ensemble?.positions) {
        for (const pos of ensemble.positions) {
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

  // ── 6. 生成 CSV ─────────────────────────────────────────────────
  const capitalStr = currency === 'HKD'
    ? `HK$${capital.toLocaleString()}`
    : `US$${capital.toLocaleString()}`;

  const lines = [
    `QuantEdge ${strategy} · 调仓参考清单`,
    `数据日期,${runDate}`,
    `总资金,${capitalStr}`,
    `生成时间,${new Date().toISOString().slice(0, 16).replace('T', ' ')}`,
    '',
    '股票代码,市场,方向,目标权重,参考价格(USD),参考价格(HKD),建议股数,估算市值(USD),估算市值(HKD)',
  ];

  for (const r of rows) {
    const pUsd  = r.isHk ? '-' : `$${r.priceUsd.toFixed(2)}`;
    const pHkd  = r.isHk ? `HK$${r.priceHkd.toFixed(3)}` : '-';
    const vUsd  = r.isHk ? '-' : `$${r.valueUsd.toFixed(0)}`;
    const vHkd  = r.isHk ? `HK$${r.valueHkd.toFixed(0)}` : '-';
    const mkt   = r.isHk ? '港股' : '美股';
    const wPct  = (r.weight * 100).toFixed(2) + '%';
    lines.push(`${r.ticker},${mkt},买入,${wPct},${pUsd},${pHkd},${r.shares},${vUsd},${vHkd}`);
  }

  // 统计跳过的仓位数
  const totalSignalPositions = sorted.length;
  const droppedCount = totalSignalPositions - rows.length;
  const totalValueUsd = totalUsd + totalHkd / USD_HKD;
  const utilization = capitalUsd > 0 ? (totalValueUsd / capitalUsd * 100).toFixed(1) : '0';

  // 合计行
  const sumUsdStr = totalUsd > 0 ? `$${totalUsd.toFixed(0)}` : '-';
  const sumHkdStr = totalHkd > 0 ? `HK$${totalHkd.toFixed(0)}` : '-';
  lines.push(`合计,,,,,,,${sumUsdStr},${sumHkdStr}`);

  // 换算为用户输入货币的统一总计
  const deployedInInputCurrency = currency === 'HKD'
    ? totalUsd * USD_HKD + totalHkd
    : totalUsd + totalHkd / USD_HKD;
  const deployedStr = currency === 'HKD'
    ? `HK$${deployedInInputCurrency.toFixed(0)}`
    : `$${deployedInInputCurrency.toFixed(0)}`;
  lines.push(`已部署合计（${currency}）,${deployedStr}（输入总资金 ${capitalStr}）`);
  lines.push(`资金利用率,${utilization}%（已部署 / 输入总资金）`);
  if (droppedCount > 0) {
    lines.push(`⚠️ 注意,${droppedCount} 个仓位因资金不足（股数取整为0）已跳过，建议增加总资金以完整复制组合`);
  }
  lines.push('');
  lines.push('* 价格为前一交易日收盘价参考，实际成交价以富途为准');
  lines.push('* 港股按手数取整，美股按1股取整');
  lines.push('* 本文件仅供参考，不构成投资建议');

  // UTF-8 BOM，确保 Excel 正确识别中文
  const bom = '\uFEFF';
  const csv = bom + lines.join('\r\n');

  return new Response(csv, {
    headers: {
      'Content-Type':        'text/csv; charset=utf-8',
      'Content-Disposition': `attachment; filename="orders_${strategy}_${runDate}.csv"`,
      'Cache-Control':       'no-store',
    },
  });
}
