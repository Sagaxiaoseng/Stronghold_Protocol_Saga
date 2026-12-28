"""只计算 D 牌和买入。每步都使用本回合的名单、预算与实际库存。"""
from stronghold.core.board import OPS,RULES,shop,planner
from stronghold.strategy.ratings import Ratings,counts,activated
from stronghold.market.economy import pairs, five_timing, defense_pick, investor_before_merge
from stronghold.market.synergy_lock import lock_context, agility_lock
from stronghold.market.offer_value import gear_score, orb_review
from stronghold.strategy.miracle import fee, market, MEMBERS
from stronghold.market import fund_plan
from stronghold.market import coin_budget
from stronghold.market.market_guards import vision_guard, INVESTORS
from stronghold.market.investor_value import card_value, recruit_value
from stronghold.market.yan_trade import QIU, SWIRE, investor_window, investor_pick, on_purchase, swire_first
from stronghold.market.roll_targets import update_targets, reweight, unit_priority, unit_score, shop_pair, reward_offer
from stronghold.strategy.lineup_value import hire_trade, copy_target, hire_increment, pending_hire
from stronghold.market.recruit_gear import RECRUIT, HR, inventory_plan, recruit_available, describe
from stronghold.market.sale_value import sale_values, trade, check_sell_plan
from stronghold.strategy.miracle_opening import fund_opening
from stronghold.combat.estimate import plan as estimate
from stronghold.strategy.opening_roster import with_opening

LOW,HIGH=60,80
GEAR=shop.GEAR

def names(store):
    return [c if isinstance(c,str) else c.get("name") or ("-" if c.get("kind")=="empty" else "?") for c in store]


