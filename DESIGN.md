# QuantEdge Design System

> 本文档是 QuantEdge 前端设计语言的权威参考，新页面和组件必须遵守此规范。
> 最后更新：2026-05-10（v2.0 — 新增美学方向、排版体系、间距、动效、圆角层级）

---

## 品牌记忆点

> **"这是机构级别的量化信号"**

每个视觉决策都服务于这句话。用户看完 QuantEdge 后，应该感到：
*微微被震慑（这是严肃的工具），然后立刻感到自己能读懂它。*

---

## 美学方向

**方向：Precision Instrument（精密仪器）**

工业实用 × 编辑权威。数据密集但视觉层级清晰，严肃不冷漠。
参照：Bloomberg Terminal 的信息密度，但有更强的视觉辨识度。

**装饰层级：Intentional（有意识的装饰）**
- 微妙背景处理（Regime Bar 的渐变色彩暗示）允许
- 装饰性渐变 blob、几何图案、无意义的动效：禁止
- 颜色只承载语义权重，不做装饰

**竞品定位**：Finviz / Unusual Whales / Koyfin 均使用 Inter 或 Roboto。
QuantEdge 通过字体和圆角层级制与竞品形成差异化。

---

## Design Tokens

### Colors

```css
:root {
  /* Backgrounds */
  --bg:      #070D1A;   /* 主背景，深海蓝 */
  --bg2:     #0D1626;   /* 卡片/面板背景 */
  --bg3:     #121F35;   /* 输入框、次级面板 */

  /* Borders */
  --border:       #1E2E45;
  --border-hover: #2E4465;

  /* Accent colors */
  --blue:    #3B82F6;   /* 主强调色，CTA、高亮、active 状态 */
  --blue-dk: #1D4ED8;   /* blue hover 态 */
  --gold:    #F59E0B;   /* 次强调色，顶排名、金色徽章 */
  --green:   #10B981;   /* 上涨、正信号 */
  --red:     #EF4444;   /* 下跌、警告 */
  --purple:  #8B5CF6;   /* Pro 徽章、推荐计划 */
  --amber:   #F59E0B;   /* 同 gold，用于 Free 徽章 */

  /* Text */
  --t1:      #F1F5F9;   /* 主文字 */
  --t2:      #CBD5E1;   /* 次文字 */
  --t3:      #94A3B8;   /* 辅助文字、描述 */
  --t4:      #64748B;   /* 最淡，label / 占位 */

  /* Border radius */
  --r: 12px;
}
```

### Typography

**字体加载（Google Fonts CDN）**：
```html
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:ital,wght@0,300;0,400;0,500;0,600;0,700;0,800;1,400&family=DM+Sans:opsz,wght@9..40,400;9..40,500;9..40,600;9..40,700&family=JetBrains+Mono:wght@400;500;600;700;800&display=swap" rel="stylesheet">
```

**CSS 变量**：
```css
:root {
  --font-display: 'Plus Jakarta Sans', 'DM Sans', sans-serif;
  --font-body:    'DM Sans', sans-serif;
  --font-mono:    'JetBrains Mono', 'Fira Code', monospace;
}
```

**字体职责分工**：

| 用途 | 字体 | 字重 | 说明 |
|------|------|------|------|
| 标题 / Hero / Logo | `Plus Jakarta Sans` | 700–800 | 几何感强，竞品无人使用，辨识度高 |
| 正文 / UI 标签 / 按钮 | `DM Sans` | 400–600 | 比 Inter 更有呼吸感，严肃不冷漠 |
| 数字 / 收益率 / 表格 | `JetBrains Mono` | 600–700 | x高更高，字距更宽，大量数字扫读效率最佳 |
| 代码 / 时间戳 / API Key | `JetBrains Mono` | 400–500 | 同上 |

**字体禁忌**：
- 禁止将 Inter、Roboto、system-ui 作为主显示字体（竞品趋同陷阱）
- 禁止衬线字体用于数据密集区域
- 所有数字必须设置 `font-variant-numeric: tabular-nums` 保持对齐

