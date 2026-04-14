/**
 * POST /api/admin/pipeline-trigger
 * 触发 GitHub Actions Daily Pipeline (workflow_dispatch)
 */
const REPO     = 'LunaMask88/futu-portfolio-optimizer-v2';
const WORKFLOW = 'daily.yml';

export async function onRequestPost(context) {
  const { request, env } = context;

  const secret   = env.ADMIN_SECRET || '';
  const provided = (request.headers.get('Authorization') || '').replace('Bearer ', '').trim();
  if (!secret || provided !== secret) {
    return Response.json({ ok: false, error: 'unauthorized' }, { status: 401 });
  }

  const GH_TOKEN = env.GH_PAT || '';
  if (!GH_TOKEN) {
    return Response.json({ ok: false, error: 'GH_PAT not configured in CF secrets' }, { status: 500 });
  }

  const resp = await fetch(
    `https://api.github.com/repos/${REPO}/actions/workflows/${WORKFLOW}/dispatches`,
    {
      method:  'POST',
      headers: {
        'Authorization':        `Bearer ${GH_TOKEN}`,
        'Accept':               'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent':           'QuantEdge-Admin',
        'Content-Type':         'application/json',
      },
      body: JSON.stringify({ ref: 'main' }),
    }
  );

  if (resp.status === 204) {
    return Response.json({ ok: true });
  }
  const text = await resp.text().catch(() => '');
  return Response.json({ ok: false, error: text.slice(0, 200) }, { status: resp.status });
}