def prepare(s,orders,*,previous=None):
    s=with_opening(s)
    r,lv=s["round"],s["level"]
    if not (1<=r<=15 and 1<=lv<=6 and s["life"]>0 and s["coins"]>=0):
        raise ValueError("错误的回合或余额")
    if orders.get("round")!=r:
        raise ValueError("名单回合过期")
    for k in ("floor","reserve","rolls","free"):
        if type(orders.get(k,0))!=int or orders.get(k,0)<0:
            raise ValueError("预算与次数必须为非负整数")
    if s.get("upgradeReserve"):
        reserve=shop.whole(s.get("upgradeReserve",0),"预留费用")
        orders=dict(orders,reserve=max(orders.get("reserve",0),reserve))
    if orders.get("reserve",0)>s["coins"] or orders.get("rolls",0)>30:
        raise ValueError("超出本轮预算或刷新上限")
    if type(orders.get("maxBuys",1))!=int or not 1<=orders.get("maxBuys",1)<=6:
        raise ValueError("单次指令最多买入 1 至 6 张")
    if type(orders.get('gearLast',False))!=bool:
        raise ValueError('gearLast 需填写布尔值')
    if type(orders.get('dynamicTargets',True))!=bool:
        raise ValueError('dynamicTargets 需填写布尔值')
    if any(type(orders.get(k,False))!=bool for k in ("autoFreeze","lastShop")):
        raise ValueError("冻结开关需为布尔值")
    if not isinstance(orders.get("lockTargets",[]),list) or any(n not in OPS for n in orders.get("lockTargets",[])):
        raise ValueError("锁店目标需为干员名列表")
    if not orders.get("weights"):
        raise ValueError("缺少模型目标")
    for group in orders.get("alternatives",[]):
        if (not isinstance(group,list) or len(set(group))<2 or
                any(n not in orders["weights"] for n in group)):
            raise ValueError("同一缺口的替补组必须包含至少两个已赋权目标")
    for n,w in orders["weights"].items():
        if n not in OPS and n not in GEAR:
            raise ValueError("未知目标 "+n)
        if type(w) not in (int,float) or not 0<=w<=100:
            raise ValueError("权值需在 0 至 100")
    if not 0<=orders.get("low",LOW)<orders.get("high",HIGH)<=100:
        raise ValueError("档位重叠")
    # 不将地图默认障碍假设覆盖实机已确认的站位。
    state=dict(s,mode="个人20",active=activated(counts(s["roster"])),store=[],free=orders.get("free",0),
               upgradeReserve=orders.get("reserve",0))
    state.pop("_routes",None)
    if "transferTargets" in orders:
        state["transferTargets"]=orders["transferTargets"]
    forecast,_=estimate(state,combat_only=True)
    combat={k:forecast[k] for k in ("verdict","mass","margin","enemyMix","cases","coverage","flags","agilityWarning") if k in forecast}
    if orders.get("enemy"):
        combat["enemyMix"].update(orders["enemy"])
    if "risk" in orders:
        if orders["risk"] not in ("宽裕","临界","高危"):
            raise ValueError("无法确定风险")
        combat["verdict"]=orders["risk"]
    q=Ratings(state,combat)
    stock=market(state)
    pair=pairs(s["roster"])
    table={}
    weights=dict(orders["weights"])
    q.noRecruit={n for n,w in weights.items() if w==0}
    if not orders.get("dynamicTargets",True):
        q.noRecruit.update(INVESTORS-weights.keys())
    q.investorFloor=orders.get("floor",3)
    q.investorRolls=orders.get("rolls",0)
    yan=q.investorPlan=investor_window(q,stock)
    guard=vision_guard(s,(s.get("sellPlan") or {}).get("sell",()))
    pool={k for k,v in OPS.items() if v.get("tier") and v["tier"]<=lv}
    pool.update(n for n,tier in s.get("custom",{}).items() if tier<=lv)
    for n in sorted((set(weights)|set(GEAR)|pool)-RECRUIT):
        gear=n in GEAR
        if gear:
            item=GEAR[n]
            cost=item["basePrice"]
            raw=gear_score(n,q,pair,cost)
        else:
            item=OPS[n]
            price=item.get("price")
            if price is None:
                tier=s.get("custom",{}).get(n,6)
                price=shop.RULES["customPool"]["price"][str(tier)]
            cost=fee(n,price,s["layers"].get("远见",0))
            raw=q.next_copy(n)
        dynamic=raw["buyScore"]
        basis=""
        if n not in weights:
            points=min(70,.68*dynamic)
        elif gear:
            points=.85*weights[n]+.15*dynamic
        else:
            weights[n],dynamic,basis=unit_priority(q,n,raw,weights[n])
            points=unit_score(weights[n],dynamic)
        outside=not gear and (n not in stock.cards or not stock.cards[n].remaining)
        reject=("本局禁用或已无库存" if outside else raw.get("excluded") or raw.get("defer"))
        first_part=bool(gear and raw.get("transfer") and not raw["transfer"]["ready"])
        if first_part:
            points=min(points,73)  # 明确囤第一件仍要复核，不在 D 牌过程中直接买。
        if reject or weights.get(n)==0:
            points=0
        table[n]=dict(name=n,kind="gear" if gear else "unit",cost=cost,
                      model=weights.get(n),dynamic=dynamic,score=round(points,1),
                      reason=reject or "",excluded=outside or bool(raw.get("excluded")),target=raw.get("target"),merge=n in pair,
                      firstPart=first_part,openingPick=raw.get("openingPick",False))
        if not gear and n in weights:
            table[n].update(requested=orders["weights"][n],rawDynamic=raw["buyScore"],basis=basis)
        if not gear:
            table[n]["lineup"]=raw["lineup"]
            if "yu" in raw:
                table[n]["yu"]=raw["yu"]
            if "leeIncome" in raw:
                table[n]["leeIncome"]=raw["leeIncome"]
            if "investor" in raw:
                table[n]["investor"]=raw["investor"]
            if (n not in weights and not reject and orders.get("dynamicTargets",True)
                    and raw["lineup"]["routePriority"] and not (s.get("target") or s.get("targets"))):
                # 这轮名单没有列入的核心牌只停下来确认，不替代显式零权重。
                table[n].update(score=max(orders.get("low",LOW),table[n]["score"]),
                                reviewOnly=raw["lineup"]["why"])
            if raw.get("stackFit"):
                table[n]["stackFit"]=raw["stackFit"]
                if n not in weights and not reject and raw["stackFit"]["value"]>=70 and orders.get("dynamicTargets",True):
                    table[n]["score"]=max(orders.get("low",LOW),table[n]["score"])
            if raw.get("checkFit") and not reject and weights.get(n)!=0:
                table[n].update(reviewOnly=raw["checkFit"],score=min(table[n]["score"],orders.get("high",HIGH)-.1))
        if (raw.get("swiftDelta") and not reject and orders.get("dynamicTargets",True)
                and n not in weights and not (s.get("target") or s.get("targets"))):
            # 名单外的迅捷补位只交回复核。W 已下场、迅捷已亮时，重算自然取消。
            why=f"考虑让{n}与W开迅捷，W休整末可加{raw['swiftRest']:g}层，核对上场与替换位置"
            table[n].update(score=max(orders.get("low",LOW),points),
                            opportunity=dict(bond="迅捷",auto=False,why=why))
        if raw.get("reviewOnly") and weights.get(n)!=0:
            table[n].update(reviewOnly=raw["reason"],score=max(orders.get("low",LOW),round(points,1)))
    if previous and orders.get("dynamicTargets",True):
        reweight(previous,table)
    gaps,pending=update_targets(q,orders,table)
    if q.precisionReserves:
        pending["精准"]=list(q.precisionReserves)
    if orders.get("dynamicTargets",True):
        low,high=orders.get("low",LOW),orders.get("high",HIGH)
        copy=copy_target(state)
        if copy and "塞雷娅" in table and table["塞雷娅"]["model"]!=0 and not table["塞雷娅"]["reason"]:
            v=table["塞雷娅"]
            v.update(copyTarget=copy,score=max(low,v["score"]))
        for n,card in table.items():
            if (card["kind"]!="unit" or card["model"]==0 or card["merge"]
                    or card["excluded"] or card.get("opportunity") or card["score"]>=high
                    or n in orders.get("lockTargets",[]) or n==s.get("target") or n in (s.get("targets") or [])):
                continue
            offer=hire_trade(q,n,card["cost"],s["coins"]-orders.get("reserve",0))
            if not offer:
                continue
            priority=round(low+(high-low)*min(.98,max(0,(offer["score"]-55)/40)),1)
            if priority>card["score"] or (offer.get("yanTrade") and (q.held[n] or n==SWIRE)):
                # 可以胜过一般中档牌，但即使原始估值超过自动买入线，买卖也要单独核对。
                card.update(hireTrade=offer,initial=card["score"],
                            reason="",score=min(max(card["score"],priority),high-.1))
    for n in pair:
        if n in table:
            table[n]=reward_offer(table[n],orders,s["coins"]-orders.get("reserve",0))
    goals={n:v["score"] for n,v in table.items() if v["kind"]=="unit" and v["score"]>=orders.get("high",HIGH)}
    q.noRecruit={n for n,w in weights.items() if w==0}
    q.investorWindow=yan if orders.get("recruitTargets",s.get("recruitTargets")) is None else None
    q.s=dict(q.s)
    if "recruitTargets" in orders:
        q.s["recruitTargets"]=orders["recruitTargets"]
    elif goals and not (s.get("target") or s.get("targets") or s.get("recruitTargets") is not None):
        q.s["recruitTargets"]=goals
    for n in sorted(RECRUIT):
        cost=GEAR[n]["basePrice"]
        raw=gear_score(n,q,pair,cost)
        offer=raw.get("recruit")
        points=raw["buyScore"] if offer and weights.get(n)!=0 else 0
        if n in weights:
            points=min(points,weights[n])
        table[n]=dict(name=n,kind="gear",cost=cost,model=weights.get(n),dynamic=raw["buyScore"],
                      score=points,reason=raw.get("defer",""),target=raw.get("target"),
                      recruit=offer,merge=False,firstPart=False,openingPick=False)
    # 本轮不急着再买一张，不代表已持有的那张可以低价卖掉。
    book=sale_values(q,orders["weights"])
    fund=None
    if fund_plan.applies(state):
        fund=fund_plan.prepare(state,combat,stock,q,weights=weights)
        if fund:
            for n,f in fund["units"].items():
                v=table.get(n)
                if (v and weights.get(n) and not v["reason"] and f["score"]>v["score"]):
                    v.update(dynamic=f["dynamic"],score=f["score"],basis=f["reason"])
    unknown_hires=(orders.get("dynamicTargets",True) and not q.danger and s.get("hires") is None
                   and bool(hire_increment(q.field,q.active,0)) and len(q.bench)<RULES["maxDeck"])
    disabled=sorted(n for n,v in table.items() if v["model"]==0 and not v["reason"]
                    and v.get("lineup",{}).get("routePriority"))
    return dict(mode=state["mode"],actualDifficulty=s.get("actualDifficulty"),disabledTargets=disabled,
                yanInvestor=yan,
                combat=combat,round=r,level=lv,life=s["life"],coins=s["coins"],orders=orders,table=table,
                saleBook=book,saleWarning=check_sell_plan(s,book),unknownHires=unknown_hires,
                gaps=gaps,pending=pending,pendingHire=pending_hire(q) if orders.get("dynamicTargets",True) else None,
                recruitGear=inventory_plan(q),coinAmounts=coin_budget.amounts(s),
                closing=bool(s.get("endTurn") or s.get("setupPending")),
                vision=guard,orbReview=orb_review(q) if lv==6 and weights.get("缪尔赛思")!=0 else None,
                five=q.five if r<14 and state.get("transferTargets")!={} and weights.get("缪尔赛思")!=0 else None,
                openingStep=fund_opening(s),fundContext=fund,
                agility=lock_context(q,stock) if orders.get("dynamicTargets",True) else None,
                fiveTiming=five_timing(state,combat,stock,q,orders.get("reserve",0)),
                custom=s.get("custom",{}),maxBoard=s.get('maxBoard',8),occupied=len(q.field),
                bench=len(q.bench),free=orders.get("free",0))


