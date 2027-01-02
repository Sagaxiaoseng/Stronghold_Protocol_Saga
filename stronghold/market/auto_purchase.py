"""批次内把确定收益变成可核价的购买候选。这里只做决策，不发送点击。"""
from collections import Counter

from stronghold.core.board import RULES
from stronghold.market import refresh_choice
from stronghold.market.promotion import promotion
from stronghold.market.offer_value import GOLD, value
from stronghold.market.sale_value import group_loss, sale_warning
from stronghold.strategy.operator_traits import HIRES, BENCH, sale_refund

# 单次付费刷新的机会成本作为分差，避免 0.1 分的优势改变操作。
MIN_GAIN = 2 * GOLD
MIN_LEAD = GOLD
CORE = set(HIRES) | set(BENCH) | {
    "华法琳","空弦","霍尔海雅","云迹","塞雷娅","佩佩","旅骨","仇白","凛御银灰","吉星",
    "Mon3tr","阿米娅","赤刃明霄陈","蓝毒","老鲤","铃兰","魔王","伊桑","缪尔赛思",
}


def space_options(plan, *, funding=False):
    """在场和整备区一起计数。只卖一张有确定实体编号和售价的低损失散牌。"""
    order=plan["orders"]
    if not (order.get("batch") and order.get("autoSpace") and (funding or plan["bench"]==RULES["maxDeck"])):
        return []
    s,book=plan["economyState"],plan["saleBook"]
    if s.get("sellPlan") or plan.get("saleWarning") or plan.get("closing"):
        return []
    roster=book["roster"]
    ids=Counter(u.get("uid") for u in roster)
    if any(type(uid) not in (int,str) or count!=1 for uid,count in ids.items()):
        return []
    copies=Counter(u["name"] for u in roster)
    slots=Counter(u.get("slot") for u in roster if not u.get("pos"))
    protected=set(order.get("lockTargets",())) | set(book["protect"])
    from stronghold.strategy.courtyard import enabled
    if enabled(s) and 11<=s["round"]<=13 and s.get("transferTargets")!={}:
        from stronghold.market.market_guards import investment
        inv=investment(s)
        if not inv["need"] or (s.get("layers",{}).get("远见",0)>=100 and s.get("life",0)>6):
            protected.update(inv["names"])
    protected.update(n for group in order.get("alternatives",()) for n in group)
    protected.update((book.get("stackCore"),s.get("target")))
    result=[]
    for row in book["rows"]:
        u=roster[row["index"]]
        n,uid,slot=u["name"],u.get("uid"),u.get("slot")
        if (n in protected or (n in CORE and not row.get("growthExpired"))
                or n in (s.get("targets") or ()) or copies[n]!=1
                or type(slot) is not int
                or not 1<=slot<=RULES["maxDeck"] or slots[slot]!=1 or row["field"] or row["keep"]
                or u.get("elite") is not False or u.get("copies",1)!=1 or row.get("lowPairBonus")
                or any(u.get(k) for k in ("pos","deploy","fixed","keep","primary","equipment",
                                          "extraBond","unavailable","benchOnly"))
                or order["weights"].get(n,0)>=order.get("low",68)
                or row["refund"]!=sale_refund(u)):
            continue
        card=plan["table"].get(n,{})
        profile=card.get("lineup",{})
        if (profile.get("routePriority") or profile.get("jointSupport") or profile.get("seek")
                or profile.get("role") in ("叠层核心","输出核心") or card.get("stackFit")
                or n=="海沫" and (copies["旅骨"] or row["refund"]>1)):
            continue
        loss,lost=group_loss(book,[row])
        if lost or loss>=30 or sale_warning(book,{row["index"]},make_space=not funding):
            continue
        result.append(dict(name=n,uid=uid,slot=slot,refund=row["refund"],loss=loss,
                           netLoss=round(loss-GOLD*row["refund"],2),why=row["why"]))
    return sorted(result,key=lambda a:(a["netLoss"],a["loss"],a["slot"]))


