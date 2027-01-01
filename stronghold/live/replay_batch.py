"""按真实双帧商店记录比较旧决定和批量策略，不连接游戏、不推演新交易。"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from time import perf_counter

from stronghold.market.batch import batch_order
from stronghold.market.roll_policy import confirmed, prepare


LABELS = {"buy": "买入", "cycle": "买卖", "roll": "刷新", "review": "复核",
          "freeze": "锁店", "stop": "停止"}
SCOPE = "仅重算已记录双帧的决策，不代表实机成交。未验证锁店、整备区、价格和回执。"


def _brief(decision):
    data = {k: decision[k] for k in ("op", "name", "cost", "why") if k in decision}
    if data["op"] == "buy" and decision.get("cycle"):
        data["op"] = "cycle"
    return data


def replay(directory):
    root = Path(directory)
    groups = defaultdict(list)
    with (root / "rolls.jsonl").open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                event = json.loads(line)
                if "decision" in event:
                    groups[event["id"]].append(event)
    rows = []
    skipped = []
    init_seconds = policy_seconds = 0.
    for key, events in groups.items():
        if not re.fullmatch(r"R\d{2}_\d+", key):
            raise ValueError("无效的计划编号")
        record = json.loads((root / "计划" / f"{key}.json").read_text(encoding="utf-8-sig"))
        state = record["state"]
        order = dict(record["plan"]["orders"])
        # 只换用新版批次默认档位和张数。原始预算、目标权重及禁买保持不变。
        for field in ("high", "low", "maxBuys"):
            order.pop(field, None)
        started = perf_counter()
        plan = prepare(state, batch_order(state, order))
        init_seconds += perf_counter() - started
        for index, event in enumerate(events):
            # 只追溯原始刷新。旧购买后的阵容和同店余牌不能由本次预测补写。
            if event["n"] != index or not event.get("first") or not event.get("obs"):
                skipped.append(dict(id=key, count=len(events)-index, why="缺少连续双帧记录"))
                break
            old = event["decision"]
            started = perf_counter()
            new = confirmed(plan, event["first"], event["obs"], event["n"])
            policy_seconds += perf_counter() - started
            rows.append(dict(id=key, round=state["round"], n=event["n"],
                             coins=event["obs"].get("coins"), free=plan["free"],
                             old=_brief(old), new=_brief(new)))
            if index + 1 == len(events):
                break
            if old["op"] != "roll":
                skipped.append(dict(id=key, count=len(events)-index-1, why="旧操作后没有独立阵容快照"))
                break
            cost = old["cost"]
            if type(cost) is not int or cost < 0 or cost > plan["coins"] or (not cost and plan["free"] < 1):
                raise ValueError(f"{key} 原始刷新费用异常")
            if cost:
                plan["coins"] -= cost
                plan["dryRolls"] = plan.get("dryRolls",0)+1
            else:
                plan["free"] -= 1
    total = init_seconds + policy_seconds
    return dict(scope=SCOPE, batches=len(groups), samples=len(rows), skipped=skipped,
                old=dict(Counter(row["old"]["op"] for row in rows)),
                new=dict(Counter(row["new"]["op"] for row in rows)),
                prepareMs=round(init_seconds*1000, 3), confirmedMs=round(policy_seconds*1000, 3),
                msPerSample=round(total*1000/len(rows), 3) if rows else None, rows=rows)


def _action(entry):
    return LABELS.get(entry["op"], entry["op"]) + (entry.get("name") or "")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="实战接管的单局目录")
    parser.add_argument("--json", action="store_true", help="输出 JSON 明细")
    args = parser.parse_args(argv)
    try:
        report = replay(args.directory)
    except (OSError, KeyError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    print(SCOPE)
    print(f"{report['batches']} 批，{report['samples']} 组双帧")
    for side, label in (("old", "原记录"), ("new", "新版建议")):
        print(label, "、".join(f"{LABELS.get(k,k)} {v}" for k, v in report[side].items()))
    for row in report["rows"]:
        print(f"R{row['round']:02d} 刷新 {row['n']} 次后，{row['coins']} 金  "
              f"{_action(row['old'])} → {_action(row['new'])}")
    for skip in report["skipped"]:
        print(f"{skip['id']} 跳过 {skip['count']} 组，{skip['why']}")
    if report["samples"]:
        print(f"新版准备共 {report['prepareMs']} ms，双帧决策共 {report['confirmedMs']} ms，"
              f"含准备平均每组 {report['msPerSample']} ms。未计截图、识别和执行。")


if __name__ == "__main__":
    main()
