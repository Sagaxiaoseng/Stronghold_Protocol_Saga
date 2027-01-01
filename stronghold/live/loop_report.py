"""按实战开战和观战回执切分操作时间。纯离线，不连接游戏。"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from .session_stats import _source, _json_lines, summarize


def placement_batch(cmd):
    """一条批次只记录一个起止时间，购牌后连续拖动另列混合耗时。"""
    kinds = set()
    for part in cmd.split(";"):
        tokens = part.split()
        if not tokens or tokens[0] in ("scan", "look") or tokens[0].startswith("w"):
            continue
        if tokens[0] in ("autoplace", "place"):
            kinds.add("move")
        elif len(tokens) >= 4 and tokens[0].isdigit() and tokens[1].isdigit() and not 475 <= int(tokens[1]) <= 513:
            kinds.add("move")
        elif part in ("auto place", "auto fight"):
            kinds.update(("move", "other"))
        elif tokens[0] != "1071":
            kinds.add("other")
    if "move" in kinds:
        return "mixed" if "other" in kinds else "move"


def rounds(directory, first_shop):
    rec = Path(directory) / "记录"
    starts = list(_json_lines(rec / "start.jsonl"))
    ends = list(_json_lines(rec / "end.jsonl"))
    if ends and ends[0][2] == "open":
        base = ends.pop(0)[4]
    else:
        base = ends[0][4]
    ready = rec / "ready.jsonl"
    retries = [v["time"] for v in _json_lines(ready) if v["clicks"] == 2] if ready.exists() else []
    commands = []
    solo_file = rec / "solo.jsonl"
    steps = list(_json_lines(solo_file)) if solo_file.is_file() else []
    for (t0, cmd), (t1, stamp, actual, _, count, _) in zip(starts, ends):
        if actual != cmd or count < base or t1 < t0:
            raise ValueError("指令时间或输入记录不匹配")
        delta = count - base
        if cmd in ("solo run", "solo step", "solo round"):
            for item in steps:
                if item["command"] != cmd or not t0 <= item["start"] <= item["end"] <= t1:
                    continue
                n = item["inputs"]
                if type(n) is not int or not base <= n <= count:
                    raise ValueError("本地流程分步输入计数异常")
                if item["op"] == "watch":
                    if n != base:
                        raise ValueError("只读观战时输入数发生变化")
                else:
                    tag = "move" if item["op"] in ("place","deploySource") else None
                    commands.append((item["start"], item["end"], n-base, n-base, True, tag))
                base = n
            if base != count:
                raise ValueError("本地流程分步记录缺失，无法按轮归因")
            continue
        auto = _source(cmd, delta) == "autonomous"
        retry = (cmd.split()[0] in ("ready-reviewed", "fight") and delta == 2
                 and any(t0 <= t <= t1 for t in retries))
        commands.append((t0, t1, delta, delta if auto else int(retry), auto, placement_batch(cmd)))
        base = count
    rows = []
    begin = first_shop
    # 对照两张带时间戳的原始截图，单独标明观察漏记的区间，不改原始日志。
    watches = list(_json_lines(rec / "watch.jsonl"))
    patch_file = rec.parent / "观战估时.json"
    if patch_file.is_file():
        by_stamp = {e[1]: e for e in ends}
        for segment in json.loads(patch_file.read_text("utf8")):
            first, last = (by_stamp[segment[k]] for k in ("from", "to"))
            n = segment["round"]
            if (first[4] != last[4] or first[0] >= last[0] or
                    not first[2].startswith((f"ready-reviewed {n} ", f"fight {n} ")) or
                    any(v.get("watchedRound") == n for _,_,_,v in watches)):
                raise ValueError("估时区间已有记录、缺少开战指令或期间存在输入")
            watches.append([first[0],last[0],first[2],dict(watchedRound=n, screen="estimated",
                            life=segment.get("life"))])
    for fight, end, cmd, view in sorted(watches, key=lambda w:w[0]):
        if not begin <= fight <= end:
            raise ValueError("开店时间或观战区间重叠")
        r = view.get("watchedRound")
        if not r:
            raise ValueError("观战记录缺少回合")
        steps = [a for a in commands if begin <= a[0] <= fight]
        inputs = sum(a[2] for a in steps)
        auto = sum(a[3] for a in steps)
        script = sum(min(fight,a[1])-a[0] for a in steps if a[4])
        def elapsed(tag):
            return round(sum(min(fight,a[1])-a[0] for a in steps if a[5] == tag), 3)
        rows.append(dict(move=elapsed("move"), mixed=elapsed("mixed"), round=r, operation=round(fight-begin,3), battle=round(end-fight,3),
                         inputs=inputs, auto=auto, script=round(script,3),
                         nextLife=view.get("life"), screen=view.get("screen")))
        begin = end
    return rows


def report(directory, first_shop, result="进行中"):
    root = Path(directory)
    rows = rounds(root, first_shop)
    total = {k: round(sum(row[k] for row in rows),3) for k in ("operation","battle","inputs","auto","script","move","mixed")}
    def percent(k,n):
        return round(total[k]*100/total[n],2) if total[n] else None
    total.update(autoPct=percent("auto","inputs"), scriptPct=percent("script","operation"))
    data = dict(result=result, firstShop=first_shop, rounds=rows, total=total, allCommands=summarize(root))
    notespath = root/"逐回合决策.json"
    notes = json.loads(notespath.read_text("utf8")) if notespath.exists() else {}
    lines = [f"# {root.name} · {result}", "",
             f"操作 {total['operation']:.1f} 秒，战斗观测 {total['battle']:.1f} 秒。",
             f"脚本自主输入 {total['auto']}/{total['inputs']}（{total['autoPct']}%），自主指令执行用时占操作 {total['scriptPct']}%。",
             "", "操作从首个稳定商店或上轮观战结束计至本轮观战开始，包含决策间隔、读图和指令。战斗观测含部分结算过场。自主输入按 Maa 实际计数差值和自动补点统计，指定坐标及人工复核的开战算指定操作。自主用时只统计独立自动批次，混合批次中的自动补点不分摊。", "",
             "|回合|操作秒|战斗秒|调位秒|含调位混合批次秒|自主/输入|下轮生命|决策|", "|---:|---:|---:|---:|---:|---:|---:|---|"]
    for row in rows:
        note = notes.get(str(row["round"]),{})
        lines.append("|{round}|{operation:.1f}|{battle:.1f}|{move:.1f}|{mixed:.1f}|{auto}/{inputs}|{hp}|{note}|".format(
            **row,hp=row["nextLife"] if row["nextLife"] is not None else "待核",note=note.get("note","").replace("|","／")))
    estimated = [str(row["round"]) for row in rows if row["screen"] == "estimated"]
    if estimated:
        lines.append("\nR" + "、R".join(estimated) + " 观战回执漏记，战斗秒数取开战后与下轮第一张回执截图的时间差，属于估计值。")
    lines.extend(["", "## 开战阵容", "", "两位数字依次表示列和行，左下角为 11。b 表示备战区，星号表示精二。"])
    for n,v in notes.items():
        lines.append(f"\nR{n}  {v.get('board','')}".replace("*","★"))
    (root/"循环统计.json").write_text(json.dumps(data, ensure_ascii=False,indent=2),encoding="utf8")
    (root/"循环复盘.md").write_text("\n".join(lines)+"\n",encoding="utf8")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("first_shop", type=float)
    parser.add_argument("--result", default="进行中")
    args = parser.parse_args()
    print(report(args.directory,args.first_shop,args.result)["total"])