def direct(plan,store,item,choices,check,*,candidate=None):
    """买入净值至少覆盖两次刷新，且对其他可买商品、升级和刷新的优势至少为一刷。"""
    o=plan["orders"]
    if not (o.get("batch") and o.get("autoEconomy") and item):
        return
    n,slot=item["name"],item["slot"]
    # 同店同价同名的第三张完全等价，沿用双帧核过的那一槽。
    if (candidate and candidate.get("merge") and candidate["name"]==n and
            any(x["slot"]==candidate["slot"] and x["name"]==n and x["cost"]==item["cost"]
                and x["value"]==item["value"] for x in choices)):
        slot=candidate["slot"]
    if candidate is not None and (candidate.get("name"),candidate.get("slot"))!=(n,slot):
        return
    v=candidate if candidate is not None else plan["table"][n]
    merge=promotion(plan,v) if v.get("merge") else None
    if (not 1<=slot<=len(store) or store[slot-1]!=n or item["cost"]!=v["cost"]
            or item["cost"]>plan["coins"]-o.get("reserve",0) or v.get("model")==0
            or (n in o["weights"] and o["weights"][n]<o.get("low",68))
            or (n not in o["weights"] and not o.get("dynamicTargets",True))
            or (v.get("merge") or v.get("reviewOnly")) and not merge
            or any(v.get(k) for k in ("reason","excluded","cycle","hireTrade","recruit",
                                      "firstPart","copyTarget","freezeAfter"))
            or item.get("hireTrade") or item.get("avoidSale") or item.get("defer")
            or plan.get("pendingFreeze") or plan.get("lockOnly") or plan.get("closing")
            or plan.get("openingStep") or plan.get("saleWarning") or plan.get("recruitGear")):
        return
    rating=item.get("rating",{})
    if (rating.get("checkFit") and not merge or rating.get("breaks") or rating.get("excluded")
            or rating.get("lineup",{}).get("filler") or rating.get("lineup",{}).get("rewardOnly") and not merge):
        return
    high=o.get("high",84)
    explicit=(v.get("model") or 0)>=high
    if refresh_choice.bench_pair(plan,n,v):
        return
    if v["kind"]=="gear":
        gear=item.get("gear",{})
        if (not explicit or gear.get("transfer") or gear.get("recruit") or
                len(plan["economyState"].get("inventory") or [])>=RULES["maxInventory"] or
                not o.get("gearLast") and plan["coins"]-v["cost"]-o.get("reserve",0)<o.get("floor",3)):
            return
    elif v.get("opportunity") and not explicit:
        return
    # 高权目标允许使用已融合模型权重的分数。禁止给负价值的重复牌兜底。
    def net(x):
        t=plan["table"][x["name"]]
        # 开局强卡留对已按边际价值折价。同一比较中不能只给未持有的候选融合意愿。
        pair=(t.get("openingPair") and plan["round"]<=4 and t["cost"]<=2
              and plan["bench"]<RULES["maxDeck"] and plan["coins"]-t["cost"]>=max(check["reserve"],o.get("reserve",0)+o.get("floor",3))
              and not t.get("reviewOnly") and plan["combat"]["verdict"]!="高危")
        # 明确追金且已经有正净值时，第三张按模型与经济分的差额有限上调。
        # 不把只有奖励价值的临时凑数卡算作目标，也不借此突破预留。
        if (merge and x["name"]==n and check.get("advice")=="buy"
                and x["value"]>=MIN_GAIN and x["cost"]<=3
                and o["weights"].get(n,0)>=max(90,high) and (t.get("model") or 0)>=high
                and t["score"]>=high and not t.get("lineup",{}).get("rewardOnly")
                and not rating.get("lineup",{}).get("rewardOnly")
                and plan["coins"]-x["cost"]>=max(check["reserve"],o.get("reserve",0)+o.get("floor",3))):
            return max(x["value"],min(value(t["score"],x["cost"]),x["value"]+1.5*GOLD))
        if (not t.get("merge") and x["value"]>0 and (t.get("model") or 0)>=high
                and (pair or not t.get("lineup",{}).get("ownedCopies"))):
            return max(x["value"],value(t["score"],x["cost"]))
        return x["value"]
    gain=net(item)
    other=max((net(x) for x in choices if x["name"]!=n),default=0)
    alternative=max(0,other,check["roll"]["value"] or 0,(check["upgrade"] or {}).get("value") or 0)
    margin=round(gain-alternative,2)
    if gain<MIN_GAIN or margin<MIN_LEAD:
        return
    check=dict(check,selected=n,net=gain,alternative=alternative,margin=margin,action="buy")
    return dict(v,slot=slot,op="buy",economic=True,economyCheck=check,**({"promotion":merge} if merge else {}),
                why=f"{n}净值{gain:g}，领先其他选择{margin:g}分")


def after_sale(plan,sale,store):
    """仅在模拟腾位或实机回执通过后调用。出售不触发招募，不重置空刷计数。"""
    from stronghold.market.roll_policy import prepare
    s=dict(plan["economyState"])
    s["roster"]=[u for u in s["roster"] if u["uid"]!=sale["uid"]]
    s.update(coins=plan["coins"]+sale["refund"],free=plan["free"],store=store)
    for key in ("benchFull","_routes","postMoveVerified","expectedFormation","sellPlan","active"):
        s.pop(key,None)
    p=prepare(s,dict(plan["orders"],free=plan["free"]))
    s["active"]=p["saleBook"]["active"]
    if type(sale["uid"]) is int:
        p["soldUid"]=max(plan.get("soldUid",0),sale["uid"])
    for k in ("paidRolls","dryRolls","trades","retainedHires"):
        if k in plan:
            p[k]=plan[k]
    return s,p


