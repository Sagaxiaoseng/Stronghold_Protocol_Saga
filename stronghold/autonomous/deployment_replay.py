"""按自主部署事务和末帧重放暂停点。仅读本地存档；没有活动窗口或输入端口。"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import re
from types import SimpleNamespace

from stronghold.autonomous.replay import _lines, projected_roster
from stronghold.core.board import Board
from stronghold.live.deploy_recovery import DeploymentGuard, bench_probe, check_destination, landing
from stronghold.live.identity import position
from stronghold.live.live_vision import Vision, normalized
from stronghold.live.maa_reader import MaaReader
from stronghold.live.placement import Verified, face, in_detail, near, range_direction
from stronghold.live.maa_session import _matches, _stamp
from stronghold.strategy.move_plan import shortest, space_ok


def _json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _image(path):
    from stronghold.live.live import load_image
    return normalized(load_image(path))


def _checkpoint(root, event, previous):
    rev = event["revision"]
    direct = root / "solo" / "reviews" / f"R{event['round']:02d}_{rev:04d}.json"
    for path in [direct, *sorted((root / "复核节点").glob("[0-9]*.json"))]:
        if not path.exists():
            continue
        record = _json(path)
        if record.get("revision") == rev and record.get("phase") == "deploy":
            if (record.get("pending") or {}).get("units") != event["action"]["units"]:
                raise ValueError("暂停目标和原阵断点不一致")
            return record["data"], path.name
    # 旧档有时只保存购买后的名单。仅允许紧接着的刷新和收店，按收店回执校正余额。
    last = None
    for row in _lines(root / "rolls.jsonl"):
        if ((row.get("checkpoint") or {}).get("round") == event["round"] and
                row["time"] <= event["started"]):
            last = row
    if (not last or not previous or previous.get("nextPhase") != "deploy"
            or previous["revision"] + 1 != rev or previous["round"] != event["round"]):
        raise ValueError("缺少相邻收店回执")
    chain = [v for v in _lines(root / "solo" / "decisions.jsonl")
             if v["revision"] < rev and last["time"] <= v["time"] <= event["started"]]
    if (not chain or not chain[0]["started"] <= last["time"] <= chain[0]["time"]
            or chain[0]["action"]["op"] != "buy" or chain[-1] != previous
            or any(v["status"] != "verified" or v["round"] != event["round"]
                   or v["revision"] != rev-len(chain)+k for k,v in enumerate(chain))
            or any(v["action"]["op"] not in ("roll","freeze","close") for v in chain[1:])):
        raise ValueError("名单快照后有调位、接管或未核实交易，禁止沿用旧位置")
    s = last["checkpoint"]
    close = previous["after"]
    if any(s[k] != close[k] for k in ("level", "life", "hires")):
        raise ValueError("收店和名单回执不符")
    return dict(s, coins=close["balance"]), "rolls.jsonl + close"


def _path(s, goal):
    board = Board(s["map"], s.get("closed", ()), s.get("opened", ()))
    units = {u["uid"]: u for u in s["roster"]}
    target = [dict(units[i], pos=[x, y], facing=d) for i, name, x, y, d in goal
              if units[i]["name"] == name]
    if len(target) != len(goal):
        raise ValueError("姓名与原目标不符")
    steps = shortest(board, s["roster"], target, s.get("maxBoard", 8))
    # 同一原目标只重算移动次序，不重选阵容，更不把投影当作新画面。
    projected_roster(s, dict(steps=steps, units=goal))
    loc = {i: position(u) for i, u in units.items()}
    paths = [loc]
    for t in steps:
        if t["op"] == "turn":
            continue
        dst = tuple(t["dest"]) if t.get("dest") else next(k for k in range(1,11) if k not in loc.values())
        loc = landing(loc, t["uid"], dst, t.get("other"))
        paths.append(loc)
    return board, steps, paths


def transactions(root):
    """不把后续开战、AI 调位、换人后的新画面当作原事务的证据。"""
    log = list(_lines(root / "solo" / "decisions.jsonl"))
    solo = list(_lines(root / "记录" / "solo.jsonl"))
    ends = list(_lines(root / "记录" / "end.jsonl"))
    starts = list(_lines(root / "记录" / "start.jsonl"))
    receipts = root / "记录" / "solo_placement.jsonl"
    proof = {v["revision"]: v for v in _lines(receipts)} if receipts.exists() else {}
    if ends and ends[0][2] == "open":
        ends = ends[1:]
    for i, (event, step) in enumerate(zip(log, solo, strict=True)):
        if event.get("action", {}).get("op") != "place":
            continue
        if (step["op"] != "place" or step["status"] != event["status"]
                or step["round"] != event["round"] or not step["start"] <= event["time"] <= step["end"]):
            raise ValueError("自主执行记录与动作错位")
        j = next(k for k, ((t, cmd), end) in enumerate(zip(starts, ends, strict=True))
                 if t <= event["started"] <= end[0] and cmd == step["command"] == end[2])
        end = ends[j]
        if j > 0 and solo[i-1]["end"] < starts[j][0]:
            base = ends[j-1][4]
        else:
            base = solo[i-1]["inputs"]
        common = dict(game=root.name, round=event["round"], revision=event["revision"],
                      inputs=step["inputs"]-base, seconds=round(step["end"]-step["start"],3),
                      priorStatus=event["status"], oldMoves=event["moves"])
        if event["status"] == "verified":
            yield dict(common, result="verified"), None
            continue
        if end[4] != step["inputs"] or not 0 <= end[0]-step["end"] < 2:
            yield dict(common, result="missing", evidence="缺少动作停止后的原始画面"), None
            continue
        def shot(row):
            if not re.fullmatch(r"[0-9]{6}_[0-9]+",row[1]):
                raise ValueError("未知截图文件名")
            return root / "记录" / (row[1]+".jpg")
        first = shot(end)
        later = None
        # 只有“恢复输入但未点击”的画面能用于独立占格对照。
        if (j+1 < len(ends) and ends[j+1][2] in ("resume","look","scan")
                and ends[j+1][4] == end[4] and 0 < ends[j+1][0]-end[0] <= 30):
            later = shot(ends[j+1])
        # 点击查看详情的后续画面只作旁证，不记作自动采集或第二次确认。
        inspected = None
        if (j+1 < len(ends) and ends[j+1][4] == end[4]+1
                and re.fullmatch(r"\d+ \d+;w[0-9.]+",ends[j+1][2]) and ends[j+1][0]-end[0] <= 30):
            inspected = shot(ends[j+1])
        info = proof.get(event["revision"], {})
        if info and info.get("target") != event["action"]["units"]:
            raise ValueError("历史部署回执与当前目标错位")
        yield dict(common, why=event["why"], frame=first.name,
                   documentedDone=len(info["completed"]) if "completed" in info else None), (
            event, log[i-1] if i else None, first, later, inspected, info)


@dataclass
class Replay:
    root: Path
    reader: object

    def classify(self, row, args):
        event, previous, first, later, inspected, receipt = args
        s, source = _checkpoint(self.root,event,previous)
        goal = event["action"]["units"]
        board, steps, paths = _path(s, goal)
        row.update(checkpoint=source, steps=steps, planned=len(steps))
        guard=DeploymentGuard(s,0)
        mover=Verified(SimpleNamespace(reader=self.reader),board,(s["actualDifficulty"],s["round"],s["life"]),
                       guard=guard)
        img=_image(first)
        why=event["why"]
        if in_detail(img):
            owner=mover.panel_owner(img)
            if not owner:
                raise ValueError("原详情没有可靠的名称或回合信息")
            row["owner"]=owner
            row["range"]=range_direction(img, owner)
            if "详情姓名" in why:
                if owner not in {name for t in steps for name in (t["name"],t.get("otherName"))}:
                    raise ValueError("原姓名面板和调位对象不符")
                return "single", f"原详情可读为{owner}，缺第二张连续姓名帧"
            if "稳定备战" in why and s["map"]=="m05":
                return "single", f"识别到{owner}详情，需确认第二帧、关面板后重查原格"
            return "missing", "面板未能与暂停原因可靠配对"
        points = guard.view(mover,img)
        if s.get("birdcages") or s.get("reconstructions"):
            raise ValueError("召唤物需要单独核对")
        compatible = [k for k, loc in enumerate(paths) if set(loc.values()) == points.keys()]
        row["possiblePrefix"] = compatible
        if not compatible:
            raise ValueError("原阵与任何一步的占格均不相符")
        if "没有空闲整备位" in why:
            if (0 in compatible and steps and steps[0]["op"] == "replace"
                    and space_ok(s["roster"],steps) and not any(t["op"]=="bench" for t in steps)):
                return "route", "同一目标改为整备位直接换人后平移，未要求空槽"
            raise ValueError("无法保持原目标并满足整备空间")
        if "画面变化" in why:
            if later is None or len(compatible)!=1 or compatible[0]<1:
                raise ValueError("缺少独立无点击画面或占格无法唯一对应")
            k=compatible[0]
            move=[t for t in steps if t["op"]!="turn"][k-1]
            if move["op"] != "bench":
                raise ValueError("末个动作不能按撤回复读")
            uid=move["uid"]
            dst=paths[k][uid]
            second=_image(later)
            if first==later or first.read_bytes()==later.read_bytes():
                raise ValueError("无独立复核帧")
            again=guard.view(mover,second)
            for markers in (points, again):
                check_destination(paths[k-1],uid,dst,None,markers)
            center=bool(_matches(_stamp(img,points[dst]),_stamp(second,again[dst])))
            offset=bench_probe(img,second,dst,points[dst],again[dst])
            if not all(near(p,again[k],3) for k,p in points.items()) or offset is None:
                raise ValueError("两个原始落点不稳定")
            row.update(second=later.name,slot=dst,unit=move["name"],centerStable=center,tapOffset=offset)
            return "pair", f"两帧占格对应第{k}步，{move['name']}已离开原位，先验 b{dst} 姓名，禁止重复撤回"
        if "朝向" not in why:
            raise ValueError("尚未支持这一暂停原因")
        needs = []
        # 只复用同一事务、同一实名目标的最终范围证明。不能从下一回合或计划表推定方向。
        known = set(receipt.get("rangeFacing", ())) if receipt.get("target") == goal else set()
        for uid, name, x, y, direction in goal:
            pos=(x,y)
            if pos not in points:
                continue
            if uid in known:
                row.setdefault("rangeFacing", []).append(dict(uid=uid,name=name,at=[x,y],direction=direction))
                continue
            actual=face(img,points[pos])
            if actual!=direction:
                needs.append(dict(uid=uid,name=name,at=[x,y],seen=actual,desired=direction))
        row["unresolvedArrows"]=needs
        if inspected is not None and in_detail(detail := _image(inspected)):
            name=mover.panel_owner(detail)
            direction=range_direction(detail,name)
            if name and direction and any(n["name"]==name and n["desired"]==direction for n in needs):
                row.update(inspected=inspected.name,range=direction)
                return "single",f"人工点开的{name}详情可识别为朝{direction}，原档缺独立第二张详情"
        step=receipt.get("uncertain") or {}
        if (step.get("op") == "swap" and guard.equivalent(step["name"])
                and any(n["uid"]==step["uid"] and n["at"]==step["dest"] and n["seen"] is None for n in needs)):
            return "single", f"{step['name']}仅打脚下，需独立第二帧并查交换两端身份"
        unproven = [n["name"] for n in needs if not guard.equivalent(n["name"])]
        if unproven:
            return "missing", "缺有效选向回执或对应详情，待核对"+"、".join(unproven)
        return "missing","没有完整方向证据，不能从目标朝向倒推实况"

    def run(self):
        for row, args in transactions(self.root):
            if args:
                try:
                    row["result"],row["evidence"]=self.classify(row,args)
                except (ValueError,KeyError,IndexError,OSError,StopIteration) as exc:
                    row.update(result="missing",evidence=str(exc) or "证据链不完整")
            yield row


def audit(roots):
    roots=[Path(p).resolve() for p in roots]
    with MaaReader(live=False) as reader:
        rows=[row for root in roots for row in Replay(root,reader).run()]
    return dict(counts=Counter(r["result"] for r in rows),rows=rows)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("games",type=Path,nargs="+")
    p.add_argument("--out",type=Path)
    args=p.parse_args()
    data=audit(args.games)
    for r in data["rows"]:
        if r["result"]!="verified":
            print(r["game"][:15],f"R{r['round']:02d}",r["revision"],r["result"],r["evidence"])
    print(dict(data["counts"]))
    if args.out:
        if args.out.suffix!=".json":
            p.error("请指定新的 JSON 文件")
        payload=json.dumps(data,ensure_ascii=False,indent=2)
        with args.out.open("x",encoding="utf8") as out:
            out.write(payload+"\n")


if __name__=="__main__":
    main()
