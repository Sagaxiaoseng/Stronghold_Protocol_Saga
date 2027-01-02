"""备战期的单步经济决策。比较普通店目标、合成和装备，行动后必须重新读盘。"""
from collections import Counter
from math import comb

from stronghold.core.board import OPS, RULES, shop
from stronghold.strategy.miracle import MEMBERS, fee, market, offer_name
from stronghold.strategy.miracle_opening import FUND, opening, fund_opening
from stronghold.strategy.ratings import Ratings, OPENING, role
from stronghold.strategy.operator_traits import member_bonds, equipment_names
from stronghold.market.yan_trade import QIU, SWIRE, yan_line, investor_plan, investor_window, investor_pick, swire_first
from stronghold.strategy.roster_value import REPEATS, IBERIA_MEDICS, iberia_five, mech_healing
from stronghold.market.market_plan import comparison
from stronghold.market import fund_plan, yan_four, victoria as victoria_market
from stronghold.strategy import courtyard
from stronghold.market.synergy_lock import agility_lock, lock_context, investor_lock_context, investor_lock
from stronghold.market.offer_value import gear_score, value, GOLD, trade_value
from stronghold.strategy.lineup_value import hire_trade, copy_target, pending_hire
from stronghold.strategy.operator_traits import sale_refund
from stronghold.strategy.opening_roster import with_opening
from stronghold.strategy.team_routes import with_plan
from stronghold.strategy.finishers import main_plan, COURTYARD, CHEN, BLAZE, ALIASES, QIU_RATIO, qiu_fallback
from stronghold.strategy.stack_plan import stack_plan, AGILITY
from stronghold.market.market_guards import vision_guard, sixth_cost, before_merge, MUE, sale_units
from stronghold.market.recruit_gear import inventory_plan, describe, recruit_available, brief_offer
from stronghold.market.sale_value import sale_values, group_loss, trade, sale_warning, check_sell_plan

DOG, WARF, CLOUD = "承曦格雷伊", "华法琳", "云迹"
MIMIC, TOY, ARM = "拟态物质", "见钱眼开玩偶", "双模机械臂"
REWARD = shop.RULES["refresh"]["eliteReward"]
IBERIA = "伊比利亚"
IBERIA_STACK = ("旅骨","海沫")
MEDIC = "阿米娅（医疗）"


def iberia_line(q):
    return (IBERIA in q.primary_goals and q.s.get("route")!="关闭"
            and q.s.get("strategy") not in ("奇迹","miracle"))


def price(pool, name, vision):
    return fee(name, pool.cards[name].price, vision)


def pool_hit(pool, level, names):
    """同店无放回。保底先从本阶取一张，仅在未中时对其余栏位求并集。"""
    n = sum(pool.counts[:level])
    size = min(n, pool.rows[level-1]["charChessCount"])
    by_tier = Counter()
    for name in set(names):
        card = pool.cards[name]
        if card.tier <= level:
            by_tier[card.tier] += card.remaining
    k = sum(by_tier.values())
    if not k or not size:
        return 0.
    if not pool.guarantee or not pool.counts[level-1]:
        return shop.at_least_one(n,k,size)
    locked = by_tier[level]/pool.counts[level-1]
    if locked == 1:
        return 1.
    return locked + (1-locked)*shop.at_least_one(n-1,k,size-1)


def roll_buy(pool, level, names, wallet, free=0, vision=0):
    """不同买价共用同一钱包。只在没中时继续，未买牌归池，不变卖干员。"""
    free = shop.whole(free,"免费次数")
    wallet = shop.whole(wallet,"刷新及购买预算")
    costs = {n:price(pool,n,vision) for n in names if pool.cards[n].tier<=level and pool.cards[n].remaining}
    # 按可负担集合变化分段。一次付费未中后，所有连续返刷也未中的条件概率为 q(1-r)/(1-qr)。
    miss = 1.
    for low in sorted(set(costs.values())):
        if wallet < low:
            break
        high = min((v for v in costs.values() if v>low), default=wallet+1)
        paid = (wallet-low)//shop.PAY - max(0,(wallet-high)//shop.PAY)
        if not paid and not (free and wallet<high):
            continue
        p = pool_hit(pool,level,[n for n,c in costs.items() if c<=low])
        if not p:
            continue
        q = 1-p
        tail = (1-pool.rebate)/(1-q*pool.rebate)
        if wallet < high and free:
            miss *= q**free * tail
        miss *= (q*tail)**paid
    return 1-miss


def pairs(roster):
    # 精锐会占池，但不能拆成三张初始卡用拟态。指令赠卡按画面上的初始卡张数判定。
    plain = Counter(u["name"] for u in roster if not u.get("elite"))
    return [n for n,k in plain.items() if k == (OPS[n].get("upgradeCopies") or 3)-1]


def finish_odds(pool, name, need, wallet, *, natural=1, vision=0):
    """只追一名干员的普通店基线。每买一张同时扣减该干员与总库存，可同店买多张。"""
    if pool.guarantee or pool.rebate:
        raise ValueError("该对照只适用于无保底、无奇迹返刷的普通商店")
    card = pool.target(name)
    need = shop.whole(need,"尚缺张数",1)
    cash = shop.whole(wallet,"资金")-need*price(pool,card.name,vision)
    if cash < 0 or card.remaining<need or card.tier>pool.level:
        return 0.
    shops = shop.whole(natural,"自然新店数") + cash//shop.PAY
    total, slots = sum(pool.counts[:pool.level]), pool.rows[pool.level-1]["charChessCount"]
    # 只跟踪还没凑齐的路径。达到目标的分支从下一次迭代中移除。
    misses = {0:1.}
    for _ in range(shops):
        left = Counter()
        for bought, p in misses.items():
            n, k = total-bought, card.remaining-bought
            size = min(slots,n)
            for j in range(min(size+1,need-bought)):
                left[bought+j] += p * (comb(k,j)*comb(n-k,size-j)/comb(n,size))
        misses = left
    return max(0.,1-sum(misses.values()))


def routes(s, pool, targets, reserve=0):
    """首个升级价只读画面。同轮继续升级先按新等级原价试算，下一步重读。"""
    r, level, cash = s["round"], s["level"], s["coins"]
    free, vision = s.get("free",0), s["layers"].get("远见",0)
    pair = pairs(s["roster"])
    six = {n for n,c in pool.cards.items() if c.tier==6 and c.remaining}
    goals = set(targets)
    rows, spend = [], 0
    for lv in range(level,7):
        if lv > level:
            cost = s.get("upgradeCost") if lv==level+1 else pool.rows[lv-2]["initialUpgradePrice"]
            if cost is None:
                break
            spend += shop.whole(cost,"升级费用")
        wallet = cash-spend-reserve
        if wallet < 0:
            break
        def buy(names):
            return roll_buy(pool,lv,names,wallet,free,vision)
        can_reward = bool(six) and lv+REWARD["extraTier"]>=6
        access = (six if lv==6 else set()) | (set(pair) if can_reward else set())
        rows.append(dict(level=lv, upgrade=spend, wallet=wallet, reserve=reserve,
                         single=pool_hit(pool,lv,goals), buy=buy(goals), complete=buy(pair),
                         sixAccess=buy(access), sixDirect=buy(six), sixSeen=pool_hit(pool,lv,six),
                         pool=sum(pool.counts[:lv]), slots=pool.rows[lv-1]["charChessCount"]))
        if r==15 and wallet==0 and not free:
            break
    return rows


