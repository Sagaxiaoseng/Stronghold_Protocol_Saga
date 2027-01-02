"""实战计划预检与中期低歧义购买。所有候选仍走原来的双帧、核价和成交回执。"""
from stronghold.core.board import OPS, RULES, shop
from stronghold.market.batch import ALIASES, acquisition, batch_order, canonical
from stronghold.market.market_guards import INVESTORS


def live_order(state, order):
    """在领取一次性计划前收紧超限参数。阵容和禁买信息不作模糊纠错。"""
    opts=canonical(order)
    notes=[]
    for u in state["roster"]:
        if u["name"] not in OPS:
            raise ValueError(f"名单中有未知干员 {u['name']}，核实姓名与位置后再试")
    mid=7<=state["round"]<=13
    opts.setdefault("autoMidgame",mid)
    if type(opts.get("autoResume",True)) is not bool:
        raise ValueError("autoResume 必须是布尔值")
    if "weights" not in order and opts["autoMidgame"] and opts.get("dynamicTargets",True):
        opts["autoWeights"]=True
    cap=opts.get("maxBuys")
    if type(cap) is int and cap>6:
        opts["maxBuys"]=6
        notes.append("单批购买上限已收紧至6张")
    if opts.get("cycleTargets") and (opts.get("maxTrades")==0 or not opts.get("dynamicTargets",True)):
        opts["cycleTargets"]=[]
        notes.append("按禁止周转或关闭动态评估的设置取消周转名单")
    for n,w in list(opts["weights"].items()):
        if n in OPS or n in shop.GEAR:
            continue
        # 仅剔除数据库明确没有的低权占位。不猜相似名称，也不丢弃未知的零分禁买。
        if (type(w) in (int,float) and 0<w<opts.get("low",68)
                and n not in opts.get("lockTargets",()) and n not in opts.get("targets",())
                and not any(n in group for group in opts.get("alternatives",()))):
            del opts["weights"][n]
            notes.append(f"{n}不在本期卡池，忽略低权占位")
        else:
            raise ValueError(f"未知目标 {n}，计划仍可修改")
    for n in order.get("weights",{}):
        if n in ALIASES:
            notes.append(f"{n}按{ALIASES[n]}处理")
    cfg=batch_order(state,opts)
    if notes:
        cfg["adjustments"]=notes
    return cfg


def local_weight(q, n, row, order):
    """名单省略时，只为明确的首张主力和有兑现价值的三连生成动态目标。"""
    if (not order.get("autoWeights") or not order.get("dynamicTargets",True)
            or n in order["weights"] or row.get("defer") or row.get("excluded")
            or row.get("checkFit")):
        return
    p=row["lineup"]
    court=row.get("courtyard")
    # 有整备空位时，留白华/空弦对子不会立即换下任何人，仍保留上场前的换位检查。
    if row.get("breaks") and not (court and court["reserve"] and len(q.bench)<RULES["maxDeck"]
                                  and not q.s.get("benchFull")):
        return
    if court and court["priority"]>=order["low"]:
        return row["buyScore"]
    if p["filler"] or p.get("rewardOnly") or p.get("triple",{}).get("rewardOnly"):
        return
    if (p["role"] in ("输出核心","备选输出") and p["ownedCopies"]==1 and not row["elite"]
            and p["usable"] and row["buyScore"]>=70 and len(p["main"])>=2):
        return 90
    if not (p["routePriority"] or row["elite"] or row.get("openingPick")):
        return
    if p["ownedCopies"] and not row["elite"]:
        return
    if row["buyScore"]>=order["low"] and (p["usable"] or row["elite"] or p.get("reserveFinisher")):
        return min(100,round(row["buyScore"]))


def enabled(plan):
    o=plan["orders"]
    return (o.get("batch") and o.get("autoMidgame") and o.get("autoEconomy")
            and o.get("dynamicTargets",True) and 7<=plan["round"]<=13
            and plan["combat"]["verdict"]!="高危" and not plan.get("pendingHire")
            and not plan.get("closing") and not plan.get("saleWarning")
            and not plan.get("pendingFreeze") and not plan.get("lockOnly")
            and not plan.get("orbReview") and plan["bench"]<RULES["maxDeck"]-1)


