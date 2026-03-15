/**
 * POST /api/admin/send-midterm-email
 *
 * 中期选举特别简报（仅 Pro 用户）
 * - 包含历史规律数据、策略 vs SPY 对比图、板块轮动图
 * - 支持 { targets: [...] } 精准投递，否则发全部 Pro 用户
 * - 每位用户生成 24h magic link 直达仪表盘
 *
 * 认证：Authorization: Bearer {ADMIN_SECRET}
 */

const TOKEN_TTL = 86400; // 24h

function chunkArray(arr, size) {
  const out = [];
  for (let i = 0; i < arr.length; i += size) out.push(arr.slice(i, i + size));
  return out;
}

function buildEmail({ email, magicLink, runDate }) {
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

        <!-- 选前12M -->
        <div style="background:#1A1008;border:1px solid #3D2800;
                    border-top:3px solid #F59E0B;border-radius:10px;padding:18px 16px;">
          <div style="font-size:0.65rem;font-weight:700;letter-spacing:1px;
                      text-transform:uppercase;color:#F59E0B;margin-bottom:10px;">
            选前 12 个月
          </div>
          <div style="font-size:2rem;font-weight:800;color:#F59E0B;line-height:1;">+1.9%</div>
          <div style="font-size:0.72rem;color:#92400E;margin-top:4px;">平均收益</div>
          <div style="margin-top:14px;padding-top:12px;border-top:1px solid #3D2800;">
            <div style="font-size:1.2rem;font-weight:700;color:#FCD34D;">5 / 9 年</div>
            <div style="font-size:0.7rem;color:#92400E;margin-top:2px;">正收益（56%）</div>
          </div>
        </div>

        <!-- 选后12M -->
        <div style="background:#0C1A0C;border:1px solid #166534;
                    border-top:3px solid #10B981;border-radius:10px;padding:18px 16px;">
          <div style="font-size:0.65rem;font-weight:700;letter-spacing:1px;
                      text-transform:uppercase;color:#10B981;margin-bottom:10px;">
            选后 12 个月
          </div>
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
      <div style="font-size:0.72rem;font-weight:700;color:#22C55E;margin-bottom:6px;">
        📌 核心不对称
      </div>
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
            <th style="text-align:left;padding:8px 10px;color:#475569;
                       font-weight:500;font-size:0.7rem;">策略</th>
            <th style="text-align:right;padding:8px 10px;color:#475569;
                       font-weight:500;font-size:0.7rem;">2018 选后12M</th>
            <th style="text-align:right;padding:8px 10px;color:#475569;
                       font-weight:500;font-size:0.7rem;">2022 选后12M</th>
            <th style="text-align:right;padding:8px 10px;color:#475569;
                       font-weight:500;font-size:0.7rem;">两次均值</th>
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

      <!-- 结论警告卡 -->
      <div style="background:#1A0C0C;border:1px solid #7F1D1D;border-left:4px solid #EF4444;
                  border-radius:8px;padding:14px 18px;margin-bottom:14px;">
        <div style="font-size:0.72rem;font-weight:700;color:#EF4444;margin-bottom:6px;">
          ❌ 回测结论：不建议使用 SQQQ / PSQ 对冲
        </div>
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

      <!-- 衰耗数据表 -->
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1px;
                  text-transform:uppercase;color:#475569;margin-bottom:8px;">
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

      <!-- 套保对组合的实际效果 -->
      <div style="font-size:0.65rem;font-weight:700;letter-spacing:1px;
                  text-transform:uppercase;color:#475569;margin-bottom:8px;">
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

      <!-- 致命陷阱警告 -->
      <div style="background:#1A0A0A;border:1px solid #991B1B;border-radius:8px;
                  padding:14px 18px;">
        <div style="font-size:0.72rem;font-weight:700;color:#EF4444;margin-bottom:8px;">
          ⚠️ 致命陷阱：若选举后忘记解仓
        </div>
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
      <div style="font-size:0.72rem;font-weight:700;color:#3B82F6;margin-bottom:10px;">
        📅 2026 年展望：现在处于"选前积累"阶段
      </div>
      <div style="font-size:0.82rem;color:#94A3B8;line-height:1.8;">
        <div style="margin-bottom:6px;">
          <span style="color:#F59E0B;font-weight:700;">现在 → 10月</span>
          &nbsp;选前波动期 · 防御为主 · 降低集中度
        </div>
        <div style="margin-bottom:6px;">
          <span style="color:#10B981;font-weight:700;">11月 选举日</span>
          &nbsp;不确定性消除 · 历史上市场快速定价
        </div>
        <div>
          <span style="color:#A78BFA;font-weight:700;">2027 年</span>
          &nbsp;历史上选后年 100% 为正 · 系统将自动捕捉趋势
        </div>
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
      <div style="font-size:0.7rem;color:#334155;margin-top:8px;">
        链接 24 小时内有效 · 仅限本人使用
      </div>
    </div>

  </div>

  <!-- 底部 -->
  <div style="padding:14px 32px;border-top:1px solid #1E2E45;
              color:#334155;font-size:0.68rem;line-height:1.8;">
    <a href="https://www.quantedgefund.com" style="color:#475569;text-decoration:none;">
      quantedgefund.com
    </a>
    &nbsp;·&nbsp;
    回测数据仅供参考，不构成投资建议。历史表现不代表未来收益。
    <br>
    如不想再收到此类邮件，请<a href="https://www.quantedgefund.com/api/unsubscribe?e=${btoa(email)}" style="color:#475569;">点击退订</a>。
  </div>
</div>`;
}

export async function onRequestPost(context) {
  const { request, env } = context;

  // 验证 Admin Token
  const token = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!env.ADMIN_SECRET || token !== env.ADMIN_SECRET) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  // 解析请求体，支持 targets 精准投递
  let body = {};
  try { body = await request.json(); } catch {}
  const targets = Array.isArray(body.targets) && body.targets.length > 0
    ? new Set(body.targets.map(e => e.toLowerCase()))
    : null;

  // 加载用户列表
  let cursor = null;
  const allUsers = [];
  do {
    const listResp = await env.TIER1_KV.list({ prefix: 'user:', ...(cursor ? { cursor } : {}) });
    for (const key of listResp.keys) {
      const raw = await env.TIER1_KV.get(key.name);
      if (!raw) continue;
      try {
        const u = JSON.parse(raw);
        if (!u.email) continue;
        allUsers.push(u);
      } catch {}
    }
    cursor = listResp.list_complete ? null : listResp.cursor;
  } while (cursor);

  // 仅 Pro 用户 + targets 过滤
  // targets 指定时（测试发送）跳过 Pro 层级检查，直接发给目标邮箱
  const proUsers = targets
    ? [...targets].map(email => ({ email }))
    : allUsers.filter(u => u.tier === 'pro' || u.tier === 'institutional');

  // 加载退订名单（KV prefix: unsubscribed:）
  const unsubKeys = await env.TIER1_KV.list({ prefix: 'unsubscribed:' });
  const unsubSet  = new Set(unsubKeys.keys.map(k => k.name.replace('unsubscribed:', '').toLowerCase()));

  // 过滤已退订用户
  const users = proUsers.filter(u => !unsubSet.has(u.email.toLowerCase()));

  if (!users.length) {
    return Response.json({ ok: true, sent: 0, skipped: 0, failed: 0, note: 'no_pro_users' });
  }

  const fromAddr = env.RESEND_FROM || 'QuantEdge <noreply@quantedgefund.com>';
  const origin   = 'https://www.quantedgefund.com';
  const now      = Date.now();
  const today    = new Date().toISOString().split('T')[0];
  const subject  = `QuantEdge 专业版 · 2026中期选举特别简报 · ${today}`;

  let sent = 0, failed = 0;
  const errors = [];

  for (const user of users) {
    const { email } = user;

    // 生成 24h magic link
    const magicToken = crypto.randomUUID();
    await env.TIER1_KV.put(
      `token:${magicToken}`,
      JSON.stringify({ email, expires: now + TOKEN_TTL * 1000, page: 'tier2' }),
      { expirationTtl: TOKEN_TTL }
    );
    const magicLink = `${origin}/tier2?token=${magicToken}`;

    const html = buildEmail({ email, magicLink, runDate: today });

    try {
      const resp = await fetch('https://api.resend.com/emails', {
        method:  'POST',
        headers: {
          'Content-Type':  'application/json',
          'Authorization': `Bearer ${env.RESEND_API_KEY}`,
        },
        body: JSON.stringify({ from: fromAddr, to: email, subject, html }),
      });
      if (resp.ok) {
        sent++;
      } else {
        failed++;
        const errText = await resp.text().catch(() => '');
        errors.push({ email, error: errText.slice(0, 100) });
        console.error(`[send-midterm-email] ${email}: ${errText.slice(0, 200)}`);
      }
    } catch (e) {
      failed++;
      errors.push({ email, error: e.message });
      console.error(`[send-midterm-email] fetch error for ${email}:`, e);
    }

    // Resend 限速：每秒最多 2 请求
    await new Promise(r => setTimeout(r, 600));
  }

  // 记录发送历史
  try {
    const histKey = 'admin:send_history';
    const existing = (await env.TIER1_KV.get(histKey, { type: 'json' })) || [];
    const entry = {
      type: 'midterm',
      sent: sent,
      skipped: 0,
      date: new Date().toISOString().slice(0, 16).replace('T', ' '),
    };
    await env.TIER1_KV.put(histKey, JSON.stringify([entry, ...existing].slice(0, 20)));
  } catch {}

  return Response.json({
    ok:    true,
    sent,
    failed,
    total: users.length,
    unsubscribed: proUsers.length - users.length,
    date:  today,
    ...(errors.length ? { errors } : {}),
  });
}
