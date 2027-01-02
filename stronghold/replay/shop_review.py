"""逐店回放 Pilot 已验证的双帧决策。只读记录，每笔都从当时状态开始，不模拟后续发牌。"""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

from stronghold.autonomous.controller import choose
from stronghold.autonomous.game_state import GameState
from stronghold.market.roll_policy import names
from stronghold.strategy.operator_traits import sale_refund


def _records(path):
    with path.open(encoding="utf-8-sig") as file:
        for line in file:
            if line.strip():
                yield json.loads(line)


def _key(action):
    return tuple(action.get(k) for k in ("op", "name", "slot", "cost"))


def _sold(action):
    sale = action.get("spaceSale") or {}
    return [sale["uid"], *sale.get("remainingSales", ())] if sale else []


def _frames(state, action, entry, sales):
    """卖人后才记录店面时，仅在原人、槽位、目标、退款和两帧都一致时还原余额。"""
    frames = [dict(entry[k], free=state["free"], upgradeCost=state.get("upgradeCost"))
              for k in ("first", "obs")]
    if any(names(f["store"]) != names(state["store"]) or f["round"] != state["round"] for f in frames):
        raise ValueError("计划与双帧不是同一店")
    if all(f["coins"] == state["coins"] for f in frames):
        return frames, "原店面双帧"
    roster = {u["uid"]: u for u in state["roster"]}
    ids = _sold(action)
    if not ids or ids != [a["uid"] for a in sales] or len(set(ids)) != len(ids):
        raise ValueError("余额发生变化，缺少对应出售回执")
    for sale in sales:
        u = roster.get(sale["uid"])
        if (sale.get("verified") is not True or not u or u.get("pos") or u.get("slot") != sale.get("slot")
                or u["name"] != sale["sold"] or sale.get("forBuy") != action["name"]
                or sale_refund(u) != sale.get("refund")):
            raise ValueError("原出售人、位置、售价或交易目标不符")
    refund = sum(a["refund"] for a in sales)
    if any(f["coins"] - refund != state["coins"] for f in frames):
        raise ValueError("退款与两帧余额不符")
    return [dict(f, coins=state["coins"]) for f in frames], f"按已确认出售回执还原售前余额，扣回{refund}金"


def checkpoints(folder):
    """只支持一笔计划对应一笔店面回执的记录。拒绝错位配对或截断记录。"""
    log, sales = [], defaultdict(list)
    for row in _records(folder / "rolls.jsonl"):
        if "decision" in row:
            log.append(row)
        if row.get("sold"):
            sales[row["id"]].append(row)
    history = [r for r in _records(folder / "solo" / "decisions.jsonl")
               if r["action"]["op"] in ("buy", "roll", "freeze")]
    if not history or len(log) != len(history) or len({e["id"] for e in log}) != len(log):
        raise ValueError("单步商店决策与双帧记录数量不符、重复或为空")
    for original, entry in zip(history, log):
        key = entry["id"]
        old = original["action"]
        if (Path(key).name != key or original.get("status") != "verified"
                or _key(old) != _key(entry["decision"])):
            raise ValueError(f"{key} 原操作未核实或配对不一致")
        state = json.loads((folder / "计划" / f"{key}.json").read_text(encoding="utf-8-sig"))["state"]
        if original["round"] != state["round"]:
            raise ValueError(f"{key} 回合不符")
        frames, note = _frames(state, old, entry, sales[key])
        game = GameState.start(state)
        game.turn["dry"] = original["dry"]
        yield key, original, game, frames, note


def compare(folder):
    for key, origin, game, frames, note in checkpoints(folder):
        state = game.data
        choice = choose(game, frames)
        old, new = origin["action"], choice.action
        same = (_key(old) == _key(new) and _sold(old) == _sold(new)
                and bool(old.get("cycle")) == bool(new.get("cycle"))
                and old.get("promotion") == new.get("promotion"))
        yield key, origin, game, frames, note, choice, same


def _details(action, roster):
    op = {"buy":"买", "freeze":"锁", "roll":"刷", "review":"复核", "close":"收店"}
    sale = "、".join(roster[i] for i in _sold(action))
    return [op.get(action["op"], action["op"]), action.get("name"), action.get("slot"),
            action.get("cost"), sale, "是" if action.get("promotion") else "", action.get("net")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path, help="含计划、rolls.jsonl 和 solo 的实战记录目录")
    parser.add_argument("--csv", type=Path, help="另存逐店对照表，不覆盖已有文件")
    args = parser.parse_args()
    rows = []
    stats = Counter()
    for key, origin, game, frames, note, choice, same in compare(args.session):
        state = game.data
        roster = {u["uid"]: u["name"] for u in state["roster"]}
        old, new = origin["action"], choice.action
        a, b = _details(old, roster), _details(new, roster)
        stats["相同" if same else "变化"] += 1
        if not same:
            print(f"R{state['round']} #{origin['revision']}  {a[0]}{a[1] or ''} → {b[0]}{b[1] or ''}")
        rows.append([state["round"], origin["revision"], key, state["coins"], state["free"],
                     "、".join(names(frames[1]["store"])), *a, *b, "相同" if same else "变化",
                     note, new.get("why"), (new.get("soloSwap") or {}).get("out")])
    if args.csv:
        fields = ["操作","目标","店面槽位","支出","先卖","合成","净分"]
        with args.csv.open("x", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["回合","序号","计划","金币","免费刷新","商品顺序",
                             *(p+k for p in ("原","新") for k in fields),
                             "动作比较","双帧来源","重算理由","拟换下的独行"])
            writer.writerows(rows)
    print(f"逐店独立回放 {len(rows)} 笔，动作相同 {stats['相同']}，变化 {stats['变化']}")


if __name__ == "__main__":
    main()