def priorities(s, pool, ratings=None):
    """区分指定目标、场上功能和补一名即可点亮的经济盟约。重复干员不重复算人数。"""
    ratings = ratings or Ratings(s,dict(verdict="临界"))
    own, r = pool.own, s["round"]
    focus = ratings.focus
    amounts = Counter(u["name"] for u in s["roster"] if not u.get("elite"))
    wanted, reasons = {}, {}
    def prefer(n, points, why):
        # 所有路径复用 next_copy 对独行替换的可行性检查。
        if n in pool.cards and pool.cards[n].remaining and points>wanted.get(n,0):
            row=ratings.next_copy(n)
            if row.get("defer") or row.get("excluded") or row["lineup"]["filler"] or row.get("checkFit"):
                return
            wanted[n], reasons[n] = points, why
    if ratings.victoria and not s.get("target") and not s.get("targets"):
        for n,c in pool.cards.items():
            if not c.remaining:
                continue
            row=ratings.next_copy(n)
            if row.get("victoria") and row["buyScore"]>=70:
                prefer(n,row["buyScore"],row["victoria"]["reason"])
            elif (row.get("openingPick") or row["strong"] or row["elite"]) and row["buyScore"]>=55:
                prefer(n,row["buyScore"],"、".join(row["reasons"]) or "即时战力或三连")
        return wanted,reasons,sorted(wanted,key=lambda n:(-wanted[n],n))
    fire=yan_line(ratings)
    if fire and 3<=s["level"] and r<=13:
        if not own["风絮"]:
            prefer("风絮",112 if r<=11 else 98,"先把炎的招募叠层做起来")
        if qiu_fallback(ratings) and (not own[QIU] or amounts[QIU]>=2):
            prefer(QIU,100,"补仇白或合首金，保证没有火陈也有人输出")
        if own["风絮"] and r<14:
            for n in ("塞雷娅","伊桑"):
                if n not in pool.cards or not pool.cards[n].remaining:
                    continue
                if n=="塞雷娅":
                    if not own[n] and "炎" in ratings.active:
                        prefer(n,95,"核对站位后复制风絮的招募收益")
                elif hire_trade(ratings,n,price(pool,n,ratings.layers.get("远见",0)),s["coins"]):
                    prefer(n,94,"比较伊桑与卖出后的额外招募，先核对卡池")
    for n in main_plan(ratings.routes).get("finishers",[])[:1]:
        # 找牌目标只统计当前可抽的卡。现货与三连奖励另算，仍保留首张火陈。
        if n==CHEN and n in pool.cards and pool.cards[n].tier>s["level"] and fire and r<=11:
            continue
        if n in pool.cards and (n!=BLAZE or s["level"]>=6):
            profile=ratings.next_copy(n)["lineup"]
            if profile["routePriority"]:
                prefer(n,99,profile["why"])
    if r <= 5:
        for n in (CLOUD,DOG,"蛇屠箱","夏栎","野鬃"):
            if not own[n]:
                prefer(n, 65, "前期补阻挡、输出或叠层")
    if r<=2:
        for n in OPENING:
            if n in pool.cards and pool.cards[n].remaining and ratings.next_copy(n).get("openingPick"):
                prefer(n,115,"前两回合优先拿首张")
    if r<=2 and not ratings.danger:
        for n in AGILITY:
            if n in pool.cards and not own[n] and ratings.next_copy(n)["agilityDelta"]:
                lit="灵巧" in ratings.next_copy(n)["unlocks"]
                prefer(n,98 if lit else 88,"尽早点亮灵巧" if lit else "前两回合留灵巧叠层牌")
    if r <= 12 and not own["车尔尼"]:
        prefer("车尔尼", 68, "补前排和小鼓")
    if r < 15 and amounts[WARF] < 2 and not any(u["name"]==WARF and u.get("elite") for u in s["roster"]):
        save_pair = own[WARF] and r<=12 and s["coins"]>=6
        prefer(WARF, 97 if save_pair or (not own[WARF] and r<=12) else 86,
               "保留第二张，有位置再对准多次开技的核心" if own[WARF] else "叠层核心，优先对准高频开技干员")
    if own[WARF] and r<14 and not fire:
        for n in ("霍尔海雅","空弦","薇薇安娜","云迹","奥尔佳"):
            if n in pool.cards and not own[n] and (ratings.next_copy(n).get("supportPlan") or {}).get("bonus"):
                prefer(n,94,"给华法琳找开技目标")
        if not own[MEDIC] and MEDIC in pool.cards and ratings.next_copy(MEDIC)["lineup"].get("jointSupport"):
            prefer(MEDIC,94,"阿米娅（医疗）协助华法琳给同一目标额外叠层")
    if r<14 and iberia_line(ratings) and not ratings.danger:
        for n in IBERIA_STACK:
            if ratings.plain[n]==ratings.held[n] and n in pool.cards:
                prefer(n,94,"伊比利亚在三四本优先补齐金旅骨、金海沫")
        if ratings.held["蓝毒"]==ratings.plain["蓝毒"]:
            prefer("蓝毒",90,"保留伊比利亚远程输出，核心前核对精准和灵巧覆盖")
    if iberia_five(ratings) or mech_healing(ratings):
        for n in ("空弦","旅骨",*IBERIA_MEDICS):
            if n in pool.cards:
                profile=ratings.next_copy(n)["lineup"]
                if profile["routePriority"]:
                    prefer(n,96,profile["why"])
    if r<14 and not own["空弦"] and (ratings.held["霍尔海雅"] or "精准" in focus.need):
        prefer("空弦",96,"先拿空弦，再评估补精准的收益")
    for n in REPEATS:
        fit=ratings.next_copy(n).get("stackFit") if n in pool.cards else None
        if fit and fit["value"]>=70:
            prefer(n,96,f"{n}有合法叠层位置，预计可上{fit['bodies']}张")
    if 5<=r<=10 and not own["罗比菈塔"]:
        prefer("罗比菈塔",70,"补同排叠层和阻挡")
    if (r < 14 and own[CLOUD] and "奇迹" not in s["active"] and
            (not iberia_line(ratings) or "奇迹" in ratings.primary_goals) and
            (not focus.on or "奇迹" in focus.need or ratings.routes and ratings.routes["applied"])
            and sum(bool(own[n]) for n in MEMBERS["奇迹"]) == 1):
        for n in MEMBERS["奇迹"]:
            if not own[n]:
                prefer(n, 102, "与云迹点亮奇迹，整备区也计人数")
    if focus.on and not (ratings.routes and ratings.routes["applied"]):
        for n,c in pool.cards.items():
            if c.remaining:
                row = ratings.next_copy(n)
                if row["focusDelta"]>0 and not row["breaks"] and row["buyScore"]>=45:
                    prefer(n,83,"、".join(row["reasons"]) or "推进目标盟约")
    elif r >= 6 and not focus.summary and not ratings.routes:
        for n in ("赤刃明霄陈","塞雷娅","夕","缪尔赛思"):
            if not own[n]:
                prefer(n,86,"补主输出、复制或转职")
        if any(own[n] for n in ("截云","仇白","黍","夕","赤刃明霄陈")) or "炎" in s["active"]:
            for n in ("风絮","黍","老鲤"):
                if not own[n] and r < 15:
                    prefer(n,84,"炎阵容可用，先检查上场位置")
    if ratings.five and r<14:
        for n in ratings.five["support"]:
            v=ratings.next_copy(n)
            if v["layers"].get("capExtra") and not v["breaks"]:
                prefer(n,94,"留五本补叠层辅助，按实际受益人重新排位")
    investment=investor_plan(ratings)
    if investment:
        for n in investment["seek"]:
            estimate=ratings.next_copy(n).get("investor")
            if estimate and estimate["score"]>=60:
                prefer(n,min(96,estimate["score"]),estimate["why"])
    for n in pairs(s["roster"]):
        if not ratings.next_copy(n)["lineup"].get("rewardOnly"):
            prefer(n,110,"补齐精锐并领取高一阶奖励" if s["level"]<6 else "补齐精锐并领取六阶奖励")
    specified = s.get("targets") or []
    if isinstance(specified,str):
        specified = [specified]
    if s.get("target"):
        specified = [s["target"], *specified]
    names = [n for n in dict.fromkeys(pool.target(n).name for n in specified)
             if not ratings.next_copy(n).get("excluded")]
    for n in names:
        prefer(n,105,"指定目标")
    # 为本店每一名干员打分。无预设偏好的战力牌也能凭实际波次进入购买候选。
    for item in s.get("store") or ():
        if not item:
            continue
        n = offer_name(item)
        if n not in pool.cards or not pool.cards[n].remaining:
            continue
        row = ratings.next_copy(n)
        if row["strong"]:
            prefer(n,96,"能直接补战力，"+n+"可上场")
        if row["buyScore"]>=55 and not row["breaks"]:
            prefer(n,70,"、".join(row["reasons"]) or "当前局面综合收益高")
        if row["newTiers"] and not row["breaks"] and row["buyScore"]>=45:
            prefer(n,75,"点亮或升档"+"、".join(row["newTiers"]))
    if ratings.court and not names and 4<=r<14:
        for n,card in pool.cards.items():
            if not card.remaining or card.tier>min(6,s["level"]+1):
                continue
            intent=ratings.next_copy(n).get("courtyard")
            if intent and intent["priority"]>=68:
                prefer(n,intent["priority"],intent["reason"])
    # 指定目标、确定合成和路线关键牌保留优先档，档内与一般招募均按边际收益重排。
    for n,weight in wanted.items():
        rating=ratings.next_copy(n)
        score = rating["buyScore"]
        if rating["lineup"].get("rewardOnly") and n not in names:
            wanted[n]=score
        else:
            wanted[n] = (round(weight+score*.12,2) if weight>=97 else round(.3*weight+.7*score,2))
    return wanted, reasons, names or sorted(wanted, key=lambda n:(-wanted[n],n))


def sale_check(s, name, cost, sale, ratings=None):
    """按每张实体的实际返金筹款。只按售出后的普通卡数判断对子。"""
    plain = Counter(u["name"] for u in s["roster"] if not u.get("elite"))
    selected=sale_units(s,sale)
    refund=sum(map(sale_refund,selected))
    after=plain[name]-sum(u["name"]==name and not u.get("elite") for u in selected)+1
    pair_only = after == 2 and (OPS[name].get("upgradeCopies") or 3)==3
    guard = vision_guard(s, sale)
    q=ratings or Ratings(s,dict(verdict="临界",mass={}))
    book=sale_values(q)
    chosen=[a for a in book["rows"] if any(s["roster"][a["index"]] is u for u in selected)]
    loss,lost=group_loss(book,chosen)
    warning=sale_warning(book,{a["index"] for a in chosen},buy=name,shortage=cost-s["coins"],
                         reserve=s.get("upgradeReserve") or 0)
    net=round(value(q.next_copy(name)["buyScore"],cost-refund)-loss,1)
    if warning and "投资人" in lost:
        net=min(0,net)
    return dict(sell=sale, refund=refund, balance=s["coins"]+refund-cost,
                sellUids=[u.get("uid") for u in selected],liquidDelta=(1-cost if pair_only else None),
                pairOnly=pair_only,loss=loss,lost=lost,net=net,
                reject=guard["reject"] or bool(warning) or net<=0 or any(a["keep"] for a in chosen) or s["coins"]+refund<cost,
                warning=warning,
                vision=guard,
                equipment=["灵巧涡轮手套","精准狙击镜","随身身份牌"] if name==DOG else [])


def courtyard_window(s,pool,reserve=0):
    """四合院在四本的牌与远见差距。升级后仍然可以拿到的卡也按实际钱包比较。"""
    plan=s.get("_routes") or {}
    first=(plan.get("picks") or [{}])[0].get("name")
    manual=s.get("route","自动")
    if (not courtyard.enabled(s) and ALIASES.get(manual,manual) not in COURTYARD and not (manual=="自动" and first in COURTYARD and plan.get("applied"))) or s["level"]!=4:
        return None
    if s.get("targets") or s.get("target") or s.get("strategy") in ("奇迹","miracle"):
        return None
    owned={u["name"] for u in s["roster"]}
    live={n for n,c in pool.cards.items() if c.remaining and c.tier<=4}
    main=["华法琳","空弦"] if courtyard.enabled(s) else ["空弦","霍尔海雅","华法琳"]
    needs=[n for n in main if n in live and n not in owned]
    if (pool.own[WARF]==2 and WARF in live and
            not any(u.get("elite") and u["name"]==WARF for u in s["roster"])):
        needs.append(WARF)
    vision="远见" in s["active"]
    partners=sorted(n for n in live-owned if n!="空弦" and "远见" in OPS.get(n,{}).get("bonds",()))
    if not vision and "空弦" in owned:
        needs.extend(partners)
    if courtyard.enabled(s):
        if WARF in live and any(u["name"]==WARF and u.get("elite") for u in s["roster"]) and not any(
                u["name"]==WARF and not u.get("elite") for u in s["roster"]):
            needs.append(WARF)
        if "霍尔海雅" in live-owned:
            needs.append("霍尔海雅")
    if not needs:
        return None
    subset=routes(s,pool,needs,reserve)[:2]
    alt=subset[1] if len(subset)>1 else None
    medic=pool.cards.get("阿米娅（医疗）")
    has_medic=bool(medic and medic.remaining) or "阿米娅（医疗）" in owned
    pending=("空弦" in needs or (not vision and "空弦" in owned and partners))
    if courtyard.enabled(s) and WARF not in owned and WARF in live:
        pending=True
    prefer=bool((pending or (not has_medic and not vision)) and s["round"]<14 and
                subset[0]["buy"]>0 and (alt is None or subset[0]["buy"]>alt["buy"]))
    return dict(needs=needs,vision=vision,medic=has_medic,preferFour=prefer,
                odds=[{k:x[k] for k in ("level","wallet","single","buy")} for x in subset])


def soft_drop(q,v):
    """道中允许为优先叠层目标放弃第三精准或额外聚合，但不熄灭二精准。"""
    lost=set(v["breaks"])
    if lost=={IBERIA} and (v.get("stackFit") or {}).get("doubleIberia"):
        return True
    return (q.s["round"]<14 and not q.danger and v["lineup"].get("routePriority")
            and not lost-{"精准","聚合"} and ("精准" not in lost or q.before["精准"]>=3))


def iberia_window(s,combat,pool,q,rows):
    """在各档实付余额下比较下一张追金牌与六伊补位。两类概率可重叠，不相加。"""
    if (not iberia_line(q) or q.danger or s["level"] not in (3,4,5) or s["round"]>=14
            or s.get("target") or s.get("targets") or s.get("sellPlan") or IBERIA in pool.bonds):
        return
    free,vision=s.get("free",0),q.layers.get("远见",0)
    def live(n):
        c=pool.cards.get(n)
        if not c or not c.remaining:
            return False
        v=q.next_copy(n)
        return not (v.get("excluded") or v.get("defer") or v.get("checkFit") or
                    v["lineup"]["filler"] or (v["breaks"] and not soft_drop(q,v)))
    needed={}
    targets=(*IBERIA_STACK,"空弦") if iberia_five(q) else IBERIA_STACK
    for n in targets:
        if not live(n):
            continue
        priority=q.next_copy(n)["lineup"]["routePriority"]
        if n=="空弦" and not priority:
            continue
        # 首金之后只在确有第二个有效站位时追第二张金旅骨。不能把整备区的金卡拆成散张。
        repeat=q.next_copy(n).get("stackFit") or {}
        extra=(n=="旅骨" and (priority or (repeat.get("value",0)>=70
               and repeat["bodies"]==2 and not repeat["waiting"])))
        if q.held[n]>q.plain[n] and not extra:
            continue
        missing=(OPS[n].get("upgradeCopies") or 3)-q.plain[n]
        if 0<missing<=pool.cards[n].remaining:
            needed[n]=missing
    seek=sorted(needed,key=needed.get)
    finish=[n for n in seek if needed[n]==1]
    members={u["name"] for u in q.roster if IBERIA in member_bonds(u)
             and not u.get("benchOnly") and not u.get("unavailable")}
    count=max(q.active.get(IBERIA,0),len(members)+int(bool(q.active.get("调和"))))
    # 已有六人但尚未站全时，优先调整场上和整备区，不为第七个人重复计入开档收益。
    sixth=[]
    if count==5 and q.limit>=6:
        sixth=[n for n in pool.cards if IBERIA in OPS[n].get("bonds",()) and n not in q.held and live(n)]
        sixth.sort(key=lambda n:(-q.next_copy(n)["buyScore"],n))
    regen=[n for n in IBERIA_MEDICS if live(n) and q.next_copy(n).get("mechRegen")] if mech_healing(q) else []
    if not seek and not sixth and not regen:
        return
    pressure=(combat.get("mass",{}).get("高危",0)>=.2 or q.front_pressure
              or (combat.get("coverage") or {}).get("unguarded"))
    # 按还可叠层的回合数折扣，临界防线先补战力。六伊开档单独与追金比较。
    turns=min(1,(14-s["round"])/4)
    weight=turns*(.4 if pressure else 1)
    odds=[]
    ordered=list(dict.fromkeys(finish+regen+(seek+sixth if iberia_five(q) else sixth+seek)))
    charge=0 if free else shop.PAY
    for row in rows:
        lv,wallet=row["level"],row["wallet"]
        def buy(names):
            return roll_buy(pool,lv,names,wallet,free,vision)
        next_buy,merge,six,healing=buy(seek),buy(finish),buy(sixth),buy(regen)
        # 分值按可购机会变化折成刷新等价分，非游戏金币。合成机会只含本轮已有的对子。
        score=GOLD*(weight*(6*next_buy+4*merge)+9*six+6*healing)
        if not odds:
            baseline=score
        targets=[n for n in ordered if pool.cards[n].tier<=lv and wallet>=price(pool,n,vision)+charge]
        odds.append(dict(level=lv,wallet=wallet,seek=targets[:3],buy=round(next_buy,4),merge=round(merge,4),
                         regen=round(healing,4),
                         sixth=round(six,4),delta=round(score-baseline,2)))
    names=[n for n in ordered if pool.cards[n].tier<=s["level"]]
    floor=min((price(pool,n,vision) for n in names),default=0)
    return dict(need=needed,seek=names,sixth=sixth,regeneration=regen,odds=odds,buyCost=floor,rollCost=charge)