def after_buy(order,name):
    """本次指令内填上缺口即降权。下回合可重新以追金为目标。"""
    weights=dict(order["weights"])
    if name in weights:
        weights[name]=min(weights[name],75)
    for group in order.get("alternatives",[]):
        if name in group:
            for other in group:
                if other!=name:
                    weights[other]=0
    return dict(order,weights=weights)


def replan_purchase(s,plan,item,post):
    """只接收已核对的普通买入。新牌先在整备区，不能提前点亮在场盟约。"""
    if item["kind"]!="unit" or item["merge"] or post["coins"]!=plan["coins"]-item["cost"]:
        raise ValueError("装备、合成或余额异常需重新读取局面")
    roster=s["roster"]
    uid=max((u["uid"] for u in roster if isinstance(u.get("uid"),int)),default=0)+1
    unit=dict(uid=uid,name=item["name"],elite=False,pos=None,equipment=[],facing="右")
    order=dict(after_buy(plan["orders"],item["name"]),free=plan["free"])
    if item["name"]==QIU:
        # 已验单才更新获得层。读买入前的实际人数，不把休整末风絮、夕提前入账。
        from stronghold.market.market_guards import investment
        gain,_=on_purchase(QIU,investment(dict(s,active=activated(counts(roster))))["orbs"])
        s=dict(s,layers={**s["layers"],**{b:s["layers"].get(b,0)+v for b,v in gain.items()}})
    s=dict(s,roster=[*roster,unit],coins=post["coins"],hires=(s["hires"]+1 if s.get("hires") is not None else None),
           free=plan["free"],store=post["store"])
    if "coinSlots" in post:
        s["coinSlots"]=post["coinSlots"]
    s.pop("postMoveVerified",None)
    s.pop("expectedFormation",None)
    s["active"]=activated(counts(s["roster"]))
    s.pop("_routes",None)
    updated=prepare(s,order,previous=plan)
    if item.get("freezeAfter"):
        # 购买后同名牌会降权，只剩一张，仍须保留原先确定的锁店目标。
        updated["pendingFreeze"]=item["freezeAfter"]
    return s,updated