def retain(plan, card, cash):
    """只买入保留。已上场金卡与新来的普通牌分开算，不靠未来卖价凑预算。"""
    if not enabled(plan):
        return False
    o=plan["orders"]
    h=card.get("hireTrade") or {}
    p=card.get("lineup") or {}
    wind=plan.get("hireProgress") or {}
    if (not wind.get("stackFirst") or not wind.get("remaining") or not h.get("hold")
            or h.get("net") not in (0,1) or h.get("score",0)<85 or card["cost"]>2
            or not h.get("gain") or max(h["gain"].values())<6
            or card["name"] in INVESTORS or card["model"]==0 or card["merge"]
            or h.get("candidates") or h.get("nextRefund") or h.get("tokenRefund")
            or any(card.get(k) for k in ("reviewOnly","reason","excluded","opportunity","copyTarget",
                                         "stackFit","cycle","cycleOnly","skipReplacement"))
            or p.get("jointSupport") or p.get("routePriority") or p.get("seek") or p.get("rewardOnly")
            or card["name"] in o.get("lockTargets",())
            or plan.get("trades",0)+plan.get("retainedHires",0)>=o["maxTrades"]
            or cash-card["cost"]<max(o["floor"],4 if plan["level"]>=5 else 3)):
        return False
    # 保留新买入的确定叠层卡，同时为下一张主力预留现金。额外白卡还需有获得时增益。
    return (card["name"] in plan["tradeCandidates"] or card["name"] in plan["pairCandidates"]
            or (card["name"] in plan["stackCandidates"] and any(h.get("acquire",{}).values())))


def setup_buy(plan, review, cash):
    """成型依赖未见牌时，只有能立即叠层且保留后续主力和刷新预算才留第一名。"""
    if not enabled(plan):
        return
    ctx=plan["investorSetup"]
    o=plan["orders"]
    if (ctx["later"] or not ctx["link"] or ctx["wind"]<6 or review["cost"]>3
            or plan.get("trades",0)+plan.get("retainedHires",0)>=o["maxTrades"]
            or plan["level"]<5 or ctx["need"]<2 or review["model"]==0
            or not (plan.get("hireProgress") or {}).get("remaining")
            or any(review.get(k) for k in ("merge","opportunity","reviewOnly","hireTrade","reason","excluded"))
            or cash-review["cost"]<max(o["floor"],ctx["reserve"]+1+3*(ctx["need"]-1))):
        return
    return dict(review,op="buy",reviewInvestor=False,investorHold=True,retainHire=True)


def carry_pair(plan,card,cash):
    """仅放行接近高档线、当场给两项主线叠层且可保留在整备区的输出对子。"""
    p=card.get("lineup",{})
    o=plan["orders"]
    if (not enabled(plan) or p.get("role") not in ("备选输出","输出核心")
            or p.get("ownedCopies")!=1 or not p.get("usable") or card["cost"]>3
            or card["score"]<max(o["low"],o["high"]-3)
            or (card.get("requested") or card.get("localWeight") or 0)<max(90,o["high"])
            or cash-card["cost"]<max(o["floor"],4)
            or any(card.get(k) for k in ("merge","opportunity","reviewOnly","reason","excluded",
                                         "hireTrade","stackFit","firstPart","cycle","copyTarget"))):
        return False
    gains=acquisition(plan["economyState"],card["name"])
    return sum(gains.get(b,0)>=6 for b in p.get("main",()))>=2


def covered(plan,rescue):
    """四本的泛化补挡建议与本轮实测冲突时，让刷新前的经济比较作最终判断。"""
    if not rescue or not enabled(plan):
        return False
    status=plan["combat"]
    guard=status.get("coverage") or {}
    return ((plan.get("fiveTiming") or {}).get("defense",{}).get(rescue["name"])=="补第二道阻挡"
            and plan["table"][rescue["name"]]["score"]<plan["orders"]["low"]
            and guard.get("stops") and all(guard["stops"].values()) and guard.get("unguarded")==[]
            and not any("接敌" in flag or "前排" in flag for flag in status.get("flags",())))