def late_options(s,pool,q,pair):
    """后期的终端、可合成对象与转职材料。三选一出现之前不预支转职。"""
    result={}
    if any("变形同构体" in equipment_names(v) for v in
           [s.get("inventory"),*(u.get("equipment") for u in q.field)]):
        from stronghold.strategy.lineup_value import transfer
        ready=transfer(q,q.field,orb_owned=True)
        if ready.get("target") and (ready.get("finisherBonus") or s.get("transferTargets")
                                   or q.court and ready.get("ready") and ready["target"]==courtyard.ARCHER):
            result["readyTransfer"]=ready
    if s["round"]<9:
        return result or None
    active=q.active
    plan=main_plan(q.routes)
    finishers=plan.get("finishers",[])
    if iberia_line(q) and (q.held["蓝毒"] or ("蓝毒" in pool.cards and pool.cards["蓝毒"].remaining)):
        result.update(line=IBERIA,carry=["蓝毒"],note="伊比利亚留蓝毒打输出，核心前按 BP 核对三精准、灵巧覆盖与射程")
    elif finishers:
        note=("火陈先核对贴身射程与灵巧覆盖，单人不强求转谢拉格" if finishers[0]==CHEN else
              "先核对炎、迅捷和200层迅捷，优先五本碰六，不强冲六" if finishers[0]==BLAZE else
              "把灵巧覆盖给远程主力，首领前核对三精准、奥术与本家三人档")
        result.update(line=plan["name"],carry=finishers,note=note)
    elif "灵巧" in active:
        if "精准" in active and ("谢拉格" in active or "奥术" in active) and ("炎" not in active or "奥术" in active):
            line="精灵谢" if "谢拉格" in active else "精灵奥"
            result.update(line=line,carry=["圣聆初雪","艾雅法拉","空弦","迷迭香","维什戴尔","逻各斯"],
                          note=line+"优先远程输出，赤刃明霄陈不作默认终端")
        elif "炎" in active and (q.held[CHEN] or CHEN in pool.cards and pool.cards[CHEN].remaining):
            result.update(line="炎灵巧",carry=[CHEN],note="炎灵巧先核对近战射程")
        if "carry" in result:
            result["carry"]=[n for n in result["carry"] if q.held[n] or (n in pool.cards and pool.cards[n].remaining)]
    if qiu_fallback(q) and q.held[QIU] and "炎" in active:
        result.update(line=plan.get("name","炎"),carry=[*finishers,QIU],currentCarry=QIU,relativeOutput=QIU_RATIO,
                      note="先让仇白持续命中，按火陈约一半估值。保留首张火陈现货，不单追火陈")
    if s["level"]>=5 and pair and not q.danger:
        from stronghold.strategy.lineup_value import orb_reward
        card=pool.cards.get(MUE)
        opt=orb_reward(q,q.field)
        live=[n for n in pair if n in pool.cards and pool.cards[n].remaining and pool.cards[n].tier<=s["level"]]
        if live and card and card.remaining and (opt.get("target") and opt["bonus"]>2 or opt["orbs"]>1):
            result["viaPair"]=dict(pairs=live,choices=REWARD["choices"],seek=MUE,transfer=opt)
    return result or None


def five_plan(s,pool,q,row):
    """分开看五本找辅助、碰到第三张和三选一见到指定奖励，不能相加。"""
    if not q.five:
        return
    f=q.five
    inv=f["investors"]
    support=[n for n in f["support"] if not q.next_copy(n).get("excluded")]
    support.sort(key=lambda n:-q.next_copy(n)["buyScore"])
    def odds(names):
        return round(roll_buy(pool,5,names,row["wallet"],s.get("free",0),q.layers.get("远见",0)),6)
    seek=sorted(f["seek"],key=lambda n:(-q.next_copy(n)["buyScore"],n))
    chance=f["ifMerged"]*row["complete"]
    # 这是材料和合成牌同时到店的购入底价。刷新花费和空位仍需另计。
    minimum=None
    if seek:
        def cost(n):
            return price(pool,n,q.layers.get("远见",0))
        minimum=sum(sorted(map(cost,seek))[:inv["need"]])+min(map(cost,f["pairs"]))
    return dict(f,support=support,seek=seek,supportBuy=odds(support),
                supportOdds={n:odds([n]) for n in support},minSetupCost=minimum,
                viaPair=round(chance,6),expectedOrbs=round(chance*inv["orbs"],5))


def wind_option(s,pool,q):
    """看见三选一之前，只评估转型条件。转炎要有足够不同成员。"""
    if (q.danger or s["round"]>8 or s["level"]>3 or q.held["风絮"] or
            "炎" in pool.bonds or s.get("route","自动") not in ("自动","炎灵巧","炎") or
            s.get("target") or s.get("targets") or s.get("strategy") in ("奇迹","miracle")):
        return None
    if not (q.routes or {}).get("applied") and s.get("bondGoals") and "炎" not in q.focus.need:
        return None
    if "风絮" not in pool.cards or pool.cards["风絮"].banned:
        return None
    owned={n for n in q.held if "炎" in OPS[n].get("bonds",())}
    options=[n for n,c in pool.cards.items() if n not in owned and n!="风絮" and c.remaining
             and c.tier<=4 and "炎" in OPS[n].get("bonds",()) and not q.next_copy(n).get("excluded")]
    need=max(0,q.thresholds["炎"][0]-len(owned)-1)
    if len(options)<need or (not owned and "灵巧" not in q.active):
        return None
    options.sort(key=lambda n:(-q.next_copy(n)["buyScore"],n))
    return dict(name="风絮",need=need,seek=options[:3] if need else [],
                reason="转炎先补不同成员" if need else "核对三名炎干员同时在场",
                bonus=8+6*min(2,len(owned)))


def wind_window(s,pool,q):
    """四本能实际补的风絮。过了 R11 重新比较上五，禁用或空池不等牌。"""
    if s["round"]>11 or s["level"]>4 or not yan_line(q) or "炎" in pool.bonds:
        return
    if any(u["name"]=="风絮" for u in q.field):
        return "active" if "炎" in q.active else "activate"
    if any(u["name"]=="风絮" and not (u.get("unavailable") or u.get("benchOnly")) for u in q.bench):
        return "deploy"
    c=pool.cards.get("风絮")
    if c and c.remaining and c.tier<=4 and not q.next_copy("风絮").get("excluded"):
        return "seek"


def foundation(s,pool,q):
    """比较跨过四本的代价。用有用的场上组合判断，整备区成员只能满足允许的盟约人数。"""
    if (s["level"]>4 or s["round"]>=14 or q.danger or s.get("target") or s.get("targets")
            or s.get("strategy") in ("奇迹","miracle") or s.get("route")=="关闭"):
        return None
    plan=q.routes or {}
    line=s.get("route","自动")
    if line=="自动":
        line=(plan.get("picks") or [{}])[0].get("name") if plan.get("applied") else None
    field={u["name"] for u in q.field}
    # 每条路线的低本过渡条件。高阶终端不作为上五的前置条件。
    groups={
        "四合院":(("精准","灵巧","奥术","远见"),(WARF,"空弦","霍尔海雅","奥尔佳","云迹","佩佩","薇薇安娜")),
        "炎灵巧":(("炎",),("风絮","仇白","诗怀雅","余")),
        "叙拉古迅捷":(("叙拉古","迅捷"),("忍冬","伺夜","拉普兰德","斥罪","安洁莉娜","W")),
        "四家锏":(("卡西米尔","谢拉格","莱塔尼亚"),("车尔尼","初雪","雪猎","折光","耶拉","卡涅利安","玛恩纳")),
        "奇迹倒转":(("奇迹","投资人"),(CLOUD,"星源","复奏","安洁莉娜",WARF,"空弦")),
        "伊比利亚":(("伊比利亚",),("旅骨","海沫","流明","温蒂")),
        "卡西米尔":(("卡西米尔",),("砾","瑕光","历阵锐枪芬","远牙","玛恩纳","野鬃")),
    }
    display=line or "当前阵容"
    line=ALIASES.get(line,line)
    if line in COURTYARD:
        line="四合院"
    if line in ("炎","炎迅捷"):
        line="炎灵巧"
    if line in ("砾叠层","卡西米尔砾"):
        line="卡西米尔"
    if line in groups:
        goals,core=groups[line]
    else:
        goals=tuple(q.focus.need or q.active or ("灵巧","精准","奥术","远见"))
        core=(WARF,"空弦","霍尔海雅",CLOUD,"风絮","忍冬","仇白")
    live=[b for b in goals if b in q.active]
    pieces=[n for n in core if n in field]
    sources=sorted({u["name"] for u in q.field if
                    any(k>0 and b in live for b,k in q.hold[id(u)]["layers"]["gain"].items())})
    layers=max((q.layers.get(b,0) for b in live),default=0)
    # 有稳定来源加搭档，或已经积累出可用的层数。只点亮一个盟约不等于成型。
    ready=bool(live and ((pieces and sources and len(set(pieces+sources))>=2)
                         or (pieces and layers>=40)))
    if line=="四合院":
        ready=ready and bool(field.intersection((WARF,"空弦","霍尔海雅","佩佩","薇薇安娜")))
    if line=="炎灵巧":
        # 历史层数、仇白和余的战力都不能替代每轮可持续的招募结算。
        wind=wind_window(s,pool,q)
        if wind:
            ready=wind=="active"
    if line=="四家锏":
        ready=bool(len(live)>=2 and (sources or layers>=40) and pieces)
    def useful(n):
        card=pool.cards.get(n)
        return (card and card.remaining and card.tier<=4 and n not in q.held
                and not q.next_copy(n).get("excluded") and not q.next_copy(n).get("defer"))
    needs=[n for n in core if useful(n)]
    # 优先选点亮目标需要的补件。已有但在整备区的干员提示调入，不重新购买。
    for n,c in pool.cards.items():
        if (not ready and n not in needs and c.tier<=4 and any(
                b in goals and b not in live and b not in pool.bonds for b in OPS[n].get("bonds",()))
                and useful(n) and set(q.next_copy(n)["unlocks"]).intersection(goals)):
            needs.append(n)
    needs.sort(key=lambda n:(line=="炎灵巧" and n!="风絮",-q.next_copy(n)["buyScore"],n))
    deploy=[n for n in core if n in q.held and n not in field]
    stay=bool(not ready and (needs or deploy) and s["round"]<=11)
    return dict(line=display,ready=ready,active=live,field=pieces,sources=sources,
                need=needs[:5],deploy=deploy,preferFour=stay)


