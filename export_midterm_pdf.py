"""
export_midterm_pdf.py
将中期选举简报邮件导出为 PDF（每个模块尽量单独一页）

用法：
    python3 export_midterm_pdf.py --secret YOUR_ADMIN_SECRET
    或：export ADMIN_SECRET=xxx && python3 export_midterm_pdf.py
"""

import argparse, os, sys
from pathlib import Path

# 在这些章节标题之前强制分页
# 对应邮件中各 section 的 uppercase 小标题开头文字
BREAK_BEFORE_SECTIONS = [
    'QuantEdge 实测',        # 图1：策略 vs SPY
    '选后 12 个月实测回报',   # 数据表
    '板块轮动',               # 图2：板块轮动
    '专项研究',               # SQQQ 套保分析（用户要求单独一页）
    '2026 年展望',            # 展望 + CTA
]

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--secret', default=os.environ.get('ADMIN_SECRET', ''))
    parser.add_argument('--out', default='marketing/posts/midterm_email_2026.pdf')
    args = parser.parse_args()

    if not args.secret:
        print("❌ 请提供 ADMIN_SECRET：--secret XXX 或 export ADMIN_SECRET=XXX")
        sys.exit(1)

    base = Path(__file__).parent
    out_path = (base / args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    url = (f"https://www.quantedgefund.com/api/admin/preview-email"
           f"?type=midterm&tier=pro&token={args.secret}")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        venv_site = base / "alpha_picks_tracker/.venv/lib"
        for p in venv_site.glob("python*/site-packages"):
            sys.path.insert(0, str(p))
        from playwright.sync_api import sync_playwright

    print(f"📄 正在渲染预览页…")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 794, 'height': 1123})  # A4 px
        page.goto(url, wait_until='networkidle', timeout=30000)

        # ── 注入分页 CSS ──────────────────────────────────────────
        page.add_style_tag(content="""
          @media print {
            /* 顶层卡片去掉圆角，避免分页切割痕迹 */
            body > div > div { border-radius: 0 !important; }

            /* 分页锚点 */
            .pdf-break {
              page-break-before: always !important;
              padding-top: 4px;
            }
            /* 图片禁止跨页切割 */
            img { page-break-inside: avoid !important; }
            /* 表格行禁止跨页 */
            tr  { page-break-inside: avoid !important; }
          }
        """)

        # ── 按标题文字找到 section，插入分页符 ───────────────────
        page.evaluate("""(breakKeywords) => {
          // 找所有带 uppercase 内联样式的短文字 div（即 section 小标题）
          document.querySelectorAll('div').forEach(div => {
            // 只处理叶节点或仅含 span/strong 的简单节点
            const hasBlockChild = [...div.children].some(
              c => c.tagName !== 'SPAN' && c.tagName !== 'STRONG' && c.tagName !== 'B'
            );
            if (hasBlockChild) return;

            const style = div.getAttribute('style') || '';
            if (!style.includes('uppercase')) return;

            const txt = div.textContent.trim();
            for (const kw of breakKeywords) {
              if (txt.startsWith(kw)) {
                // 向上找最近的 section 容器（margin-bottom:22px 或 16px）
                let el = div.parentElement;
                for (let i = 0; i < 6; i++) {
                  if (!el) break;
                  const s = el.getAttribute('style') || '';
                  if (s.includes('margin-bottom')) {
                    el.classList.add('pdf-break');
                    break;
                  }
                  el = el.parentElement;
                }
                break;
              }
            }
          });

          // 2026展望 的容器样式不含 margin-bottom，单独处理
          document.querySelectorAll('div').forEach(div => {
            if ((div.getAttribute('style') || '').includes('background:#121F35')) {
              div.classList.add('pdf-break');
            }
          });
        }""", BREAK_BEFORE_SECTIONS)

        page.pdf(
            path=str(out_path),
            format='A4',
            print_background=True,
            margin={'top': '14mm', 'bottom': '14mm', 'left': '10mm', 'right': '10mm'},
        )
        browser.close()

    size_kb = out_path.stat().st_size // 1024
    print(f"✅ 已保存：{out_path}  ({size_kb} KB)")
    print(f"   分页节点：{', '.join(BREAK_BEFORE_SECTIONS)}")

if __name__ == '__main__':
    main()
