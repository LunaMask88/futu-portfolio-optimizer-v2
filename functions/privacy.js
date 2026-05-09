export async function onRequestGet() {
  const html = `<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>隐私政策 | QuantEdge</title>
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
  <h1>隐私政策</h1>
  <p class="date">最后更新：2026年5月</p>
  <p>本隐私政策说明 QuantEdge 如何收集、使用和保护您的个人信息。</p>
  <h2>1. 我们收集的信息</h2>
  <p>我们仅收集提供服务所必要的最少量信息：</p>
  <ul>
    <li><strong>电子邮件地址</strong>：注册时提供，用于发送登录链接和服务通知</li>
    <li><strong>IP 地址</strong>：用于速率限制和防滥用检测，不用于追踪个人行为</li>
    <li><strong>注册来源信息</strong>（可选）：页面 URL、来源渠道，用于改进产品</li>
    <li><strong>会话令牌</strong>：通过 Cookie 或 localStorage 存储，用于保持登录状态</li>
    <li><strong>支付信息</strong>：由 Stripe 直接处理，我们不存储信用卡号或银行账户信息</li>
  </ul>
  <h2>2. 信息使用方式</h2>
  <p>收集的信息仅用于以下目的：</p>
  <ul>
    <li>提供和维护平台服务</li>
    <li>发送登录链接和服务通知</li>
    <li>处理订阅付款（通过 Stripe）</li>
    <li>防止滥用和未经授权的访问</li>
    <li>改进平台功能和用户体验</li>
  </ul>
  <h2>3. 信息存储</h2>
  <p>您的账户信息（邮箱、订阅状态）存储在 Cloudflare KV 数据库中，部署在 Cloudflare 全球边缘节点。我们不将您的数据出售或转让给第三方，仅以下情况除外：</p>
  <ul>
    <li>Stripe（支付处理）</li>
    <li>Resend（电子邮件发送）</li>
    <li>Cloudflare（基础设施托管）</li>
  </ul>
  <h2>4. Cookie 与本地存储</h2>
  <p>我们使用以下技术保持您的登录状态和语言偏好：</p>
  <ul>
    <li><strong>HttpOnly Cookie</strong>（tier1_session）：7 天有效期，用于身份验证</li>
    <li><strong>localStorage</strong>（qe_lang）：保存语言偏好（简体中文/繁体中文/英文）</li>
  </ul>
  <p>我们不使用第三方追踪 Cookie 或广告 Cookie。</p>
  <h2>5. 数据保留</h2>
  <p>账户数据在您主动注销或要求删除前保留。会话令牌有效期为 7 天，登录 Magic Link 有效期为 30 分钟，过期自动失效。</p>
  <h2>6. 您的权利</h2>
  <p>您可以随时要求：</p>
  <ul>
    <li>查看我们持有的关于您的数据</li>
    <li>更正不准确的数据</li>
    <li>删除您的账户及相关数据</li>
    <li>取消订阅营销邮件</li>
  </ul>
  <p>请通过首页"联系我们"提交相关请求。</p>
  <h2>7. 未成年人</h2>
  <p>本平台不面向 18 岁以下用户。如发现未成年人提供了个人信息，我们将立即删除。</p>
  <h2>8. 政策更新</h2>
  <p>我们可能不定期更新本政策。重大变更将通过电子邮件通知注册用户。</p>
  <h2>9. 联系我们</h2>
  <p>如有隐私相关疑问，请通过首页"联系我们"发送邮件。</p>
</main>
<footer>© 2026 QuantEdge · 所有内容仅供参考，不构成投资建议</footer>
</body>
</html>`;
  return new Response(html, {
    headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'public, max-age=3600' },
  });
}
