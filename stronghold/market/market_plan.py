"""备战决策摘要。最多刷新三次，看到结果后可买一件或继续。"""
from functools import lru_cache

from stronghold.core.board import shop
from stronghold.strategy.miracle import fee
from stronghold.market.offer_value import GOLD, gear_score, value, trade_value
from stronghold.market.recruit_gear import brief_offer
from stronghold.strategy.ratings import Ratings

DEPTH = 3


def distribution(pool, level, items, wallet):
    """按效用降序累计命中率并作差，得到一店能买到的最佳正效用的分布。"""
    slots = pool.rows[level-1]
    total = sum(pool.counts[:level])
    locked = pool.counts[level-1] if pool.guarantee else 0
    gear = {n:shop.gear_capacity(n)-pool.gear_held[n]
            for n,x in shop.GEAR.items() if x["tier"]<=level}
    gear_total = sum(gear.values())
    count = top = equipment = 0
    last, probs = 0., []
    for item in items:
        if item["cost"]>wallet or item["value"]<=0:
            continue
        n = item["name"]
        if n in gear:
            equipment += gear[n]
        else:
            card = pool.cards[n]
            count += card.remaining
            if card.tier==level:
                top += card.remaining
        missed = 1-shop.at_least_one(gear_total,equipment,slots["itemCount"])
        if locked:
            # 保底没中时先扣去一张非目标，再算其余普通栏位。
            missed *= 0 if top==locked else (1-top/locked)*(
                1-shop.at_least_one(total-1,count,slots["charChessCount"]-1))
        else:
            missed *= 1-shop.at_least_one(total,count,slots["charChessCount"])
        p = 1-missed
        if p>last:
            probs.append((item["value"],p-last))
            last = p
    return probs


def search_value(pool, level, items, cash, free, depth=DEPTH):
    """冻结阵容和评分，只让钱包和免费次数变化。未买回池，最多买一件即停。"""
    @lru_cache(None)
    def table(wallet):
        return distribution(pool, level, items, wallet)

    @lru_cache(None)
    def roll(wallet, tickets, left):
        charge = 0 if tickets else shop.PAY
        after = wallet-charge
        if after<0 or not left:
            return 0.
        def draw(new_tickets):
            cont = max(0., roll(after,new_tickets,left-1))
            return cont + sum(p*max(0.,gain-cont) for gain,p in table(after))
        if tickets>1:
            ev = draw(tickets-1)
        else:
            ev = (1-pool.rebate)*draw(0)+pool.rebate*draw(1)
        return ev-GOLD*charge

    if not free and cash<shop.PAY:
        return None
    return round(roll(cash,free,depth),2)


def rated(name, score, cost, **kwargs):
    return dict(name=name,cost=cost,score=score,value=value(score,cost),**kwargs)


def catalogue(s, pool, q, level, pairs, wallet=None):
    from stronghold.strategy.lineup_value import hire_trade
    items = []
    if wallet is None:
        wallet=s.get("coins",0)-(s.get("upgradeReserve") or 0)
    for n,c in pool.cards.items():
        if not c.remaining or c.tier>level:
            continue
        x = q.next_copy(n)
        if x.get("excluded"):
            continue
        price = fee(n,c.price,s["layers"].get("远见",0))
        cycle=hire_trade(q,n,price,wallet) if n not in pairs and not (s.get("target") or s.get("targets")) else None
        if cycle and (x.get("defer") or trade_value(cycle)>value(x["buyScore"],price)):
            # 先付全价。回收的 1 金只影响比较价值，不增加可支付的预算。
            item=rated(n,cycle["score"],price,delta=0,use="留牌" if cycle.get("hold") else "买卖复核",
                       why=[cycle["why"]],hireTrade=cycle)
            item["value"]=trade_value(cycle)
            items.append(item)
            continue
        if x.get("defer") or x.get("checkFit") or x["lineup"]["filler"]:
            continue
        items.append(rated(n,x["buyScore"],price,delta=x["focusDelta"],use=x["use"],
                           replace=x["replace"],why=x["reasons"][:4],link=x["layers"]["link"],
                           linkDelta=x["linkDelta"],routeDelta=x["routeDelta"]))
    for n,c in shop.GEAR.items():
        if c["tier"]>level or shop.gear_capacity(n)<=pool.gear_held[n]:
            continue
        g = gear_score(n,q,pairs,c["basePrice"])
        if g.get("defer"):
            continue
        items.append(rated(n,g["buyScore"],c["basePrice"],delta=g["focusDelta"],
                           target=g["target"],why=g["reason"]))
    return sorted(items,key=lambda x:(-x["value"],x["cost"],x["name"]))


