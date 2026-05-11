---
name: 三语 i18n 覆盖情况
description: index.html / tier2.html / tracker.html 的 i18n 完成状态，2026-05-11 全面补齐
type: project
originSessionId: a360a6d8-cf61-4a0a-b24a-b07a273800f2
---
三个主页面均已支持简体中文 / 繁体中文 / English 三语切换（2026-05-11 补齐）。

**index.html**
- 语言对象：`I18N = { 'zh-CN', 'zh-TW', en }`，用 `data-i18n` 属性驱动
- 新增 `#smart-money` 段落（聪明钱精选介绍），已加三语 key（前缀 `sm_`）

**tier2.html**
- 语言对象：`I18N = { zh, tw, en }`，`applyI18n()` 函数驱动
- 之前未覆盖的动态渲染内容已修复：
  - `renderT2ActionBanner()`：MATRIX（16种市场状态 title/action）、情绪标签、历史验证统计标签
  - `renderMA200Card()`：卡片标题、评分单位、偏离/MA斜率、历史统计表格标签

**tracker.html**
- 语言对象：`TRK = { zh, 'zh-tw', en }`，`setLang()` 用 `data-i18n` 属性驱动
- 之前未覆盖的内容已修复（2026-05-11）：
  - 7个 tab 已加 `data-i18n`：投资池、市场情绪、轧空扫描、板块轮动、期权信号、十倍股雷达、十倍股方法论
  - `loadGlobalSignalBar()`：情绪标签、chip 标题（市场情绪/期权信号/领涨板块）、日期提示
  - `renderSummaryPool()` / `renderPoolItem()`：评分单位、信号源、空结果提示、guest 遮罩文字

**How to apply:** 新增动态渲染的中文文字时，务必加到 TRK/I18N 三语字典，并在 JS 函数里用 `t.KEY` 引用，不要硬编码中文字符串。
