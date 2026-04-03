// GET /api/admin/preview-email?type=daily|weekly|monthly|midterm|expiry&tier=free|pro&token=ADMIN_SECRET
// 读取最新 KV 数据，构建邮件 HTML，直接返回（用于 admin iframe 预览）

export async function onRequestGet(context) {
  const { request, env } = context;
  const url   = new URL(request.url);
  const token = url.searchParams.get('token') || '';
  const type  = url.searchParams.get('type')  || 'daily';
  const tier  = url.searchParams.get('tier')  || 'free';

  if (!env.ADMIN_SECRET || token !== env.ADMIN_SECRET) {
    return new Response('<p style="font-family:sans-serif;color:red;padding:20px">Unauthorized</p>', {
      status: 401, headers: { 'Content-Type': 'text/html;charset=utf-8' },
    });
  }

  const isPro = tier === 'pro';
  let html;

  try {
    if (type === 'daily') {
      // 优先读真实发送快照，无快照则用简化预览
      const snapshot = await env.TIER1_KV.get(`preview:daily:${tier}`);
      if (snapshot) {
        html = snapshot;
      } else {
        const [regimeRaw, tier2Raw] = await Promise.all([
          env.TIER1_KV.get('tier1:regime:latest'),
          env.TIER1_KV.get('tier2:signal:latest'),
        ]);
        const regime = regimeRaw ? JSON.parse(regimeRaw) : {};
        const tier2  = tier2Raw  ? JSON.parse(tier2Raw)  : {};
        html = buildDailyPreview({ isPro, regime, tier2 });
      }

    } else if (type === 'weekly') {
      const snapshot = await env.TIER1_KV.get(`preview:weekly:${tier}`);
      if (snapshot) {
        html = snapshot;
      } else {
        const summaryRaw = await env.TIER1_KV.get('week:summary:latest');
        const s = summaryRaw ? JSON.parse(summaryRaw) : {};
        html = buildWeeklyPreview({ isPro, s });
      }

    } else if (type === 'monthly') {
      const snapshot = await env.TIER1_KV.get('preview:monthly:pro');
      if (snapshot) {
        html = snapshot;
      } else {
        // 无快照时从 KV 数据直接构建预览
        const now = new Date();
        const prevM  = now.getMonth() === 0 ? 12 : now.getMonth();
        const prevY  = now.getMonth() === 0 ? now.getFullYear() - 1 : now.getFullYear();
        const reportYm = `${prevY}-${String(prevM).padStart(2,'0')}`;
        const [paperRaw, monthSnapRaw, weekRaw] = await Promise.all([
          env.TIER1_KV.get('paper:portfolios:latest'),
          env.TIER1_KV.get(`paper:month:${reportYm}`),
          env.TIER1_KV.get('week:summary:latest'),
        ]);
        const paper     = paperRaw     ? JSON.parse(paperRaw)     : {};
        const monthSnap = monthSnapRaw ? JSON.parse(monthSnapRaw) : {};
        const week      = weekRaw      ? JSON.parse(weekRaw)      : {};
        html = buildMonthlyPreview({ paper, monthSnap, week, reportYm });
      }

    } else if (type === 'midterm') {
      const rawData = await env.TIER1_KV.get('midterm:briefing:latest');
      const d = rawData ? JSON.parse(rawData) : {};
      html = buildMidtermPreview({ d });

    } else if (type === 'expiry') {
      html = buildExpiryPreview({ isPro });

    } else {
      html = '<p style="font-family:sans-serif;padding:20px">未知邮件类型</p>';
    }
  } catch (e) {
    html = `<p style="font-family:sans-serif;color:orange;padding:20px">构建预览时出错：${e.message}</p>`;
  }

  return new Response(html, {
    headers: { 'Content-Type': 'text/html;charset=utf-8', 'X-Frame-Options': 'SAMEORIGIN' },
  });
}

