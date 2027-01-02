"""三连前先算合并腾位，三选一只给实际出现的奖励打分。"""
from stronghold.core.board import OPS, RULES, blocker, role
from stronghold.core.shop import promotion_tier
from stronghold.market.economy import evaluate, pairs
from stronghold.market.offer_value import GOLD
from stronghold.strategy.ratings import activated, counts


def capacity(roster, name):
    """按实际合成门槛推导腾位。星极只要两张，合成后不会额外空出整备槽。"""
    required=OPS.get(name,{}).get("upgradeCopies") or 3
    if name not in OPS or required not in (2,3):
        return
    peers=[u for u in roster if u["name"]==name and u.get("elite") is False]
    if len(peers)!=required-1 or any(u.get("copies",1)!=1 for u in peers):
        return
    field=sum(bool(u.get("pos")) for u in peers)
    bench=sum(not u.get("pos") for u in roster)
    freed=len(peers)-field-int(not field)
    return dict(field=field,freed=freed,after=bench-freed,room=RULES["maxDeck"]-bench+freed)


def early_refill(plan, card):
    """两张都在场且没有替补。仅明示追金或本地评分达标的前期强卡可以先碰。"""
    o,s=plan["orders"],plan["economyState"]
    name=card["name"]
    weight=o.get("weights",{}).get(name)
    approved=(weight is not None and weight>=max(90,o.get("high",84)))
    if weight is None and o.get("autoWeights") and not card.get("excluded") and card.get("model")!=0:
        approved = card.get("score",0)>=max(85,o.get("high",84))
    last_round=6 if o.get("autoWeights") and plan["level"]==3 else 5
    if (name not in {"卡达","镜匠","拉普兰德","陨星"} or not 3<=plan["round"]<=last_round
            or plan["round"]!=s["round"]
            or plan["level"]<2 or plan["combat"]["verdict"]=="高危"
            or not approved
            or card.get("stackFit") or card.get("cost",9)>2
            or plan["coins"]-card["cost"]-o.get("reserve",0)<max(4,o.get("floor",3))
            or plan["occupied"]!=plan["maxBoard"] or s.get("remainingSeconds",99)<15):
        return False
    # 不预支奖励的职业、可用性与站位。保留另一名对空手和至少两个近战阻挡位。
    others=[u for u in s["roster"] if u.get("pos") and u["name"]!=name and not u.get("unavailable")]
    return (sum(blocker(u) for u in others)>=2 and
            any(role(u)["profession"] in ("术师","狙击") or role(u)["branch"]=="领主" for u in others))


def promotion(plan, card):
    o,s=plan["orders"],plan["economyState"]
    name=card["name"]
    space=capacity(s["roster"],name)
    if (not o.get("autoMerge") or not space or space["room"]<1
            or type(plan.get("level")) is not int or not 1 <= plan["level"] <= 6
            or plan.get("orbReview") or s.get("sellPlan") or plan.get("pendingHire")
            or card.get("lineup",{}).get("filler") or card.get("opportunity")):
        return
    if plan["level"] == 6 and plan.get("bench",space["after"]+space["freed"]) >= RULES["maxDeck"]:
        # 先有真实购买位。不能在按钮尚不可用时借用合成后才会释放的空位。
        return
    peers=[u for u in s["roster"] if u["name"]==name and not u.get("elite")]
    if (any(any(u.get(k) for k in ("extraBond","equipment","fixed","keep","unavailable",
                                   "primary","benchOnly")) for u in peers)
            or any(u.get("uid") is None for u in peers)
            or len({u["uid"] for u in peers})!=len(peers)):
        return
    # 双上场少一个站位。保护独立叠层的双卡，缺替补时核对前期补位条件。
    if space["field"]==2:
        spare=any(not u.get("pos") and not u.get("unavailable") and not u.get("benchOnly")
                  for u in s["roster"])
        # 双白空弦在四本碰五。另有对空和替补、尚无华法琳联动时再评估合并。
        from stronghold.strategy.courtyard import enabled
        archer_merge=(name=="空弦" and enabled(s) and plan["level"]==4 and 5<=plan["round"]<=8
                      and s.get("life",0)>6 and spare and plan["combat"]["verdict"]!="高危"
                      and s.get("remainingSeconds",99)>=16 and not s.get("reconstructions")
                      and plan["coins"]-card["cost"]-o.get("reserve",0)>=4
                      and not any(u["name"]=="华法琳" for u in s["roster"])
                      and any(u.get("pos") and u["name"]=="霍尔海雅" for u in s["roster"]))
        if (name in {"空弦","旅骨","霍尔海雅","砾"} and not archer_merge) or not (spare or early_refill(plan,card)):
            return
    return dict(space,ids=[u["uid"] for u in peers],tier=promotion_tier(plan["level"]))


def reward_choice(plan, card, choices, *, survivor_uid=None):
    """先扣款并合成，避免沿用旧阵容的对子分。分歧、同档、连锁晋升均交回复核。"""
    info=card["promotion"]
    o,s=plan["orders"],plan["economyState"]
    if len(choices)!=3 or any(n not in OPS or
            (OPS[n].get("tier") or plan["custom"].get(n))!=info["tier"] for n in choices):
        return dict(op="review",why="奖励数量或星级不符")
    peers=[u for u in s["roster"] if u["uid"] in info["ids"]]
    if info["field"]==2:
        survivor=next((u for u in peers if u.get("pos") and u["uid"]==survivor_uid),None)
        if survivor is None:
            return dict(op="review",why="需要先核实合成后保留的在场副本")
    else:
        survivor=next((u for u in peers if u.get("pos")),peers[0])
    roster=[u for u in s["roster"] if u["uid"] not in info["ids"]]
    roster.append(dict(survivor,elite=True,copies=OPS[card["name"]].get("upgradeCopies") or 3))
    state=dict(s,roster=roster,coins=plan["coins"]-card["cost"],free=plan["free"],store=[],
               frozen=False,active=activated(counts(roster)),eliteChoices=list(choices))
    for key in ("benchFull","_routes","postMoveVerified","expectedFormation","sellPlan"):
        state.pop(key,None)
    if state.get("hires") is not None:
        state["hires"]+=1
    from stronghold.combat.estimate import plan as forecast
    result=evaluate(state,forecast(state,combat_only=True)[0])
    scores={v["name"]:v["score"] for v in result.get("eliteChoices",())}
    if result["next"]["op"]!="reward" or set(scores)!=set(choices):
        return dict(op="review",why="奖励与阵容或卡池不符")
    scores={n:round(v+.22*o["weights"].get(n,0),2) for n,v in scores.items()
            if o["weights"].get(n)!=0 and (o.get("dynamicTargets",True) or n in o["weights"])}
    if not scores:
        return dict(op="review",why="奖励均不在允许名单")
    best=max(scores,key=scores.get)
    second=max((v for n,v in scores.items() if n!=best),default=None)
    if (best in pairs(roster) or second is not None and scores[best]-second<GOLD
            or result["next"].get("orbs") and result["next"].get("name")!=best):
        return dict(op="review",why="奖励分差小、转职有分歧或会再次合成",scores=scores)
    return dict(op="reward",name=best,index=choices.index(best),scores=scores)
