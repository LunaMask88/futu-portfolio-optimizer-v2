/**
 * GET /api/admin/pipeline-status
 * 返回 GitHub Actions 最近运行记录 + run.log 最后30行 + KV 发送历史
 */
const REPO = 'LunaMask88/futu-portfolio-optimizer-v2';

export async function onRequestGet(context) {
  const { request, env } = context;

  const secret   = env.ADMIN_SECRET || '';
  const provided = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!secret || provided !== secret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  const GH_TOKEN  = env.GH_PAT || '';
  const ghHeaders = {
    'Authorization':        `Bearer ${GH_TOKEN}`,
    'Accept':               'application/vnd.github+json',
    'X-GitHub-Api-Version': '2022-11-28',
    'User-Agent':           'QuantEdge-Admin',
  };

  const [runsResp, logResp, sendHistory] = await Promise.all([
    fetch(`https://api.github.com/repos/${REPO}/actions/runs?per_page=6`, { headers: ghHeaders }),
    fetch(`https://api.github.com/repos/${REPO}/contents/run_history_v2/run.log`, { headers: ghHeaders }),
    env.TIER1_KV.get('admin:send_history', { type: 'json' }).catch(() => []),
  ]);

  // 最近6次运行
  let runs = [];
  if (runsResp.ok) {
    const data = await runsResp.json();
    runs = (data.workflow_runs || []).map(r => ({
      id:          r.id,
      status:      r.status,      // queued | in_progress | completed
      conclusion:  r.conclusion,  // success | failure | cancelled | null
      created_at:  r.created_at,
      html_url:    r.html_url,
      trigger:     r.event,       // schedule | workflow_dispatch
      duration_s:  (r.run_started_at && r.updated_at && r.status === 'completed')
        ? Math.round((new Date(r.updated_at) - new Date(r.run_started_at)) / 1000)
        : null,
    }));
  }

  // run.log 最后30行（base64 解码）
  let logTail = '';
  if (logResp.ok) {
    try {
      const logData = await logResp.json();
      if (logData.content) {
        const decoded = atob(logData.content.replace(/\n/g, ''));
        const lines   = decoded.split('\n').filter(l => l.trim());
        logTail = lines.slice(-30).join('\n');
      }
    } catch {}
  }

  return Response.json({ ok: true, runs, logTail, sendHistory: sendHistory || [] });
}