// ── 通用样式 ─────────────────────────────────────────────────────
const BASE_STYLE = `
  body{margin:0;padding:0;background:#0a0f1e;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;}
  .wrap{max-width:540px;margin:0 auto;padding:24px 16px;}
  .card{background:#0D1626;border:1px solid #1E2E45;border-radius:14px;overflow:hidden;}
  .hdr{padding:22px 28px 16px;border-bottom:1px solid #1E2E45;}
  .logo{font-size:1.15rem;font-weight:800;color:#e2e8f0;}
  .logo b{color:#3B82F6}
  .meta{color:#475569;font-size:.73rem;margin-top:2px;}
  .body{padding:22px 28px 24px;}
  .ftr{padding:12px 28px;border-top:1px solid #1E2E45;color:#334155;font-size:.7rem;line-height:1.8;}
  .badge{display:inline-block;padding:2px 8px;border-radius:20px;font-size:.72rem;font-weight:600;margin-left:8px;}
  .badge-pro{background:rgba(245,158,11,.12);color:#f59e0b;border:1px solid rgba(245,158,11,.3)}
  .badge-free{background:rgba(59,130,246,.12);color:#3B82F6;border:1px solid rgba(59,130,246,.3)}
  .section{margin-bottom:18px;}
  .section-title{font-size:.72rem;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:#475569;margin-bottom:8px;}
  .kv{display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid #1a2740;font-size:.85rem;}
  .kv:last-child{border-bottom:none}
  .kv-label{color:#94A3B8;}
  .kv-val{color:#e2e8f0;font-weight:600;}
  .tag{display:inline-block;padding:2px 8px;border-radius:5px;font-size:.72rem;font-weight:700;}
  .tag-bull{background:rgba(16,185,129,.15);color:#10B981;}
  .tag-bear{background:rgba(239,68,68,.15);color:#EF4444;}
  .tag-neu{background:rgba(148,163,184,.12);color:#94A3B8;}
  .blur{filter:blur(5px);user-select:none;pointer-events:none;}
  .upgrade-box{background:rgba(59,130,246,.08);border:1px solid rgba(59,130,246,.25);border-radius:10px;
    padding:16px;text-align:center;margin-top:12px;}
  .upgrade-box p{color:#94A3B8;font-size:.83rem;margin-bottom:10px;}
  .btn-upgrade{display:inline-block;padding:9px 24px;background:#00D4AA;color:#000;border-radius:7px;
    font-size:.83rem;font-weight:700;text-decoration:none;}
  .unsub{font-size:.7rem;color:#334155;margin-top:4px;}
  .unsub a{color:#475569;}
`;

// ── 日报预览 ─────────────────────────────────────────────────────
function buildDailyPreview({ isPro, regime, tier2 }) {
  const today     = tier2?.run_date || regime?.date || new Date().toISOString().slice(0,10);
  const regName   = { bull:'牛市', bear:'熊市', neutral:'震荡', recovery:'复苏', crisis:'危机' };
  const reg       = regime?.regime || 'unknown';
  const regLabel  = regName[reg] || reg;
  const regClass  = reg === 'bull' || reg === 'recovery' ? 'bull' : reg === 'bear' || reg === 'crisis' ? 'bear' : 'neu';
  const tierLabel = isPro ? '专业版' : '免费版';

  const proSignals = isPro ? `
    <div class="section">
      <div class="section-title">📊 策略信号（Pro）</div>
      ${buildStrategyRows(tier2?.strategies || tier2?.signals || {})}
    </div>
    <div class="section">
      <div class="section-title">📋 当前持仓权重</div>
      ${buildHoldingRows(tier2?.weights || tier2?.holdings || {})}
    </div>` : `
    <div class="upgrade-box">
      <p>升级 Pro 解锁完整策略信号、持仓权重与风险指标</p>
      <a href="https://www.quantedgefund.com/tier1" class="btn-upgrade">升级 Pro →</a>
    </div>`;

  return `<!DOCTYPE html><html lang="zh-Hans"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>${BASE_STYLE}</style></head>
<body><div class="wrap"><div class="card">
  <div class="hdr">
    <div class="logo">Quant<b>Edge</b><span class="badge badge-${isPro?'pro':'free'}">${tierLabel}</span></div>
    <div class="meta">每日信号 · ${today}</div>
  </div>
  <div class="body">
    <div class="section">
      <div class="section-title">🌐 市场制度</div>
      <div class="kv"><span class="kv-label">当前制度</span>
        <span><span class="tag tag-${regClass}">${regLabel}</span></span></div>
      <div class="kv"><span class="kv-label">VIX</span>
        <span class="kv-val">${regime?.vix?.toFixed?.(1) ?? '-'}</span></div>
      <div class="kv"><span class="kv-label">数据日期</span>
        <span class="kv-val">${regime?.date || '-'}</span></div>
    </div>
    ${proSignals}
  </div>
  <div class="ftr">
    <a href="https://www.quantedgefund.com" style="color:#3B82F6;text-decoration:none">quantedgefund.com</a>
    <span class="unsub"> · <a href="#">退订</a></span>
  </div>
</div></div></body></html>`;
}

function buildStrategyRows(signals) {
  const entries = Object.entries(signals);
  if (!entries.length) return '<div style="color:#475569;font-size:.82rem">暂无信号数据</div>';
  return entries.slice(0,5).map(([k,v]) => {
    const dir = (v?.direction || v?.signal || '').toString().toLowerCase();
    const cls = dir === 'long' || dir === '1' ? 'bull' : dir === 'short' || dir === '-1' ? 'bear' : 'neu';
    return `<div class="kv"><span class="kv-label">${k}</span>
      <span class="tag tag-${cls}">${dir || '-'}</span></div>`;
  }).join('');
}

