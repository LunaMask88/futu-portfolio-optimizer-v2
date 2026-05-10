/**
 * GET /api/tracker/summary
 *
 * 聪明钱投资池 — 汇总所有信号源，交叉计分，返回推荐榜单
 *
 * 信号源：
 *   insider  (tracker:insider:latest)  — Form4 内幕买入，极强=3/强=2/中=1
 *   congress (tracker:congress:latest) — 国会信号 ★★★=3/★★=2/★=1，bipartisan+0.5
 *   tenx     (tracker:tenx:latest)     — 十倍股评分 ≥8.5=3/≥7=2/≥5.5=1
 *   squeeze  (tracker:squeeze:latest)  — 轧空 score≥80=2, else=1
 *   guru     (tracker:guru:latest)     — 持有基金数 min(N,3)
 *
 * 卖出预警：tracker:insider:sells:latest 中的 ticker 标记 has_sell_warning
 *
 * Tier 分级：
 *   guest (未登录) → 401
 *   free           → 前 5 条
 *   pro            → 前 20 条
 */

function parseCookies(request) {
  const cookies = {};
  for (const part of (request.headers.get('Cookie') || '').split(';')) {
    const idx = part.indexOf('=');
    if (idx < 0) continue;
    const k = part.slice(0, idx).trim();
    const v = part.slice(idx + 1).trim();
    if (k) cookies[k] = v;
  }
  return cookies;
}

function safeJson(raw, fallback = null) {
  if (!raw) return fallback;
  try { return JSON.parse(raw); } catch { return fallback; }
}

function addToPool(pool, ticker, company, source, pts, label) {
  if (!ticker) return;
  if (!pool[ticker]) {
    pool[ticker] = {
      ticker,
      company: company || ticker,
      score: 0,
      sources: new Set(),
      signals: [],
      has_sell_warning: false,
    };
  }
  // 更优先使用非 ticker 的公司名
  if (pool[ticker].company === pool[ticker].ticker && company && company !== ticker) {
    pool[ticker].company = company;
  }
  pool[ticker].score += pts;
  pool[ticker].sources.add(source);
  pool[ticker].signals.push({ type: source, pts, label });
}

