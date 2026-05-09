export async function onRequestGet() {
  const html = `<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>风险披露 | QuantEdge</title>
<style>
  :root{--bg:#0D1626;--bg2:#0C1A2C;--border:#1E2E45;--t1:#F1F5F9;--t2:#CBD5E1;--t3:#94A3B8;--t4:#64748B;--blue:#3B82F6;--red:#EF4444;}
  *{box-sizing:border-box;margin:0;padding:0;}
  body{background:var(--bg);color:var(--t1);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;line-height:1.7;min-height:100vh;}
  nav{display:flex;align-items:center;justify-content:space-between;padding:1rem 6%;border-bottom:1px solid var(--border);}
  .logo{font-size:1.1rem;font-weight:800;text-decoration:none;color:var(--t1);}
  .logo span{color:var(--blue);}
  .back{color:var(--blue);text-decoration:none;font-size:.88rem;}
  .back:hover{text-decoration:underline;}
  main{max-width:760px;margin:0 auto;padding:3rem 6%;}
  h1{font-size:1.8rem;font-weight:800;margin-bottom:.5rem;}
  .date{color:var(--t4);font-size:.82rem;margin-bottom:2rem;}
  .warning-box{background:#1A0C0C;border:1px solid #7F1D1D;border-left:4px solid var(--red);border-radius:8px;padding:1rem 1.25rem;margin-bottom:2rem;}
  .warning-box p{color:#FCA5A5;font-size:.88rem;margin:0;}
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
  <h1>风险披露</h1>
  <p class="date">最后更新：2026年5月</p>
  <div class="warning-box">
    <p>⚠️ <strong>重要提示：</strong>投资涉及重大风险，包括本金损失。本平台内容仅供参考，不构成投资建议。请在作出任何投资决策前，咨询具有资质的财务顾问。</p>
  </div>
  <h2>1. 过往表现不代表未来</h2>
  <p>本平台展示的回测结果、历史收益及策略表现均基于历史数据模拟。历史表现不保证未来结果。实际交易可能因以下因素与回测结果存在重大差异：</p>
  <ul>
    <li>市场流动性限制：实际买卖价差可能高于回测假设</li>
    <li>滑点与冲击成本：大额交易可能影响市场价格</li>
    <li>回测时间段选择偏差</li>
    <li>数据质量与前视偏差</li>
  </ul>
  <h2>2. 非投资建议</h2>
  <p>本平台所有内容（包括但不限于）：</p>
  <ul>
    <li>持仓权重与调仓信号</li>
    <li>市场制度状态判断</li>
    <li>内部人交易追踪数据</li>
    <li>国会议员交易数据</li>
    <li>机构持仓变动数据</li>
  </ul>
  <p>均仅供信息参考，不构成买入、卖出或持有任何证券的建议，亦不构成任何形式的财务、税务或法律建议。</p>
  <h2>3. 主要投资风险</h2>
  <p>股票及相关证券投资涉及以下风险（但不限于此）：</p>
  <ul>
    <li><strong>市场风险</strong>：证券价格可能因市场整体波动而下跌，包括宏观经济、地缘政治等因素</li>
    <li><strong>流动性风险</strong>：某些证券可能难以以合理价格快速买卖</li>
    <li><strong>集中风险</strong>：持仓集中于特定行业或股票可能导致更大波动</li>
    <li><strong>汇率风险</strong>：跨境投资涉及汇率波动风险</li>
    <li><strong>监管风险</strong>：法规变化可能影响特定行业或公司</li>
    <li><strong>黑天鹅风险</strong>：无法预见的极端事件可能导致重大损失</li>
  </ul>
  <h2>4. 数据准确性</h2>
  <p>本平台数据来源于公开市场数据及第三方数据提供商。我们尽力确保数据准确，但不对数据的准确性、完整性或及时性作任何保证。数据可能存在延迟、错误或遗漏。</p>
  <h2>5. 量化模型局限性</h2>
  <p>本平台采用量化模型进行分析。量化模型存在固有局限性：</p>
  <ul>
    <li>模型基于历史数据构建，可能在市场结构发生根本变化时失效</li>
    <li>极端市场环境下模型表现可能显著劣于历史回测</li>
    <li>模型不能预测个别公司的特定事件（如财务丑闻、管理层变动等）</li>
  </ul>
  <h2>6. 适合性声明</h2>
  <p>在使用本平台前，请确认您：</p>
  <ul>
    <li>了解投资风险，并能够承担潜在损失</li>
    <li>具备足够的投资知识和经验</li>
    <li>已充分了解相关投资产品的特性</li>
    <li>在必要时已寻求独立的专业意见</li>
  </ul>
  <h2>7. 责任限制</h2>
  <p>在法律允许的最大范围内，QuantEdge 不对因使用本平台信息而产生的任何直接、间接、附带或衍生损失承担责任，包括但不限于投资亏损、利润损失或机会成本。</p>
</main>
<footer>© 2026 QuantEdge · 所有内容仅供参考，不构成投资建议</footer>
</body>
</html>`;
  return new Response(html, {
    headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'public, max-age=3600' },
  });
}