function buildHoldingRows(weights) {
  const entries = Object.entries(weights);
  if (!entries.length) return '<div style="color:#475569;font-size:.82rem">暂无持仓数据</div>';
  return entries.slice(0,6).map(([k,v]) => {
    const pct = typeof v === 'number' ? (v*100).toFixed(1)+'%' : v;
    return `<div class="kv"><span class="kv-label">${k}</span><span class="kv-val">${pct}</span></div>`;
  }).join('');
}

// ── 周报预览 ─────────────────────────────────────────────────────
function buildWeeklyPreview({ isPro, s }) {
  const tierLabel = isPro ? '专业版' : '免费版';
  const dateRange = s.week_start ? `${s.week_start} – ${s.week_end}` : '-';
  const perf = s.weekly_perf;
  const perfRows = perf
    ? Object.entries(perf).slice(0,5).map(([k,v]) => {
        const pct = typeof v === 'number' ? (v>=0?'+':'') + (v*100).toFixed(2)+'%' : v;
        const col = typeof v === 'number' ? (v>=0 ? '#10B981' : '#EF4444') : '#e2e8f0';
        return `<div class="kv"><span class="kv-label">${k}</span>
          <span class="kv-val" style="color:${col}">${pct}</span></div>`;
      }).join('')
    : '<div style="color:#475569;font-size:.82rem">暂无周报数据</div>';

  return `<!DOCTYPE html><html lang="zh-Hans"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>${BASE_STYLE}</style></head>
<body><div class="wrap"><div class="card">
  <div class="hdr">
    <div class="logo">Quant<b>Edge</b><span class="badge badge-${isPro?'pro':'free'}">${tierLabel}</span></div>
    <div class="meta">📊 周度复盘 · ${dateRange}</div>
  </div>
  <div class="body">
    <div class="section">
      <div class="section-title">📈 本周策略表现</div>
      ${perfRows}
    </div>
    ${!isPro ? `<div class="upgrade-box"><p>Pro 用户可查看完整策略权重与持仓分析</p>
      <a href="https://www.quantedgefund.com/tier1" class="btn-upgrade">升级 Pro →</a></div>` : ''}
  </div>
  <div class="ftr">
    <a href="https://www.quantedgefund.com" style="color:#3B82F6;text-decoration:none">quantedgefund.com</a>
    <span class="unsub"> · <a href="#">退订</a></span>
  </div>
</div></div></body></html>`;
}

