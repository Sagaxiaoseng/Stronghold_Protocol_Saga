"""用已核实的三连或装备回执重建同一批的决策现场。缺失信息一律停在复核。"""
from stronghold.core.board import OPS, RULES
from stronghold.market.batch import acquisition
from stronghold.market.roll_policy import after_buy, prepare
from stronghold.strategy.ratings import activated, counts
from stronghold.strategy import victoria


PASSIVE={"精准狙击镜","灵巧涡轮手套","迅捷作战粮","奥术法阵","萨尔贡浓茶",
         "聚合急救箱","叙拉古正装","伊比利亚骨刺刀","莱塔尼亚小鼓","炎国短刀",
         "阿戈尔重刃","卡西米尔竞技旗","谢拉格不融冰","乌萨斯呼吸器"}


def eligible(plan, *, standalone=False):
    o=plan["orders"]
    mid = o.get("autoMidgame") and 7<=plan["round"]<=13
    return (o.get("batch") and (mid or standalone) and o.get("autoEconomy")
            and not plan.get("pendingFreeze")
            and not plan.get("lockOnly") and not plan.get("closing"))


def can_track_gear(state,plan,card):
    bag=state.get("inventory")
    from stronghold.market.closing_shop import ITEMS, closing_offer
    end=card.get("endItem") and card["name"] in ITEMS and closing_offer(state,card["name"],card["cost"])
    if card.get("endItem") and (not end or end["targetUid"]!=card.get("targetUid")):
        return False
    luo=card.get("victoria") and victoria.enabled(state) and (
        victoria.wearable(card["name"]) or card["name"]==victoria.TOY)
    if luo and (state.get("victoriaPending") or victoria.names_of_gear(state)[card["name"]]):
        return False  # 赠品或同名合成会改变槽位，核实后再继续
    return (eligible(plan,standalone=bool(luo or end)) and card["kind"]=="gear" and (luo or end or card["name"] in PASSIVE)
            and not card.get("recruit") and not card.get("firstPart")
            and isinstance(bag,list) and all(isinstance(n,str) for n in bag)
            and len(bag)<RULES["maxInventory"] and card["name"] not in bag)


def rebuild_state(state,plan,card,post,*,reward=None,standalone=False):
    """调用者已核实双帧、扣款、原店售空与槽位。每个已知获得事件只计一次。"""
    permitted=(eligible(plan,standalone=standalone) if reward is not None
               else can_track_gear(state,plan,card))
    if not permitted or post["coins"]!=plan["coins"]-card["cost"]:
        return
    s=dict(state,coins=post["coins"],free=plan["free"],store=post["store"],frozen=False)
    for key in ("_routes","postMoveVerified","expectedFormation","benchFull","eliteChoices","sellPlan"):
        s.pop(key,None)
    if "coinSlots" in post:
        s["coinSlots"]=post["coinSlots"]
    order=dict(plan["orders"],free=plan["free"])
    if reward is None:
        s["inventory"]=[*state["inventory"],card["name"]]
        if victoria.enabled(state):
            from stronghold.core.board import shop
            held=shop.amounts(s.get("gearHeld"),True)
            held[card["name"]]+=1
            s["gearHeld"]=dict(held)
        order["weights"]={**order["weights"],card["name"]:0}
    else:
        info=card["promotion"]
        if type(s.get("hires")) is not int:
            return
        peers=[u for u in s["roster"] if u["uid"] in info["ids"]]
        required=OPS[card["name"]].get("upgradeCopies") or 3
        if (len(peers)!=required-1 or len(peers)!=len(info["ids"])
                or any(u["name"]!=card["name"] or u.get("elite") for u in peers)):
            return
        occupied=set(reward["before"])
        from stronghold.live.trade_receipt import slots
        old=slots(s)
        if not occupied<=old or len(old-occupied)!=info["freed"]:
            return
        surviving=[u for u in peers if u.get("pos") or u.get("slot") in occupied]
        if info["field"]!=sum(bool(u.get("pos")) for u in peers):
            return
        if info["field"]==2:
            # 奖励页与原店恢复后各两帧。不能按 uid、阵容顺序或选中格推断继承。
            proof=reward.get("mergeProof")
            surviving=[u for u in peers if proof==[u["uid"],u["uid"]]]
        if len(surviving)!=1 or reward["slot"] in occupied:
            return
        rest=[u for u in s["roster"] if u["uid"] not in info["ids"]]
        gold=dict(surviving[0],elite=True,copies=required)
        name=reward["name"]
        if sum(u["name"]==name and not u.get("elite") for u in rest)>=(OPS[name].get("upgradeCopies") or 3)-1:
            return
        ids=[u["uid"] for u in s["roster"]]
        if not all(type(x) is int for x in ids) or len(ids)!=len(set(ids)):
            return
        uid=max([plan.get("soldUid",0),*ids])+1
        newcomer=dict(uid=uid,name=name,elite=False,pos=None,slot=reward["slot"],equipment=[],facing="右")
        s["layers"]=dict(s["layers"])
        for unit,roster in ((card["name"],[*rest,gold]),(name,[*rest,gold,newcomer])):
            for bond,gain in acquisition(s,unit).items():
                s["layers"][bond]=s["layers"].get(bond,0)+gain
            if unit=="角峰":
                s["hornUses"]=s.get("hornUses",0)+1
            s.update(roster=roster,active=activated(counts(roster)),hires=s["hires"]+1)
            order=after_buy(order,unit)
        victoria.purchase(s,card["name"])
        victoria.acquisition_gift(s,name)
        if slots(s)!=occupied|{reward["slot"]}:
            return
    return s,order


def rebuild(state,plan,card,post,*,reward=None,standalone=False):
    result=rebuild_state(state,plan,card,post,reward=reward,standalone=standalone)
    if result is None:
        return
    s,order=result
    updated=prepare(s,order,previous=plan)
    for key in ("trades","retainedHires","soldUid"):
        if key in plan:
            updated[key]=plan[key]
    return s,updated