**字体尺寸阶梯**（基于 1.25 modular scale）：

| 层级 | 尺寸 | 字重 | 行高 | 用途 |
|------|------|------|------|------|
| Hero | 48–56px | 800 | 1.1 | 主页英雄标题 |
| H1 | 32–36px | 800 | 1.15 | 页面主标题 |
| H2 | 24px | 700 | 1.2 | 区块标题 |
| H3 | 18px | 700 | 1.3 | 卡片标题 |
| Body LG | 16px | 400 | 1.7 | 重要描述文案 |
| Body | 14px | 400 | 1.65 | 主体正文 |
| Caption | 12px | 400–500 | 1.5 | 辅助说明、数据标签 |
| Mono Data | 24–28px | 700 | 1.1 | KPI 数字、主要指标 |
| Mono SM | 12–13px | 500–600 | 1.4 | 表格数据、百分比 |

### Color Usage Rules（颜色语义规则）

> **核心规则：Gold 颜色只用于机构信号事件。**

| 颜色 | 变量 | 允许用途 | 禁止用途 |
|------|------|----------|----------|
| Blue `#3B82F6` | `--blue` | CTA 按钮、Active 状态、交互高亮、导航焦点 | 信号事件 |
| **Gold `#F59E0B`** | `--gold` | **内部人买入（Form4 P 类）、国会交易（STOCK Act）、Guru 新建仓** | 按钮 hover、升级 CTA、通用强调、装饰 |
| Green `#10B981` | `--green` | 上涨、正收益、Risk-On 状态、成功状态 | 任何非涨跌语义 |
| Red `#EF4444` | `--red` | 下跌、负收益、警告、卖出预警 | 任何非涨跌语义 |
| Purple `#8B5CF6` | `--purple` | Pro 徽章、推荐计划专属 | 其他用途 |

**Gold 稀缺性原则**：颜色的稀缺性创造语义引力。用户在一次 session 内即可学会"看到金色 = 有人使用了信息优势"。一旦 Gold 被滥用于通用强调，这个语义价值立即消失。

---

## Spacing（间距体系）

**基准单位：4px**

```css
:root {
  --sp-1:  4px;   /* 紧密元素间距（图标+文字）*/
  --sp-2:  8px;   /* 元素内部 padding */
  --sp-3:  12px;  /* 小间距、内联元素 */
  --sp-4:  16px;  /* 标准卡片内边距 */
  --sp-5:  20px;  /* 较大内边距 */
  --sp-6:  24px;  /* 页面水平边距、Section 内元素 */
  --sp-8:  32px;  /* 卡片之间的 gap */
  --sp-12: 48px;  /* 页面 Section 顶部间距 */
  --sp-16: 64px;  /* Hero 顶部留白 */
}
```

**密度规则**：
- 表格行内：8px vertical padding（紧凑 = 精确）
- 卡片内边距：16–20px（可阅读）
- Section 间距：80–110px（呼吸感，不失严肃）
- 最大内容宽度：1280px，左右 padding `max(24px, 4%)`

---

## Border Radius（圆角层级）

**原则：锐利 = 精确，圆润 = 可操作**

```css
:root {
  --r-sm:   4px;    /* 数据单元、表格行高亮、Chip 内数字区 */
  --r:      8px;    /* 卡片 / 面板 / 输入框（原 12px，现收紧）*/
  --r-lg:   16px;   /* 弹窗 / Modal / 覆盖层 */
  --r-pill: 9999px; /* 按钮 / 标签 / 徽章 / 搜索框 */
}
```

