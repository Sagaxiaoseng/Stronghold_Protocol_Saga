"""从历史局面单独重判，不执行游戏，不用历史 AI 决策或未来发牌给候选加分。"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import argparse
import json
from pathlib import Path
import re
from statistics import median
from time import perf_counter

from stronghold.autonomous.controller import choose, opening_plan, readiness
from stronghold.autonomous.game_state import GameState, location, require
from stronghold.live.identity import ambiguous_copies
from stronghold.live.local_turn import read
from stronghold.market.roll_policy import names

# 保留当时可见的地图、手牌、装备和层数。排除人工目标、路线、预留金和未执行的订单。
EXTERNAL = {"target", "targets", "route", "strategy", "previousRoute", "bondGoals", "upgradeReserve",
            "endTurn", "sellPlan", "expectedFormation", "confirmedSurplus", "recruitTargets",
            "transferTargets", "autoFreeze", "speedKill", "_routes", "_goalWeights", "rateNames"}
SHOP_INPUTS = {"buy", "roll", "freeze", "skill", "upgrade", "deploySource"}


def local_state(raw):
    return {k: deepcopy(v) for k, v in raw.items() if k not in EXTERNAL}


def _lines(path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def _compact(action):
    return {k: action[k] for k in ("op", "slot", "name", "cost", "kind", "freezeAfter", "category", "why", "net", "cycle",
                                   "spaceSale", "promotion", "level", "uid", "pos", "facing") if k in action}


def _same(old, new):
    if old["op"] == "buy" and any(old.get(k) != new.get(k) for k in ("kind","freezeAfter")):
        return False
    return all(old.get(k) == new.get(k) for k in ("op", "slot", "name", "cost", "cycle", "spaceSale", "promotion"))


def _history(root):
    """一批内只依照原交易和刷新恢复下一张历史快照。分歧后的样本为独立对照。"""
    key = game = baseline = None
    route = None
    counts = Counter()
    for event in _lines(root / "rolls.jsonl"):
        if not any(k in event for k in ("decision", "checkpoint", "bought", "refreshReceipt")):
            continue
        if key != event["id"]:
            key = event["id"]
            require(re.fullmatch(r"R\d{2}_\d+", key), "非法批次标识")
            raw = read(root / "计划" / (key + ".json"))["state"]
            game = GameState.start(local_state(raw))
            require(int(key[1:3]) == game.data["round"], "计划回合与文件名不符")
            if baseline and baseline.data["round"] == game.data["round"]:
                game.turn = dict(baseline.turn)
                if any(baseline.data[k] != game.data[k] for k in ("hires", "level")):
                    game.turn["dry"] = 0
            baseline = game
            counts["batches"] += 1
        if "bought" in event and event.get("verified") is False:
            counts["unconfirmedPurchases"] += 1
        if "checkpoint" in event:
            state = local_state(event["checkpoint"])
            game.sync(state)
            game.turn["dry"] = 0
            game.turn["buys"] += 1
            counts["checkpoints"] += 1
        if "decision" not in event:
            continue
        if route:
            game.data["previousRoute"] = route
        yield game, event, counts
        route = game.data.get("previousRoute", route)
        # 所有评分均已完成，之后才读取原决策及当时记录的实际交易。
        old = event["decision"]
        if old["op"] == "roll":
            fee = old["cost"]
            require(fee in (0, 1) and game.data["coins"] >= fee, "历史刷新余额矛盾")
            game.turn["rolls"] += 1
            game.turn["dry"] += fee
            game.data["coins"] -= fee
            game.data["free"] = max(0, game.data["free"] - int(not fee))
            game.data["store"] = []


def rejudge(root, *, archive=None):
    rows, diverged, counts = [], set(), {}
    for game, event, counts in _history(root):
        a, b = event.get("first"), event.get("obs")
        start = perf_counter()
        result = choose(game, (a, b))
        elapsed = round((perf_counter()-start)*1000, 2)
        recovery = None
        if archive and result.action.get("category")=="recognition":
            reread = perf_counter()
            updated,recovery=archive.recover(game,event)
            recovery.update(before=result.action, ms=round(1000*(perf_counter()-reread),2))
            if updated:
                result=updated
        if result.context.get("route"):
            game.data["previousRoute"] = result.context["route"]
        old, new = _compact(event["decision"]), _compact(result.action)
        context = result.context
        same = _same(old, new)
        row = dict(index=len(rows)+1, batch=event["id"], round=game.data["round"], time=event.get("time"),
                   level=game.data["level"], coins=game.data["coins"], hires=game.data["hires"],
                   shop=names((b or {}).get("store") or []), old=old, new=new,
                   sameAction=same, afterDivergence=event["id"] in diverged, decisionMs=elapsed,
                   fundsBeforeReady=(new["op"] in ("freeze","close") and
                                     bool(game.data["coins"] or game.data["free"])),
                   risk=context.get("risk"), route=context.get("route"), candidates=result.candidates)
        if recovery:
            row["recovery"]=recovery
            if recovery.get("verified"):
                row["coins"]=recovery["observedCoins"]
                row["shop"]=[n or "-" for n in recovery["shop"]]
                if recovery.get("uncharged"):
                    # 本批的最后一步保持原店。后续批次不能平白少一次刷新预算。
                    game.turn["dry"]-=1
                    game.turn["rolls"]-=1
        rows.append(row)
        if not same:
            diverged.add(event["id"])
    require(rows, "目录缺少可对照的商店决策")
    return rows, counts


def projected_roster(s, hint):
    """只推演站位步骤。记录实机只能复核的动作，不能把目标坐标当成新截图。"""
    from stronghold.core.board import Board, RULES
    from stronghold.strategy.reconstruction import observed
    from stronghold.strategy.move_plan import space_ok
    board = Board(s["map"], s.get("closed", ()), s.get("opened", ()))
    reserved = set(observed(s, board).values()) | set(map(tuple, s.get("birdcages", ())))
    require(space_ok(s["roster"], hint["steps"], reserved=sum(isinstance(p, int) for p in reserved)),
            "撤回或转向没有空余整备位")
    units = {u["uid"]: deepcopy(u) for u in s["roster"]}
    loc = {uid: location(u) for uid, u in units.items()}
    unknown = ambiguous_copies(units.values())
    cautions = []
    for step in hint["steps"]:
        uid, other = step["uid"], step.get("other")
        src = loc[uid]
        if step["op"] == "turn":
            require(isinstance(src, tuple) and src == tuple(step["dest"]), "转向对象不在目标格")
            cautions.append("朝向需核对")
            continue
        if any(units[i]["name"] in unknown for i in (uid, other) if i is not None):
            cautions.append("同名不同档位或装备")
        if step.get("otherName") == step["name"]:
            cautions.append("同名换位")
        if step["op"] == "bench":
            dst = next((i for i in range(1, RULES["maxDeck"] + 1)
                        if i not in loc.values() and i not in reserved), None)
            require(dst, "没有空余整备位")
        else:
            dst = tuple(step["dest"])
            require(dst not in reserved and board.legal(units[uid], dst), "目标格被占用或不可部署")
        require((tuple(step["src"]) if step.get("src") else None) ==
                (src if isinstance(src, tuple) else None), "调位源位置不符")
        require(other == next((i for i, p in loc.items() if p == dst), None), "换位对象不符")
        if other is not None:
            loc[other] = src
        loc[uid] = dst
    goal = {uid: ((x, y), direction) for uid, _, x, y, direction in hint["units"]}
    require({i: p for i, p in loc.items() if isinstance(p, tuple)} ==
            {i: p for i, (p, _) in goal.items()}, "调位步骤与拟定终点不同")
    for uid, u in units.items():
        if uid in goal:
            u.update(pos=list(loc[uid]), facing=goal[uid][1])
            u.pop("slot", None)
        else:
            u.update(pos=None, slot=loc[uid])
    return GameState.start(dict(s, roster=list(units.values()))).data, sorted(set(cautions))


def check_layouts(root):
    path = root / "逐轮阵容.json"
    if not path.is_file():
        return []
    results = []
    for r, snapshot in sorted(read(path).items(), key=lambda pair: int(pair[0])):
        game = GameState.start(local_state(snapshot))
        require(int(r) == game.data["round"], "回合末名单编号不符")
        game.phase = "deploy"
        pick = choose(game)
        hint = pick.payload.get("formation")
        row = dict(round=int(r), action=pick.action, flags=pick.context.get("flags"), moves=pick.context.get("moves"))
        if pick.action["op"] == "place" or pick.action.get("category") == "identity":
            try:
                after, cautions = projected_roster(game.data, hint)
                row["cautions"] = cautions
                row["turns"] = sum(x["op"]=="turn" for x in hint["steps"])
                row["projectedReady"] = readiness(after, hint).action
            except (ValueError, KeyError) as exc:
                row["projectedReady"] = dict(op="review", why=str(exc))
        results.append(row)
    return results


def _stats(rows):
    freq = Counter(row["new"]["op"] for row in rows)
    old = Counter(row["old"]["op"] for row in rows)
    old_review = [row for row in rows if row["old"]["op"] == "review"]
    return dict(samples=len(rows), old=old, new=freq, oldInputs=sum(old[k] for k in SHOP_INPUTS),
                rereads=sum("recovery" in row for row in rows),
                restored=sum(bool(row.get("recovery",{}).get("verified")) for row in rows),
                medianDecisionMs=round(median(row["decisionMs"] for row in rows),2) if rows else None,
                fundsBeforeReady=sum(row["fundsBeforeReady"] for row in rows),
                afterDivergence=sum(row["afterDivergence"] for row in rows),
                nextInputs=sum(freq[k] for k in SHOP_INPUTS),
                resolved=sum(r["new"]["op"] in SHOP_INPUTS for r in old_review),
                resolvedByClosing=sum(r["new"]["op"] == "close" for r in old_review),
                reviewReasons=Counter(row["new"]["category"] for row in rows if row["new"]["op"] == "review"),
                newHandoffs=sum(r["old"]["op"] != "review" and r["new"]["op"] == "review" for r in rows),
                changed=sum(not r["sameAction"] for r in rows))


def analyze(directory, *, vision=False, recover=False):
    from stronghold.autonomous.receipt_audit import verify
    root = Path(directory).resolve()
    observed = []
    if vision:
        from stronghold.autonomous.vision_replay import scan
        observed = scan(root)
    if recover:
        from stronghold.live.maa_reader import MaaReader
        from stronghold.autonomous.recovery_replay import Archive
        with MaaReader(live=False) as reader:
            recovery=Archive(root,reader)
            rows,audit=rejudge(root,archive=recovery)
            transactions=verify(root,rows,archive=recovery)
    else:
        rows, audit = rejudge(root)
        transactions=verify(root,rows)
    layouts = check_layouts(root)
    if recover:
        from stronghold.autonomous.recovery_replay import check_copies
        check_copies(root,layouts)
    state = read(root / "计划" / (rows[0]["batch"] + ".json"))["state"]
    opening = opening_plan(local_state(state)).action
    watch = root / "记录" / "watch.jsonl"
    screens = [(event[3]["watchedRound"], event[3].get("screen")) for event in _lines(watch)] if watch.exists() else []
    inputs = {}
    original = root / "N20_操作与耗时.json"
    if original.is_file():
        for phase in read(original)["phases"]:
            if phase["round"]:
                inputs[phase["round"]] = dict(inputs=phase["inputs"], auto=phase["bySource"]["autonomous"]["inputs"])
    rounds = []
    for r in range(1, 16):
        subset = [row for row in rows if row["round"] == r]
        after = dict(screens).get(r) or next((x["screen"] for x in observed if x["after"]==r),None)
        rounds.append(dict(round=r, original=inputs.get(r), shop=_stats(subset), after=after))
    baseline=None
    if recover and (root/"P0纯评分回放.json").is_file():
        old=read(root/"P0纯评分回放.json")
        keys=("batch","time","round","index")
        if (old.get("session")==root.name and len(old.get("rows",[]))==len(rows)
                and all(all(x.get(k)==y.get(k) for k in keys) for x,y in zip(old["rows"],rows))):
            baseline=old["stats"]
    return dict(session=root.name, opening=opening, stats=_stats(rows), audit=audit, recoveryMode=recover,
                beforeRecovery=baseline,
                transactions=transactions, observations=observed,
                rounds=rounds, formations=layouts, rows=rows,
                scope="按当时局面独立重判商店，未调用语言模型，未连接游戏。候选不等于成交，不外推通关率。")


def markdown(report):
    s = report["stats"]
    rounds = report["rounds"]
    lines = ["# N20 纯评分离线重判", "", f"记录 `{report['session']}`。{report['scope']}", "",
             f"共有 {s['samples']} 个决策点，覆盖 {sum(bool(r['shop']['samples']) for r in rounds)} 轮。"
             f"其中 {s['nextInputs']} 次可提出具体操作，{s['new'].get('close',0)} 次建议收店排阵，"
             f"{s['new'].get('review',0)} 次交回复核。原记录有 {s['old'].get('review',0)} 次商店复核，"
             f"此版其中 {s['resolved']} 次给出操作、{s['resolvedByClosing']} 次转收尾，另有 {s['newHandoffs']} 个新增复核点。",
             "", "旧路线、购买权重和预留费用已移除。每次改选后，后续画面仍以原局已发生的情况为准。"
             "买入与确认合计为一个决策点，计数不表示鼠标点击次数。无商店样本的回合不计成功或失败。",
             "", "| 回合 | 商店样本 | 买 | 刷 | 升 | 锁 | 指令 | 调入 | 收尾 | 复核 | 原局战后界面 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for row in rounds:
        st = row["shop"]
        values = [f"R{row['round']}", st["samples"] or "—"]
        values += [st["new"].get(k,0) if st["samples"] else "—" for k in
                   ("buy", "roll", "upgrade", "freeze", "skill", "deploySource", "close", "review")]
        lines.append("| " + " | ".join(map(str, [*values, row["after"] or "—"])) + " |")
    if report.get("recoveryMode"):
        lines[0]="# N20 识别纠错回放"
        lines += ["","## 同一批商店节点的复读结果",""]
        base=report.get("beforeRecovery")
        if base:
            lines += [f"上版 P0 需要复核 {base['new'].get('review',0)} 次，本次需要复核 {s['new'].get('review',0)} 次。"
                      f"本次对 {s['rereads']} 处冲突重读，恢复 {s['restored']} 处。",""]
        lines += ["仅接受同一条命令停止时的末帧。历史留图支持重新判断，实机仍需在操作前重取两帧。"
                  "原日志的扣款、购买和冻结回执单独校验。","",
                  "| 编号 | 回合 | 复读依据 | 下一步 |","|---|---|---|---|"]
        labels=dict(buy="买入",roll="刷新",freeze="冻结",close="收尾排阵",review="仍需复核")
        for row in report["rows"]:
            item=row.get("recovery")
            if not item:
                continue
            why="、".join([*item["reasons"]]+([item["why"]] if item.get("why") else []))
            action=row["new"]
            label=labels.get(action["op"],action["op"])+(action.get("name") or "")
            lines.append(f"| {row['index']} | R{row['round']} | {why} | {label} |")
    lines += ["", "## 仍需复核的商店画面", "", "| 编号 | 回合 | 金 | 目标 | 原因 |",
              "|---|---|---:|---|---|"]
    for row in report["rows"]:
        a = row["new"]
        if a["op"] == "review":
            lines.append(f"| {row['index']} | R{row['round']} | {row['coins']} | {a.get('name') or '—'} | {a['why']} |")
    tail = [f"R{row['round']} 第 {row['index']} 点" for row in report["rows"] if row["fundsBeforeReady"]]
    lines += ["", f"另有 {len(tail)} 个收尾或锁店点尚有余款或免费刷新。若后续未处理，准备前仍会停下。"
              + ("对应" + "、".join(tail) + "。" if tail else ""),
              "", f"同一批次内已有 {s['afterDivergence']} 个样本出现在首次改选之后。"
              f"本机单次商店评分中位数为 {s['medianDecisionMs']} 毫秒，包含校验和评分，"
              "不含 OCR、点击、二次确认、调位和战斗。"]
    t = report["transactions"]
    matched = t["aligned"]
    count = sum(matched["attempted"].values())
    proven = sum(matched["accepted"].values())
    lines += ["", "## 与新建议一致的历史操作", "",
              f"本次建议的 {s['nextInputs']} 笔动作中，有 {count} 笔与原局同一节点的操作一致。"
              f"用新建议重验原回执，通过 {proven} 笔，另 {count-proven} 笔仍缺确认。"
              f"改选的 {s['nextInputs']-count} 笔没有对应的实机回执。"]
    if matched["problems"]:
        lines += ["", "当时若执行相同动作，仍需现场核实以下结果。", ""]
        for bad in matched["problems"]:
            lines.append(f"- R{bad['round']} 第 {bad['index']} 点，{bad['name'] or bad['op']}，{bad['why']}。")
            extra=bad.get("supplement")
            if extra:
                status="补验通过" if extra["committed"] else "仅有画面佐证"
                lines.append(f"  {status}。{extra['why']}。留图 `{extra['image']}`。")
    lines += ["", "## 原交易回执校验", "",
              f"原局共 {sum(t['attempted'].values())} 笔历史动作，"
              f"其中 {sum(t['accepted'].values())} 笔可通过新版状态校验。"
              "仅校验原动作，未以旧回执证明改选后的操作能成功。", "",
              "| 编号 | 回合 | 原动作 | 需要现场重读或复核 |", "|---|---|---|---|"]
    for row in t["problems"]:
        lines.append(f"| {row['index']} | R{row['round']} | {row['name'] or row['op']} | {row['why']} |")
    if report["observations"]:
        lines += ["", "## 战斗后画面", "",
                  "Maa 静态 OCR 读取原截图。观战末帧与新回合入口属于不同阶段。"
                  "下表只列单张入口图可见的高置信度数字，实机仍要两张独立休整画面一致才能更新。"
                  "悬赏仅在有前一回合完整名单时试算。", "",
                  "| 时点 | 界面 | 可见层数或选项 | 处理 |", "|---|---|---|---|"]
        for snap in report["observations"]:
            a = snap.get("decision",{})
            label = snap["screen"]
            obs = snap["observation"]
            shown = "、".join(snap.get("names",[])) or "、".join(k+str(v) for k,v in obs.get("layers",{}).items())
            result = a.get("why","缺少收尾名单") if label == "bounty" else "—"
            if "geometry" in snap:
                result = "占格及部署余量吻合" if snap["geometry"]["matches"] else "占格或余量需复核"
            if a.get("op") == "bounty":
                result = "建议选" + a["name"]
            elif label == "result":
                result = f"原局{obs.get('outcome','')}，通过 {obs.get('passed','未知')} 轮"
            elif label == "secretShop":
                result = "机密商店免费三选一，需复核"
            lines.append(f"| R{snap['after']} 后 | {label} | {shown or '—'} | {result} |")
    lines += ["", "## 收尾阵容", ""]
    if not report["formations"]:
        lines.append("没有逐轮实名收尾快照，跳过站位复算。未将购买清单或中途快照当作回合末阵容。")
    else:
        lines += ["按原局收尾时的持牌计算新阵型。仅在假设所有移动和朝向都成功时评估战前检查。"
                  "实机必须另核验每次拖动和准备画面。", "",
                  "| 回合 | 计划移动 | 调位前 | 假设完全落位后 | 需要关注 |", "|---|---:|---|---|---|"]
        for row in report["formations"]:
            choice = row.get("projectedReady", row["action"])
            note = "、".join(row.get("cautions", []))
            if choice["op"] != "ready":
                note += " " + choice["why"]
            strategy = "可尝试" if row["action"]["op"] == "place" else row["action"]["why"]
            if row["action"].get("checkCopies"):
                strategy="脚本先读详情，核验通过再调位"
            lines.append(f"| R{row['round']} | {row.get('moves')} | {strategy} | {'通过' if choice['op']=='ready' else '复核'} | {note.strip() or '—'} |")
    identities=[(x["round"],item) for x in report["formations"] for item in x.get("identity",[])]
    if identities:
        lines += ["", "## 同名干员身份", "",
                  "旧记录没有逐格双帧详情。用战前两张图独立比较同名起点的角标、模型暗部亮度和色差。"
                  "色差仅作辅助检查，不能替代姓名、等级、生命上限、攻防和装备核验，不能据此认定拖动成功。","",
                  "| 回合 | 干员 | 同名位置的画面对照 | 详情核验 |","|---|---|---|---|"]
        for r,item in identities:
            status=("两图与记录一致，金卡位置 " + "、".join(item["frames"][0]["gold"])
                    if item["consistent"] else item.get("why","画面不符"))
            lines.append(f"| R{r} | {item['name']} | {status} | 待实机 |")
    return "\n".join(lines) + "\n"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    cli.add_argument("--vision", action="store_true", help="用 Maa 静态 OCR 抽查留图，不连接游戏")
    cli.add_argument("--recover", action="store_true", help="用同批留图复读冲突，单列同名副本核验，另存报告")
    cli.add_argument("--out", type=Path, help="写入离线报告的目录，省略只打印统计")
    args = cli.parse_args()
    result = analyze(args.directory, vision=args.vision, recover=args.recover)
    if args.out:
        stem="P0识别纠错回放" if args.recover else "P0纯评分回放"
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / (stem+".json")).write_text(json.dumps(result, ensure_ascii=False, indent=2,
                                               allow_nan=False), encoding="utf-8")
        (args.out / (stem+".md")).write_text(markdown(result), encoding="utf-8")
    print(json.dumps(dict(result["stats"], audit=result["audit"]), ensure_ascii=False))


if __name__ == "__main__":
    main()
