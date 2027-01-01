"""逐个复核实战日志中的历史双帧。只读计划及成交快照，不连接游戏。"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from stronghold.market.roll_policy import confirmed, names, prepare


def brief(action):
    result = {k: action[k] for k in ("op", "name", "slot", "cost", "why", "cycle",
                                     "promotion", "visibleCombo", "spaceSale") if k in action}
    if not result.get("why"):
        result["why"] = action.get("basis") or action.get("lineup", {}).get("why", "")
    return result


def action_inputs(action):
    # 只计能独立发出的第一步。卖出、合成和周转后的后续动作需新回执。
    if action["op"] == "buy":
        return 2
    return int(action["op"] in ("roll", "freeze"))


def summarize(rows, audit=None):
    counts = {}
    for side in ("old", "new"):
        freq = Counter(r[side]["op"] for r in rows)
        automatic = sum(bool(action_inputs(r[side])) for r in rows)
        counts[side] = dict(freq=freq, automatic=automatic,
                            percentage=round(100*automatic/len(rows), 2) if rows else None)
    if not audit:
        return counts
    total = audit["total"]
    old = total["bySource"]["autonomous"]["inputs"]
    # 同一状态的重复求解只计一次，不把第二次请求当成另一笔可执行交易。
    seen = set()
    diverged = set()
    delta = prefix_delta = 0
    for r in rows:
        key = (r["round"], r["coins"], tuple(r["store"]), r["roster"])
        diff = action_inputs(r["new"]) - action_inputs(r["old"])
        batch = r.get("id")
        if diff and key not in seen:
            delta += diff
            if batch not in diverged:
                prefix_delta += diff
            seen.add(key)
        if any(r["old"].get(k) != r["new"].get(k)
               for k in ("op","slot","name","cost","cycle","spaceSale","promotion")):
            # 改选之后的历史快照仍可单独重判，但同一批次不再累计潜在接管量。
            diverged.add(batch)
    counts["projection"] = dict(total=total["inputs"], original=old,
        originalPct=round(100*old/total["inputs"], 2), delta=delta, estimated=old+delta,
        estimatedPct=round(100*(old+delta)/total["inputs"], 2),
        prefixDelta=prefix_delta, prefixEstimated=old+prefix_delta,
        prefixPct=round(100*(old+prefix_delta)/total["inputs"], 2))
    return counts


def replay(directory, audit=None, *, live=False, observer=None):
    root = Path(directory)
    def compile_plan(state,order,previous=None):
        if live and order.get("batch"):
            from stronghold.market.midgame import live_order
            order=live_order(state,order)
        return prepare(state,order,previous=previous)
    rows = []
    batches = set()
    skipped = []
    key = checkpoint = None
    paid = 0
    with (root / "rolls.jsonl").open(encoding="utf-8-sig") as stream:
        for line in stream:
            if not line.strip():
                continue
            event = json.loads(line)
            if not {"checkpoint", "updated", "decision"}.intersection(event):
                continue
            if event["id"] != key:
                key = event["id"]
                if not re.fullmatch(r"R\d{2}_\d+", key):
                    raise ValueError("无效的计划编号")
                record = json.loads((root / "计划" / f"{key}.json").read_text(encoding="utf-8-sig"))
                state = record["state"]
                plan = compile_plan(state, record["plan"]["orders"])
                batches.add(key)
                checkpoint = None
                paid = 0
            if "checkpoint" in event:
                checkpoint = event["checkpoint"]
            if "updated" in event:
                if not checkpoint:
                    raise ValueError(f"{key} 缺少成交后的阵容快照")
                state, checkpoint = checkpoint, None
                saved = event["updated"]
                plan = compile_plan(state, saved["orders"],previous=plan)
                for field in ("trades", "retainedHires", "pendingFreeze", "soldUid"):
                    if field in saved:
                        plan[field] = saved[field]
            if "decision" not in event:
                continue
            old = event["decision"]
            if not event.get("first") or not event.get("obs") or checkpoint is not None:
                skipped.append(dict(id=key, n=event["n"], why="缺少完整双帧或成交后计划"))
                continue
            plan["paidRolls"] = paid
            obs = event["obs"]
            new = confirmed(plan, event["first"], obs, event["n"])
            if live and plan["orders"].get("batch") and new["op"] in ("buy","freeze","roll"):
                if any(v.get("frozen") is not False or any(
                        c.get("kind")!="empty" and c.get("score",0)<.80 for c in v["store"])
                        for v in (event["first"],obs)):
                    new=dict(op="review",why="未确认解冻或卡名置信度不足")
            if observer:
                observer(event,state,plan,new)
            roster = sorted((u["name"], bool(u.get("elite")), u.get("pos") or []) for u in state["roster"])
            rows.append(dict(id=key, round=state["round"], n=event["n"], time=event["time"],
                             coins=obs.get("coins"), store=names(obs["store"]), roster=json.dumps(roster,ensure_ascii=False),
                             old=brief(old), new=brief(new)))
            # 下一个样本始终用历史成交或刷新，绝不伪造改选后的发牌、余额和奖励。
            if old["op"] == "roll":
                cost = old["cost"]
                if type(cost) is not int or cost < 0 or cost > plan["coins"] or (not cost and not plan["free"]):
                    raise ValueError(f"{key} 原始刷新费用异常")
                if cost:
                    paid += 1
                    plan["coins"] -= cost
                    plan["dryRolls"] = plan.get("dryRolls", 0) + 1
                else:
                    plan["free"] -= 1
    if audit is not None:
        audit = json.loads(Path(audit).read_text(encoding="utf-8-sig"))
    return dict(scope="各双帧独立重判，整局以原始输入数固定折算。只计第一步，不含新回执、后续买卖、移位或用时。",
                batches=len(batches), samples=len(rows), skipped=skipped,
                stats=summarize(rows, audit), rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = replay(args.directory, args.audit)
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