def comparison(s, combat, pool, q, pairs, routes, *, refresh=None):
    """短期刷新价值加三升四解锁核心后的自然店增量，不把未来收入计入当前余额。"""
    free = s.get("free",0)
    out = []
    natural=None
    horizon=min(2,14-s["round"]) if s["level"]==3 and 7<=s["round"]<14 else 0
    for route in routes:
        lv, wallet, upgrade = (route[k] for k in ("level","wallet","upgrade"))
        # 钱包已扣升级和预留，不能按原有余额估算升本后的碰牌收益。
        local = q if lv==s["level"] else Ratings(dict(s,level=lv,coins=wallet,upgradeReserve=0),combat)
        items = catalogue(s,pool,local,lv,pairs,wallet)
        depth = DEPTH
        if refresh is not None:
            # 未买的低权重牌仍在抽卡分母中，只移除它们的命中收益。
            items = [x for x in items if x["name"] not in refresh["skip"]]
            # 底线只限制继续刷，命中后可以用这笔钱买牌。
            # 补强金是刷新底线的一部分，命中后可以用。手动指定的预留始终不可动。
            protected = route["reserve"] - s.get("upgradeReserve",0)
            wallet += protected
            floor = max(refresh["floor"], protected)
            depth = min(depth, refresh["left"], free + max(0,wallet-floor))
            if lv==s["level"]:
                depth = min(depth, refresh["streakLeft"])
        can_buy = wallet-(0 if free else shop.PAY)
        ev = search_value(pool,lv,items,wallet,free,depth) if depth else None
        lock_value = 0
        if (refresh and refresh["lock"] and depth==1 and lv==s["level"] and ev is not None):
            # 最后一刷锁定后还要占用下一轮资金。按半值估算，和可直接买的牌同店取优。
            with_lock = [dict(x,cost=0,value=x["value"]*.5)
                         if x["name"] in refresh["lock"] and x["cost"]>can_buy else x for x in items]
            with_lock.sort(key=lambda x:-x["value"])
            updated = search_value(pool,lv,with_lock,wallet,free,depth)
            lock_value = round(updated-ev,2)
            ev = updated
        good = [x for x in items if x["value"]>0 and x["cost"]<=can_buy]
        units = [x for x in good if x["name"] in pool.cards]
        equips = [x for x in good if x["name"] in shop.GEAR]
        more = [x for x in units if pool.cards[x["name"]].tier>s["level"]]
        # 三本常因高危持续留本。用同一张卡池、相同购买力，比较未来两次自然店的最佳一张。
        # 每轮按 0.8 折现，不外推到五、六本，不给只剩一刷且没有余款的赌博局加分。
        credit=0.
        if horizon and lv<=4 and not (s.get("target") or s.get("targets")):
            natural_value=sum(gain*prob for gain,prob in distribution(pool,lv,items,5))
            if lv==3:
                natural=natural_value
            elif (natural is not None and ev is not None and more and more[0]["value"]>=GOLD*6
                    and can_buy>=more[0]["cost"]+shop.PAY):
                credit=round(max(0,natural_value-natural)*sum(.8**k for k in range(1,horizon+1)),2)
                credit=min(credit,GOLD*upgrade)
        focus = sorted((x for x in items if x["name"] in pool.cards and x["delta"]>0),
                       key=lambda x:(-x["delta"],-x["value"]))
        out.append(dict(level=lv,upgrade=upgrade,wallet=wallet,
                        net=round(ev-GOLD*upgrade+credit,2) if ev is not None else None,
                        cards=units[:5],gear=equips[:2],new=more[:3],focus=focus[:3]))
        if local.victoria and lv==s["level"] and depth:
            from stronghold.strategy.victoria import TOY
            # 投资品不占用整轮找牌机会。用扣费后的实际钱包、原刷新上限重算，
            # 排除刚拿到的玩偶，不能把未消耗的回款提前算成现钱。
            toy=next((x for x in items if x["name"]==TOY),None)
            if toy:
                left=wallet-toy["cost"]
                follow=min(depth,free+max(0,left-floor)) if refresh is not None else depth
                rest=[x for x in items if x["name"]!=TOY]
                out[-1]["afterToy"]=max(0,search_value(pool,lv,rest,left,free,follow) or 0)
        if credit:
            out[-1]["futureShops"]=credit
        if lock_value:
            out[-1]["lockValue"]=lock_value
        if refresh is not None:
            out[-1]["depth"]=depth
    return out