export async function onRequestGet(context) {
  const { request, env } = context;

  // ── Session 验证（guest 仍可获取限量数据）────────────────────
  const cookies = parseCookies(request);
  const token =
    cookies['tier1_session'] ||
    (request.headers.get('Authorization') || '').replace('Bearer ', '').trim() ||
    null;

  let tier = 'guest';

  if (token) {
    const session = await env.TIER1_KV.get(`session:${token}`, { type: 'json' });
    if (session && Date.now() < session.expires) {
      const userRaw = await env.TIER1_KV.get(`user:${session.email}`);
      const user    = userRaw ? JSON.parse(userRaw) : null;
      tier = user?.tier || 'free';
    }
  }

  // ── 并行读取所有信号源 KV ────────────────────────────────────
  const [insiderRaw, sellsRaw, congressRaw, tenxRaw, squeezeRaw, guruRaw, strategyRaw] = await Promise.all([
    env.TIER1_KV.get('tracker:insider:latest'),
    env.TIER1_KV.get('tracker:insider:sells:latest'),
    env.TIER1_KV.get('tracker:congress:latest'),
    env.TIER1_KV.get('tracker:tenx:latest'),
    env.TIER1_KV.get('tracker:squeeze:latest'),
    env.TIER1_KV.get('tracker:guru:latest'),
    env.TIER1_KV.get('tier2:signal:latest'),
  ]);

  const pool = {};  // { ticker: poolItem }

  // ── 1. 内幕买入 ──────────────────────────────────────────────
  const insiderData = safeJson(insiderRaw, []);
  const insiderTrades = Array.isArray(insiderData) ? insiderData : (insiderData.trades || []);
  const insiderScoreMap = { '极强': 3, '强': 2, '中': 1 };
  for (const t of insiderTrades) {
    if (t.txType === 'sell') continue;
    const pts = insiderScoreMap[t.signal] || 0;
    if (pts <= 0) continue;
    const valStr = t.value > 0
      ? (t.value >= 1e6 ? `$${(t.value / 1e6).toFixed(1)}M` : `$${(t.value / 1e3).toFixed(0)}K`)
      : '';
    addToPool(pool, t.ticker, t.company, 'insider', pts,
      `${t.owner || ''}（${t.title || '—'}）${valStr ? valStr + '买入，' : ''}${t.signal}信号`);
  }

  // ── 2. 内幕卖出预警标记 ──────────────────────────────────────
  const sellsData = safeJson(sellsRaw, []);
  const sellsTrades = Array.isArray(sellsData) ? sellsData : (sellsData.trades || []);
  const sellTickers = new Set(sellsTrades.map(t => t.ticker).filter(Boolean));
  for (const ticker of sellTickers) {
    if (pool[ticker]) pool[ticker].has_sell_warning = true;
  }

  // ── 3. 国会信号 ──────────────────────────────────────────────
  const congressData = safeJson(congressRaw, {});
  const levelMap = { '★★★': 3, '★★': 2, '★': 1 };
  for (const sig of (congressData.signals || [])) {
    if (sig.direction !== 'buy') continue;
    let pts = (levelMap[sig.level] || 0) + (sig.bipartisan ? 0.5 : 0);
    if (pts <= 0) continue;
    const buyerStr = (sig.buyers || []).slice(0, 3)
      .map(b => (b.person || '').split(' ').slice(-1)[0])
      .filter(Boolean).join('、');
    addToPool(pool, sig.ticker, sig.asset, 'congress', pts,
      `${sig.buyCount || ''}位议员买入${sig.bipartisan ? '（两党共识）' : ''}，${sig.level}${buyerStr ? ' · ' + buyerStr : ''}`);
  }

  // ── 4. 十倍股雷达 ────────────────────────────────────────────
  const tenxData = safeJson(tenxRaw, {});
  for (const s of (tenxData.results || [])) {
    const score = s.overall_score || 0;
    const pts = score >= 8.5 ? 3 : score >= 7.0 ? 2 : score >= 5.5 ? 1 : 0;
    if (pts <= 0) continue;
    const reason = s.buy_reason ? s.buy_reason.slice(0, 55) + (s.buy_reason.length > 55 ? '…' : '') : '';
    addToPool(pool, s.ticker, s.name, 'tenx', pts,
      `${s.industry_cn || s.sector_cn || ''} ${score.toFixed(1)}分${reason ? ' — ' + reason : ''}`);
  }

  // ── 5. 轧空扫描 ──────────────────────────────────────────────
  const squeezeData = safeJson(squeezeRaw, {});
  for (const s of (squeezeData.results || [])) {
    const pts = (s.score || 0) >= 80 ? 2 : 1;
    addToPool(pool, s.ticker, s.ticker, 'squeeze', pts,
      `空头比率${s.short_float != null ? s.short_float + '%' : '—'}，爆仓压力${s.score || '—'}分`);
  }

  // ── 6. Guru 持仓 ─────────────────────────────────────────────
  const guruData = safeJson(guruRaw, []);
  const guruFunds = Array.isArray(guruData) ? guruData : (guruData.funds || []);
  const guruHoldings = {};  // { ticker: Set<fundName> }
  for (const fund of guruFunds) {
    const fundName = fund.name || fund.fund || '?';
    for (const h of (fund.holdings || [])) {
      if (!h.ticker) continue;
      if (!guruHoldings[h.ticker]) guruHoldings[h.ticker] = new Set();
      guruHoldings[h.ticker].add(fundName);
    }
  }
  for (const [ticker, guruSet] of Object.entries(guruHoldings)) {
    const gurus = [...guruSet];
    const pts = Math.min(gurus.length, 3);
    if (pts <= 0) continue;
    addToPool(pool, ticker, ticker, 'guru', pts,
      `${gurus.length}位大师持仓：${gurus.slice(0, 3).join('、')}`);
  }

  // ── 7. 制度集成策略持仓 ──────────────────────────────────────
  const strategyData = safeJson(strategyRaw, {});
  const positions = strategyData.positions || {};
  const regime    = strategyData.regime || '';
  for (const [ticker, weight] of Object.entries(positions)) {
    if (ticker === 'CASH' || !weight || weight < 0.02) continue;
    const pts = weight >= 0.10 ? 2 : 1;
    const pct = (weight * 100).toFixed(1);
    addToPool(pool, ticker, ticker, 'strategy', pts,
      `制度集成策略持仓 ${pct}%${regime ? '（' + regime + '制度）' : ''}`);
  }

  // ── 排序、限制、序列化 ────────────────────────────────────────
  const LIMIT = tier === 'pro' ? 20 : tier === 'free' ? 5 : 3;  // guest: 3
  const allResults = Object.values(pool)
    .sort((a, b) => b.score - a.score);

  const total = allResults.length;
  const sliced = allResults.slice(0, LIMIT).map(p => {
    const base = {
      ticker:       p.ticker,
      company:      p.company,
      score:        Math.round(p.score * 10) / 10,
      sources:      [...p.sources],
      source_count: p.sources.size,
      in_pool:      p.sources.size >= 2,
    };
    // guest 不返回买入理由和卖出预警（仅作为预览）
    if (tier === 'guest') return base;
    return { ...base, has_sell_warning: p.has_sell_warning, signals: p.signals };
  });

  // ── 日调用量计数器（非阻塞，误差可接受）─────────────────────────
  const dateKey = `analytics:summary:${new Date().toISOString().slice(0, 10)}`;
  env.TIER1_KV.get(dateKey).then(v => {
    const next = String((parseInt(v || '0', 10) + 1));
    env.TIER1_KV.put(dateKey, next, { expirationTtl: 90 * 24 * 3600 });
  }).catch(() => {/* 计数失败不影响主响应 */});

  return Response.json(
    {
      ok:           true,
      tier,
      pool:         sliced,
      total,
      generated_at: new Date().toISOString(),
    },
    { headers: { 'Cache-Control': 'no-store' } }
  );
}
