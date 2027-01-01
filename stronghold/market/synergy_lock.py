"""末店保留可用的灵巧组合或投资人。只计算候选，不操作冻结开关。"""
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


def investor_lock_context(q, pool):
    """留牌可以看未来五本的余池，绝不把未来的投资人当作本轮可买。"""
    from stronghold.core.board import RULES
    from stronghold.market.market_guards import INVESTORS, investment
    from stronghold.market.recruit_gear import PHONE, PAGER, odds
    from stronghold.market.yan_trade import yan_line
    from stronghold.strategy.miracle import fee
    from stronghold.strategy.operator_traits import equipment_names

    s = q.s
    r, level = s["round"], s["level"]
    if (q.danger or not 5 <= r <= 12 or level < 3 or s.get("route") == "关闭"
            or s.get("target") or s.get("targets") or not s.get("autoFreeze", True)
            or s.get("benchFull") or s.get("remainingSeconds", 99) <= 2):
        return
    inv = investment(s)
    need = inv["need"]
    if (need not in (1, 2) or len(q.bench) + need + 1 > RULES["maxDeck"]
            or (need == 2 and r > 9)):
        return
    # 第三人能赶上仇白、诗怀雅、奇迹返款或碰六拿球，才牺牲下轮自然商店。
    yan = yan_line(q) and ("炎" in q.active or q.held["风絮"] or q.held["赤刃明霄陈"])
    miracle = s.get("strategy") in ("奇迹", "miracle") or "奇迹" in q.primary_goals
    rewards = q.five and q.five["seek"] and s.get("transferTargets") != {}
    if not (yan or miracle or rewards):
        return
    missing = INVESTORS.difference(inv["names"], getattr(q, "noRecruit", ()))
    pool_names = sorted(n for n in missing if (c := pool.cards.get(n)) and not c.banned
                        and c.remaining and c.tier <= max(level, 5))
    if len(pool_names) < need:
        return
    # 三四本能留早期投资人，但还需留够上五、找第三名、兑现收益的时间。
    needs_five = sum(pool.cards[n].tier <= level for n in pool_names) < need
    if needs_five and r + 5 - level > 10:
        return
    gear = sorted(set(equipment_names(s.get("inventory"))) & {PHONE, PAGER})
    cards = {}
    for n in pool_names:
        c = pool.cards[n]
        if c.tier > level:
            continue
        cost = fee(n, c.price, q.layers.get("远见", 0))
        if need == 2 and cost > 3 and n != "老鲤":
            continue
        # 道具已有且本等级能保证招到同名时，不重复锁店。人事部仍需另付购牌费。
        alternative = next(((g, carrier) for g in gear for carrier in sorted(q.held)
                            if (odds(pool, carrier, g, n) or {}).get("certain")), None)
        cards[n] = dict(cost=cost, alternative=alternative)
    if cards:
        return dict(need=need, cards=cards, held=inv["names"], needsFive=needs_five)


def investor_lock(ctx, store, cash, *, ending=False, disabled=()):
    """普通单卡不抢当前仍可买的牌。无保底替代才建议自动冻结。"""
    if not ctx:
        return
    choices = []
    for slot, n in enumerate(store, 1):
        card = ctx["cards"].get(n)
        if not card or n in disabled or (cash >= card["cost"] and not ending):
            continue
        choices.append((not card["alternative"], n == "老鲤", -card["cost"], -slot, n))
    if not choices:
        return
    _, _, _, neg_slot, name = max(choices)
    card = ctx["cards"][name]
    gain = "可开三投资人" if ctx["need"] == 1 else "仍差一名不同投资人"
    if ctx["needsFive"]:
        gain += "，要上五本找第三名"
    why = f"已有{'、'.join(ctx['held'])}，下轮{card['cost']}金拿{name}后{gain}"
    if card["alternative"]:
        gear, carrier = card["alternative"]
        return dict(op="review", name=name, slot=-neg_slot, cost=card["cost"],
                    why=f"{why}。当前{gear}给{carrier}可定向拿{name}，若要留道具再冻结整店")
    return dict(op="freeze", name=name, slot=-neg_slot, cost=card["cost"],
                why=f"{why}，冻结整店留{name}")