def level_value(s,pool,q,rows,wind,base,iberia=None):
    """比较留本和上本获得关键牌的机会。三选一的抽样规则是按余量无放回的近似。"""
    if iberia and s["level"]==5:
        # 五本只比较当前追牌目标的实付概率，不再套用低本补阵容的奖励。
        for row,odds in zip(rows,iberia["odds"]):
            row["levelDelta"]=odds["delta"]
        return
    if (q.danger or s["round"]>=14 or s["level"]>4 or s.get("target") or s.get("targets")
            or s.get("strategy") in ("奇迹","miracle") or s.get("route")=="关闭"):
        return
    if s.get("bondGoals") and not (q.routes or {}).get("applied") and s["level"]<4 and not iberia:
        return
    weights={}
    def seek(n,w):
        c=pool.cards.get(n)
        if c and c.remaining and not q.next_copy(n).get("excluded") and not q.next_copy(n).get("defer"):
            weights[n]=max(weights.get(n,0),w)
    if wind:
        seek("风絮",wind["bonus"])
    if not q.held[WARF]:
        seek(WARF,16)
    elif not q.held["霍尔海雅"]:
        seek("霍尔海雅",15)
    if not q.held["空弦"]:
        seek("空弦",16 if q.held[WARF] else 10)
    if q.held[WARF] and not q.held[MEDIC] and MEDIC in pool.cards and q.next_copy(MEDIC)["lineup"].get("jointSupport"):
        seek(MEDIC,16)
    for n in REPEATS:
        if iberia and n in iberia["need"]:
            continue
        fit=q.next_copy(n).get("stackFit") if n in pool.cards and q.held[n] else None
        if fit and fit["value"]>=70 and (fit["pair"] or q.held[n]>q.plain[n]):
            seek(n,16)
    if base and not base["ready"]:
        for n in base["need"][:3]:
            seek(n,10)
    free=s.get("free",0)
    vision=s["layers"].get("远见",0)
    baseline=0.
    for idx,row in enumerate(rows):
        lv=row["level"]
        reward=min(REWARD["maxTier"],lv+REWARD["extraTier"])
        count=pool.counts[reward-1]
        odds={}
        access=0
        for n,w in weights.items():
            c=pool.cards[n]
            direct=roll_buy(pool,lv,[n],row["wallet"],free,vision)
            choice=(shop.at_least_one(count,c.remaining,min(count,REWARD["choices"]))
                    if count and c.tier==reward and lv<reward else 0)
            via=choice*row["complete"]
            if direct or choice:
                odds[n]=dict(direct=round(direct,5),choice=round(choice,5),viaPair=round(via,5))
            access+=w*(direct+via)
        if row is rows[0]:
            baseline=access
        # 只调相对分，避免把未刷出的牌算成现货。跨五本未成型时单独检查。
        delta=(access-baseline)*.6
        if iberia:
            delta+=iberia["odds"][idx]["delta"]
        if s["level"]<=2 and lv>=3 and row["wallet"]>=(0 if free else shop.PAY)+3:
            delta+={4:4,5:9}.get(s["round"],16 if s["round"]>=6 else 0)
        if lv>=5 and base and not base["ready"] and (base["need"] or base["deploy"]):
            delta-=15 if base["preferFour"] else 5
        row.update(stackOdds=odds,levelDelta=round(delta,2))


def yan_pair_window(s,pool,q,wallet,after,*,skip=()):
    """四本第一组三连和五本首张目标的同预算比较。奖励仅在合成后出现一次。"""
    if s.get("eliteChoices") or s.get("setupPending") or s.get("endTurn"):
        return
    info=yan_four.rewards(q,pool)
    if not info:
        return
    vision,free=q.layers.get("远见",0),s.get("free",0)
    costs={}
    for n in pairs(q.roster):
        c=pool.cards.get(n)
        if not c or c.banned or not c.remaining or c.tier>4 or n in skip:
            continue
        peers=[u for u in q.roster if u["name"]==n and not u.get("elite")]
        if (len(peers)!=2 or any(u.get("fixed") or u.get("unavailable") or u.get("copies",1)!=1
                                for u in peers) or all(u.get("pos") or u.get("deploy") for u in peers)):
            continue
        v=q.next_copy(n)
        if (v.get("excluded") or v.get("defer") or v.get("checkFit") or v["breaks"]
                or v["lineup"].get("filler") or not v["elite"]):
            continue
        costs[n]=price(pool,n,vision)
    if not costs:
        return
    names=sorted(costs,key=lambda n:(n!="风絮",-q.next_copy(n)["buyScore"],costs[n],n))
    available=[]
    for item in s.get("store") or ():
        if not isinstance(item,(str,dict)):
            continue
        name=offer_name(item)
        if name not in costs:
            continue
        actual=costs[name] if isinstance(item,str) else item.get("cost",costs[name])
        if type(actual) is int and 0<=actual<=wallet:
            available.append(name)
    complete=1. if available else roll_buy(pool,4,names,wallet,free,vision)
    if complete<=0:
        return
    # 两条路径均按同一组目标取并集。五本碰出的六阶奖励不计作五阶直购。
    direct=roll_buy(pool,5,info["targets"],after,free,vision)
    core_direct=roll_buy(pool,5,info["core"],after,free,vision)
    via=complete*info["ifMerged"]
    core_via=complete*info["coreChance"]
    weight=info["investorWeight"]
    edge=core_via-core_direct+weight*((via-core_via)-(direct-core_direct))
    # 只为现成的对子分配机会成本。五阶直购已占优或临近首领时，解除留四限制。
    defer=bool(s.get("upgradeCost") and s["round"]<=11 and edge>.04)
    credit=GOLD*min(s.get("upgradeCost") or 0,5)*max(0,edge)*(1 if s["round"]<=11 else .5)
    return dict(info,pairs=names,visible=available,costs=costs,complete=round(complete,6),
                viaPair=round(via,6),viaCore=round(core_via,6),direct=round(direct,6),
                directCore=round(core_direct,6),defer=defer,credit=round(credit,2))


def five_timing(s,combat,pool,q,reserve=0,*,iberia=None,skip=()):
    """四升五只给能买到的补强计分。升本不会免费换店，手动预留和自动补强费都要扣。"""
    if s["level"]!=4 or s["round"]>=14 or s.get("sellPlan") or s.get("target") or s.get("targets"):
        return None
    cost=s.get("upgradeCost")
    free=s.get("free",0)
    wallet=max(0,s["coins"]-reserve)
    left=s["coins"]-cost if cost is not None else None
    after=max(0,wallet-cost) if cost is not None else 0
    vision=q.layers.get("远见",0)
    margin=combat.get("margin")
    unguarded=(combat.get("coverage") or {}).get("unguarded")
    pressure=bool(q.danger or unguarded or q.front_pressure or
                  combat.get("mass",{}).get("高危",0)>=.2 or (margin and margin[1]<1))
    # 临界但生命充足且上界仍可通过时只调低升级收益，不因普通过渡牌就停止找核心。
    urgent=bool(q.danger or unguarded or (margin and margin[1]<1) or (pressure and s["life"]<=10))
    # 现有双辅只能说明有叠层来源。缺有效受益者，或有路漏人时仍比较四本补强。
    linked=sum(bool(q.held[n]) for n in (WARF,"空弦","霍尔海雅"))
    missing=[]
    if iberia is None and iberia_line(q):
        # 分档 D 牌也会直接调用此入口，需沿用相同的追金目标和预留费。
        iberia=iberia_window(s,combat,pool,q,routes(s,pool,[],min(reserve,s["coins"])))
    if iberia:
        missing=list(iberia["seek"])
    elif yan_line(q):
        if wind_window(s,pool,q)=="seek":
            missing.append("风絮")
    elif linked:
        for name in (WARF,"空弦","霍尔海雅"):
            c=pool.cards.get(name)
            if not q.held[name] and c and c.remaining and not q.next_copy(name).get("excluded"):
                missing.append(name)
    defense={}
    new=[]
    air=q.env["air"]
    for n,c in pool.cards.items():
        if not c.remaining or c.tier>5 or (c.tier<5 and not pressure):
            continue
        v=q.next_copy(n)
        if (v.get("excluded") or v.get("defer") or (v["breaks"] and not soft_drop(q,v)) or v["use"]=="整备区"
                or {"失去唯一治疗","失去唯一对空","减少前排"}.intersection(v["reasons"])):
            continue
        if c.tier==5:
            if v["strong"] or v["buyScore"]>=60 or v["lineup"].get("jointSupport"):
                new.append(n)
            continue
        if q.held[n] and not v["elite"]:
            continue
        _,_,branch,heal,block,aerial,*_=role(n,v["elite"])
        # 解放者不开技能时无法阻挡。控制效果仅提示核对，不假定敌人可以被控。
        if air>=.25 and aerial and q.shortage["air"] and v["combat"]>=65:
            use="补对空"
        elif air<.75 and block>=3 and branch!="解放者" and v["combat"]>=60:
            use="补第二道阻挡"
        elif heal and not q.healers:
            use="补治疗"
        elif branch=="凝滞师" or (air<.75 and n in ("伊桑","霍尔海雅","W","仇白")):
            use="补控制"
        else:
            continue
        defense[n]=use
    # 计实际可购概率而非出现概率，保底、远见折扣和免费刷新由 roll_buy 统一处理。
    new.sort(key=lambda n:(-q.next_copy(n)["buyScore"],n))
    new_odds=roll_buy(pool,5,new,after,free,vision)
    four=missing+list(defense)
    stay_odds=roll_buy(pool,4,four,wallet,free,vision)
    keep_odds=roll_buy(pool,5,four,after,free,vision)
    gap=max(0,stay_odds-keep_odds)
    # 购入有价值的五阶牌时，返还一部分只看一轮的升级扣分。仍然全额扣实际金币。
    delta=GOLD*min(6,cost or 0)*min(.8,new_odds) if not pressure else 0
    if not iberia:
        delta-=GOLD*(5 if pressure else 3)*gap
    # 只在追金机会损失盖过新牌补强且当前仍可买到时暂缓。接近首领战时不锁四本。
    protect=bool(iberia and missing and s["round"]<=11 and len(iberia["odds"])>1 and
                 -iberia["odds"][1]["delta"]>GOLD*(1+3*new_odds) and gap>0)
    wait=bool(cost and (not new_odds or urgent or
              protect or (not iberia and missing and s["round"]<=11 and gap>new_odds)))
    via=yan_pair_window(s,pool,q,wallet,after,skip=skip) if not iberia else None
    if via:
        wait=wait or via["defer"]
        delta-=via["credit"]
    wind=wind_window(s,pool,q)
    # 分开处理等牌、调入已有成员和首次点亮，不能只看五阶总概率。
    setup={"seek":"四本先找风絮","deploy":"先调入已有风絮","activate":"先让风絮点亮炎"}.get(wind)
    if setup:
        wait=True
        delta=min(0,delta)
        why=setup+"，仇白或余和已叠的炎不能替代持续招募收益"
        if pressure:
            why+="，优先补当波防线"
    elif via and via["defer"]:
        why=("先守住当波，" if pressure else "")+"留四碰五阶，优先"+"、".join(via["pairs"][:3])
        why+=f"。碰到目标约{via['viaPair']:.1%}，升五直购约{via['direct']:.1%}"
    elif pressure:
        why="战力有缺口，优先复核阻挡、控制和治疗"
    elif not new_odds:
        why="升级后无法刷新并买到有效五阶牌"
    elif protect:
        why=f"留四本找{'、'.join(missing[:3])}，至少买到一张的概率由升五后的{keep_odds:.1%}提高到{stay_odds:.1%}"
    elif wait:
        why="留四更容易补齐关键牌"
    else:
        why="按本轮能买到的五阶补强比较"
    if cost is not None:
        why+=f"，升五花 {cost} 金，"+(f"余 {left} 金" if left>=0 else f"还差 {-left} 金")
        if reserve:
            why+=f"，扣预留后可用 {after} 金"
    else:
        why="升级价待核实，先看本店补强"
    return dict(preferFour=wait,pressure=pressure,urgent=urgent,afterUpgrade=left,wallet=after,
                **({"yanFour":via} if via else {}),
                seek=missing,new=new[:4],buyFive=round(new_odds,4),
                stayBuy=round(stay_odds,4),afterBuy=round(keep_odds,4),
                delta=round(delta,2),reason=why,defense=defense)