// ── 月报预览（无快照时从 KV 直接渲染）────────────────────────────
function buildMonthlyPreview({ paper = {}, monthSnap = {}, week = {}, reportYm = '' }) {
  const portfolios = paper.portfolios || {};
  const snapReturns   = monthSnap.returns       || {};
  const positionPerf  = monthSnap.position_perf || {};
  const ymParts = reportYm.split('-');
  const monthLabel = ymParts.length === 2
    ? `${ymParts[0]}年${parseInt(ymParts[1])}月` : reportYm || '当月';

  // 策略月收益行（排除 SPY 和高股息低波动）
  const ORDER = ['HRP层次RP','横截面动量','最小波动','制度集成','最大分散化','收缩最大分散','风险平价','反转分散化'];
  const spyRet = snapReturns['SPY基准'] != null ? snapReturns['SPY基准'] * 100 : null;
  const fmtPct = (v, d=1) => v == null ? '—' : (v>=0?'+':'') + v.toFixed(d) + '%';

  const rows = ORDER.map(name => {
    const snapRet = snapReturns[name];
    const p       = portfolios[name];
    const mRet    = snapRet != null ? snapRet * 100
                  : p?.month_return != null ? p.month_return * 100 : null;
    const cumRet  = p?.total_return != null ? p.total_return * 100 : null;
    const exc     = mRet != null && spyRet != null ? mRet - spyRet : null;
    const isEns   = name === '制度集成';
    const retCol  = mRet  == null ? '#475569' : mRet  >= 0 ? '#10B981' : '#EF4444';
    const excCol  = exc   == null ? '#475569' : exc   >= 0 ? '#10B981' : '#EF4444';
    const excStr  = exc != null ? (exc>=0?'+':'') + exc.toFixed(1) + ' ppt' : '—';
    return `<div class="kv" style="${isEns ? 'background:rgba(59,130,246,.05);padding:8px;border-radius:6px;' : ''}">
      <span class="kv-label" style="font-weight:${isEns?'700':'400'};color:${isEns?'#93C5FD':'#94A3B8'}">
        ${isEns ? '★ ' : ''}${name}
      </span>
      <span>
        <span class="kv-val" style="color:${retCol}">${fmtPct(mRet)}</span>
        <span style="color:${excCol};font-size:.75rem;margin-left:8px">${excStr}</span>
        <span style="color:#475569;font-size:.7rem;margin-left:8px">${fmtPct(cumRet)} 累计</span>
      </span>
    </div>`;
  }).join('');

  const spyRow = spyRet != null
    ? `<div class="kv"><span class="kv-label" style="color:#64748B">SPY 基准</span>
       <span class="kv-val" style="color:${spyRet>=0?'#64748B':'#EF4444'}">${fmtPct(spyRet)}</span></div>`
    : '';

  // 好/坏标的
  const all = Object.entries(positionPerf)
    .filter(([,v]) => v.return_pct != null)
    .map(([t,v]) => ({t, ...v}))
    .sort((a,b) => b.return_pct - a.return_pct);
  const gainers = all.filter(p => p.return_pct > 0).slice(0,3);
  const losers  = all.filter(p => p.return_pct < 0).sort((a,b) => a.return_pct-b.return_pct).slice(0,3);
  const holdingRows = (items, isGood) => items.map(p => {
    const col = isGood ? '#10B981' : '#EF4444';
    const sign = p.return_pct >= 0 ? '+' : '';
    return `<div class="kv">
      <span class="kv-label">${p.t}</span>
      <span class="kv-val" style="color:${col}">${sign}${p.return_pct.toFixed(1)}%</span>
    </div>`;
  }).join('');

  const holdingsSection = (gainers.length || losers.length) ? `
    <div class="section">
      <div class="section-title">📊 持仓表现</div>
      ${gainers.length ? `<div style="font-size:.7rem;color:#10B981;margin-bottom:4px">✅ 贡献最大</div>` : ''}
      ${holdingRows(gainers, true)}
      ${losers.length ? `<div style="font-size:.7rem;color:#EF4444;margin:8px 0 4px">⚠️ 拖累最大</div>` : ''}
      ${holdingRows(losers, false)}
    </div>` : '';

  return `<!DOCTYPE html><html lang="zh-Hans"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>${BASE_STYLE}</style></head>
<body><div class="wrap"><div class="card">
  <div class="hdr">
    <div class="logo">Quant<b>Edge</b><span class="badge badge-pro">专业版</span></div>
    <div class="meta">📈 月度绩效报告 · ${monthLabel}</div>
  </div>
  <div class="body">
    <div class="section">
      <div class="section-title">策略月度收益 vs SPY</div>
      ${rows || '<div style="color:#475569;font-size:.82rem">暂无月收益数据</div>'}
      ${spyRow}
    </div>
    ${holdingsSection}
  </div>
  <div class="ftr">
    <a href="https://www.quantedgefund.com" style="color:#3B82F6;text-decoration:none">quantedgefund.com</a>
    <span class="unsub"> · <a href="#">退订</a></span>
  </div>
</div></div></body></html>`;
}

// ── 中期选举简报预览 ─────────────────────────────────────────────
// 直接渲染完整邮件 HTML（与 send-midterm-email.js buildEmail 同步），不依赖 KV
function buildMidtermPreview({ d }) {
  const today = new Date().toISOString().split('T')[0];
  const mockLink = 'https://www.quantedgefund.com/tier2?token=PREVIEW';
  const email = 'preview@quantedgefund.com';
  const emailHtml = buildMidtermEmailHtml({ email, magicLink: mockLink, runDate: today });
  return `<!DOCTYPE html><html lang="zh-Hans"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{margin:0;padding:0;background:#0a0f1e;}</style></head>
<body>${emailHtml}</body></html>`;
}