def split_offer(plan,card,store,cash):
    """同店至少两张、只够一张。买后仍按原槽位验证剩牌，不跨合成奖励。"""
    order=plan["orders"]
    n=card["name"]
    if (plan["round"]>=15 or not order.get("autoFreeze",True) or card["kind"]!="unit"
            or card["merge"] or card["model"]==0 or card["cost"]<=0 or cash>=2*card["cost"]
            or card["score"]<order.get("low",LOW) or store.count(n)<2):
        return
    remaining=store.copy()
    remaining[card["slot"]-1]="-"
    return dict(name=n,slot=remaining.index(n)+1,store=remaining)


def funding_review(plan,card,store,cash,lock):
    """建议是否值得变现。只在确认出售且重新读到账面金额后才允许购买。"""
    if (card["kind"]!="unit" or card["model"]==0 or plan["closing"] or
            (card["model"] is None and not card.get("opportunity",{}).get("auto"))):
        return
    if split_offer(plan,card,store,cash):
        card=dict(card,slot=max(i for i,n in enumerate(store,1) if n==card["name"]))
    split=split_offer(plan,card,store,cash)
    proposal=trade(plan["saleBook"],card,cash,plan["bench"],lock=bool(lock or split),
                   reserve=plan["orders"].get("reserve",0))
    if not proposal or not proposal["worth"]:
        return
    sell="、".join(f"{a['name']}#{a['uid']}" for a in proposal["sell"])
    why=f"建议卖{sell}回收{proposal['refund']}金，核对后买{card['name']}"
    if split:
        proposal["freezeAfter"]=split
        why+=f"，买一张后冻结第{split['slot']}格的另一张"
    return dict(card,op="review",salePlan=proposal,why=why)


