export async function onRequestGet() {
  const html = `<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>服务条款 | QuantEdge</title>
<style>
  :root{--bg:#0D1626;--bg2:#0C1A2C;--border:#1E2E45;--t1:#F1F5F9;--t2:#CBD5E1;--t3:#94A3B8;--t4:#64748B;--blue:#3B82F6;}
  *{box-sizing:border-box;margin:0;padding:0;}
  body{background:var(--bg);color:var(--t1);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;line-height:1.7;min-height:100vh;}
  nav{display:flex;align-items:center;justify-content:space-between;padding:1rem 6%;border-bottom:1px solid var(--border);}
  .logo{font-size:1.1rem;font-weight:800;text-decoration:none;color:var(--t1);}
  .logo span{color:var(--blue);}
  .back{color:var(--blue);text-decoration:none;font-size:.88rem;}
  .back:hover{text-decoration:underline;}
  main{max-width:760px;margin:0 auto;padding:3rem 6%;}
  h1{font-size:1.8rem;font-weight:800;margin-bottom:.5rem;}
  .date{color:var(--t4);font-size:.82rem;margin-bottom:2.5rem;}
  h2{font-size:1.05rem;font-weight:700;color:var(--t1);margin:2rem 0 .75rem;padding-top:1.5rem;border-top:1px solid var(--border);}
  p{color:var(--t2);font-size:.9rem;margin-bottom:1rem;}
  ul{color:var(--t2);font-size:.9rem;margin:.5rem 0 1rem 1.5rem;}
  li{margin-bottom:.4rem;}
  footer{text-align:center;padding:2rem 6%;border-top:1px solid var(--border);color:var(--t4);font-size:.78rem;margin-top:4rem;}
</style>
</head>
<body>
<nav>
  <a class="logo" href="/">Quant<span>Edge</span></a>
  <a class="back" href="/">← 返回首页</a>
</nav>
<main>
  <h1>服务条款</h1>
  <p class="date">最后更新：2026年5月</p>
  <p>欢迎使用 QuantEdge（以下简称"本平台"）。请在使用前仔细阅读以下条款。访问或使用本平台，即表示您同意受本条款约束。</p>
  <h2>1. 服务说明</h2>
  <p>本平台提供量化投资组合分析、市场制度状态监测及相关数据展示服务。所有内容仅供参考，不构成投资建议、证券推荐或财务咨询。</p>
  <h2>2. 账户与访问</h2>
  <p>您通过提供有效电子邮件地址注册账户。您有责任：</p>
  <ul>
    <li>保管好您的登录链接和会话信息</li>
    <li>不得将账户访问权转让给他人</li>
    <li>如发现未经授权的访问，立即通知我们</li>
  </ul>
  <h2>3. 订阅与付款</h2>
  <p>部分功能需要付费订阅（Pro 版）。订阅费用通过 Stripe 处理，适用以下规则：</p>
  <ul>
    <li>订阅在您取消前自动续期</li>
    <li>付款成功后不提供退款，除非法律另有规定</li>
    <li>我们保留修改定价的权利，价格变更前会提前通知</li>
    <li>按次购买的 Pass（单日/7天）在有效期届满后自动失效</li>
  </ul>
  <h2>4. 禁止行为</h2>
  <p>使用本平台时，您不得：</p>
  <ul>
    <li>以自动化方式批量抓取数据（爬虫、API 滥用等）</li>
    <li>尝试绕过身份验证或访问未授权内容</li>
    <li>将本平台内容用于商业转售或再发布</li>
    <li>用于任何违反适用法律法规的用途</li>
  </ul>
  <h2>5. 免责声明</h2>
  <p>本平台按"现状"提供服务，不对数据准确性、完整性或适用于特定用途作出任何明示或暗示的保证。我们不对因依赖本平台内容而产生的任何投资损失承担责任。</p>
  <h2>6. 服务变更与终止</h2>
  <p>我们保留随时修改、暂停或终止服务的权利。对于付费订阅用户，重大服务变更将提前以电子邮件通知。</p>
  <h2>7. 适用法律</h2>
  <p>本条款受中华人民共和国（香港特别行政区）法律管辖。</p>
  <h2>8. 联系我们</h2>
  <p>如有疑问，请通过首页"联系我们"发送邮件。</p>
</main>
<footer>© 2026 QuantEdge · 所有内容仅供参考，不构成投资建议</footer>
</body>
</html>`;
  return new Response(html, {
    headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'public, max-age=3600' },
  });
}