def defense_pick(timing,offers,cash):
    """先停下复核能即刻补漏的现货。不会根据单卡面板直接替换场上成员。"""
    if not timing or not timing["urgent"]:
        return
    options=[a for a in offers if a["name"] in timing["defense"] and a["cost"]<=cash
             and not a.get("defer") and not a.get("avoidSale")]
    if not options:
        return
    card=max(options,key=lambda a:a.get("rating",{}).get("combat",a.get("dynamic",0)))
    n=card["name"]
    why=timing["defense"][n]
    return dict(op="defend",name=n,cost=card["cost"],slot=card["slot"],
                text=f"先核对{n}能否{why}，确认接敌位置和替换损失后再花钱")


def investor_before_merge(plan,offers,cash,bench):
    """普通商店与连续刷新共用。只为奖励碰牌时，先给更重要的现货留钱。"""
    if not plan or plan["investors"]["need"]!=1 or not plan["seek"]:
        return
    def profile(a):
        return a.get("rating",a).get("lineup",{})
    # 真正的主力三连仍然优先，按原来的顺序开投资人再拿第三张。
    main=[a for a in offers if not profile(a).get("rewardOnly")]
    order=before_merge(plan,main,cash,bench)
    if order:
        return order
    if any(a["name"] not in plan["seek"] and not a.get("defer") and a["cost"]<=cash
           and (a.get("score",a.get("rating",{}).get("buyScore",0))>=80
                or profile(a).get("routePriority") or a.get("rating",{}).get("strong")) for a in main):
        return
    # 只为随机奖励合成时，连同投资人的花费一起算，买完仍须有三金机动资金。
    return before_merge(plan,[a for a in offers if not profile(a).get("filler")],cash-3,bench)