def freeze_target(plan,obs,rolls,*,ending=False):
    """在最后一次刷新、预算耗尽或买入批次结束前检查剩余槽。R15 无下轮。"""
    order=plan["orders"]
    if plan["round"]>=15 or not order.get("autoFreeze",True) or obs.get("frozen") is True:
        return
    cash=plan["coins"]-order.get("reserve",0)
    floor=order.get("floor",3)
    last=(ending or order.get("lastShop") or rolls>=order.get("rolls",0)
          or (rolls>0 or not order.get("reserve")) and cash<floor+int(not plan["free"]))
    if not last:
        return
    high=order.get("high",HIGH)
    wanted=[]
    store=names(obs.get("store") or [])
    for slot,n in enumerate(store,1):
        v=plan["table"].get(n)
        if not v or v["kind"]!="unit" or v["reason"] or v["model"]==0:
            continue
        # 本轮无法调入时仍可留到下轮，买入路径另行校验可用位置。
        v=shop_pair(v,store,order.get("low",LOW),for_lock=True)
        explicit=n in order.get("lockTargets",[])
        if (v.get("hireTrade") or v.get("lineup",{}).get("triple",{}).get("rewardOnly")) and not explicit:
            continue
        priority=v["score"]>=high and (v["model"] is not None or v.get("opportunity",{}).get("auto"))
        # 两张同店的中档目标或能合成的最后一张，错过的代价高于普通单卡。
        pair_value=(v["model"] is not None and v["score"]>=order.get("low",LOW)
                    and (v["merge"] or store.count(n)>=2))
        if (priority or explicit or pair_value or v.get("copyTarget")) and (ending or v["cost"]>cash or plan["bench"]>=RULES["maxDeck"]):
            wanted.append((explicit,priority or pair_value,v["score"],slot,n))
    if wanted:
        *_,slot,n=max(wanted)
        why=plan["table"][n].get("copyTarget") or f"保留{n}到下一回合"
        return dict(op="freeze",name=n,slot=slot,why=why+"，冻结整店")
    disabled={n for n in store if order["weights"].get(n)==0}
    return agility_lock(plan.get("agility"),store,cash,ending=ending,disabled=disabled)


def _refresh_gear(window,item,cash):
    if not item.get("investor"):
        return item
    outcomes={tuple(names):p for names,p in item["outcomes"]}
    new=recruit_value(dict(window,recruitAll=item["recruitAll"]),outcomes,cash,item["price"],
                      hr=item["gear"]==HR,owned=item["owned"])
    result=dict(item,score=new["score"],value=new)
    result["why"]=describe(item["gear"],result)
    return result


def _refresh_card(window,v,cash):
    """只重算眼前这一店。复用原始卡池，扣除已花的刷新费和次数。"""
    if (v.get("recruit") or {}).get("investor"):
        offer=_refresh_gear(window,dict(v["recruit"],gear=v["name"]),cash)
        score=offer["score"] if v["model"] is None else min(v["model"],offer["score"])
        return dict(v,recruit=offer,dynamic=offer["score"],score=score)
    if not v.get("investor") or v.get("opportunity") or v.get("hireTrade"):
        return v
    info=card_value(window,v["name"],cash,v["cost"])
    independent=v["investor"]["independent"]
    value=max(independent,info["score"] if info["score"]>=60 else 0)
    if v.get("basis"):
        value=max(value,v["dynamic"])
    points=unit_score(v["model"],value) if v["model"] is not None else min(70,.68*value)
    return dict(v,dynamic=value,score=round(points,1),investor=dict(info,independent=independent))


