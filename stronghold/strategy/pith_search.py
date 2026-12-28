"""Pith 灵巧阿戈尔的克莱门莎获取率。离线重算，每次拿牌后传入最新 state。

    from stronghold.strategy.pith_search import search, example
    report = search(example(), budgets=(12, 24), reserve=4)

示例只沿用最近一局的 BP 与升本价格，改带莫菲丝。阵容是设定的快照，
不声称真实发到了两对。所有概率是给定余池模型和指定行动的条件概率。
"""
from collections import Counter
from functools import lru_cache

from stronghold.core import shop
from stronghold.market.economy import REWARD, pool_hit
from stronghold.market.recruit_gear import PHONE, PAGER, HR, candidates, odds, distinct_hit
from stronghold.strategy.miracle import market, count_held, fee
from stronghold.strategy.operator_traits import affiliations, equipment_names
from stronghold.strategy.ratings import activated, counts

TARGET = "克莱门莎"
PITH = "盟约·辅助干员"


def example():
    field = [PITH, "斯卡蒂", "水月", "仇白", "卡达", "陨星", "华法琳", "深巡"]
    bench = ["水月", "深巡"]
    return dict(mode="个人20", round=12, level=5, coins=12, free=0, upgradeCost=10,
                bans="谢拉格 叙拉古 卡西米尔 伊比利亚 莱塔尼亚 坚守 奇迹 突袭 不屈 聚合".split(),
                custom={"莫菲丝": 5}, layers={},
                roster=[dict(name=n, pos=[i%4+1, i//4+1] if i < len(field) else None)
                        for i,n in enumerate(field+bench)])


def _pairs(pool, state):
    # 精锐占若干份余池，不能拆回初始对子。策略赠卡不在普通商店中。
    plain = Counter(u["name"] for u in state["roster"] if not u.get("elite"))
    return {n: fee(n,c.price,state["layers"].get("远见",0))
            for n,c in pool.cards.items()
            if c.tier<=5 and c.remaining and plain[n]==(shop.PRESET.get(n,{}).get("upgradeCopies") or 3)-1}


def _first_merge(pool, pairs, cash, free):
    """只碰第一组已有对子。每剩一金，重算还买得起哪些尾张的并集。"""
    @lru_cache(None)
    def chance(left):
        return pool_hit(pool, 5, [n for n,cost in pairs.items() if cost<=left])
    miss = 1.
    if free:
        miss = 1-shop.expenses(chance(cash),0,free,0,pool.rebate)["budgetBuy"]
    for paid in range(shop.PAY,cash+1,shop.PAY):
        # 一次付费及其引起的全部免费连刷，购买价始终由当前余额覆盖。
        miss *= 1-shop.expenses(chance(cash-paid),shop.PAY,0,0,pool.rebate)["budgetBuy"]
    return 1-miss


def _recruit(pool, roster, target):
    # 直接查原生第一盟约，不能将调和享受的核心效果当成转职。
    result = {}
    for n in sorted({u["name"] for u in roster}):
        if not affiliations(n):
            continue
        bond = affiliations(n)[0]
        if bond not in affiliations(target) and n!=PITH:
            continue
        labels = {}
        for item in (PHONE,PAGER,HR):
            cards = candidates(pool,n,item)
            info = odds(pool,n,item,target)
            price = shop.GEAR[item]["basePrice"]
            labels[item] = dict(candidates=cards, cost=price, stock=pool.gear.get(item,0),
                                chance=info["chance"] if info else 0.,
                                allSlots=info["allSlots"] if info else 0.)
            if item==PHONE:
                gold = odds(pool,n,item,target,upgraded=True)
                labels[item]["upgraded"] = gold["chance"] if gold else 0.
        result[n] = dict(firstBond=bond, gear=labels)
    return result


def _six(pool, probability, recruit, free, reserve, state):
    """普通刷新优先买目标，未命中时比较直刷和买一次招募装备。"""
    price = pool.target(TARGET).price
    keep = max(price,reserve)
    other = keep-price
    all_equipment = sum(pool.gear.values())
    stock = len(equipment_names(state.get("inventory")))
    enabled = stock < shop.STATIC["maxInventory"]
    alternatives = []
    for item in (PHONE, PAGER, HR):
        carriers = [(v["gear"][item]["chance"],n) for n,v in recruit.items()]
        chance, _ = max(carriers,default=(0,None))
        if chance and enabled and pool.gear.get(item,0):
            cost = shop.GEAR[item]["basePrice"]
            alternatives.append((pool.gear[item]/all_equipment,cost,chance,item==HR))
    @lru_cache(None)
    def direct(cash, rolls):
        if cash < keep:
            return 0.
        return shop.expenses(probability,cash,rolls,keep,pool.rebate)["budgetBuy"]
    @lru_cache(None)
    def combined(cash, rolls):
        if not alternatives or not probability:
            return direct(cash,rolls)
        # 预留尾款。只有确认本店的电话/寻呼直接给牌，才允许把这部分用于招募。
        left = cash-(0 if rolls else shop.PAY)
        if left < keep:
            return 0.
        if pool.rebate==1:
            return direct(cash,rolls)
        more = max(0,rolls-1)
        again = 0 if more else pool.rebate
        base = combined(left,more)
        offers = []
        for frequency, cost, p, buy in alternatives:
            if left-cost < (keep if buy else other):
                continue
            # 招募未中后停止买装备，只继续普通店；忽略副产物及其卖价。
            tail = (1-again)*direct(left-cost,more) + again*direct(left-cost,1)
            offers.append((frequency,p+(1-p)*tail))
        # 最后一次免费刷新返还时会回到同一状态。按招募成功率排序，
        # 枚举接受前 k 种装备的策略，直接解一次线性方程得到循环值。
        best = 0.
        taken = gain = 0.
        for freq, value in [(0.,0.)]+sorted(offers,key=lambda x:-x[1]):
            taken += freq
            gain += freq*value
            loop = (1-probability)*(1-taken)
            best = max(best,(probability+(1-probability)*gain+loop*(1-again)*base)/(1-loop*again))
        return best

    def run(cash):
        # 逐次填充失败状态，避免预算大时递归层数随预算增长。
        if alternatives and probability and pool.rebate<1:
            for left in range(keep,cash+1):
                combined(left,0)
            for left_free in range(1,free):
                combined(cash,left_free)
        return dict(wallet=cash, paidRolls=max(0,(cash-keep)//shop.PAY),
                    direct=direct(cash,free), withOneRecruit=combined(cash,free))
    return run


def search(state, *, budgets=(12,24), reserve=4):
    """预算是各自场景的总金数，非免费店数量。reserve 含买克莱门莎所需 4 金。"""
    if state["level"] not in (5,6):
        raise ValueError("请传入五本或六本快照")
    reserve = shop.whole(reserve,"预留资金")
    free = shop.whole(state.get("free",0),"免费刷新次数")
    s = dict(state,layers=state.get("layers",{}))
    if "active" not in s:
        s["active"] = activated(counts(s["roster"]))
    # 不将场上的策略干员错误扣进普通卡池。
    own = count_held([u for u in s["roster"] if u["name"] in shop.PRESET or u["name"] in shop.CUSTOM])
    pool = market(dict(s,level=6),own=own)
    target = pool.target(TARGET)
    six = pool.quote(TARGET,0)
    cards = {n:c.remaining for n,c in pool.cards.items() if c.tier==6 and c.remaining}
    hits = target.remaining
    merge = shop.at_least_one(pool.counts[5],hits,REWARD["choices"])
    by_name = distinct_hit(tuple(sorted(v for n,v in cards.items() if n!=TARGET)),hits,
                           REWARD["choices"])
    pairs = _pairs(pool,s)
    carriers = _recruit(pool,s["roster"],TARGET)
    run = _six(pool,six["chance"],carriers,free,reserve,s)
    up = 0 if s["level"]==6 else s.get("upgradeCost")
    if up is not None:
        up = shop.whole(up,"升六价格")
    available = not s.get("benchFull") and sum(not (u.get("pos") or u.get("deploy"))
                                              for u in s["roster"])<shop.STATIC["maxDeck"]
    rows = []
    for value in budgets:
        cash = shop.whole(value,"预算")
        row = dict(budget=cash, alreadySix=run(cash))
        if up is not None:
            row["fromCurrent"] = run(max(0,cash-up))
        if s["level"]==5:
            attempt = _first_merge(pool,pairs,cash-max(0,reserve-target.price),free)
            row["stayFive"] = dict(firstTriple=attempt, viaTriple=attempt*merge,
                                   distinctVariant=attempt*by_name)
        rows.append(row)
    return dict(target=TARGET,banned=target.banned,remaining=hits,owned=target.own,
                benchAvailable=available, inventoryByTier=list(pool.counts),
                sixPool=cards,slots=six["slots"],chance=six["chance"],guarantee=pool.guarantee,
                rebate=pool.rebate, free=free,upgradeCost=up, reserve=reserve,
                pairs=pairs, perTriple=merge, distinctVariant=by_name, carriers=carriers, rows=rows,
                fiveCarriers=_recruit(market(dict(s,level=5),own=own),s["roster"],TARGET),
                assumptions=[
                    "均为再拿一张的条件概率，要求有整备空位。按当前余池同店不放回，跨店未购归还；未计首店、锁店、跨轮白送、出售和未来层数变化。",
                    "已到六本与从当前本升级后分列，未填升级费时省略后者。预算相互独立，预留含目标价，三连与电话直接给牌可动用这部分。",
                    "五本只追现有普通对子，按本次剩余金额筛掉买不起的尾张，首次合成即止。三选一按六阶余量抽三张，另列按不同名抽取的情景，两种均非官方概率。",
                    "招募单件命中率以已拿到该装备且持有指定载体为条件。电话排本人，寻呼抽至多三个不同名字，人事部按一格优先与全格优先分列。",
                    "联合概率在普通刷新未中时可买一次随机出现的招募装备，假设装备独立按剩余张数抽、人事只算一个优先位且另付卡价。忽略失败副产物、其对余池影响和特殊刷新返刷。"
                ])
