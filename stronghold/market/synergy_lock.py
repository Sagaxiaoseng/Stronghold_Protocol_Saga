"""末店保留能实际组成两人灵巧的组合。只计算候选，不操作冻结开关。"""
from itertools import combinations

from stronghold.strategy.operator_traits import affiliations, member_bonds
from stronghold.strategy.stack_plan import AGILITY


def lock_context(q, pool):
    """持牌改变后重建。BP 灰标只筛部分牌，能否发出以实际卡池为准。"""
    s = q.s
    if (s["round"] > 8 or q.limit < 2 or "灵巧" in q.active
            or s.get("target") or s.get("targets") or not s.get("autoFreeze", True)):
        return
    members = {u["name"] for u in q.roster
               if not u.get("benchOnly") and "灵巧" in member_bonds(u)}
    if len(members) >= 2:
        return  # 已经能靠换位点亮，不必多买一人
    present = {u["name"] for u in q.field if "灵巧" in member_bonds(u)}
    room = q.limit - len(q.field) - len(members - present)
    cards = {}
    for name, card in pool.cards.items():
        if (name in members or not card.remaining or card.tier > s["level"]
                or "灵巧" not in affiliations(name)):
            continue
        row = q.next_copy(name)
        if (row.get("excluded") or row.get("defer") or row["breaks"]
                or row["use"] == "整备区" or row["replace"] in members
                or {"减少前排", "失去唯一治疗", "失去唯一对空"}.intersection(row["reasons"])):
            continue
        # 缺两人时不能把两个候选都假定替换同一个在场干员。
        if room < 2 - len(members) and not (present and row["replace"]):
            continue
        cards[name] = dict(cost=card.price, score=row["buyScore"])
    if len(cards) >= 2 - len(members):
        return dict(held=sorted(members), cards=cards, early=s["round"] <= 4,
                    focused="灵巧" in q.focus.need or q.layers.get("灵巧", 0) > 0)


def agility_lock(ctx, store, cash, *, ending=False, disabled=()):
    """商店传槽位顺序下的名称。只在收尾或预算不足时保留有用组合。"""
    if not ctx:
        return
    cards, held = ctx["cards"], ctx["held"]
    slots = {n:i for i,n in enumerate(store, 1) if n in cards and n not in disabled}
    best = None
    for buy in combinations(slots, 2 - len(held)):
        cost = sum(cards[n]["cost"] for n in buy)
        if not ending and cost <= cash:
            continue
        members = [*held, *buy]
        # 前四轮给能持续叠层的成员留位置。之后优先现有目标和单卡本身有用的组合。
        growth = sum(n in AGILITY for n in members)
        if not (ctx["focused"] or (ctx["early"] and (growth or held or "霜叶" in buy))
                or any(cards[n]["score"] >= 50 for n in buy)):
            continue
        # 同一店有多种配法，按可上场的边际分、持续叠层和总费用排序。
        value = sum(cards[n]["score"] for n in buy) + 8 * growth - 3 * cost
        if best is None or value > best[0]:
            best = value, buy, cost, members
    if best:
        _, buy, cost, members = best
        name = max(buy, key=lambda n:cards[n]["score"])
        why = f"冻结整店，保留{'、'.join(buy)}。共需{cost}金，{'、'.join(members)}上场后可开灵巧"
        return dict(op="freeze", name=name, slot=slots[name], members=members, cost=cost, why=why)
