"""双帧确认后，在真正刷新前按当前钱包与店面重算一次经济决策。"""
from stronghold.core.board import OPS, shop
from stronghold.market.economy import evaluate
from stronghold.market.roll_targets import reward_offer

# 同轮同本，付费刷新连续三次没有购买时，先检查上本与补强，再交回复核。
DRY_LIMIT = 3


def bench_pair(plan, name, card):
    """满场时，不把只能留在整备区的低分高价过渡对子按即战补强买入。"""
    order=plan["orders"]
    lineup=card.get("lineup") or {}
    return (order.get("batch") and order.get("autoEconomy")
            and card["kind"]=="unit" and card["cost"]>=3 and not card.get("merge")
            and plan.get("occupied",0)>=plan.get("maxBoard",8)
            and lineup.get("ownedCopies")==1 and lineup.get("role")=="过渡"
            and not any(lineup.get(k) for k in ("seek","jointSupport","routePriority"))
            and not card.get("stackFit") and name not in order.get("lockTargets",())
            and (lineup.get("triple") or {}).get("score",0)<=1
            and (card.get("model") or 0)<order.get("high",84)
            and card.get("score",0)<order.get("low",68))


def before_roll(plan, store, rolls, action, *, candidate=None, can_make_space=False, space_loss=None):
    order, table = plan["orders"], plan["table"]
    weights = order["weights"]
    low = order.get("low", 60)
    skip = {n for n,w in weights.items() if w == 0 or w < low}
    if not order.get("dynamicTargets", True):
        skip.update((OPS.keys() | shop.GEAR.keys()) - weights.keys())
    # 复用评分表时余额可能已下降，不能在经济复核中重新捡回刚因保底资金跳过的奖励三连。
    wallet=plan["coins"]-order.get("reserve",0)
    skip.update(n for n,t in table.items() if t["model"] == 0 or t.get("skipReplacement")
                or bench_pair(plan,n,t) or reward_offer(t,order,wallet)["reason"])
    offers = [dict(kind="empty") if n == "-" or n in skip else
              dict(name=n, slot=i, cost=table[n]["cost"]) for i,n in enumerate(store,1)]
    free, cash = plan["free"], plan["coins"]
    # rolls 是本批总次数，含免费次数和购牌前的刷新，不能作为连续付费次数。
    dry = plan.get("dryRolls", plan.get("paidRolls", 0))
    progress=plan.get("hireProgress") or {}
    limit=2 if progress.get("stackFirst") and not plan.get("closing") and not order.get("lastShop") else DRY_LIMIT
    state = dict(plan["economyState"], coins=cash, free=free, store=offers, frozen=False)
    budget = dict(skip=skip, left=max(0,order.get("rolls",0)-rolls), floor=order.get("floor",3),
                  canMakeSpace=can_make_space,
                  streakLeft=max(0,limit-dry)+free, lock=set())
    if plan["round"]<15 and order.get("autoFreeze",True):
        # 只计下一次看到后确实能锁的单卡。不能把所有买不起的牌都算成命中。
        from stronghold.market.roll_policy import freeze_target
        after=dict(plan,coins=cash-action["cost"],free=max(0,free-1))
        for name,card in table.items():
            if (card["kind"]=="unit" and name not in skip and
                    card["cost"]>after["coins"]-order.get("reserve",0) and
                    freeze_target(after,dict(store=[name]),rolls+1)):
                budget["lock"].add(name)
    combat=plan["combat"]
    if order.get("risk")=="宽裕":
        combat=dict(combat,mass={"宽裕":1.0})
    result = evaluate(state, combat, refresh=budget)
    move = result["next"]
    now, *levels = result["comparison"]
    upgrade = max((v for v in levels if v["net"] is not None and not v["defer"]),
                  key=lambda v:v["net"], default=None)
    choices = [v for v in result["offers"] if v["cost"] <= wallet and
               not v.get("defer") and not v.get("avoidSale") and
               not v.get("rating",{}).get("lineup",{}).get("filler")]
    best = max(choices, key=lambda v:v["value"], default=None)
    chosen = next((v for v in choices if v["name"] == move.get("name") and
                   v["slot"] == move.get("slot",v["slot"])), None)
    net = now["net"]
    check = dict(coins=cash, free=free, dry=dry, reserve=result["budget"]["reserve"],
                 buy=best and {k:best[k] for k in ("name","slot","cost","value")},
                 upgradeCost=state.get("upgradeCost"),
                 upgrade=upgrade and dict(level=upgrade["level"],cost=upgrade["upgrade"],value=upgrade["net"]),
                 roll=dict(cost=action["cost"],value=net,depth=now["depth"],lockValue=now.get("lockValue",0)),
                 advice=move["op"])
    if upgrade and upgrade.get("futureShops"):
        check["upgrade"]["futureShops"]=upgrade["futureShops"]

    def review(op, why, item=None):
        if op in ("buy","defend") and item:
            from stronghold.market.auto_purchase import direct
            buy=direct(plan,store,item,choices,check,candidate=candidate)
            if buy:
                return buy
        detail = {k:item[k] for k in ("slot","name","cost")} if item else {}
        return dict(op="review", why=why, economyCheck=dict(check,action=op), **detail)

    # 普通中档牌必须通过同样的收益门槛。分歧时保留原有复核，不越过升本和特殊流程。
    if candidate and move["op"]=="roll" and not move.get("seek") and not result.get("fundPlan"):
        take=next((x for x in choices if x["slot"]==candidate["slot"]),None)
        if take:
            return review("buy","比较现货与继续刷新",take)
    if move["op"] == "upgrade":
        return review("upgrade", move["text"])
    if move["op"] in ("buy","gear") and chosen and (chosen["value"]>0 or result.get("fundPlan")):
        return review("buy", move["text"], chosen)
    # 终局结余不结转。已明确开放末笔装备预算，且本店、升本都没有
    # 正收益时，最多尝试一个三刷批次，始终保留至少一件目标的实付费用。
    if (state.get("round") in (14,15) and order.get("gearLast") is True
            and order.get("batch") and not candidate and not result.get("fundPlan")
            and move["op"] in ("hold","roll","defend","scout") and dry<DRY_LIMIT
            and not (best and best["value"]>0) and not (upgrade and upgrade["net"]>0)):
        usable=[v for n,v in table.items() if n not in skip and v.get("bossGear")
                and weights.get(n,0)>=order.get("high",84) and v["score"]>=order.get("high",84)
                and v.get("targetPos") and v["cost"]<=wallet-action["cost"]]
        if usable and not any(v["name"] in store for v in usable):
            return dict(action,economyCheck=dict(check,action="roll",gearBudget=min(v["cost"] for v in usable),
                       cause="首领回合无可结转余额，保留可穿戴的目标装备费用"))
    if move["op"] == "defend":
        # 高危不能让低收益重复卡压过有效搜索。保留紧急补前排、补奶的第一张。
        urgent=chosen and chosen.get("rating",{})
        patch_gap=bool(urgent and {"缺治疗","补前排"} & set(urgent.get("reasons",()))
                       and not any(u["name"]==chosen["name"] for u in state["roster"]))
        searching=net and net>0 and (free or dry<limit)
        # 需要腾位时比较补强净收益，不能先把现货按空仓评分，等到出售时才发现亏损。
        def affordable(item):
            if not item or space_loss is None or table[item["name"]].get("merge"):
                return True
            return item["value"]-space_loss>=max(6,(net or 0)+3)
        if searching and not affordable(chosen):
            chosen=None
            patch_gap=False
        if searching and not affordable(best):
            best=None
        if (not patch_gap and not candidate and upgrade and upgrade.get("futureShops")
                and upgrade["net"]>=max(0,net or 0,best["value"] if best else 0)+3
                and not result.get("iberia") and not result.get("fundPlan")
                and not any(x["name"] in result["pairs"] and x["value"]>0 for x in choices)):
            return review("upgrade","升四后仍有买牌余量，解锁高价值补强并改善后续自然商店")
        if chosen and chosen["value"]>0 and (not searching or patch_gap or
                chosen["value"]>=max(6,(net or 0)-3)):
            return review("defend", move["text"], chosen)
        # 高危提示没有指定救场牌时，也不能刷掉显著优于搜索的现货或三连。
        if (order.get("autoEconomy") and best and "rating" in best
                and (table[best["name"]].get("merge") or not any(u["name"]==best["name"]
                     for u in state["roster"]) or best["rating"].get("lineup",{}).get("routePriority"))
                and best["value"]>=max(6,(net or 0)+3) and not best["rating"].get("breaks")):
            return review("buy",f"高危，先核对{best['name']}的即时补强价值",best)
        if state["roster"] and (not net or net <= 0) and action["cost"]:
            return review("defend", move["text"])
    elif move["op"] not in ("roll","buy","gear","hold","scout"):
        return review(move["op"], move["text"], chosen)
    elif not result.get("fundPlan") and not move.get("seek"):
        # 非定向局的旧经济建议可能仅按命中率排序，用同量纲净值补上比较。
        buy_value = best["value"] if best else 0
        up_value = upgrade["net"] if upgrade else 0
        if best and buy_value > 0 and buy_value >= max(net or 0, up_value):
            return review("buy", f"现货{best['name']}的净收益不低于上本或刷新", best)
        if up_value > max(0,net or 0):
            return review("upgrade", f"升到{state['level']+1}本后重读商店与费用")
    if action["cost"]:
        if dry>=limit and progress.get("stackFirst") and limit<DRY_LIMIT:
            return review("pause", f"已有仇白，连续{dry}次空刷，风絮还差{progress['remaining']}次招募，先核对低费周转和叠层位")
        if dry >= limit:
            return review("pause", f"同本连续{dry}次付费刷新未购牌，暂停追牌，先复核补强与站位")
        if net is None or net <= 0:
            return dict(op="stop", why="扣除刷新费用和预留后无正收益，保留余款补强",
                        economyCheck=dict(check,action="hold"))
        if move["op"] in ("hold","scout") and not now.get("lockValue"):
            return review(move["op"], move["text"])
    return dict(action, economyCheck=dict(check,action="roll"))
