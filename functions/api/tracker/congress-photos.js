/**
 * GET /api/tracker/congress-photos
 * 返回 {姓名: 照片URL} 映射，供前端渲染议员头像
 * 数据源: unitedstates/congress-legislators (GitHub) → bioguide ID
 * 照片源: unitedstates/images (GitHub) 225×275 官方照片
 * KV 缓存 7 天
 */

const YAML_URL   = 'https://raw.githubusercontent.com/unitedstates/congress-legislators/main/legislators-current.yaml';
const PHOTO_BASE = 'https://raw.githubusercontent.com/unitedstates/images/gh-pages/congress/225x275/';
const KV_KEY     = 'congress:photos';
const TTL        = 60 * 60 * 24 * 7;   // 7 天

export async function onRequestGet(context) {
  const { env } = context;

  // 优先返回 KV 缓存
  const cached = await env.TIER1_KV.get(KV_KEY, { type: 'json' });
  if (cached) {
    return Response.json(cached, {
      headers: { 'Cache-Control': 'public, max-age=86400' },
    });
  }

  try {
    const resp = await fetch(YAML_URL, {
      headers: { 'User-Agent': 'QuantEdge research contact@quantedgefund.com' },
    });
    if (!resp.ok) return Response.json({});

    const yaml = await resp.text();
    const map  = parseYamlBioguide(yaml);

    await env.TIER1_KV.put(KV_KEY, JSON.stringify(map), { expirationTtl: TTL });

    return Response.json(map, {
      headers: { 'Cache-Control': 'public, max-age=86400' },
    });
  } catch {
    return Response.json({});
  }
}

/**
 * 从 YAML 文本中提取 { name: photoUrl } 映射
 * 同时建立三种 key 以提高匹配率：
 *   1. official_full（原始）：如 "Susan M. Collins"
 *   2. 去掉中间名/中间首字母：如 "Susan Collins"
 *   3. YAML first + last（处理昵称差异）：如 "Josh Gottheimer"
 */
function parseYamlBioguide(yaml) {
  const map     = {};
  const entries = yaml.split('\n- id:');
  for (const entry of entries) {
    const bioMatch   = entry.match(/\bbioguide:\s*(\w+)/);
    const nameMatch  = entry.match(/official_full:\s*(.+)/);
    const firstMatch = entry.match(/\n\s+first:\s*(.+)/);
    const lastMatch  = entry.match(/\n\s+last:\s*(.+)/);
    if (!bioMatch || !nameMatch) continue;

    const bioguide = bioMatch[1].trim();
    const url      = PHOTO_BASE + bioguide + '.jpg';
    const full     = nameMatch[1].trim();

    // 1. 原始全名
    map[full] = url;

    // 2. 去掉中间名/首字母（"Susan M. Collins" → "Susan Collins"）
    const simplified = full.replace(/\s+[A-Z]\.\s+/, ' ').trim();
    if (simplified !== full && !map[simplified]) map[simplified] = url;

    // 3. YAML first + last（处理 "Josh" vs "Joshua" 等昵称）
    if (firstMatch && lastMatch) {
      const altName = `${firstMatch[1].trim()} ${lastMatch[1].trim()}`;
      if (!map[altName]) map[altName] = url;
    }
  }
  return map;
}
