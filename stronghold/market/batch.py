"""实战批次的授权范围。只压缩能在本地明确判断的复核，不绕过策略的预算/禁买检查。"""
from stronghold.strategy.operator_traits import HIRES, ACQUIRE, estimate, sale_refund
from stronghold.market.market_guards import INVESTORS
from stronghold.market.yan_trade import SWIRE

ALIASES={"狙击镜":"精准狙击镜","华法林":"华法琳","塞雷亚":"塞雷娅",
         "云际":"云迹","火陈":"赤刃明霄陈","缪尔赛斯":"缪尔赛思","勒缪安":"蕾缪安"}
EVEN_TRADES=("至简","温蒂")


def canonical(order):
    """只接受明确别名，冲突时不让较高权重覆盖禁买。"""
    if not isinstance(order.get("weights",{}),dict):
        raise ValueError("weights 需要名称和权值组成的对象")
    if any(k in order and not isinstance(order[k],list) for k in ("lockTargets","alternatives")):
        raise ValueError("锁店目标和替补组需要列表")
    weights={}
    for name,value in order.get("weights",{}).items():
        key=ALIASES.get(name,name)
        if key in weights and weights[key]!=value:
            raise ValueError(f"{name} 与 {key} 权值冲突")
        weights[key]=value
    fields={}
    if "lockTargets" in order:
        fields["lockTargets"]=[ALIASES.get(n,n) for n in order["lockTargets"]]
    if "alternatives" in order:
        if not all(isinstance(g,list) for g in order["alternatives"]):
            raise ValueError("替补组需要列表")
        fields["alternatives"]=[[ALIASES.get(n,n) for n in g] for g in order["alternatives"]]
    return dict(order,weights=weights,**fields)


def batch_order(state, order):
    """auto 独立入口。调用者给出的预算、阈值、上限及零分禁买均保留。"""
    config=dict(round=state["round"],rolls=3,maxBuys=3,floor=3,low=68,high=84,
                free=state.get("free",0),autoFreeze=True,maxTrades=2,autoEconomy=True,autoSpace=True,
                autoMerge=True)
    config.update(canonical(order))
    config["batch"]=True
    if any(type(config[k]) is not bool for k in ("autoEconomy","autoSpace","autoMerge")):
        raise ValueError("自动经济成交、自动腾位、自动三连必须是布尔开关")
    if type(config["maxTrades"]) is not int or not 0<=config["maxTrades"]<=6:
        raise ValueError("maxTrades 须在 0～6")
    explicit=config.get("cycleTargets",[])
    if not isinstance(explicit,list) or any(name not in EVEN_TRADES for name in explicit):
        raise ValueError("cycleTargets 只接受至简、温蒂组成的列表")
    if explicit and (not config["maxTrades"] or not config.get("dynamicTargets",True)):
        raise ValueError("指定周转卡时必须允许动态评估和周转")
    if any(n in config.get("lockTargets",()) or n==state.get("target")
            or n in (state.get("targets") or ()) or any(n in g for g in config.get("alternatives",()))
            for n in explicit):
        raise ValueError("周转卡不能同时指定为核心、替补或锁店目标")
    if any(type(config.get(k,False)) is not bool for k in ("autoWeights","autoMidgame")):
        raise ValueError("自动名单和中期决策须使用布尔值")
    if not config["weights"] and not (config.get("autoWeights") and config.get("dynamicTargets",True)):
        raise ValueError("auto 需要非空的本回合权重名单")
    return config


def promote_copy(state,table,combat):
    """有在场复制源且可以继续招募时，补一张能实际配合的塞雷娅。"""
    card=table.get("塞雷娅")
    if (not card or not card.get("copyTarget") or card.get("reviewOnly") or
            card.get("model") is not None or card.get("reason") or card.get("merge")
            or card.get("excluded") or combat["verdict"]=="高危"
            or state.get("targets") or state.get("target") or state.get("setupPending")
            or state.get("remainingSeconds",99)<=6 or state["round"]>=14):
        return
    if not any(u.get("pos") and u["name"] in ("风絮","夕") and
               type(state.get("hires")) is int and state["hires"]<HIRES[u["name"]]
               for u in state["roster"]):
        return
    card.update(score=max(86,card["score"]),localCopy=True)


def promote_turnover(q,orders,table):
    """为纯周转牌补上实际售价和获得收益，禁止出售已有成员或破坏目标组合。"""
    if not orders.get("maxTrades"):
        return
    from stronghold.strategy.lineup_value import hire_trade
    low=orders.get("low",60)
    for n in EVEN_TRADES:
        card=table.get(n)
        if (not card or card.get("reason") or card.get("excluded") or card.get("model")==0
                or n in orders.get("lockTargets",()) or n==q.s.get("target")
                or n in (q.s.get("targets") or ()) or any(n in g for g in orders.get("alternatives",()))):
            continue
        explicit=n in orders.get("cycleTargets",())
        if not explicit and (card.get("requested") or 0)>=low:
            continue
        if q.held[n] or card.get("merge") or card.get("reviewOnly") or card.get("opportunity"):
            if explicit:
                card.update(reviewOnly="周转牌已有同名或特殊用途，核对实体后再操作")
            continue
        offer=hire_trade(q,n,card["cost"],q.s["coins"]-orders.get("reserve",0),floor=orders.get("floor",3))
        if offer and offer.get("net")==0 and offer.get("gain"):
            card.update(hireTrade=offer,score=max(card["score"],low),cycleOnly=explicit)
        elif explicit:
            card.update(score=0,reason="周转用途未确认或本轮已无额外招募收益")