| 元素类型 | 圆角 | 理由 |
|----------|------|------|
| 数据高亮 `.cmp-hi2 / .cmp-lo2` | `4px` | 数字是测量值，锐利传递精确 |
| 卡片 / 面板 `.card / .stat-card` | `8px` | 信息容器，中性 |
| 输入框 `.login-input` | `8px` | 表单元素，中性 |
| 弹窗 `.login-box / modal` | `16px` | 覆盖层，柔和边界 |
| 主 CTA `.btn-lg / .btn-card.primary` | `9999px` | 圆角 pill = 明确的交互邀请 |
| 标签 `.sig-chip / .tier-badge` | `9999px` | 标签 = 操作相关元素 |
| 图表容器 `.chart-box` | `12px` | 内容展示区，适中 |

---

## Motion（动效规范）

**方向：最小功能型（Minimal-Functional）**

只在动效帮助用户理解状态变化时使用。机构工具不弹跳，不表演。

```css
:root {
  --ease-in:   cubic-bezier(.4, 0, 1, 1);
  --ease-out:  cubic-bezier(0, 0, .2, 1);
  --ease-move: cubic-bezier(.4, 0, .2, 1);

  --dur-micro:  100ms;  /* 按钮 hover / 图标过渡 / 焦点环 */
  --dur-flash:  150ms;  /* 数据更新闪烁（数字变动高亮）*/
  --dur-short:  200ms;  /* 卡片展开 / Tab 切换 / Dropdown */
  --dur-med:    300ms;  /* 页面切换 / Modal 进入 / 图表渲染 */
}
```

**数据更新闪烁**（Data Flash）：
```css
@keyframes data-flash {
  0%   { background: rgba(59,130,246,.2); }
  100% { background: transparent; }
}
.data-updated { animation: data-flash var(--dur-flash) var(--ease-out); }
```

**禁止的动效**：
- bounce / spring / elastic — 传递轻浮感，与机构定位冲突
- 装饰性滚动动画（parallax 等）
- 无语义的旋转 / 翻转
- 超过 400ms 的任何过渡（用户在等待，不在欣赏）

---

## Layout

- 最大宽度：`1280px`，居中，左右 padding `max(24px, 4%)`
- Nav 高度：`64px`，`position: sticky; top: 0`，`backdrop-filter: blur(14px)`
- Section padding：`padding: 110px 6% 80px`（主页）；tracker 页面用 `28px 0` 顶部间距

---

## Components

### Nav

```html
<nav>
  <a class="nav-logo">Quant<span>Edge</span></a>   <!-- span 为 --blue -->
  <ul class="nav-links">…</ul>
  <div class="nav-right">
    <span class="tier-badge">FREE</span>           <!-- 或 PRO (purple) -->
    <button class="btn-nav-login">退出</button>
    <button class="btn-upgrade">升级 Pro</button>
  </div>
</nav>
```

**Tier badge 颜色规则：**
- `FREE` → `background: rgba(245,158,11,.12)` / `color: --gold`
- `PRO`  → `background: rgba(139,92,246,.15)` / `color: --purple`

---

### Tabs

```html
<div class="tabs">
  <button class="tab active">⭐ 投资池 <span class="tab-badge">27</span></button>
  <button class="tab">内部人买入 <span class="tab-badge">实时</span></button>
  <!-- … -->
</div>
```

- Active tab：`color: --blue; border-bottom: 2px solid --blue`
- Badge：`background: rgba(59,130,246,.2); color: --blue; border-radius: 999px`

**Tracker 全部 tab（顺序固定）：**
⭐ 投资池 · 📈 市场情绪(MA200) · 内部人买入(实时) · 国会交易(STOCK Act) · Guru 持仓(13F) · 资金流向(COT) · 💥 轧空扫描(SS) · 🔄 板块轮动(ETF) · 📊 期权信号(PCR) · 🚀 十倍股雷达(10X) · 📋 十倍股方法论(HOW)

---

### Stat Card

```html
<div class="stat-card">
  <div class="stat-label">Pool 成员</div>
  <div class="stat-value blue">27</div>
  <div class="stat-sub">多信号共振</div>
</div>
```