def compact(o):
    """给 LLM 的小摘要。不传整份干员表、全量持牌特质或敌人数据库。"""
    eco = o.get("economy")
    ans = dict(round=o["round"],life=o["life"],risk=o["verdict"],flags=o["flags"],
               action=o["action"],income=o.get("target"))
    if "precisionPace" in o:
        ans["precisionPace"]=o["precisionPace"]
    if "agilityWarning" in o:
        ans["agilityWarning"]=o["agilityWarning"]
    if "supportCheck" in o:
        ans["supportCheck"]=o["supportCheck"]
    if "bossPosition" in o:
        from stronghold.combat.boss_position import brief
        ans["bossPosition"]=brief(o["bossPosition"])
    if not eco:
        return ans
    if "bounty" in o:
        ans["bounties"] = [{k:x[k] for k in ("name","risk","goldCap","advice","duel")}
                           for x in o["bounty"]["choices"]]
    ans.update(focus=eco["focus"],next=eco["next"],notes=eco["notes"],offers=[])
    for k in ("latePlan","fivePlan","eliteChoices","openingPicks","fundPlan","foundation","iberia","windBudget","windOption","pivot","stackPlan","vision"):
        if k in eco:
            ans[k]=eco[k]
    if eco.get("fiveTiming"):
        ans["fiveTiming"]={k:v for k,v in eco["fiveTiming"].items() if k!="defense"}
    if eco.get("courtPlan"):
        ans["courtPlan"]=eco["courtPlan"]
    if eco.get("courtyard"):
        ans["courtyard"]=eco["courtyard"]
    if eco.get("routePlan"):
        ans["routePlan"] = eco["routePlan"]
    if "miracle" in o:
        ans["next"] = o["miracle"]["next"]
    detail = o.get("detail",{})
    if detail.get("loss") or detail.get("bossWin") is False or detail.get("qualify") is False:
        ans["next"] = dict(op="defend",text=o["action"])
    for x in eco["offers"]:
        v = x.get("rating") or x.get("gear")
        if not v:
            continue
        row = rated(x["name"],v["buyScore"],x["cost"],delta=v["focusDelta"],
                    slot=x["slot"],why=v.get("reasons",v.get("reason")))
        if "rating" in x:
            if v["layers"].get("capExtra"):
                row["capExtra"]=v["layers"]["capExtra"]
                row["capAt"]=v["layers"]["capAt"]
            row.update(use=v["use"],replace=v["replace"],link=v["layers"]["link"],
                       combat=v["combat"],partners=v["partners"],linkDelta=v["linkDelta"],routeDelta=v["routeDelta"],
                       acquire=v["layers"]["acquire"],gain=v["layers"]["gain"])
            for key in ("benchmark","frenzy","excluded","swapPlan","hireOutlook","transfer","supportPlan","pairPlan","stackFit","lineup","outputFactor","openingDelta","investor","leeIncome"):
                if v.get(key) is not None:
                    row[key]=v[key]
        else:
            row.update(target=v["target"])
            if v.get("recruit"):
                row["recruit"]=brief_offer(v["recruit"])
            if v.get("transfer"):
                row["transfer"]=v["transfer"]
        if x.get("defer"):
            row["defer"]=x["defer"]
        if x.get("hireTrade"):
            row.update(hireTrade=x["hireTrade"],score=x["hireTrade"]["score"],value=x["value"],
                       use="留牌" if x["hireTrade"].get("hold") else "买卖复核",
                       why=[x["hireTrade"]["why"]],replace=None)
        ans["offers"].append(row)
    if "gearChoices" in eco:
        ans["gearChoices"]=eco["gearChoices"]
    if "recruitGear" in eco:
        ans["recruitGear"]=[brief_offer(a) for a in eco["recruitGear"]]
    if "salePlan" in eco:
        ans["salePlan"]=eco["salePlan"]
    if "comparison" in eco:
        first = eco["comparison"][0]
        needs = []
        for goal in eco["focus"]:
            if goal["need"]==0:
                needs.append(goal["name"]+"已达标")
            elif not goal["active"]:
                needs.append(f"{goal['name']}差{goal['nextAt']-goal['members']}人点亮"
                             if goal["nextAt"] else f"核对{goal['name']}激活状态")
            else:
                needs.append(f"{goal['name']}还差{goal['need']}层" if goal["need"] else "继续叠"+goal["name"])
        if ans["next"]["op"]=="defend":
            needs.insert(0,"先保住本轮，暂停追层")
        elif o["round"]>=14:
            needs.insert(0,"首领先保输出和生存")
        boss=o.get("bossPosition",{})
        if "agilityWarning" in o:
            needs.insert(0,o["agilityWarning"]+"，保留射程和治疗，检查换位")
        if boss.get("uncovered"):
            needs.insert(0,"先检查治疗盲区 "+"、".join(boss["uncovered"]))
        if any(n in boss.get("coStun",[]) for n in boss.get("priority",[])+boss.get("lowPriority",[])):
            needs.insert(0,"先将医疗移出预估点名的九格，同时保持对主力的治疗")
        ans["objective"] = needs or ["按本轮战力缺口和已亮盟约选牌"]
        ans["protect"] = [x["name"] for x in sorted(eco["held"],key=lambda v:-v["focusDelta"])
                          if x["focusDelta"]>0 and (x["atRisk"] or x["layers"]["gain"])][:4]
        keep=eco.get("vision",{}).get("keep",[])
        core=eco.get("stackPlan",{}).get("core")
        ans["protect"]=list(dict.fromkeys(([core] if core else [])+keep+ans["protect"]))[:4]
        ans.update(budget=eco["budget"],searchDepth=DEPTH,goldWeight=GOLD,passScore=0,
                   focusPicks=[{k:v[k] for k in ("name","score","delta","cost","value")} for v in first["focus"]],
                   targets=first["cards"],equipment=first["gear"],routes=[])
        for item,route in zip(eco["comparison"],eco["routes"]):
            ans["routes"].append(dict(level=item["level"],upgrade=item["upgrade"],
                wallet=item["wallet"],net=item["net"],defer=item.get("defer",False),
                levelDelta=item.get("levelDelta",0),sixPenalty=route.get("sixPenalty",0),
                new=[{k:x[k] for k in ("name","cost","score","value")} for x in item["new"]],
                goals=route["shortlist"],fullBudgetBuy=round(route["shortBuy"],4),
                pair=round(route["complete"],4),sixDirect=round(route["sixDirect"],4)))
        budget = eco["budget"]
        if not eco.get("fundPlan") and ans["next"]["op"] in ("buy","roll","upgrade","hold"):
            ranked = [(x["value"],x["name"]) for x in ans["offers"]
                      if x["cost"]<=budget["coins"]-budget["reserve"] and not x.get("defer")]
            ranked += [(x["net"],f"{x['level']}本刷新") for x in ans["routes"] if x["net"] is not None and not x["defer"]]
            ranked.append((0,"不购买"))
            ranked.sort(reverse=True)
            if len(ranked)>1 and ranked[0][0]-ranked[1][0]<=GOLD:
                ans["closeChoices"] = [dict(option=n,value=v) for v,n in ranked[:3]
                                       if ranked[0][0]-v<=GOLD]
    return ans