def evaluate(s, combat, *, refresh=None):
    s=with_opening(s)
    pool = market(s)
    s = with_plan(s,pool)
    lv, cash, r = s["level"], s["coins"], s["round"]
    vision, free = s["layers"].get("远见",0), s.get("free",0)
    cost = s.get("upgradeCost")
    danger = combat["verdict"]=="高危" or s["life"]<=3
    uncertain = combat["mass"].get("高危",0)>=.2
    opening_step=fund_opening(s)
    manual_reserve = shop.whole(s.get("upgradeReserve",0),"预留费用")
    # 小贾 R2 可以把补强预算直接花在合适的现货上，手动预留仍为硬约束。
    early = fund_plan.applies(s) and lv==1
    # 空场首店保留补强费会把所有能买到的首发都排除出刷新收益。
    protect = (danger or uncertain) and not opening_step and not early and (refresh is None or s["roster"])
    reserve = min(cash, max(manual_reserve,3 if protect else 0))
    ratings = Ratings(s,combat)
    # 自动补强预留只限制本次碰牌，不覆盖风絮等按原余额估算的招募收益。
    ratings.tripleCash=cash-reserve
    ratings.investorReserve=reserve
    ratings.investorPlan=investor_window(ratings,pool)
    points, reasons, goals = priorities(s,pool,ratings)
    pair = pairs(s["roster"])
    priority_pairs = {n for n in pair if not ratings.next_copy(n)["lineup"].get("rewardOnly")}
    pair.sort(key=lambda n:(n not in priority_pairs,n not in goals,-ratings.next_copy(n)["buyScore"],n))
    choices = routes(s,pool,goals,reserve)
    now = choices[0]
    result = dict(targets=goals, pairs=pair, routes=choices, offers=[], notes=[],
                  weights=ratings.weights,held=list(ratings.hold.values()),focus=ratings.focus.summary)
    pace=courtyard.timing(ratings,pool,manual_reserve) if ratings.court else None
    if ratings.court:
        result["courtPlan"]=dict(ratings.court,upgrade=pace)
    if r<=2:
        result["openingPicks"]=sorted((n for n in OPENING if n in goals and pool.cards[n].tier<=lv
                                      and ratings.next_copy(n).get("openingPick")),
                                     key=lambda n:-ratings.next_copy(n)["buyScore"])
    if ratings.routes:
        result["routePlan"] = ratings.routes
    if r<14 and yan_line(ratings):
        from stronghold.strategy.lineup_value import wind_progress
        progress=wind_progress(ratings)
        if progress and progress["stackFirst"]:
            result["windBudget"]=dict(remaining=progress["remaining"],budget=progress["budget"],
                                      nextGain=progress["nextGain"],paidMissLimit=2)
    if s.get("rateNames"):
        result["ratings"] = [ratings.next_copy(n) for n in shop.parts(s["rateNames"])]
    notes = result["notes"]
    yan=ratings.investorPlan
    if s.get("inventory"):
        held_gear=inventory_plan(ratings)
        if held_gear:
            result["recruitGear"]=held_gear
            notes.extend(describe(a["gear"],a) for a in held_gear)
    luo=bool(ratings.victoria)
    five=None if luo else five_plan(s,pool,ratings,now)
    if five:
        result["fivePlan"]=five
        inv=five["investors"]
        if five["support"]:
            notes.append("五本看"+"、".join(five["support"])+"，开技或事件超过原上限才计入额外层数")
        if five["ifMerged"]:
            notes.append(f"碰六阶后约{five['ifMerged']:.1%}见缪尔赛思，按当前投资人可得{inv['orbs']}颗球")
            if five["seek"]:
                notes.append(f"投资人还缺{inv['need']}名，补齐再碰可拿{inv['ifActive']}颗球，含合成牌至少{five['minSetupCost']}金，未计刷新")
            elif inv["need"]==0:
                notes.append("领取缪尔赛思前保持投资人点亮，三名不同成员可在整备区")
    sale = s.get("sellPlan") or {}
    guard = vision_guard(s, sale.get("sell", ()))
    if guard["message"]:
        result["vision"] = guard
        notes.append(guard["message"])
    setup=stack_plan(ratings)
    if setup:
        result["stackPlan"]=setup
    wind=None if luo else wind_option(s,pool,ratings)
    if wind and lv==2 and (pair or s.get("eliteChoices")):
        result["windOption"]=wind
        notes.append("二本碰三阶若见风絮，可转炎。"+wind["reason"]+"，不预支奖励")
    base=foundation(s,pool,ratings) if not luo and (lv==4 or (lv<4 and choices[-1]["level"]>=5)) else None
    if base:
        result["foundation"]=base
        if base["preferFour"] and lv==4:
            notes.append("先补阵容基础，再上五本"+("，可调入"+"、".join(base["deploy"]) if base["deploy"] else "")
                         +("，优先找"+"、".join(base["need"][:3]) if base["need"] else ""))
    iberia=None if luo else iberia_window(s,combat,pool,ratings,choices)
    if iberia:
        result["iberia"]=iberia
        if iberia["need"]:
            note="、".join(f"{n}差{k}张" for n,k in iberia["need"].items())
            notes.append(f"伊比利亚追金，{note}。留{lv}本至少买到其中一张的概率{iberia['odds'][0]['buy']:.1%}")
        if iberia["sixth"]:
            notes.append("可补第六名伊比利亚干员，需核实六人能同时站场")
        if iberia["regeneration"]:
            notes.append("械前找"+"、".join(iberia["regeneration"])+"补双聚合，复核海沫是否在覆盖内")
    if luo:
        result["victoria"]=victoria_market.timing(ratings,pool,choices,roll_buy)
        notes.append(result["victoria"]["reason"])
    else:
        level_value(s,pool,ratings,choices,wind,base,iberia)
    # 付费上六的机会成本在两种决策入口共用，不改真实概率和钱包。
    if lv<6 and choices[-1]["level"]==6:
        six=choices[-1]
        at_five=choices[-2]
        penalty=round(GOLD*sixth_cost(s,six["upgrade"]-at_five["upgrade"],at_five["complete"]),2)
        if penalty:
            six["sixPenalty"]=penalty
            six["levelDelta"]=round(six.get("levelDelta",0)-penalty,2)
            notes.append(f"奇迹{ratings.layers.get('奇迹',0)}层，五本碰牌概率{at_five['complete']:.1%}，付费上六额外减{penalty:g}分")
    late=None if luo else late_options(s,pool,ratings,pair)
    if late:
        result["latePlan"]=late
        if late.get("note"):
            notes.append(late["note"])
        if late.get("readyTransfer"):
            notes.append(late["readyTransfer"]["reason"])
        if "viaPair" in late:
            via=late["viaPair"]
            notes.append("碰"+"、".join(via["pairs"])+"找六阶三选一。若见缪尔赛思，"+via["transfer"]["reason"]+"。奖励未必出现")
    window=None if luo else courtyard_window(s,pool,reserve)
    if window:
        result["courtyard"]=window
        if window["preferFour"]:
            notes.append("四合院先在四本找"+"、".join(window["needs"])+
                         ("，本局缺医兔，五本少一个叠层选择" if not window["medic"] else "，上五前确认远见"))
    wait_four=bool((base and base["preferFour"]) or (window and window["preferFour"]))
    timing=None if luo else five_timing(s,combat,pool,ratings,reserve,iberia=iberia,skip=(refresh or {}).get("skip",()))
    if timing:
        timing["preferFour"]=wait_four or timing["preferFour"]
        result["fiveTiming"]=timing
        notes.append(timing["reason"])
        wait_four=timing["preferFour"]
        for row in choices[1:]:
            row["levelDelta"]=round(row.get("levelDelta",0)+timing["delta"],2)
    targeted = ratings.focus.on and not (s.get("targets") or s.get("target"))
    if luo or s.get("brief") or s.get("bondGoals") or ratings.routes:
        result["budget"] = dict(level=lv,coins=cash,reserve=reserve,free=free)
        result["comparison"] = comparison(s,combat,pool,ratings,pair,choices,refresh=refresh)
        for route,cmp in zip(choices,result["comparison"]):
            if "levelDelta" in route and cmp["net"] is not None:
                cmp["beforeLevel"]=cmp["net"]
                cmp["levelDelta"]=route["levelDelta"]
                cmp["net"]=round(cmp["net"]+route["levelDelta"],2)
            cmp["defer"]=bool(route.get("victoriaHold") or wait_four and route["level"]>4)
            if pace and route["level"]==pace["level"] and not cmp["defer"]:
                cmp["net"]=max(cmp["net"] or 0,pace["value"])
                cmp["courtTempo"]=pace["value"]
            short = [x["name"] for x in cmp["cards"]]
            route["shortlist"] = short
            route["shortBuy"] = roll_buy(pool,route["level"],short,route["wallet"],free,vision)
        if danger:
            notes.append("高危或低生命，暂停目标加减分，先核对能救场的牌")
        if s.get("target") or s.get("targets"):
            notes.append("另有指定干员，通用商店期望只供比较")
        if cost is None and lv<6:
            notes.append("缺升级实价，暂不比较上本")
    if reserve:
        notes.append(f"保留{reserve}金，不计入追牌和上本预算")
        result["withoutReserve"] = routes(s,pool,goals)

    def finish(op, text, **details):
        if op in ("buy","gear"):
            item=next((a for a in result["offers"] if a["slot"]==details.get("slot")),None)
            recruit=(item or {}).get("gear",{}).get("recruit") or {}
            if recruit.get("investor"):
                op,text="check",recruit["why"]
                details["recruit"]=brief_offer(recruit)
        if iberia and op in ("roll","upgrade") and "seek" not in details:
            goal=details.get("planLevel",details.get("level",lv))
            seek=next((o["seek"] for o in iberia["odds"] if o["level"]==goal),[])
            if seek:
                details["seek"]=seek
                if op=="roll":
                    text=f"留{lv}本找{'、'.join(seek[:2])}，至少留{iberia['buyCost']}金买牌，刷一次后重算"
        via=(timing or {}).get("yanFour")
        if via and timing["preferFour"] and op in ("roll","defend","hold") and not details.get("name"):
            details.setdefault("seek",via["pairs"])
            if op=="roll":
                text="留四本，找"+"、".join(via["pairs"][:3])+"的第三张，碰五阶后按实际三选一重算"
        result["next"] = dict(op=op,text=text,**details)
        if (op in ("buy","gear") and "windOption" in result and
                (details.get("name") in pair or details.get("name")==MIMIC)):
            chance=now.get("stackOdds",{}).get("风絮",{}).get("choice")
            if chance:
                # 本店第三张已到手可直接合成，不再乘以未来刷新命中对子概率。
                result["windOption"]["ifMerged"]=chance
        return result

    if s.get("remainingSeconds")==0:
        return finish("wait","休整已结束")
    if guard["reject"]:
        return finish("check",guard["message"])
    if sale.get("sell"):
        warning=check_sell_plan(s,sale_values(ratings))
        if warning:
            return finish("check",warning)
    if s.get("eliteChoices"):
        # 按已实际翻出的奖励打分。不拿普通店概率代替三选一概率。
        reward=[]
        fire_rewards=yan_four.rewards(ratings,pool)
        for item in s["eliteChoices"]:
            name=offer_name(item)
            if name not in OPS:
                return finish("check","合成奖励尚未全部识别，先核对")
            v=ratings.next_copy(name)
            if v.get("excluded"):
                continue
            bonus=wind["bonus"] if wind and name=="风絮" and lv==2 and not v["breaks"] else 0
            why=v["reasons"]+([wind["reason"]+f"（转型+{bonus}）"] if bonus else [])
            if not (v["breaks"] or v.get("defer") or v.get("checkFit")):
                extra_score=yan_four.reward_bonus(fire_rewards,name)
                if extra_score:
                    bonus+=extra_score
                    why.append(f"四本碰炎队五阶目标+{extra_score}")
            reward.append(dict(name=name,score=min(100,v["buyScore"]+bonus),transfer=v.get("transfer"),reasons=why))
        if not reward:
            return finish("check","先核对三选一可用成员")
        reward.sort(key=lambda a:-a["score"])
        result["eliteChoices"]=reward
        pick=reward[0]
        if not danger and not luo:
            for item in reward:
                opt=item.get("transfer") or {}
                if (opt.get("unlock") and opt.get("target") or
                        opt.get("orbs",0)>1 and (opt.get("target") or r<14) and
                        s.get("transferTargets")!={}):
                    pick=item
                    break
        if pick["name"]=="风絮" and wind and lv==2:
            result["pivot"]="炎" if "灵巧" in pool.bonds else "炎灵巧"
        extra={"orbs":pick["transfer"]["orbs"]} if pick.get("transfer") else {}
        return finish("reward","合成奖励优先"+pick["name"]+"，"+("、".join(pick["reasons"]) or "核对上场位置"),
                      name=pick["name"],cost=0,**extra)
    if s.get("gearChoices"):
        items = [offer_name(x) for x in s["gearChoices"]]
        result["gearChoices"] = sorted((gear_score(n,ratings,pair,0) for n in items if n in shop.GEAR),
                                       key=lambda x:-x["buyScore"])
        if result["gearChoices"] and result["gearChoices"][0].get("transfer",{}).get("ready"):
            top=result["gearChoices"][0]
            return finish("gear",f"免费转职材料优先{top['name']}，{top['reason']}",name=top["name"],target=top["target"])
        if MIMIC in items and len(pair)>1:
            return finish("check","拟态物质有多个初始对子，先核对可复制对象")
        if MIMIC in items and pair:
            tier = min(REWARD["maxTier"],lv+REWARD["extraTier"])
            notes.append("下列普通商店概率用于比较不拿拟态的方案，使用拟态后重新读盘")
            return finish("gear", f"免费拿拟态物质给{pair[0]}，合成后选{tier}阶奖励", name=MIMIC, target=pair[0], tier=tier)
        if result["gearChoices"]:
            top = result["gearChoices"][0]
            if top["buyScore"]>=45:
                return finish("gear",f"免费装备优先{top['name']}，{top['reason']}",
                              name=top["name"],target=top["target"])
        return finish("check","免费装备先看能否直接补强或回款，拟态物质无对子时仅给随机同阶牌")
    copy=copy_target(s) if any(offer_name(x)=="塞雷娅" for x in s.get("store") or [] if x) else None
    if copy and s.get("frozen") is not True and (s.get("endTurn") or (not free and not cash)):
        return finish("freeze",copy+"，冻结整店",name="塞雷娅")
    def lock_synergy(ending=False):
        if (s.get("frozen") or not s.get("autoFreeze",True) or not s.get("store")
                or s.get("remainingSeconds",99)<=2 or sale or r>12):
            return
        names=[offer_name(x) if x else None for x in s["store"]]
        if any(not n and (not isinstance(x,dict) or x.get("kind")!="empty")
               for n,x in zip(names,s["store"])):
            return
        keep=agility_lock(lock_context(ratings,pool),names,cash-reserve,ending=ending)
        if keep:
            return finish("freeze",keep["why"],name=keep["name"],slot=keep["slot"],
                          members=keep["members"],needGold=keep["cost"])
        keep=investor_lock(investor_lock_context(ratings,pool),names,cash-reserve,ending=ending)
        if keep:
            return finish("check" if keep["op"]=="review" else "freeze",keep["why"],
                          name=keep["name"],slot=keep["slot"],needGold=keep["cost"])
    if s.get("endTurn"):
        return lock_synergy(ending=True) or finish("hold","收尾先核对锁店状态与全员站位")
    if (opening_step and opening_step["op"]=="command"
            and s.get("remainingSeconds",99)>2 and not s.get("setupPending")):
        return finish(**opening_step)
    if s.get("store") is None:
        return finish("check","先核对现有商店，再决定是否刷新")
    if any(not x or (isinstance(x,dict) and not offer_name(x) and x.get("kind")!="empty")
           for x in s["store"]):
        return finish("check","有未确认商品，先核实再刷新")
    if ((s.get("benchFull") or len(s["roster"])>=RULES["maxDeck"]+s.get("maxBoard",RULES["maxBoard"]))
            and not (refresh and refresh.get("canMakeSpace"))):
        return finish("makeSpace","先核对整备区空位，"+(guard["message"] or "保留核心与点亮盟约所需干员"))
    if s.get("remainingSeconds",99)<=2 or s.get("setupPending"):
        return finish("hold","先完成站位和装备，不连续刷新")
    if pool.own[CLOUD] and "奇迹" not in s["active"]:
        notes.append("云迹单人不开奇迹，先补不同成员。灵巧已亮时云迹仍能叠灵巧")
    via_roll = (0 if free else shop.PAY)
    available = [price(pool,n,vision) for n in goals if pool.cards[n].remaining and pool.cards[n].tier<=lv]
    floor = min(available,default=3)
    priority_buys, lock = [], []
    book=None
    for idx,item in enumerate(s["store"],1):
        info = item if isinstance(item,dict) else {}
        if info.get("kind") == "empty":
            continue
        n = offer_name(item)
        slot = info.get("slot",idx)
        cost_now = info.get("price")
        if cost_now is None:
            cost_now = info.get("cost")
        if n in shop.GEAR:
            if cost_now is None:
                cost_now = shop.GEAR[n]["basePrice"]
            cost_now = shop.whole(cost_now,"装备标价")
            gear = gear_score(n,ratings,pair,cost_now)
            why = gear["reason"]
            if gear.get("recruit") and gear["recruit"]["total"]<=cash-reserve and gear["buyScore"]>=55:
                priority_buys.append((gear["buyScore"],-cost_now,slot,n,why))
            elif (gear.get("transfer") or gear.get("mimic")) and cost_now<=cash-reserve:
                priority_buys.append((gear["buyScore"],-cost_now,slot,n,why))
            elif gear.get("victoria") and gear["buyScore"]>=70 and cost_now<=cash-reserve:
                priority_buys.append((gear["buyScore"],-cost_now,slot,n,why))
            elif gear.get("lockGear") and cost_now>cash and r<15:
                lock.append((gear["buyScore"],n))
            elif cost_now==0 and gear["buyScore"]>=45:
                priority_buys.append((gear["buyScore"],0,slot,n,why))
            left = cash-reserve-cost_now
            after = roll_buy(pool,lv,goals,left,free,vision) if left>=0 else None
            continuation=result["comparison"][0].get("afterToy",0) if gear.get("investment") else 0
            result["offers"].append(dict(slot=slot,name=n,cost=cost_now,reason=why,gear=gear,
                value=round(value(gear["buyScore"],cost_now)+continuation,2),defer=gear.get("defer"),
                rollInstead=cost_now//shop.PAY, buyAfter=after, buyBefore=now["buy"]))
            continue
        if n not in pool.cards:
            return finish("check",f"核对商品或自编干员 {n}")
        if pool.cards[n].banned or (pool.cards[n].tier>lv and cost_now!=0):
            return finish("check",f"{n}与当前等级或禁用配置冲突，先核对店面")
        if cost_now is None:
            cost_now = price(pool,n,vision)
        cost_now = shop.whole(cost_now,"干员标价")
        why = reasons.get(n,"没有明确用途，不占目标牌预算")
        row = dict(slot=slot,name=n,cost=cost_now,reason=why,priority=points.get(n,0),
                   rating=ratings.next_copy(n))
        row["value"] = value(row["rating"]["buyScore"],cost_now)
        result["offers"].append(row)
        cycle=None
        if not row["rating"].get("excluded") and n not in pair and not (s.get("target") or s.get("targets")):
            cycle=hire_trade(ratings,n,cost_now,cash-reserve,floor=floor)
        profile=row["rating"]["lineup"]
        if not cycle and (profile["filler"] or row["rating"].get("checkFit")):
            reason=profile["why"] if profile.get("triple",{}).get("rewardOnly") else "低收益盟约挂件，保留刷新费"
            row["defer"]=row["rating"].get("checkFit",reason)
            row["reason"]=row["defer"]
            continue
        if row["rating"].get("excluded") or (row["rating"].get("defer") and not cycle):
            row["defer"] = row["rating"].get("excluded") or row["rating"]["defer"]
            row["reason"] = row["defer"]
            continue
        if n==DOG and n not in pair:
            notes.append("电狗有随机装备收益，单独成对不直接提升场上输出")
        if n==WARF and pool.own[n] and n not in pair:
            notes.append("第二张华法琳可以留对子，若上场需有可覆盖的开技目标")
        if sale.get("buy")==n:
            row["sale"] = sale_check(s,n,cost_now,sale["sell"],ratings)
        if cost_now>cash and pool.own[n] and n not in pair and r<15:
            if "sale" in row:
                avoid=row["sale"]["reject"]
            else:
                book=book or sale_values(ratings)
                offer=dict(row,score=row["rating"]["buyScore"])
                option=trade(book,offer,cash-reserve,len(ratings.bench),lock=True,reserve=reserve)
                avoid=not option or not option["worth"]
                if not avoid:
                    row["saleOption"]=option
            if avoid:
                row["avoidSale"] = True
                notes.append(f"为{n}成对的出售代价偏高，考虑冻结或放过")
                if n in goals or n==DOG:
                    lock.append((points.get(n,0),n))
        if (s.get("targets") or s.get("target")) and n not in goals and n not in priority_pairs:
            if cost_now and any(b["buy"]>0 for b in choices):
                row["defer"] = "保留指定目标的刷新和购买预算"
                continue
        if n=="塞雷娅" and copy and s.get("frozen") is not True and cost_now>cash:
            lock.append((90,n))
        if n in points and cost_now<=cash-reserve:
            priority_buys.append((points[n],-cost_now,slot,n,why))
        elif n in points and r<15 and points[n]>=97 and (not manual_reserve or cost_now>cash):
            # 手动预留导致的不可买，不额外要求冻结。
            lock.append((points[n],n))
        if cycle:
            amount=trade_value(cycle)
            # 仇白的获得收益在留牌、卖回两条路径都生效，不把同一份层数算两次。
            recycle=cycle.get("yanTrade") and (ratings.held[n] or n==SWIRE and "炎" in ratings.active)
            if recycle or amount>max(0,row["value"]) or (amount>0 and row["rating"].get("defer")):
                row.update(hireTrade=cycle,value=amount,reason=cycle["why"])
            elif row["rating"].get("defer"):
                row["defer"]=row["rating"]["defer"]
    # 和实机双帧共用整组成本。只比较已确认的两格，单张发牌概率仍按原池计算。
    if (not danger and not sale and not (s.get("targets") or s.get("target"))
            and len(ratings.bench)<RULES["maxDeck"]-1):
        from stronghold.market.roll_targets import combo_value
        from stronghold.strategy.lineup_value import wind_progress
        for item in result["offers"]:
            if not item.get("rating") or item.get("defer") or item.get("avoidSale"):
                continue
            n=item["name"]
            peers=[x for x in result["offers"] if x["name"]==n and x["slot"]!=item["slot"] and not x.get("defer")]
            if not peers:
                continue
            total=item["cost"]+min(x["cost"] for x in peers)
            if total>cash-max(reserve,manual_reserve+(refresh or {}).get("floor",floor)):
                continue
            combo=combo_value(s,n,item["rating"]["lineup"],total,cash-manual_reserve,wind_progress(ratings))
            if combo:
                item.pop("hireTrade",None)
                score=max(combo["score"],item["priority"])
                item.update(visibleCombo=combo,priority=score,reason=combo["why"],
                            value=max(item["value"],value(score,combo["net"])))
                priority_buys.append((score,-item["cost"],item["slot"],n,combo["why"]))
    # 同店已经有可买的目标，避免先买招募道具或被人事部特殊刷新冲掉。
    visible={a["name"] for a in result["offers"] if a.get("rating") and not a.get("defer") and a["cost"]<=cash-reserve}
    for item in result["offers"]:
        g=item.get("gear",{})
        if g.get("mimic") and any(x["name"]==g["target"] and x["name"] in visible
                                  and x["cost"]<=item["cost"] for x in result["offers"]):
            item["defer"]="同店可直接买到更便宜或同价的第三张"
            priority_buys[:]=[b for b in priority_buys if b[3]!=MIMIC]
    owned_search=max((a for a in result.get("recruitGear",[]) if a.get("investor")
                      and a["score"]>=60 and recruit_available(a,visible,cash-reserve)),
                     key=lambda a:a["score"],default=None)
    for item in result["offers"]:
        recruit=item.get("gear",{}).get("recruit")
        if not recruit:
            continue
        if (not recruit_available(recruit,visible,cash-reserve)
                or (owned_search and recruit.get("investor") and owned_search["score"]>=recruit["score"])):
            priority_buys=[v for v in priority_buys if v[2]!=item["slot"]]
            item["defer"]="优先核对已有招募装备" if owned_search else "先拿店内目标或留足购买费"
    if luo and not uncertain and not danger:
        action=victoria_market.choose(s,ratings,result,reserve)
        if action:
            return finish(**action)
    # 还买得起有用现货时先买，重新读取店面后再决定是否保留余牌。
    if (not free and cash-reserve<floor+shop.PAY and not priority_buys
            and not any(a.get("rating") and a["cost"]<=cash-reserve and not a.get("defer")
                        and a["value"]>0 for a in result["offers"])):
        keep=lock_synergy()
        if keep:
            return keep
    def open_investors_first():
        if (not five or r>=14 or s.get("target") or s.get("targets")
                or s.get("transferTargets")=={} or s.get("remainingSeconds",99)<=5):
            return
        order=investor_before_merge(five,result["offers"],cash-reserve,len(ratings.bench))
        if order:
            first,third=order
            five["sequence"]=[first["name"],third["name"]]
            return finish("buy",f"先买{first['name']}点亮投资人，确认亮起后再碰{third['name']}，若出缪尔赛思可拿{five['investors']['ifActive']}颗球",
                          name=first["name"],slot=first["slot"],cost=first["cost"])
    court_order=ratings.court and ratings.court["online"] and not danger and not s.get("uncertain")
    if court_order and (sequence:=open_investors_first()):
        return sequence
    rescue=defense_pick(timing,result["offers"],cash-manual_reserve)
    if rescue:
        result["defenseCandidate"]=rescue["name"]
        return finish(**rescue)
    if pace:
        # 现店缺失的核心直接拿，按余额重算升级。已有对子尽量留给更高一级的奖励。
        core=[a for a in result["offers"] if a["name"] in pace["seek"]
              and a["cost"]<=cash-manual_reserve and not a.get("defer") and not a.get("avoidSale")]
        if core:
            a=max(core,key=lambda a:a["value"])
            return finish("buy","现店先拿"+a["name"]+"，再按余额比较上本",name=a["name"],slot=a["slot"],cost=a["cost"])
        return finish("upgrade",pace["reason"],level=lv+1,cost=cost)
    ctx=fund_plan.prepare(s,combat,pool,ratings)
    if ctx:
        action,info=fund_plan.choose(ctx,result["offers"],cash-manual_reserve,free,frozen=s.get("frozen"))
        if action:
            result["fundPlan"]=info
            return finish(**action)
    # 和分档 D 牌使用相同的开局首张名单，模型指定目标、保命和预留费用仍优先。
    if r<=2 and not (s.get("target") or s.get("targets")) and (not danger or not ratings.field):
        first=[a for a in result["offers"] if a.get("rating",{}).get("openingPick")
               and a["cost"]<=cash-(manual_reserve if not ratings.field else reserve)
               and (not opening_step or cash-a["cost"]>=opening_step["cost"]+manual_reserve)]
        if first:
            best=max(first,key=lambda a:(a["value"],a["rating"]["combat"]))
            return finish("buy",f"前两回合先拿{best['name']}首张",name=best["name"],
                          slot=best["slot"],cost=best["cost"])
    strong = [a for a in result["offers"] if a.get("rating",{}).get("strong") and not a["rating"].get("excluded")
              and a["cost"]<=cash-reserve and a["value"]>0 and not a.get("defer")]
    if opening_step:
        return finish(**opening_step)
    if (r==1 and lv==2 and opening(s)==FUND and s.get("openingRolled") is False
            and cash-via_roll>=4 and not s["roster"] and not strong):
        return finish("roll","开局已升二，D 一次后买能上场的前排和输出",cost=via_roll)
    if (r==1 and lv==1 and opening(s)==FUND and not danger and not sale
            and not (s.get("target") or s.get("targets") or s.get("frozen"))
            and not any(v[0]>=80 for v in priority_buys)):
        # 低基金开局先铺第二名能接敌的前排，最后一金可换一次找锁店目标的机会。
        fronts=[a for a in result["offers"] if a.get("rating") and not a.get("defer")
                and a["cost"]<=cash-manual_reserve and "补前排" in a["rating"]["reasons"]]
        if len(s["roster"])==1 and fronts:
            front=max(fronts,key=lambda a:a["rating"]["combat"])
            return finish("buy",f"先补{front['name']}守路",name=front["name"],slot=front["slot"],cost=front["cost"])
        if cash-manual_reserve==1 and len(s["roster"])>=2 and not lock and not priority_buys:
            return finish("roll","余 1 金看新店，先核对强牌和对子再冻结",cost=via_roll)
    if danger:
        # 前排缺口不能靠同名卡仍在备战区的第二张来填，已持有的副本先调上场。
        bench_names={u["name"] for u in s["roster"] if not (u.get("pos") or u.get("deploy"))}
        def helps_now(a):
            profile=a["rating"].get("lineup",{})
            if a["name"] in pair or a["name"] in REPEATS or profile.get("routePriority"):
                return True
            return (a["name"] not in bench_names and a["rating"].get("use")!="整备区"
                    and not (profile.get("ownedCopies",0) and not profile.get("seek")
                             and len(ratings.field)>=s.get("maxBoard",RULES["maxBoard"])))
        urgent = [a for a in result["offers"] if "rating" in a and a["cost"]<=cash-manual_reserve
                  and a["value"]>0 and helps_now(a)
                  and not a.get("defer") and not a["rating"]["breaks"] and a["rating"]["combat"]>=65
                  and ({"补前排","补对空","缺治疗","高防适配","密集波次群攻"} & set(a["rating"]["reasons"]))]
        if urgent:
            item = max(urgent,key=lambda a:(a["rating"]["combat"],a["rating"]["buyScore"]))
            result["defenseCandidate"] = item["name"]
            return finish("defend",f"优先检查{item['name']}能否补当前战力，确认位置再买",
                          name=item["name"],slot=item["slot"],cost=item["cost"])
        if any(a.get("rating",{}).get("defer") for a in result["offers"]):
            return finish("defend","先把现有阻挡位分到有怪的路线，重评后再决定是否刷新找强战力")
        return finish("defend","先补直接战力，暂停追牌与上本")
    if guard["restore"] and len(guard["names"])==1 and not (s.get("target") or s.get("targets")):
        restore=[a for a in result["offers"] if a["name"] in MEMBERS["远见"]
                 and a["name"] not in guard["names"] and a["cost"]<=cash-reserve
                 and not a.get("defer") and not a.get("avoidSale")]
        if restore:
            pick=min(restore,key=lambda a:(a["cost"],-a["value"]))
            result["recoverVision"]=True
            return finish("buy",f"补{pick['name']}恢复远见，保留{guard['names'][0]}",
                          name=pick["name"],slot=pick["slot"],cost=pick["cost"])
    # R15 没有下一店冻结收益。缺少一两金时按实际替换损失核对，不能提前拆投资人。
    if r==15 and not sale and not manual_reserve and "投资人" in ratings.active:
        book=book or sale_values(ratings)
        carry=book["yanFunding"]
        for a in result["offers"]:
            if a["name"] in carry and not a.get("defer") and 1<=a["cost"]-cash<=2:
                proposal=trade(book,dict(a,score=a["rating"]["buyScore"]),
                               cash,len(ratings.bench))
                if proposal and proposal["worth"]:
                    result["salePlan"]=proposal
                    who="、".join(f"{v['name']}#{v['uid']}" for v in proposal["sell"])
                    return finish("check",f"核对卖{who}补{proposal['refund']}金买{a['name']}",
                                  name=a["name"],slot=a["slot"],cost=a["cost"])
    # 现货有多张时比较先买一张再锁与原样冻结。变现只给复核建议。
    if r<15 and not uncertain and not opening_step and not sale:
        local=[a for a in result["offers"] if "rating" in a and not a.get("defer")
               and not a["rating"]["elite"] and a["rating"]["buyScore"]>=60
               and a["cost"]>0 and cash-reserve<2*a["cost"]]
        seen=Counter(a["name"] for a in local)
        double=[a for a in local if seen[a["name"]]>=2]
        if double:
            take=max(double,key=lambda a:(a["value"],a["slot"]))
            n=take["name"]
            other=next(a["slot"] for a in double if a["name"]==n and a["slot"]!=take["slot"])
            if not any(v[3]!=n and v[0]>take["priority"] for v in priority_buys):
                if take["cost"]<=cash-reserve and len(ratings.bench)<RULES["maxDeck"]:
                    return finish("buy",f"先买一张{n}，核对后冻结另一张",name=n,
                                  slot=take["slot"],cost=take["cost"],freezeAfter=dict(name=n,slot=other))
                if not free:
                    item=dict(take,score=take["rating"]["buyScore"])
                    proposed=take.get("saleOption") or trade(book or sale_values(ratings),item,
                                   cash-reserve,len(ratings.bench),lock=True,reserve=reserve)
                    if proposed and proposed["worth"]:
                        result["salePlan"]=proposed
                        who="、".join(f"{a['name']}#{a['uid']}" for a in proposed["sell"])
                        return finish("check",f"核对卖{who}回收{proposed['refund']}金，买一张{n}后冻结另一张",
                                      freezeAfter=dict(name=n,slot=other))
                    return finish("freeze",f"保留当前阵容，冻结整店留{n}",name=n)
        if not free and not priority_buys:
            options=[a for a in result["offers"] if a.get("saleOption") and not a.get("defer")
                     and a["name"] in goals and a["rating"]["buyScore"]>=60]
            if options:
                take=max(options,key=lambda a:a["saleOption"]["net"])
                result["salePlan"]=proposed=take["saleOption"]
                who="、".join(f"{a['name']}#{a['uid']}" for a in proposed["sell"])
                return finish("check",f"核对卖{who}回收{proposed['refund']}金，再买{take['name']}",
                              name=take["name"],slot=take["slot"])
    if not court_order and not uncertain and (sequence:=open_investors_first()):
        return sequence
    if not (s.get("target") or s.get("targets")) and not any(a[0]>=109 for a in priority_buys):
        if strong:
            best = max(strong,key=lambda a:a["value"])
            return finish("buy",f"先拿{best['name']}补即时战力，再按新阵容重算",
                          name=best["name"],slot=best["slot"],cost=best["cost"])
    if window and not uncertain and not any(b[0]>=109 for b in priority_buys):
        seek=window["needs"]
        seen=[a for a in result["offers"] if a["name"] in seek and a["cost"]<=cash-reserve
              and not a.get("defer") and not a.get("avoidSale")]
        if seen and r<14:
            card=min(seen,key=lambda a:(a["name"] not in pair,seek.index(a["name"]),a["cost"]))
            why="四合院补"+card["name"]+"，再核对远见和开技站位"
            return finish("buy",why,name=card["name"],cost=card["cost"],slot=card["slot"])
    # 铃兰已有确定的朝向时，补最后一人有下轮实益。临界局仍扣除防守预算。
    linked=bool(yan and yan["need"]==1 and yan["nextGain"])
    if (yan and (linked or not uncertain) and not sale and not lock and not any(
            n in priority_pairs or n==MIMIC or (v>=(109 if linked else 97) and n not in (QIU,SWIRE))
            for v,_,_,n,_ in priority_buys) and not any(
            a["name"] not in yan["seek"] and a.get("rating",{}).get("lineup",{}).get("routePriority")
            and not a.get("defer") and a["cost"]<=cash-reserve for a in result["offers"])):
        invest=investor_pick(yan,result["offers"],cash-reserve)
        if invest and (invest["then"] or invest.get("nextGain") or not any(
                a.get("rating") and a["rating"]["buyScore"]>=80 and a["name"]!=invest["name"]
                and not a.get("defer") and a["cost"]<=cash-reserve for a in result["offers"])):
            return finish("check",invest["why"],name=invest["name"],slot=invest["slot"],
                          cost=invest["cost"],yanInvestor=invest)
        if owned_search:
            return finish("check",owned_search["why"],name=owned_search["gear"],cost=0,
                          recruit=brief_offer(owned_search))
        if linked:
            for a in result["offers"]:
                gear=a.get("gear",{})
                recruit=gear.get("recruit") or {}
                if recruit.get("investor") and gear["buyScore"]>=80 and not a.get("defer"):
                    return finish("check",recruit["why"],name=a["name"],slot=a["slot"],
                                  cost=a["cost"],recruit=brief_offer(recruit))
    cycles=[a for a in result["offers"] if a.get("hireTrade") and not a.get("defer")]
    if (not cycles and not lock and not sale and not priority_buys and not uncertain
            and not (s.get("target") or s.get("targets"))
            and any(a.get("rating") and not a.get("defer") and a["cost"]<=min(cash-reserve,2)
                    for a in result["offers"])):
        pending=pending_hire(ratings)
        if pending:
            return finish("check",pending["why"],pendingHire=pending)
    if cycles and not uncertain and not lock and not sale and not any(
            a[3] in priority_pairs or a[3]==MIMIC or a[0]>=97 for a in priority_buys):
        # 可按原价变现的牌仍优先。留在整备区时，预算按全价扣款。
        best=swire_first(cycles,cash-reserve) or max(cycles,key=lambda a:(not a["hireTrade"]["net"],a["value"]))
        alternatives=[a["value"] for a in result["offers"] if not a.get("defer")
                      and not a.get("hireTrade") and a["cost"]<=cash-reserve]
        net=best["hireTrade"].get("spend",best["hireTrade"]["net"])
        if net<=0 or (best["value"]>=max(alternatives,default=0) and
                       (not targeted or (best["value"]>=GOLD*4 and cash-reserve-net>=floor))):
            return finish("check",best["hireTrade"]["why"],name=best["name"],slot=best["slot"],cost=best["cost"])
    if targeted and r>1:
        # 自动预留的补强金可用于已明确的防线缺口，手动指定的预留继续保留。
        if uncertain and reserve>manual_reserve:
            flags = combat.get("flags",())
            gaps = []
            if combat.get("coverage",{}).get("unguarded") or any("缺阻挡" in f for f in flags):
                gaps.append("补前排")
            if "空路需复核" in flags:
                gaps.append("补对空")
            for gap in gaps:
                candidates = [a for a in result["offers"] if "rating" in a and not a.get("defer") and
                              a["cost"]<=cash-manual_reserve and not a["rating"]["breaks"] and
                              gap in a["rating"]["reasons"] and a["rating"]["use"]!="整备区"]
                if candidates:
                    item = max(candidates,key=lambda a:a["rating"]["plainBuyScore"])
                    return finish("defend",f"先确认{item['name']}能否{gap}，可动用补强预留金",
                                  name=item["name"],cost=item["cost"],slot=item["slot"])
        # 先看确定合成，再比较本店、刷新、上本与保留现金。
        certain = [a for a in priority_buys if a[3] in priority_pairs or a[3]==MIMIC or a[0]>=97]
        if certain:
            _,neg,slot,n,why = max(certain)
            return finish("buy",f"先拿{n}，{why}",name=n,cost=-neg,slot=slot)
        usable = [a for a in result["offers"] if a["cost"]<=cash-reserve and not a.get("avoidSale")
                  and not a.get("defer")]
        take = max(usable,key=lambda a:(a["value"],-a["cost"]),default=None)
        search = max((x for x in result["comparison"] if x["net"] is not None and not x["defer"]),
                     key=lambda x:(x["net"],-x["upgrade"]),default=None)
        if (iberia and take and search and search["level"]==lv and search["net"]>0 and not uncertain
                and iberia["odds"][0]["seek"] and take["name"] not in iberia["seek"]
                and take.get("rating",{}).get("lineup",{}).get("role") in ("羁绊补位","过渡")
                and cash-reserve-take["cost"]<iberia["buyCost"]+via_roll):
            # 只拦即将花掉最后一次有效刷新的过渡牌，不限制点亮六伊、输出或保命补强。
            return finish("roll","保留伊比利亚的刷新和买牌费",cost=via_roll)
        # 只在买牌和刷新相差不超过一次刷新、且还能买到空弦时，保留核心预算。
        if (take and search and search["level"]==lv and search["net"]>0
                and abs(take["value"]-search["net"])<=GOLD and lv in (3,4) and r<12
                and ratings.held["霍尔海雅"] and not ratings.held["空弦"]
                and "rating" in take and take["name"] not in ("空弦",WARF,CLOUD)
                and not set(take["rating"]["unlocks"]).intersection(ratings.focus.need)
                and not take["rating"]["strong"] and not take["rating"]["elite"]
                and (s.get("route")=="四合院" or "精准" in ratings.focus.need
                     or (ratings.routes and ratings.routes["applied"] and ratings.routes["picks"]
                         and ratings.routes["picks"][0]["name"] in COURTYARD))):
            before=roll_buy(pool,lv,["空弦"],cash-reserve,free,vision)
            after=roll_buy(pool,lv,["空弦"],cash-reserve-take["cost"],free,vision)
            if before>after:
                return finish("roll",f"先找空弦。买{take['name']}会把本轮刷到并买下空弦的概率从{before:.1%}降到{after:.1%}",
                              cost=via_roll,seek=["空弦"])
        if take and take["value"]>0 and (not search or take["value"]>=search["net"]):
            if take.get("hireTrade"):
                return finish("check",take["hireTrade"]["why"],name=take["name"],
                              slot=take["slot"],cost=take["cost"])
            v = take.get("rating")
            why = "，".join(v["reasons"]) if v else take["gear"]["reason"]
            return finish("buy",f"先拿{take['name']}，{why or '本店净收益更高'}",
                          name=take["name"],cost=take["cost"],slot=take["slot"])
        if (ratings.routes and ratings.routes["applied"] and lv<=2 and r>=6 and
                len(choices)>1 and choices[1]["wallet"]>=via_roll+3):
            return finish("upgrade",f"道中仍在低本，先升到{lv+1}本找核心",level=lv+1,cost=cost)
        if search and search["net"]>0:
            if search["level"]>lv:
                return finish("upgrade",f"先升到{lv+1}本，按新标价重算",level=lv+1,cost=cost,
                              planLevel=search["level"])
            return finish("roll",f"留在{lv}本刷一次，按新店重算",cost=via_roll)
        if r<15 and lv>=4 and goals and 2<=cash-reserve<floor+via_roll and not lock:
            return finish("scout","预算不足以现刷现买，先比较冻结或当轮补强")
        if not lock:
            return finish("hold","本店和短期刷新收益偏低，检查站位及余钱用途，离开休整期会清空资金")
    if priority_buys:
        score,neg,slot,n,why = max(priority_buys)
        if n in shop.GEAR:
            item=next(a["gear"] for a in result["offers"] if a["slot"]==slot)
            return finish("gear",f"先拿{n}，{why}",name=n,cost=-neg,slot=slot,target=item["target"])
        return finish("buy", f"先拿{n}，{why}",name=n,cost=-neg,slot=slot)
    if lock and not free and cash-reserve<floor+shop.PAY:
        n = max(lock)[1]
        return finish("freeze",f"若要保留{n}就冻结，代价是放弃下轮对应栏位的自然换牌",name=n)
    # 不把碰出六阶当作一定拿到指定六阶，也不把最后一刷看见的牌当成能买。
    def rank_level(row):
        # 没有开启目标评分时，按百分制比较目标可购概率与上本修正。
        return (100*row["buy"]+row.get("levelDelta",0),row["sixAccess"],-row["upgrade"])
    best = max((a for a in choices if not a.get("victoriaHold")),key=rank_level)
    if lv==5 and pair:
        notes.append("五本已能碰六阶，普通刷新仍只出一至五阶。比较时先留合成费")
        if len(choices)>1 and choices[1]["sixAccess"] < now["sixAccess"] and not s.get("targets") and not s.get("target"):
            best = now
    if cost is not None and lv<5 and len(choices)>1 and not choices[1].get("victoriaHold") and not s.get("targets") and not s.get("target"):
        if (cost==0 or (r>=6 and lv<=2 and choices[1]["wallet"]>=via_roll+3)) and best==now:
            best = choices[1]
    if wait_four and best["level"]>4:
        best=max((a for a in choices if a["level"]<=4),key=rank_level)
    if best["level"]>lv:
        return finish("upgrade",f"先升到{lv+1}本，再按实价重算，当前可比较到{best['level']}本",
                      level=lv+1,cost=cost,planLevel=best["level"])
    if now["buy"]>0:
        return finish("roll",f"留在{lv}本找目标，至少留{floor}金买牌，刷一次后重算",cost=via_roll)
    if lv==5 and now["complete"] and any(pool.cards[n].tier==6 and pool.cards[n].remaining for n in goals):
        return finish("roll","五本先找已有对子的第三张，碰六阶三选一，不能保证指定人选",cost=via_roll)
    if r<15 and cash-reserve>=2 and goals and lv>=4:
        return finish("scout","钱不够直接买核心，先 D 一次，命中后比较冻结与卖闲牌")
    return finish("hold","没有能直接兑现的目标，先检查站位和下一回合需求")