def local_trade(plan,card,cash,store=()):
    """区分仅为周转而买的卡与需要保留、换阵或单独选择的卡。"""
    order=plan["orders"]
    h=card.get("hireTrade")
    if h and "pair" in h:
        # 刷新会消耗余额，不能按批次开始时的余钱决定留售。
        from stronghold.strategy.lineup_value import price_hire
        h=price_hire(h,card["name"],card["cost"],cash,plan["bench"],order.get("floor",3))
        card=dict(card,hireTrade=h)
        if h["hold"] and (h["pair"] or store.count(card["name"])>=2):
            # 只在已有招募收益的同档候选里优先留对，不能借此跨过自动购买线。
            bonus=3 if h["pair"] else 1
            card["score"]=min(order.get("high",80)-.1,round(card["score"]+bonus,1))
    if not (order.get("batch") and order.get("dynamicTargets",True) and h and plan["combat"]["verdict"]!="高危"
            and card["kind"]=="unit" and not card["merge"] and not card.get("reason")
            and not card.get("reviewOnly") and not card.get("opportunity")
            and not card.get("copyTarget") and not card.get("excluded")
            and card.get("model")!=0 and card["name"] not in order.get("lockTargets",[])):
        return card
    profile=card.get("lineup",{})
    low=order.get("low",60)
    if h.get("nextRefund") and h["net"]>1 and profile.get("filler") and profile.get("ownedCopies"):
        # 已有功能卡。延迟返款不能用来支付这一轮的核心，保留显式追牌意图。
        if (card.get("requested") or 0)<low and not profile.get("seek"):
            return dict(card,score=0,reason="已有同名补位，延迟退款不抵本轮预算")
    n=card["name"]
    refund=sale_refund(card)
    even=n in EVEN_TRADES and h["net"]==0
    # 每次都先付全价，不能动硬预留。温蒂和至简确认全额退款后不消耗刷新底线。
    funded=cash>=card["cost"] and (even or cash-card["cost"]>=order.get("floor",3))
    transition=(profile.get("role")=="临时补位" and
                (profile.get("covered") or plan.get("occupied",0)>=plan.get("maxBoard",8)))
    # 常规卡每次最多净花 1 金。风絮与复制等已有可见增量时，不让个位数评分差阻断。
    worth=even or h["score"]>=76 or (h["score"]>=74 and sum(h.get("gain",{}).values())>=6)
    pair=bool(h.get("hold") and h.get("pair") and n in plan.get("pairCandidates",()))
    # 已有精锐时不把第四张当作对子。仅按这次获得和休整末的确定叠层买入，
    # 保留新买的普通牌，不能用同名出售指令来处理精锐。
    extra_hire=(n in plan.get("stackCandidates",()) and h.get("hold") and
                not h.get("pair") and card["cost"]<=2 and h.get("score",0)>=80 and
                sum(h.get("gain",{}).values())>=6 and sum(h.get("acquire",{}).values())>0 and
                (card.get("requested") is None or card["requested"]>=low))
    if (not order.get("maxTrades") or plan.get("trades",0)+plan.get("retainedHires",0)>=order["maxTrades"]
            # 高权目标不允许立即卖回。仍有实际招募收益、足额现金和空位时，可直接买入保留。
            or (not h.get("hold") and not card.get("cycleOnly") and
                max(card.get("requested") or 0,order["weights"].get(n,0))>=low)
            or n in INVESTORS or n in (SWIRE,"伊桑","吉星","角峰")
            or h.get("tokenRefund") or h.get("candidates") or h.get("nextRefund")
            or (n not in plan.get("tradeCandidates",()) and not pair and not extra_hire) or not h.get("gain")
            or h["net"] not in (0,1) or h["net"]!=card["cost"]-refund or not worth
            or not funded or (profile.get("ownedCopies") and not pair and not extra_hire) or profile.get("jointSupport")
            or profile.get("routePriority") or profile.get("seek")
            or (profile.get("role") not in ("过渡","羁绊补位") and not transition
                and not (pair and profile.get("role")=="临时补位"))
            or profile.get("rewardOnly") or card.get("stackFit")):
        return card
    if extra_hire:
        reason=f"已有精锐{n}，本次只计获得与招募，普通牌留在整备区"+h["benefit"]
        return dict(card,retainHire=True,hireTrade=dict(h,why=reason))
    if h.get("hold"):
        return dict(card,retainHire=True)
    return dict(card,cycle=True,cycleRefund=refund)


def acquisition(state,name):
    """只记获得瞬间的常驻层。休整末复制和多功能补剂不计入。"""
    if name not in ACQUIRE and name!="截云":
        return {}
    from stronghold.strategy.ratings import counts,activated
    active=activated(counts(state["roster"]))
    ctx=dict(level=state["level"],investor=state["layers"].get("投资人",0),
             hornUses=state.get("hornUses",0))
    return estimate(name,False,active,ctx,[],bench=True)["acquire"]
