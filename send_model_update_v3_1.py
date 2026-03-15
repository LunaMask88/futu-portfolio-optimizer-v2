"""
send_model_update_v3_1.py
发送模型更新通知邮件（v3.1 · 港股权重上限下调至 20%）

用法：
    python3 send_model_update_v3_1.py --secret YOUR_ADMIN_SECRET [--test your@email.com]

    --secret   管理员密钥（或 export ADMIN_SECRET=xxx）
    --test     仅发送测试邮件到指定地址，不全量推送
"""

import argparse, json, os, sys, urllib.request

BASE_URL = "https://www.quantedgefund.com"

# ── 邮件内容 ────────────────────────────────────────────────────
VERSION        = "v3.1 · 2026年3月"
EFFECTIVE_DATE = "2026-03-15"

SUMMARY = (
    "基于 10 年样本外回测分析，本次将港股总仓位上限由 30% 下调至 20%。"
    "调整后在保留港股多元化效果的同时，有效降低了因港股近年与 A 股联动性上升带来的额外波动，"
    "制度集成策略夏普比率维持 1.40，年化收益提升至 22.1%。"
)

CHANGES = [
    {
        "tag":   "参数调整",
        "title": "港股总仓位上限下调至 20%",
        "desc": (
            "将港股（.HK）标的集群权重硬性上限由 30% 下调至 20%。"
            "港股近年随 A 股联动性上升、整体波动放大，适度压缩暴露能在不牺牲分散化效果的前提下改善风险收益比。"
            "新限制于每日调仓时自动执行，现有持仓将在下次调仓信号触发时逐步收敛至新上限。"
        ),
    },
    {
        "tag":   "数据更新",
        "title": "10 年版本回测对比（制度集成策略）",
        "desc": """
<table style="width:100%;border-collapse:collapse;font-size:.78rem;margin-top:4px;">
  <thead>
    <tr style="border-bottom:1px solid #1e293b;">
      <th style="text-align:left;padding:5px 6px;color:#64748b;font-weight:600;">配置版本</th>
      <th style="text-align:right;padding:5px 6px;color:#64748b;font-weight:600;">年化收益</th>
      <th style="text-align:right;padding:5px 6px;color:#64748b;font-weight:600;">夏普</th>
      <th style="text-align:right;padding:5px 6px;color:#64748b;font-weight:600;">最大回撤</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td style="padding:5px 6px;color:#94a3b8;">仅美股（对照）</td>
      <td style="text-align:right;padding:5px 6px;color:#e2e8f0;">23.4%</td>
      <td style="text-align:right;padding:5px 6px;color:#e2e8f0;">1.38</td>
      <td style="text-align:right;padding:5px 6px;color:#e2e8f0;">−33.1%</td>
    </tr>
    <tr>
      <td style="padding:5px 6px;color:#94a3b8;">港股上限 40%</td>
      <td style="text-align:right;padding:5px 6px;color:#e2e8f0;">20.8%</td>
      <td style="text-align:right;padding:5px 6px;color:#e2e8f0;">1.38</td>
      <td style="text-align:right;padding:5px 6px;color:#e2e8f0;">−33.0%</td>
    </tr>
    <tr>
      <td style="padding:5px 6px;color:#94a3b8;">港股上限 30%</td>
      <td style="text-align:right;padding:5px 6px;color:#e2e8f0;">21.4%</td>
      <td style="text-align:right;padding:5px 6px;color:#e2e8f0;">1.40</td>
      <td style="text-align:right;padding:5px 6px;color:#e2e8f0;">−33.0%</td>
    </tr>
    <tr style="background:rgba(59,130,246,.1);">
      <td style="padding:5px 6px;color:#3b82f6;font-weight:700;">港股上限 20%&nbsp;←&nbsp;当前版本</td>
      <td style="text-align:right;padding:5px 6px;color:#3b82f6;font-weight:700;">22.1%</td>
      <td style="text-align:right;padding:5px 6px;color:#3b82f6;font-weight:700;">1.40</td>
      <td style="text-align:right;padding:5px 6px;color:#3b82f6;font-weight:700;">−33.0%</td>
    </tr>
    <tr style="border-top:1px solid #1e293b;">
      <td style="padding:5px 6px;color:#475569;">SPY 基准</td>
      <td style="text-align:right;padding:5px 6px;color:#475569;">14.9%</td>
      <td style="text-align:right;padding:5px 6px;color:#475569;">0.87</td>
      <td style="text-align:right;padding:5px 6px;color:#475569;">−33.7%</td>
    </tr>
  </tbody>
</table>
<div style="font-size:.72rem;color:#475569;margin-top:6px;line-height:1.5;">
  * 2016–2026 年 10 年样本外回测 · 最大分散化策略受益最显著：夏普 1.64 → 1.76，年化 22.7% → 26.2%
</div>
""".strip(),
    },
    {
        "tag":   "逻辑优化",
        "title": "港股流动性筛选标准同步收紧",
        "desc": (
            "配合权重上限调整，港股入池标准维持：日均成交额 ≥ HKD 1,000 万、"
            "市值 ≥ HKD 100 亿、过去 252 日零成交日占比 ≤ 20%。"
            "确保 20% 上限内的仓位均由流动性充足的蓝筹标的填充，不被壳股或低流动性标的稀释。"
        ),
    },
]


def send(secret: str, targets: list | None = None):
    payload = {
        "version":        VERSION,
        "effective_date": EFFECTIVE_DATE,
        "summary":        SUMMARY,
        "changes":        CHANGES,
    }
    if targets:
        payload["targets"] = targets

    body = json.dumps(payload).encode("utf-8")
    req  = urllib.request.Request(
        f"{BASE_URL}/api/admin/send-model-update-email",
        data    = body,
        headers = {
            "Authorization": f"Bearer {secret}",
            "Content-Type":  "application/json",
        },
        method  = "POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--secret", default=os.environ.get("ADMIN_SECRET", ""))
    parser.add_argument("--test",   default=None, help="仅发测试邮件到此地址")
    args = parser.parse_args()

    if not args.secret:
        print("❌ 请提供管理员密钥：--secret XXX 或 export ADMIN_SECRET=XXX")
        sys.exit(1)

    if args.test:
        print(f"📬 发送测试邮件 → {args.test} ...")
        result = send(args.secret, targets=[args.test])
    else:
        confirm = input(f"⚠️  即将向全部 Pro 用户发送模型更新通知，确认？(y/N) ").strip().lower()
        if confirm != "y":
            print("已取消。")
            return
        print("📤 发送中...")
        result = send(args.secret)

    if result.get("ok"):
        print(f"✅ 发送完成：成功 {result['sent']} 封 / 失败 {result.get('failed', 0)} 封 / 共 {result.get('total', 0)} 人")
    else:
        print(f"❌ 发送失败：{result.get('error', '未知错误')}")


if __name__ == "__main__":
    main()