function buildMidtermEmailHtml({ email, magicLink, runDate }) {
  const today = runDate || new Date().toISOString().split('T')[0];
  return `
<div style="font-family:-apple-system,'PingFang SC','Helvetica Neue',sans-serif;
            max-width:600px;margin:0 auto;background:#0D1626;color:#F1F5F9;
            border-radius:14px;border:1px solid #1E2E45;overflow:hidden;">

  <!-- 顶部品牌栏 -->
  <div style="padding:22px 32px 16px;border-bottom:1px solid #1E2E45;">
    <div style="font-size:1.15rem;font-weight:800;margin-bottom:2px;">
      Quant<span style="color:#3B82F6">Edge</span>
      <span style="font-size:0.72rem;font-weight:400;color:#475569;margin-left:8px;">
        专业版 · 中期选举特别简报
      </span>
    </div>
    <div style="color:#475569;font-size:0.72rem;">${today}</div>
  </div>

  <div style="padding:24px 32px 28px;">

    <!-- 标题区 -->
    <div style="margin-bottom:22px;">
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:2px;
                  text-transform:uppercase;color:#F59E0B;margin-bottom:8px;">
        ⚡ 2026 中期选举倒计时
      </div>
      <h1 style="font-size:1.25rem;font-weight:800;color:#F1F5F9;
                 line-height:1.4;margin:0 0 10px;">
        历史告诉我们：选举年之后<br>才是真正的机会窗口
      </h1>
      <p style="font-size:0.85rem;color:#94A3B8;line-height:1.7;margin:0;">
        距离 2026年11月 中期选举还有约 8 个月。我们整理了
        1950 年以来的历史规律，结合系统在上两次选举的实测表现，
        供您提前做好配置规划。
      </p>
    </div>

    <!-- 历史规律：选前 vs 选后双卡 -->
    <div style="margin-bottom:16px;">
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                  text-transform:uppercase;color:#475569;margin-bottom:10px;">
        S&amp;P 500 历史规律（1990–2022，9 次中期选举）
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
        <div style="background:#1A1008;border:1px solid #3D2800;
                    border-top:3px solid #F59E0B;border-radius:10px;padding:18px 16px;">
          <div style="font-size:0.65rem;font-weight:700;letter-spacing:1px;
                      text-transform:uppercase;color:#F59E0B;margin-bottom:10px;">选前 12 个月</div>
          <div style="font-size:2rem;font-weight:800;color:#F59E0B;line-height:1;">+1.9%</div>
          <div style="font-size:0.72rem;color:#92400E;margin-top:4px;">平均收益</div>
          <div style="margin-top:14px;padding-top:12px;border-top:1px solid #3D2800;">
            <div style="font-size:1.2rem;font-weight:700;color:#FCD34D;">5 / 9 年</div>
            <div style="font-size:0.7rem;color:#92400E;margin-top:2px;">正收益（56%）</div>
          </div>
        </div>
        <div style="background:#0C1A0C;border:1px solid #166534;
                    border-top:3px solid #10B981;border-radius:10px;padding:18px 16px;">
          <div style="font-size:0.65rem;font-weight:700;letter-spacing:1px;
                      text-transform:uppercase;color:#10B981;margin-bottom:10px;">选后 12 个月</div>
          <div style="font-size:2rem;font-weight:800;color:#10B981;line-height:1;">+15.4%</div>
          <div style="font-size:0.72rem;color:#166534;margin-top:4px;">平均收益</div>
          <div style="margin-top:14px;padding-top:12px;border-top:1px solid #166534;">
            <div style="font-size:1.2rem;font-weight:700;color:#86EFAC;">9 / 9 年</div>
            <div style="font-size:0.7rem;color:#166534;margin-top:2px;">正收益（100%）</div>
          </div>
        </div>
      </div>
      <div style="font-size:0.68rem;color:#334155;margin-top:6px;text-align:right;">
        选后数据来源：Capital Group（统计区间 1950–2024）
      </div>
    </div>

    <!-- 关键规律文字 -->
    <div style="background:#0C1A0C;border:1px solid #166534;border-left:4px solid #22C55E;
                border-radius:8px;padding:14px 18px;margin-bottom:22px;">
      <div style="font-size:0.72rem;font-weight:700;color:#22C55E;margin-bottom:6px;">📌 核心不对称</div>
      <div style="font-size:0.85rem;color:#86EFAC;line-height:1.7;">
        选前市场充满不确定性，正负收益概率各半；选举结束后政策方向明朗，
        <strong>过去 9 次选举的选后 12 个月 100% 为正收益</strong>，无一例外。
        现在是提前布局的窗口期，而不是观望的时候。
      </div>
    </div>

    <!-- 图1：策略 vs SPY -->
    <div style="margin-bottom:22px;">
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                  text-transform:uppercase;color:#475569;margin-bottom:10px;">
        QuantEdge 实测：2018 &amp; 2022 选举前后
      </div>
      <img src="https://quantedgefund.com/img/midterm_elections.png"
           alt="中期选举前后 12 个月 · 策略 vs SPY"
           style="width:100%;border-radius:8px;display:block;border:1px solid #1E2E45;" />
      <div style="font-size:0.72rem;color:#475569;margin-top:6px;line-height:1.6;">
        橙色虚线 = 选举日，左侧为选前 12 个月，右侧为选后 12 个月。
        2022 年选前 SPY 跌 <strong style="color:#EF4444;">-17.3%</strong>，
        HRP 策略几乎持平（<strong style="color:#F1F5F9;">+1.6%</strong>），在最坏的熊市周期守住了本金；
        两次选举结束后策略均快速反弹，等权均值平均
        <strong style="color:#10B981;">+18.1%</strong>，跑赢 SPY 的 +15.1%。
      </div>
    </div>

    <!-- 关键数据表 -->
    <div style="margin-bottom:22px;">
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                  text-transform:uppercase;color:#475569;margin-bottom:10px;">
        选后 12 个月实测回报
      </div>
      <table style="width:100%;border-collapse:collapse;font-size:0.82rem;">
        <thead>
          <tr style="border-bottom:1px solid #1E2E45;">
            <th style="text-align:left;padding:8px 10px;color:#475569;font-weight:500;font-size:0.7rem;">策略</th>
            <th style="text-align:right;padding:8px 10px;color:#475569;font-weight:500;font-size:0.7rem;">2018 选后12M</th>
            <th style="text-align:right;padding:8px 10px;color:#475569;font-weight:500;font-size:0.7rem;">2022 选后12M</th>
            <th style="text-align:right;padding:8px 10px;color:#475569;font-weight:500;font-size:0.7rem;">两次均值</th>
          </tr>
        </thead>
        <tbody>
          <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
            <td style="padding:8px 10px;color:#CBD5E1;font-weight:600;">等权均值</td>
            <td style="padding:8px 10px;text-align:right;color:#10B981;font-weight:700;">+19.3%</td>
            <td style="padding:8px 10px;text-align:right;color:#10B981;font-weight:700;">+16.8%</td>
            <td style="padding:8px 10px;text-align:right;color:#10B981;font-weight:700;">+18.1%</td>
          </tr>
          <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
            <td style="padding:8px 10px;color:#CBD5E1;">制度集成</td>
            <td style="padding:8px 10px;text-align:right;color:#10B981;">+15.4%</td>
            <td style="padding:8px 10px;text-align:right;color:#10B981;">+15.1%</td>
            <td style="padding:8px 10px;text-align:right;color:#10B981;">+15.3%</td>
          </tr>
          <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
            <td style="padding:8px 10px;color:#CBD5E1;">HRP 层次RP</td>
            <td style="padding:8px 10px;text-align:right;color:#10B981;">+20.2%</td>
            <td style="padding:8px 10px;text-align:right;color:#10B981;font-weight:700;">+22.9%</td>
            <td style="padding:8px 10px;text-align:right;color:#10B981;font-weight:700;">+21.6%</td>
          </tr>
          <tr>
            <td style="padding:8px 10px;color:#64748B;">SPY 基准</td>
            <td style="padding:8px 10px;text-align:right;color:#64748B;">+13.8%</td>
            <td style="padding:8px 10px;text-align:right;color:#64748B;">+16.3%</td>
            <td style="padding:8px 10px;text-align:right;color:#64748B;">+15.1%</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 图2：板块轮动 -->
    <div style="margin-bottom:22px;">
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                  text-transform:uppercase;color:#475569;margin-bottom:10px;">
        板块轮动：选前跌最多 → 选后涨最多
      </div>
      <img src="https://quantedgefund.com/img/midterm_sector_perf.png"
           alt="中期选举板块分析 · 选前8个月 vs 选后12个月"
           style="width:100%;border-radius:8px;display:block;border:1px solid #1E2E45;" />
      <div style="font-size:0.72rem;color:#475569;margin-top:6px;line-height:1.6;">
        2018 + 2022 均值。科技/半导体选前跌 <strong style="color:#F1F5F9;">-20.5%</strong>，
        选后涨 <strong style="color:#10B981;">+49.2%</strong>。
        黄金/贵金属选前跌 -18.4%，选后涨 +25.1%。
      </div>
    </div>

    <!-- SQQQ 对冲分析 -->
    <div style="margin-bottom:22px;">
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1.5px;
                  text-transform:uppercase;color:#475569;margin-bottom:10px;">
        专项研究：是否应买入 SQQQ / PSQ 对冲？
      </div>
      <div style="background:#1A0C0C;border:1px solid #7F1D1D;border-left:4px solid #EF4444;
                  border-radius:8px;padding:14px 18px;margin-bottom:14px;">
        <div style="font-size:0.72rem;font-weight:700;color:#EF4444;margin-bottom:6px;">❌ 回测结论：不建议使用 SQQQ / PSQ 对冲</div>
        <div style="font-size:0.83rem;color:#FCA5A5;line-height:1.7;">
          我们对 2018 &amp; 2022 两次中期选举前 8 个月进行了套保回测，结论是：
          SQQQ 的每日复利衰耗极其严重，实际保护效果远低于预期；
          且一旦错过解仓时机，选举后的损失可达 <strong>−53% 至 −71%</strong>。
        </div>
      </div>

      <!-- 回测图表 -->
      <img src="https://quantedgefund.com/img/sqqq_hedge_analysis.png"
           alt="SQQQ/PSQ 套保回测分析 · 2018 + 2022 中期选举前8个月"
           style="width:100%;border-radius:8px;display:block;border:1px solid #1E2E45;margin-bottom:14px;" />

      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:#475569;margin-bottom:8px;">
        SQQQ / PSQ 理论收益 vs 实际（含每日衰减耗损）
      </div>
      <table style="width:100%;border-collapse:collapse;font-size:0.8rem;margin-bottom:14px;">
        <thead>
          <tr style="border-bottom:1px solid #1E2E45;">
            <th style="text-align:left;padding:7px 10px;color:#475569;font-weight:500;font-size:0.68rem;">工具</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-weight:500;font-size:0.68rem;">理论收益</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-weight:500;font-size:0.68rem;">实际（含衰耗）</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-weight:500;font-size:0.68rem;">衰耗损失</th>
          </tr>
        </thead>
        <tbody>
          <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
            <td style="padding:7px 10px;color:#CBD5E1;">2018 SQQQ（3×反向）</td>
            <td style="padding:7px 10px;text-align:right;color:#10B981;">+49.8%</td>
            <td style="padding:7px 10px;text-align:right;color:#F59E0B;font-weight:700;">+12.0%</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−37.8%</td>
          </tr>
          <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
            <td style="padding:7px 10px;color:#CBD5E1;">2022 SQQQ（3×反向）</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−18.8%</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−1.6%</td>
            <td style="padding:7px 10px;text-align:right;color:#475569;">—</td>
          </tr>
          <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
            <td style="padding:7px 10px;color:#CBD5E1;">2018 PSQ（1×反向）</td>
            <td style="padding:7px 10px;text-align:right;color:#10B981;">+16.6%</td>
            <td style="padding:7px 10px;text-align:right;color:#10B981;">+11.6%</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−5.0%</td>
          </tr>
          <tr>
            <td style="padding:7px 10px;color:#CBD5E1;">2022 PSQ（1×反向）</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−4.8%</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−4.2%</td>
            <td style="padding:7px 10px;text-align:right;color:#475569;">—</td>
          </tr>
        </tbody>
      </table>
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:#475569;margin-bottom:8px;">
        等权值组合套保前后对比（选前 8 个月总收益）
      </div>
      <table style="width:100%;border-collapse:collapse;font-size:0.8rem;margin-bottom:14px;">
        <thead>
          <tr style="border-bottom:1px solid #1E2E45;">
            <th style="text-align:left;padding:7px 10px;color:#475569;font-weight:500;font-size:0.68rem;">方案</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-weight:500;font-size:0.68rem;">2018 选前8M</th>
            <th style="text-align:right;padding:7px 10px;color:#475569;font-weight:500;font-size:0.68rem;">2022 选前8M</th>
          </tr>
        </thead>
        <tbody>
          <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
            <td style="padding:7px 10px;color:#CBD5E1;font-weight:600;">纯策略（无套保）</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−9.6%</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−14.0%</td>
          </tr>
          <tr style="border-bottom:1px solid rgba(255,255,255,.04);">
            <td style="padding:7px 10px;color:#CBD5E1;">+10% PSQ（1× 反向）</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−9.1%</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−11.4%</td>
          </tr>
          <tr>
            <td style="padding:7px 10px;color:#CBD5E1;">+10% SQQQ（3× 反向）</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−10.5%</td>
            <td style="padding:7px 10px;text-align:right;color:#EF4444;">−11.4%</td>
          </tr>
        </tbody>
      </table>
      <div style="font-size:0.7rem;color:#475569;line-height:1.6;margin-bottom:14px;">
        加入 10% SQQQ 仓位，2018 年组合反而更差（−10.5% vs −9.6%）；
        2022 年略有改善（−11.4% vs −14.0%），但改善幅度远不值得承担衰耗风险。
      </div>
      <div style="background:#1A0A0A;border:1px solid #991B1B;border-radius:8px;padding:14px 18px;">
        <div style="font-size:0.72rem;font-weight:700;color:#EF4444;margin-bottom:8px;">⚠️ 致命陷阱：若选举后忘记解仓</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:8px;">
          <div style="text-align:center;padding:10px;background:rgba(239,68,68,.08);border-radius:6px;">
            <div style="font-size:0.62rem;color:#6B7280;margin-bottom:4px;">2018 持有至选后12M</div>
            <div style="font-size:1.1rem;font-weight:800;color:#EF4444;">SQQQ −53.7%</div>
            <div style="font-size:0.72rem;color:#EF4444;margin-top:2px;">PSQ −19.3%</div>
          </div>
          <div style="text-align:center;padding:10px;background:rgba(239,68,68,.08);border-radius:6px;">
            <div style="font-size:0.62rem;color:#6B7280;margin-bottom:4px;">2022 持有至选后12M</div>
            <div style="font-size:1.1rem;font-weight:800;color:#EF4444;">SQQQ −71.1%</div>
            <div style="font-size:0.72rem;color:#EF4444;margin-top:2px;">PSQ −30.8%</div>
          </div>
        </div>
        <div style="font-size:0.78rem;color:#FCA5A5;line-height:1.6;">
          选举结束后市场往往快速反弹，反向 ETF 在趋势向上时损失极快。
          持有 SQQQ 超过选举日，历史上 <strong>两次均损失超 50%</strong>。
        </div>
      </div>
    </div>

    <!-- 2026 展望 -->
    <div style="background:#121F35;border:1px solid #1E2E45;border-radius:10px;
                padding:18px 20px;margin-bottom:22px;">
      <div style="font-size:0.72rem;font-weight:700;color:#3B82F6;margin-bottom:10px;">📅 2026 年展望：现在处于"选前积累"阶段</div>
      <div style="font-size:0.82rem;color:#94A3B8;line-height:1.8;">
        <div style="margin-bottom:6px;"><span style="color:#F59E0B;font-weight:700;">现在 → 10月</span>&nbsp;选前波动期 · 防御为主 · 降低集中度</div>
        <div style="margin-bottom:6px;"><span style="color:#10B981;font-weight:700;">11月 选举日</span>&nbsp;不确定性消除 · 历史上市场快速定价</div>
        <div><span style="color:#A78BFA;font-weight:700;">2027 年</span>&nbsp;历史上选后年 100% 为正 · 系统将自动捕捉趋势</div>
      </div>
    </div>

    <!-- CTA -->
    <div style="text-align:center;margin-bottom:8px;">
      <a href="${magicLink}"
         style="display:inline-block;padding:13px 32px;
                background:linear-gradient(90deg,#3B82F6,#6366F1);
                color:#fff;text-decoration:none;border-radius:10px;
                font-weight:700;font-size:0.95rem;letter-spacing:.3px;">
        查看今日完整仪表盘 →
      </a>
      <div style="font-size:0.7rem;color:#334155;margin-top:8px;">链接 24 小时内有效 · 仅限本人使用</div>
    </div>

  </div>

  <!-- 底部 -->
  <div style="padding:14px 32px;border-top:1px solid #1E2E45;
              color:#334155;font-size:0.68rem;line-height:1.8;">
    <a href="https://www.quantedgefund.com" style="color:#475569;text-decoration:none;">quantedgefund.com</a>
    &nbsp;·&nbsp;回测数据仅供参考，不构成投资建议。历史表现不代表未来收益。
    <br>如不想再收到此类邮件，请<a href="https://www.quantedgefund.com/api/unsubscribe?e=${btoa(email)}" style="color:#475569;">点击退订</a>。
  </div>
</div>`;
}

