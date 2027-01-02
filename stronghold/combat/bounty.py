"""按悬赏效果编号查价和持续轮数。分数为备战风险排序，不能当作失败率。"""
from stronghold.paths import CALIBRATION
import argparse
import csv
import json
from math import log2
from pathlib import Path

from stronghold.core.board import planner

RULES = json.loads((CALIBRATION/"悬赏机制.json").read_bytes())
BENCH_FILE = (CALIBRATION/"对战悬赏.json")
DUELS = json.loads(BENCH_FILE.read_bytes()) if BENCH_FILE.exists() else {}
ACTIONS = planner.DB["rewardActions"]
CATAPULT = "enemy_10162_mnctpt"


def resolve(value):
    if not isinstance(value,str):
        raise ValueError("请填写悬赏编号或敌人全名")
    if value in RULES:
        return value
    if value in ("投石机", "投石车"):
        value = CATAPULT
    ids = [k for k in RULES if value in (ACTIONS[k][0], planner.ENEMY[ACTIONS[k][0]]["name"].strip())]
    if len(ids) != 1:
        raise ValueError(f"请核对悬赏 {value}，填写具体效果编号 " + " / ".join(ids))
    return ids[0]


def score(p, key, r, *, verdict="宽裕", life=None, capabilities=None):
    """将每场的成长面板与机制负担分开。未知能力不视为能克制。"""
    key = resolve(key)
    title, extra, trait = RULES[key]
    eid, count, gold, rounds, _ = ACTIONS[key]
    planner.check_round(r)
    # 隐秘核心有进入条件，常规局不提前计入其奖励。
    last = min(max(14, r), r + rounds - 1)
    caps = capabilities or {}
    waves, risks = [], []
    for j in range(r, last+1):
        e = p.stats(eid, j)
        waves.append(dict(round=j, hp=e["hp"], atk=e["atk"]))
        interval = planner.attack_interval(e) or 3
        pressure = (8*log2(1+count*e["hp"]/4000) + 10*log2(1+e["atk"]/400)
                    + 4*log2(1+e["atk"]/interval/250)
                    + min(9, e["def"]/180+e["res"]/15) + min(6, 3*e["speed"]))
        risks.append(pressure + (5 if e["fly"] else 0))
    reasons = [trait]
    risk = max(risks) + extra
    if len(waves) > 1:
        risk += min(12, 5+len(waves)-2)
        reasons.append(f"连续{len(waves)}场")
    trial = DUELS.get(key) if r==3 and p.mode==planner.SOLO else None
    if trial:
        # 实验没有完整模拟特殊机制。危险机制保留原评分的大部分权重。
        risk=.65*risk+.35*trial["pressure"]
        reasons.append(f"低本对战击倒{trial['kills']}/{trial['trials']}")
    for need, missing, penalty, label in (
        ("air", e["fly"] or "升空" in trait or "悬浮" in trait or "重生飞行" in trait, 35, "缺对空"),
        ("reveal", "隐匿" in trait or "破隐" in trait, 10, "缺反隐"),
        ("multiHit", "分裂" in trait or "护盾" in trait, 12, "缺高频"),
        ("sustain", "污染" in trait or "溅射" in trait or "灼燃" in trait, 10, "缺续航"),
    ):
        if missing and caps.get(need) is False:
            risk += penalty
            reasons.append(label)
    blocks = 4 if "四阻挡" in trait else 3 if "三阻挡" in trait else 0
    if blocks and caps.get("maxBlock", blocks) < blocks:
        risk += 24
        reasons.append("阻挡数不足")
    if verdict != "宽裕":
        risk += 22 if verdict == "高危" else 9
        reasons.append("原波次" + verdict)
    if life is not None and life <= 5:
        risk += 12
        reasons.append("低生命")
    if eid == CATAPULT and r <= 4:
        risk = max(risk, 92)
        reasons.append("前期避选")
    risk = min(100, round(risk))
    tier = "低" if risk < 35 else "中" if risk < 55 else "高" if risk < 75 else "极高"
    skip = risk >= 55 or verdict == "高危" or (life is not None and life <= 3) or "缺对空" in reasons
    return dict(id=key, title=title, enemy=eid, name=e["name"].strip(), count=count,
                duration=rounds, perKill=gold, goldCap=gold*count*len(waves),
                waves=waves, risk=risk, tier=tier, reasons=reasons,duel=trial,
                advice="避选" if skip else "可选" if risk < 35 and verdict=="宽裕" else "核对克制")


def rank(p, choices, r, *, covered=(), **context):
    # 先守住风险档位。同档内每多 1 金上限最多抵 2 分，避免多轮高价挤掉稳妥选项。
    rows, unknown = [], []
    for choice in ([choices] if isinstance(choices,str) else choices):
        try:
            key = resolve(choice)
        except ValueError as exc:
            unknown.append(str(exc))
            continue
        x=score(p, key, r, **context)
        # 加入对应赏金档位的可复核候选，保留逐敌风险和硬性克制缺口。
        if (r==3 and key in covered and x["enemy"]!=CATAPULT and x["tier"]!="极高"
                and not any(t.startswith("缺") or t=="阻挡数不足" for t in x["reasons"])):
            tier = "两金" if ACTIONS[key][2] == 2 else "三金"
            x["reasons"].append(f"在场阵容达到{tier}输出参考线，仍需核对机制")
            if x["advice"]=="避选":
                x["advice"]="核对克制"
        rows.append(x)
    rows.sort(key=lambda x: (x["advice"] == "避选", ("低","中","高","极高").index(x["tier"]),
                             x["risk"]-2*min(4,x["goldCap"]), x["risk"]))
    best = rows[0] if rows else None
    if unknown or not best:
        text = "核对悬赏敌人及持续场数后再选"
    elif best["advice"] == "避选":
        text = f"都不建议主动接，必须选时优先核对{best['name']}"
    else:
        text = ("优先" if best["advice"] == "可选" else "检查阵容后再考虑") + best["name"]
    return dict(choices=rows, unknown=unknown, text=text)


def export(path, mode="个人20"):
    p = planner.Planner(mode)
    checkpoints = (3, 6, 9, 12)
    with Path(path).open("w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        out.writerow(["编号","悬赏","敌人","场数","每场数量","每击倒资金","需注意",
                      *(f"R{r}风险分" for r in checkpoints),"R3风险档","R3建议","对战压力","平均削血比例","击倒数","总对照数"])
        rows = [score(p,k,3) for k in RULES]
        for row in sorted(rows, key=lambda x: (-x["risk"],x["id"])):
            k = row["id"]
            out.writerow([k,row["title"],row["name"],"后续每场" if row["duration"]==99 else row["duration"],
                          row["count"],row["perKill"],RULES[k][2],
                          *(score(p,k,r)["risk"] for r in checkpoints),row["tier"],row["advice"],
                          *((row.get("duel") or {}).get(v,"") for v in ("pressure","progress","kills","trials"))])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--round", type=int, default=3)
    cli.add_argument("--mode", default="个人20")
    cli.add_argument("--csv", type=Path)
    cli.add_argument("choices", nargs="*")
    a = cli.parse_args()
    if a.csv:
        export(a.csv, a.mode)
    if a.choices or not a.csv:
        result = rank(planner.Planner(a.mode), a.choices or list(RULES), a.round)
        print(json.dumps(result, ensure_ascii=False, indent=2))
