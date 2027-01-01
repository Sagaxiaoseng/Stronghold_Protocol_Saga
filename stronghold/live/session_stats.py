"""离线统计 Pilot 命令和 Maa 实际发出的输入。只读取日志，不加载 Maa。"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re


LABELS = {
    "autonomous": "脚本自主",
    "directed": "指定操作",
    "observe": "观察、等待及状态查询",
    "unknown": "来源不明或混合指令",
}


def _json_lines(path):
    with path.open(encoding="utf-8-sig") as stream:
        for i, line in enumerate(stream, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{path.name} 第 {i} 行不是完整的 JSON") from exc


def _source(cmd, delta):
    # 成批指令中断时，整行共用一个计数器。不能按指令个数推算实际发送次数。
    sources = set()
    for part in cmd.split(";"):
        if not part.strip():
            continue
        name = part.split()[0]
        if name=="solo" and part.strip() in ("solo preview","solo status","solo sync"):
            continue
        if name in {"roll", "auto", "autoplace", "autocontinue", "solo"}:
            sources.add("autonomous")
        elif name.isdigit() or name in {
            "skill", "upgrade", "place", "equip", "replace", "confirmgear", "ready-reviewed", "fight","sellplan",
        }:
            sources.add("directed")
        elif name not in {
            "watch", "look", "scan", "ocr", "probe", "state", "status", "map",
            "layout", "new", "pause", "resume", "authorize", "hires", "manual",
        } and not re.fullmatch(r"w[.\d]+", name):
            return "unknown"
    if not sources:
        return "unknown" if delta else "observe"
    return sources.pop() if len(sources) == 1 else "unknown"


def _roll_stats(path):
    """决策日志只解释脚本为什么停止。待执行的决定不计入已发送的输入。"""
    decisions = Counter()
    attempts, recovered, failed = Counter(), Counter(), Counter()
    runs = set()
    buys = freezes = 0
    for event in _json_lines(path):
        runs.add(event["id"])
        if event.get("recovery"):
            if event.get("stage")=="retry":
                attempts[event["recovery"]]+=1
            if event.get("stage")=="receipt":
                result=recovered if event.get("verified") else failed
                result[event["recovery"]]+=1
        if event.get("decision"):
            decisions[event["decision"]["op"]] += 1
        if event.get("verified") is True:
            buys += int("bought" in event)
            freezes += int("freeze" in event)
    stats=dict(runs=len(runs), decisions=dict(decisions),verifiedBuys=buys,verifiedFreezes=freezes)
    if attempts:
        stats["recovery"]={k:dict(retries=n,confirmed=recovered[k],failed=failed[k],
                                unresolved=n-recovered[k]-failed[k]) for k,n in attempts.items()}
    return stats


def summarize(directory):
    """按第一个有起点的命令至最后一张完成快照计时。支持复用会话的非零基线。"""
    root = Path(directory)
    records = root / "记录" if (root / "记录").is_dir() else root
    starts = list(_json_lines(records / "start.jsonl"))
    ends = list(_json_lines(records / "end.jsonl"))
    notes = []
    prev_inputs = last_end = None
    if ends and ends[0][2] == "open":
        last_end, _, _, _, prev_inputs, _ = ends.pop(0)
    elif not ends or ends[0][2] != "new":
        raise ValueError("缺少 open 或 new 初始快照，无法确定 Maa 输入计数基线")
    if len(starts) == len(ends) + 1:
        notes.append("末条指令缺少完成快照，未计入统计")
    elif len(starts) != len(ends):
        raise ValueError("开始和结束记录数量不匹配，无法可靠归因")

    # end.jsonl 没有错误字段，按同一快照编号核对 log.txt 中的错误。
    log = records / "log.txt"
    rows = {}
    if log.is_file():
        rows = {line.split()[0]: line for line in log.read_text(encoding="utf-8-sig").splitlines()
                if line.strip()}
    groups = {name: dict(batches=0, inputs=0, seconds=0.0) for name in LABELS}
    watch_file=records/"watch.jsonl"
    watched=list(_json_lines(watch_file)) if watch_file.is_file() else []
    ready_file=records/"ready.jsonl"
    ready_rows=list(_json_lines(ready_file)) if ready_file.is_file() else []
    errors = Counter()
    gaps = 0.0
    for i, ((start, cmd), (end, stamp, command, state, count, fg)) in enumerate(zip(starts, ends)):
        if cmd != command or start > end or (last_end is not None and start < last_end):
            raise ValueError(f"第 {i+1} 批命令或时间顺序不一致")
        if i:
            gaps += start - last_end
        # new 在新目录记录时继承旧会话计数，自身不发送操作。
        delta = count - prev_inputs if prev_inputs is not None else 0
        if delta < 0:
            raise ValueError(f"第 {i+1} 批 Maa 输入计数回退")
        group = groups[_source(cmd, delta)]
        group["batches"] += 1
        group["inputs"] += delta
        group["seconds"] += end - start
        solo = cmd in ("solo run","solo step","solo round")
        if cmd=="auto fight" or cmd.split()[0] in ("fight","ready-reviewed") or solo:
            # 合并指令内的观战只有读图，单列耗时，不计成又一批用户命令。
            for t0,t1,token,_ in watched:
                if (token==cmd or (solo and token=="solo")) and start<=t0<=t1<=end:
                    group["seconds"]-=t1-t0
                    groups["observe"]["seconds"]+=t1-t0
            if not solo and cmd!="auto fight" and delta==2 and any(start<=row["time"]<=end and row["clicks"]==2 for row in ready_rows):
                group["inputs"]-=1
                groups["autonomous"]["inputs"]+=1
        prefix = f"{stamp} {command} {state} {count} {fg} "
        line = rows.get(stamp, "")
        if line.startswith(prefix) and line[len(prefix):].strip():
            errors[line[len(prefix):].strip()] += 1
        last_end, prev_inputs = end, count

    total = sum(g["inputs"] for g in groups.values())
    seconds = sum(g["seconds"] for g in groups.values())
    for g in groups.values():
        g["inputPct"] = round(g["inputs"] * 100 / total, 2) if total else None
        g["commandTimePct"] = round(g["seconds"] * 100 / seconds, 2) if seconds else None
        g["seconds"] = round(g["seconds"], 3)
    rolls = records.parent / "rolls.jsonl"
    hires = records.parent / "hires.jsonl"
    per_round = {}
    if hires.is_file():
        for row in _json_lines(hires):
            per_round[row["round"]] = {k:row[k] for k in ("shopBuys","extra","hires","scriptBuys")}
    return dict(inputs=total, batches=len(ends), bySource=groups,
                hiresByRound=per_round,
                readyRetries=sum(d["clicks"]==2 for d in ready_rows),
                readyRecovered=sum(bool(d.get("recovered")) for d in ready_rows),
                commandSeconds=round(seconds, 3), gapSeconds=round(gaps, 3),
                elapsedSeconds=round(seconds + gaps, 3), errors=dict(errors) if log.is_file() else None,
                rollLog=_roll_stats(rolls) if rolls.is_file() else None, notes=notes)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="实战接管的单局目录或其记录子目录")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    args = parser.parse_args(argv)
    try:
        result = summarize(args.directory)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(f"Maa 共发出 {result['inputs']} 次输入，共记录 {result['batches']} 批命令")
    for name, data in result["bySource"].items():
        if data["batches"] or data["inputs"] or data["seconds"]:
            share = f"{data['inputPct']:.2f}%" if data["inputPct"] is not None else "无输入"
            duration = (f"（占命令执行时间 {data['commandTimePct']:.2f}%）"
                        if data["commandTimePct"] is not None else "")
            print(f"{LABELS[name]}  {data['inputs']} 次（{share}）  "
                  f"{data['batches']} 批  {data['seconds']:.3f} 秒{duration}")
    print(f"命令执行共 {result['commandSeconds']:.3f} 秒，批次间隔共 {result['gapSeconds']:.3f} 秒。")
    print("耗时按整批记录，包含批内等待和截图。批次间隔含自动战斗等，不能据此推算模型用时。")
    rolls = result["rollLog"]
    if rolls is not None:
        print(f"D 牌日志共 {rolls['runs']} 批，决策中要求复核 {rolls['decisions'].get('review', 0)} 次，"
              f"确认购买 {rolls['verifiedBuys']} 次，确认冻结 {rolls['verifiedFreezes']} 次。")
        for kind,row in rolls.get("recovery",{}).items():
            print(f"{kind} 补点 {row['retries']}，确认恢复 {row['confirmed']}，未完成 {row['failed']+row['unresolved']}")
    if result["errors"]:
        print(f"命令异常共 {sum(result['errors'].values())} 次，可加 --json 查看明细。")
    if result["readyRetries"]:
        print(f"准备补点 {result['readyRetries']}，确认开战 {result['readyRecovered']}")
    for no,row in sorted(result["hiresByRound"].items()):
        total=row["hires"]
        count=(f"商店 {row['shopBuys']}，额外 {row['extra']}，合计 {total}"
               if total is not None else "未校准手动和额外获取，合计未知")
        print(f"R{no}  脚本买入干员 {row['scriptBuys']}，{count}")
    for note in result["notes"]:
        print(note)


if __name__ == "__main__":
    main()