def _funded(plan,obs,action):
    """差价只由一至两张不拆对、不降档的闲置散牌填补。每次只授权第一笔。"""
    o=plan["orders"]
    proposal=action["salePlan"]
    selected=proposal.get("sell",[])
    reserve=o.get("reserve",0)
    need=action["cost"]+reserve-plan["coins"]
    high=o.get("high",84)
    if (not (o.get("batch") and o.get("autoEconomy") and o.get("autoSpace"))
            or obs.get("frozen") is not False or obs.get("issues")
            or action.get("kind")!="unit" or action.get("merge") or action.get("reviewOnly")
            or (action.get("model") or 0)<high or action["score"]<high
            or not (1<=need<=2 and 1<=len(selected)<=2)
            or proposal.get("lost") or proposal.get("freezeAfter") or not proposal.get("worth")
            or proposal.get("net",0)<MIN_GAIN or proposal["buy"]!=action["name"]
            or plan.get("pendingFreeze") or plan.get("lockOnly") or plan.get("closing")):
        return action
    allowed={x["uid"]:x for x in space_options(plan,funding=True)}
    ids=[row["uid"] for row in selected]
    if (len(set(ids))!=len(ids) or any(i not in allowed for i in ids)
            or any(row["name"]==action["name"] or row["name"]!=allowed[row["uid"]]["name"]
                   or row["refund"]!=allowed[row["uid"]]["refund"] for row in selected)):
        return action
    book=plan["saleBook"]
    refund=sum(allowed[i]["refund"] for i in ids)
    if (refund<need or any(refund-allowed[i]["refund"]>=need for i in ids)
            or group_loss(book,selected)[1]
            or sale_warning(book,{a["index"] for a in selected},buy=action["name"],
                            shortage=need-reserve,reserve=reserve)):
        return action
    sale=dict(allowed[ids[0]],funding=True,remainingSales=ids[1:],reserve=reserve,
              reason=f"为{action['name']}补{need}金缺口，整组净值{proposal['net']:g}")
    return dict(action,op="buy",spaceSale=sale)


def resolve(plan,obs,rolls,action):
    """普通复核不自动提升。只比较已通过局面检查的评分候选和原本要刷的店。"""
    from stronghold.market.roll_policy import names
    o=plan["orders"]
    if action["op"]=="review" and action.get("salePlan"):
        return _funded(plan,obs,action)
    pending=action.get("compareBuy") and o.get("batch") and o.get("autoEconomy")
    if action["op"]!="roll" and not pending:
        return action
    if obs.get("frozen") or obs.get("issues"):
        return dict(op="review",why="冻结或识别未确认，暂停经济成交")
    store=names(obs["store"])
    full=plan["bench"]>=RULES["maxDeck"]
    options=space_options(plan) if full else []
    if full and not options:
        # 无可出售散牌仍可通过直接合成腾位。不能将此当作后续任意商品都有位置。
        via_merge=any(n in plan["table"] and plan["table"][n].get("merge")
                      and promotion(plan,plan["table"][n]) for n in store)
    else:
        via_merge=False
    if pending:
        trial=refresh_choice.before_roll(plan,store,rolls,dict(op="roll",cost=int(not plan["free"])),
                                        candidate=action,can_make_space=bool(options or via_merge))
        if trial["op"]!="buy":
            return action
    elif full:
        trial=refresh_choice.before_roll(plan,store,rolls,action,can_make_space=bool(options or via_merge),
                                         space_loss=options[0]["netLoss"] if options else None)
    else:
        trial=refresh_choice.before_roll(plan,store,rolls,action)
    if trial.get("promotion") and obs.get("frozen") is not False:
        return dict(op="review",why="三连前需确认已解冻",name=trial["name"],merge=True)
    if not full or trial.get("kind")=="gear" or trial.get("promotion") or not o.get("batch"):
        return trial
    if trial["op"]=="roll" and not options:
        return dict(op="review",why="整备区无安全腾位对象，保留对子和核心")
    if trial["op"]!="buy":
        return trial
    return reserve_space(plan,trial,options)


def reserve_space(plan,card,options):
    """只为明确目标腾位。退款不能抵消拆对子、断羁绊等禁止条件。"""
    check=card["economyCheck"]
    for sale in options:
        if sale["name"]==card["name"]:
            continue
        gap=round(check["margin"]-sale["netLoss"],2)
        if gap>=MIN_LEAD and check["net"]-sale["netLoss"]>=MIN_GAIN:
            reason=f"换入{card['name']}，卖{sale['name']}回收{sale['refund']}金，扣除留牌损失后领先{gap:g}分"
            return dict(card,spaceSale=dict(sale,margin=gap,reason=reason),why=reason)
    return dict(op="review",name=card["name"],slot=card["slot"],why="没有值得卖出的低损失散牌，保留对子和叠层核心")