def decide(plan,obs,rolls=0,*,preview=False):
    order=plan["orders"]
    guard=plan.get("vision",{})
    if guard.get("reject"):
        return dict(op="review",why=guard["message"])
    if plan.get("saleWarning"):
        return dict(op="review",why=plan["saleWarning"])
    level = plan.get("actualDifficulty")
    actual = obs.get("actualDifficulty")
    same = planner.personal_difficulty(level) and planner.personal_difficulty(actual) and level==actual
    if preview and level is None and actual is None:
        same = True  # 仅限离线预览。实操 confirmed 始终要求两帧真实难度。
    if (obs.get("screen")!="shop" or not same or
        any(obs.get(k)!=plan[k] for k in ("round","life","level","coins"))):
        return dict(op="review",why="画面、回合或余额变化")
    step=plan.get("openingStep")
    if step and step["op"]!="upgrade":
        # D 牌脚本只负责刷新和买牌，基金、升级和核价交回上层。
        return dict(op="review",why=step["text"])
    store=names(obs.get("store") or [])
    rule=planner.DB["staticRules"]["shop"][planner.SOLO][plan["level"]-1]
    slots=rule["charChessCount"]+rule["itemCount"]
    if len(store)!=slots or not any(n!="-" for n in store):
        return dict(op="review",why="商店未展开或正在变化")
    if len(store)>=4 and all(n=="-" for n in store[:-3]) and all(
            n not in ("-","?") and OPS.get(n,{}).get("tier",0)>plan["level"] for n in store[-3:]):
        return dict(op="review",why="疑似合成后三选一")
    cash=obs["coins"]-order.get("reserve",0)
    window=plan.get("yanInvestor")
    if window:
        window=dict(window,model=dict(window["model"],free=plan["free"],
                                      rolls=max(0,order.get("rolls",0)-rolls)))
    floor=order.get("floor",3)
    low,high=order.get("low",LOW),order.get("high",HIGH)
    available=[]
    repair=[]
    for i,n in enumerate(store,1):
        if n=="-":continue
        v=plan["table"].get(n)
        if (not v or (v["kind"]=="gear")!=(i<=rule["itemCount"]) or
                (v["kind"]=="unit" and (OPS[n].get("tier") or plan["custom"].get(n,7))>plan["level"])):
            return dict(op="review",why=f"第{i}槽未确认",slot=i)
        if (not v.get("excluded") and guard.get("restore") and len(guard["names"])==1 and n in MEMBERS["远见"]
                and n not in guard["names"] and v["cost"]<=cash and v["model"]!=0):
            repair.append(dict(v,slot=i))
        if window and not v["reason"] and v["model"]!=0:
            v=_refresh_card(window,v,cash)
        v=reward_offer(v,order,cash)
        if not v["reason"] and v["score"]>0:
            available.append(dict(shop_pair(v,store,low),slot=i))
    if plan.get("pendingFreeze"):
        pending=plan["pendingFreeze"]
        if (store!=pending["store"] or plan["round"]>=15 or not order.get("autoFreeze",True)
                or order["weights"].get(pending["name"])==0):
            return dict(op="review",why="购买后剩余店面或锁定条件变化，先核对")
        return dict(op="freeze",name=pending["name"],slot=pending["slot"],
                    why=f"已买一张{pending['name']}，冻结整店保留另一张")
    lock=freeze_target(plan,obs,rolls,ending=bool(plan.get("lockOnly") or plan.get("closing")))
    if plan.get("closing"):
        return lock or dict(op="stop",why="停止刷新，核对站位")
    if not (plan.get("lockOnly") or step or repair):
        coins=coin_budget.review(plan,obs,store,available,low)
        if coins:
            return coins
    if plan.get("lockOnly"):
        # 已达本批购买上限，仍可把筹资建议交回复核，不能直接接着买。
        target=next((a for a in available if lock and a["slot"]==lock["slot"]),None)
        if target and target["cost"]>cash:
            sale=funding_review(plan,target,store,cash,lock)
            if sale:
                return sale
        return lock or dict(op="review",why="收尾锁店目标已变化")
    if lock and lock.get("members") and not repair:
        # 两张同时出现且都能上场，才给该店的灵巧组合计入点亮价值。
        if plan["round"]<=4 and all(n in store for n in lock["members"]):
            for a in available:
                if (a["name"] in lock["members"] and (a["model"] or 0)>=high
                        and a["cost"]<=cash and a["dynamic"]<72):
                    a.update(dynamic=72,score=unit_score(a["model"],72),basis="同店可开灵巧")
        if not any(a["cost"]<=cash and a["score"]>=low for a in available):
            return lock
    # 持牌评分可复用，但每次刷新后都要重新比较现货与升级，不能沿用上一店的动作。
    ctx=plan.get("fundContext")
    if ctx and not repair:
        stock=[a for a in available if a["kind"]=="unit" and (a["model"] is None or a["score"]>=low)]
        move,_=fund_plan.choose(ctx,stock,cash,plan["free"],rolls=rolls,frozen=obs.get("frozen"))
        if move and move["op"]=="buy":
            card=next(a for a in stock if a["slot"]==move["slot"])
            # 动态策略可以建议补对子，仍须遵守本批自动购买名单。
            if card["model"] is None or card["score"]<high:
                return dict(card,op="review",why=move["text"])
            available=[card]
        elif move and move["op"]=="freeze":
            if order.get("autoFreeze",True) and obs.get("frozen") is not True:
                return dict(op="freeze",name=move["name"],slot=move["slot"],why=move["text"])
            return dict(op="review",why=move["text"])
        elif move and move["op"]!="roll":
            return dict(op="stop" if move["op"]=="hold" else "review",why=move["text"])
    if repair and not step:
        # 没有明确高权值的修复卡只停下复核，不扩大自动买入名单。
        card=min(repair,key=lambda a:(a["cost"],-a["score"]))
        if card["score"]<high or card["model"] is None or card["reason"]:
            return dict(card,op="review",why="可恢复远见，核对后再刷新")
        available=[card]
    if not repair and plan.get("orbReview"):
        orb=next((a for a in available if a["name"]=="缪尔赛思"),None)
        if orb and orb["cost"]<=cash and (orb["score"]<high or orb["model"] is None):
            return dict(orb,op="review",why=plan["orbReview"])
    if step:
        # R1 先拿能保留升级费的首发四选，其他操作暂停，交回上层升本。
        available=[a for a in available if a["openingPick"] and a["cost"]+step["cost"]<=cash]
    visible={a["name"] for a in available if a["kind"]=="unit" and a["cost"]<=cash}
    available=[a for a in available if not a.get("recruit") or recruit_available(a["recruit"],visible,cash)]
    inventory=[_refresh_gear(window,a,cash) for a in plan.get("recruitGear",()) if recruit_available(a,visible,cash)]
    inventory=sorted((a for a in inventory if not a.get("investor") or a["score"]>=low),
                     key=lambda item:-item["score"])
    if inventory:
        available=[v for v in available if not ((v.get("recruit") or {}).get("investor")
                   and any(a.get("investor") and a["score"]>=v["score"] for a in inventory))]
    # 同店有尚未持有的主输出，优先为主输出留位。投资人的未来层数不能替代终端。
    if plan.get("yanInvestor") and not (lock or repair or step):
        finishers=[a for a in available if a["score"]>=low and a.get("lineup",{}).get("routePriority")
                   and a["lineup"]["role"]=="输出核心" and not a["lineup"]["ownedCopies"]]
        if finishers:
            available=finishers
    # 同一缺口有可负担的替代品时，先比较能买到的选择。单次刷新不用重算整支队伍。
    affordable={a["opportunity"]["bond"] for a in available if "opportunity" in a and a["cost"]<=cash}
    available=[a for a in available if not (a["cost"]>cash and a.get("opportunity",{}).get("bond") in affordable)]
    available.sort(key=lambda a:(-a["score"],-a.get("hireTrade",{}).get("score",0),a["cost"],a["slot"]))
    # 本店最后一名投资人与仇白/诗怀雅同现时先检查顺序。新一刷要用眼前余额重算。
    invest=None
    if (plan.get("yanInvestor") and not repair and not step and not lock and not inventory
            and not any(a["score"]>=low and a["merge"] and not a["lineup"]["rewardOnly"] for a in available)):
        invest=investor_pick(window,available,cash)
        if invest and not any(a["score"]>=high and a["name"] not in (invest["name"],invest["then"])
                              for a in available):
            first=next(a for a in available if a["slot"]==invest["slot"])
            if invest["then"] or invest.get("nextGain") or not any(
                    a["score"]>=max(low,invest["value"]["score"]) and a["name"]!=invest["name"] for a in available):
                if first["model"] is None or first["score"]<high or first.get("hireTrade"):
                    return dict(first,op="review",yanInvestor=invest,why=invest["why"])
                available=[first]
    if plan.get("five") and not repair:
        sequence=investor_before_merge(plan["five"],available,cash,plan["bench"])
        if sequence:
            first,third=sequence
            if third["score"]>=low:
                if first["model"] is None or first["score"]<high:
                    return dict(first,op="review",why=f"先补{first['name']}可亮投资人，再碰{third['name']}，核对转职需求")
                available=[first]
    if not (lock or repair or inventory or any(
            a["score"]>=high or a["merge"] and a["score"]>=low for a in available)):
        free_cycle=swire_first(available,cash)
        if free_cycle:
            return dict(free_cycle,op="review",why=free_cycle["hireTrade"]["why"])
    for a in available:
        if a["score"]<low: break
        if a.get("hireTrade"):
            if (not lock and not repair and not inventory and a["cost"]<=cash
                    and not any(v.get("merge") and v["score"]>=low for v in available)):
                return dict(a,op="review",why=a["hireTrade"]["why"])
            continue
        if a["cost"]>cash:
            if a["score"]>=high:
                sale=funding_review(plan,a,store,cash,lock)
                if sale:
                    return sale
                if lock:
                    return lock
                return dict(a,op="review",why="资金不足，未找到划算的出售方案，复核是否留店")
            continue
        offer=a.get("recruit")
        if offer:
            if offer.get("investor"):
                return dict(a,op="review",why=offer["why"])
            if (a["name"]==HR or a["score"]<high or
                    (a["model"] is None and not offer["certain"]) or plan["bench"]>=10):
                return dict(a,op="review",why=f"给{offer['carrier']}找{offer['seek']}，核对消耗与候选")
        if a.get("reviewOnly"):
            return dict(a,op="review",why=a["reviewOnly"])
        if a.get("firstPart"):
            return dict(a,op="review",why="转职还缺另一件材料，复核是否先买")
        adaptation=a.get("opportunity")
        if adaptation and (not adaptation["auto"] or a["score"]<high):
            return dict(a,op="review",why=adaptation["why"])
        split=split_offer(plan,a,store,cash)
        if (split and plan["bench"]<RULES["maxDeck"] and not step and plan["combat"]["verdict"]!="高危"
                and (a["score"]>=high or a["name"] in order.get("lockTargets",[])
                     or a["name"]=="空弦" and a["model"] is not None)):
            # 同名同价优先买右侧，保留左侧。先前建议卖牌时也按这个顺序显示。
            a=dict(a,slot=max(i for i,n in enumerate(store,1) if n==a["name"]))
            split=split_offer(plan,a,store,cash)
            return dict(a,op="buy",freezeAfter=split,why=f"买一张{a['name']}，核实扣款后冻结剩余同名牌")
        if a["score"]<high or (a["model"] is None and not adaptation and not offer):
            return dict(a,op="review",why=a.get("copyTarget",a.get("lineup",{}).get("why","中间档")))
        if a["kind"]=="unit" and plan["bench"]>=RULES["maxDeck"]:
            sale=funding_review(plan,a,store,cash,lock)
            if sale:
                return sale
            if lock:
                return lock
            return dict(a,op="review",why="整备区已满")
        if a["kind"]=="gear" and cash-a["cost"]<floor and not order.get("gearLast") and not (offer and offer["certain"]):
            return dict(a,op="review",why="装备占用核心预算")
        return dict(a,op="buy",**({"why":adaptation["why"]} if adaptation else {}))
    if step:
        return dict(op="review",why=step["text"])
    if lock:
        target=next((a for a in available if a["slot"]==lock["slot"]),None)
        if target:
            sale=funding_review(plan,target,store,cash,lock)
            if sale:
                return sale
        return lock
    if inventory:
        item=inventory[0]
        return dict(op="review",name=item["gear"],recruit=item,
                    why=item.get("why") or f"已有{item['gear']}可给{item['carrier']}找{item['seek']}，先核对再刷新")
    if plan["bench"]<RULES["maxDeck"]:
        extra=max((a for a in available if a.get("hireTrade") and a["cost"]<=cash),
                  key=lambda a:(a["hireTrade"]["score"],-a["cost"]),default=None)
        if extra:
            return dict(extra,op="review",why=extra["hireTrade"]["why"])
    if any(a["kind"]=="unit" and a["cost"]<=min(cash,2)
           and a["model"]!=0 and not a["merge"] for a in available):
        if plan.get("pendingHire"):
            hint=plan["pendingHire"]
            return dict(op="review",pendingHire=hint,why=hint["why"])
        if plan.get("unknownHires"):
            return dict(op="review",why="本轮招募次数 hires 未确认，核对风絮、夕或可露希尔的剩余收益再决定是否买卖")
    if obs.get("frozen") is True:
        return dict(op="stop",why="商店已冻结，保留当前店面")
    rescue=defense_pick(plan.get("fiveTiming"),available,cash)
    if rescue:
        return dict(op="review",name=rescue["name"],slot=rescue["slot"],why=rescue["text"])
    cost=0 if plan["free"] else 1
    if rolls>=order.get("rolls",0) or cash-cost<floor:
        return dict(op="stop",why="达到本轮刷新上限或购牌底线")
    return dict(op="roll",cost=cost)


def confirmed(plan,a,b,rolls):
    if a.get("coinSlots")!=b.get("coinSlots"):
        return dict(op="review",why="两帧不一致")
    if names(a.get("store") or [])!=names(b.get("store") or []) or a.get("remaining")!=b.get("remaining"):
        return dict(op="review",why="两帧不一致")
    first=decide(plan,a,rolls)
    last=decide(plan,b,rolls)
    if first!=last:
        return dict(op="review",why="二次核对不一致")
    if last["op"] in ("buy","roll","freeze") and b.get("remaining")!=plan["maxBoard"]-plan["occupied"]:
        return dict(op="review",why="部署人数与名单不符")
    return last
