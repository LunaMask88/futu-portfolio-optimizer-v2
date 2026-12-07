"""口径一致性检查：首页实盘段 vs 模拟盘「制度集成」。

比较（1）自 2026-02 锚点起的累计收益，（2）最新交易日。偏差超限则退出码 1，供 CI 报警。
"""
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
TOL = 0.001  # 收益率绝对偏差 0.1 个百分点
ANCHOR = "2026-02"


def main():
    cd = open(os.path.join(BASE, "website", "chart_data.js"), encoding="utf-8").read()
    d = json.loads(cd[cd.index("{"):cd.rindex("}") + 1])
    model = dict(zip(d["dates"], d["model"]))
    if ANCHOR not in model:
        print(f"[一致性] chart_data 缺少锚点 {ANCHOR}")
        return 1
    home_ret = model[sorted(model)[-1]] / model[ANCHOR] - 1
    home_last = d.get("last_date")

    st = json.load(open(os.path.join(BASE, "ib_paper_state.json"), encoding="utf-8"))
    nh = st["portfolios"]["制度集成"]["nav_history"]
    paper_ret = nh[-1]["nav"] / nh[0]["nav"] - 1
    paper_last = nh[-1]["date"]

    print(f"[一致性] 首页 {home_ret:+.2%} ({home_last}) | 模拟盘 {paper_ret:+.2%} ({paper_last})")
    ok = True
    if abs(home_ret - paper_ret) > TOL:
        print(f"[一致性] ✗ 收益偏差 {abs(home_ret - paper_ret):.2%} 超过 {TOL:.1%}")
        ok = False
    if home_last and home_last != paper_last:
        print(f"[一致性] ✗ 最新日期不一致：首页 {home_last} / 模拟盘 {paper_last}")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