// ── 到期提醒预览 ─────────────────────────────────────────────────
function buildExpiryPreview({ isPro }) {
  const exampleDate = new Date();
  exampleDate.setDate(exampleDate.getDate() + 7);
  const expDateStr = exampleDate.toISOString().slice(0,10);
  return `<!DOCTYPE html><html lang="zh-Hans"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>${BASE_STYLE}</style></head>
<body><div class="wrap"><div class="card">
  <div class="hdr">
    <div class="logo">Quant<b>Edge</b></div>
    <div class="meta">Pro Member Notice</div>
  </div>
  <div class="body">
    <div style="text-align:center;padding:12px 0">
      <div style="font-size:2rem;margin-bottom:10px">📢</div>
      <div style="font-size:1.1rem;font-weight:700;color:#F1F5F9;margin-bottom:8px">
        您的 Pro 会员将在 <span style="color:#3B82F6">7 天</span> 后到期
      </div>
      <div style="font-size:.85rem;color:#94A3B8">到期日期：<strong style="color:#CBD5E1">${expDateStr}</strong></div>
    </div>
    <div style="background:#0D1626;border:1px solid #1E2E45;border-radius:10px;padding:16px;margin:16px 0">
      <div style="font-size:.82rem;font-weight:600;color:#CBD5E1;margin-bottom:10px">续费后继续享有：</div>
      ${['📊 每日完整信号报告','🎯 8大策略信号','📈 月度绩效报告','🔔 制度切换提醒']
        .map(t => `<div style="font-size:.82rem;color:#94A3B8;padding:4px 0">${t}</div>`).join('')}
    </div>
    <div style="text-align:center">
      <a href="https://www.quantedgefund.com/tier1" style="display:inline-block;padding:11px 32px;
        background:#00D4AA;color:#000;border-radius:7px;font-size:.88rem;font-weight:700;text-decoration:none">
        立即续费 →</a>
    </div>
  </div>
  <div class="ftr">
    <a href="https://www.quantedgefund.com" style="color:#3B82F6;text-decoration:none">quantedgefund.com</a>
    <span class="unsub"> · <a href="#">退订</a></span>
  </div>
</div></div></body></html>`;
}