- 顶部 2px 渐变线按位置区分颜色（第1=blue, 第2=green, 第3=gold, 第4=purple）
- `stat-value` 颜色类：`.blue` `.green` `.gold` `.purple`

---

### Pool Card（聪明钱投资池条目）

```html
<div class="pool-item [rank-1] [in-pool]">
  <div class="pool-rank">#1</div>
  <div class="pool-ticker-block">
    <div class="pool-ticker-sym">NVDA</div>
    <div class="pool-ticker-name">NVIDIA Corp.</div>
  </div>
  <div class="pool-center">
    <div class="pool-signals-row">
      <span class="sig-chip insider">内幕买入</span>
      <span class="sig-chip congress">国会</span>
      <!-- insider / congress / tenx / squeeze / guru / strategy -->
    </div>
    <div class="pool-annotation">买入理由文字…</div>
    <!-- 可选 -->
    <div class="sell-warn">⚠ 有内部人卖出信号，注意风险</div>
  </div>
  <div class="pool-right">
    <div class="score-big">8.7</div>
    <div class="score-bar-wrap">
      <div class="score-bar-track">
        <div class="score-bar-fill" style="width:87%"></div>
      </div>
    </div>
    <div class="in-pool-pill">🔥 多源共振</div>
    <button class="share-btn">📤 分享</button>  <!-- 登录后显示 -->
  </div>
</div>
```

**状态修饰类：**
- `.rank-1` → 左侧竖线和分数改为 `--gold`
- `.in-pool` → 左侧竖线为 `--blue`，表示多信号共振
- `.blurred` → `filter: blur(5px); opacity: .4; pointer-events: none`（guest 模糊）

**Signal chip 颜色：**

| 类名 | 颜色 | 含义 |
|------|------|------|
| `.insider` | 蓝 `#93C5FD` | Form4 内幕买入 |
| `.congress` | 紫 `#C4B5FD` | 国会议员交易 |
| `.tenx` | 金 `#FCD34D` | 十倍股雷达 |
| `.squeeze` | 红 `#FCA5A5` | 轧空扫描 |
| `.guru` | 绿 `#6EE7B7` | 大师持仓 |
| `.strategy` | 靛 `#A5B4FC` | 制度集成策略 |

---

### Tier Access — Pool 数据可见规则

| 身份 | 条数 | 买入理由 | 卖出预警 | 分享按钮 |
|------|------|----------|----------|----------|
| Guest（未登录） | 3 | ✗ | ✗ | ✗ |
| Free | 5 | ✓ | ✓ | ✓ |
| Pro | 20 | ✓ | ✓ | ✓ |

**Guest 遮罩层：**
```html
<div class="guest-cta-overlay">
  <!-- 渐变遮罩 + 注册 CTA，叠加在 .blurred 卡片之上 -->
  <div class="guest-cta-title">还有 24 支股票正在被机构买入</div>
  <div class="guest-cta-sub">免费注册，解锁完整榜单…</div>
  <button class="btn-primary-lg">免费注册 →</button>
</div>
```

渐变：`background: linear-gradient(to bottom, transparent 0%, rgba(7,13,26,0.97) 55%)`

---

### Free Tier Notice

显示在 Free 用户 pool 列表末尾：

```html
<div class="free-notice">
  <span class="free-notice-text">Free 版显示前 <strong>5 条</strong>。升级 Pro 解锁完整 <strong>20 支</strong>榜单。</span>
  <button class="btn-primary-lg">升级 Pro →</button>
</div>
```

---

### Referral Banner（推荐计划，仅 Free 用户可见）

```html
<div class="referral-banner">
  <!-- 顶部紫色渐变线 via ::before -->
  <div class="referral-emoji">🎁</div>
  <div class="referral-body">
    <div class="referral-title">邀请朋友，双方各得 1 个月 Pro</div>
    <div class="referral-desc">分享你的专属链接，好友升级 Pro 后立即获得 30 天 Pro 体验。</div>
    <div class="referral-code-row">
      <div class="referral-code">A3B2F9C1</div>
      <button class="btn-copy">复制邀请链接</button>
    </div>
  </div>
</div>
```

- 边框颜色：`rgba(139,92,246,.35)`（紫）
- 推荐码字体：等宽，颜色 `--purple`
- **仅在 `gTier === 'free'` 时渲染**；Pro 用户不显示

---

### Regime Bar

```html
<div class="regime-bar">
  <div class="regime-dot"></div>   <!-- 绿色脉冲动画 -->
  <div>
    <div class="regime-label">当前市场制度</div>
    <div class="regime-value">Risk-On 扩张期</div>
  </div>
  <div class="regime-desc">动量因子占优，建议高仓位…</div>
</div>
```

---

### Buttons

| 类名 | 样式 | 用途 |
|------|------|------|
| `.btn-primary-lg` | 蓝底白字，`padding: 11px 26px` | 主 CTA |
| `.btn-upgrade` | 蓝底白字，`padding: 7px 16px` | Nav 升级 |
| `.btn-ghost-sm` | 透明边框，hover 变蓝 | 次要操作 |
| `.btn-nav-login` | 透明边框，`--t4` | Nav 登录/退出 |
| `.share-btn` | 极小透明边框，hover 变蓝 | 分享按钮 |
| `.btn-copy` | 紫色边框，hover 紫底 | 推荐链接复制 |

---

## API — Tier 判断逻辑

Pool 数据来自 `GET /api/tracker/summary`，响应包含 `tier` 字段：

```js
// 前端根据 tier 控制渲染
if (tier === 'guest') {
  // 仅显示 3 条，无 signals/sell_warning，显示 CTA 遮罩
}
if (tier === 'free') {
  // 显示 5 条完整信号，显示 Referral Banner
  loadReferralBanner();
}
if (tier === 'pro') {
  // 显示 20 条完整信号，无限制
}
```

---

## 文件结构参考

```
website/
  index.html       — 主页（Hero + 绩效 + 定价）
  tracker.html     — 聪明钱追踪主页面
  tier1.html       — Pro 策略页
  tier2.html       — 高级信号页
functions/
  api/
    tracker/summary.js    — Pool 汇总 API（含 tier 判断）
    auth-by-email.js      — 注册/登录（含 UTM + ref_code）
    referral-code.js      — 推荐码生成/查询
    stripe-webhook.js     — 付款 → tier 升级 + 推荐奖励
DESIGN.md          — 本文件
```

---

## Decisions Log（设计决策记录）

| 日期 | 决策 | 选择 | 理由 | 否决选项 |
|------|------|------|------|----------|
| 2026-05-10 | 显示字体 | Plus Jakarta Sans | 几何感强，Google Fonts CDN，竞品无人使用 | Inter（趋同）、Satoshi（Fontshare CDN 在国内受限）|
| 2026-05-10 | 正文字体 | DM Sans | 比 Inter 更有呼吸感，同属 Google Fonts，加载可靠 | Inter（趋同）、Roboto（过于工程风格）|
| 2026-05-10 | 数据字体 | JetBrains Mono | x高更高，字距更宽，大量数字扫读效率最佳 | Fira Code（fallback 保留）|
| 2026-05-10 | 主圆角 | `8px`（从 12px 收紧）| 12px 偏 SaaS 消费级，8px 更接近机构工具精确感 | 12px（原始值）|
| 2026-05-10 | Gold 语义限定 | 仅机构信号事件 | 颜色稀缺性创造语义引力，滥用会消解"内幕"暗示 | 通用强调色 |
| 2026-05-10 | 美学方向 | Precision Instrument | 竞品（Finviz/Koyfin）均走中性实用路线，锐利感形成差异 | Fintech 消费风格 |
| 2026-05-10 | 动效原则 | Minimal-Functional | 机构工具不表演，过渡只在帮助理解状态变化时出现 | 丰富 micro-interaction |
