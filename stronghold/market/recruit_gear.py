"""招募消耗品。携带者只取第一盟约，候选人可在任意一条原生盟约匹配。"""
from functools import lru_cache

from stronghold.core.board import shop, OPS
from stronghold.strategy.miracle import market, fee
from stronghold.strategy.operator_traits import affiliations, equipment_names
from stronghold.strategy.opening_roster import SKIP

PHONE, PAGER, HR = "简易通讯机","寻呼模块","人事部记录"
RECRUIT={PHONE,PAGER,HR}


@lru_cache(maxsize=4096)
def distinct_hit(weights, hit, draws):
    """按余量抽不同名字。每次选中一个非目标名字，移除该名字的全部权重。"""
    if not draws or not hit:
        return 0.
    if draws>len(weights):
        return 1.
    total=sum(weights)+hit
    return hit/total+sum(w/total*distinct_hit(weights[:i]+weights[i+1:],hit,draws-1)
                         for i,w in enumerate(weights))


def candidates(pool,carrier,gear):
    native=affiliations(carrier)
    if not native or gear not in RECRUIT:
        return {}
    bond=native[0]
    cards={n:c.remaining for n,c in pool.cards.items() if c.remaining and not c.banned and
           c.tier<=pool.level and bond in affiliations(n) and OPS[n].get("source")!="策略"}
    if gear==PHONE and len(cards)>1:
        cards.pop(carrier,None)
    return cards


def odds(pool,carrier,gear,target,*,upgraded=False):
    cards=candidates(pool,carrier,gear)
    if target not in cards:
        return None
    total=sum(cards.values())
    hit=cards[target]
    if gear==PAGER:
        draws=min(3,len(cards))
        low=high=distinct_hit(tuple(sorted(v for n,v in cards.items() if n!=target)),hit,draws)
    else:
        draws=min(total,pool.rows[pool.level-1]["charChessCount"] if gear==HR else 2 if upgraded else 1)
        high=shop.at_least_one(total,hit,draws)
        # 人事部记录只确认优先刷新，未确认有几格优先。给出 1 格和全格两种情景。
        low=hit/total if gear==HR else high
    return dict(carrier=carrier,bond=affiliations(carrier)[0],seek=target,draws=draws,
                chance=round(low,6),allSlots=round(high,6),names=len(cards),copies=hit,pool=total,
                certain=bool(low>=1 and gear!=HR))


def targets(q):
    s=q.s
    names=s.get("recruitTargets")
    if names is None:
        names=s.get("targets") or ([s["target"]] if s.get("target") else [])
    if isinstance(names,str):
        names=[names]
    if isinstance(names,dict):
        return {n:w for n,w in names.items() if n in OPS and n not in SKIP and w>0}
    return {n:100 for n in names if n in OPS and n not in SKIP}


def recommend(q,gear,price,*,owned=False,upgraded=False):
    if not q.roster or gear not in RECRUIT:
        return None
    if not hasattr(q,"recruitPool"):
        q.recruitPool=market(dict(q.s,active=q.active,layers=q.layers))
    pool=q.recruitPool
    goals=targets(q)
    disabled=getattr(q,"noRecruit",())
    choices=[]
    seen=set()
    for u in q.roster:
        n=u["name"]
        if n in seen or not affiliations(n):
            continue
        seen.add(n)
        cards=candidates(pool,n,gear)
        potential=goals
        if not goals and len(cards)==1 and gear==PHONE and q.s.get("recruitTargets") is None:
            only=next(iter(cards))
            if only!=n and pool.cards[only].tier>=4:
                potential={only:max(85,q.next_copy(only)["buyScore"])}
        for target in sorted(cards.keys() & potential.keys()):
            if target in disabled or q.next_copy(target).get("excluded"):
                continue
            info=odds(pool,n,gear,target,upgraded=upgraded)
            cost=fee(target,pool.cards[target].price,q.layers.get("远见",0)) if gear==HR else 0
            total=price+cost
            prob=info["chance"]
            desirability=min(100,potential[target])
            # 招募替代了普通店购牌，特殊刷新仍要另付目标牌价。低概率不取代高优先级现货。
            score=round(min(100,30+.18*desirability+51*prob+2*(3-price)-3*cost),1)
            info.update(uid=u.get("uid"),purchase=cost,total=total,score=score,owned=owned,
                        affordable=total<=q.s.get("coins",0)-q.s.get("upgradeReserve",0))
            if len(cards)<=6:
                info["candidates"]=sorted(cards)
            choices.append(info)
    return max(choices,key=lambda a:(a["affordable"],a["score"],-a["total"],a["seek"],a["carrier"]),default=None)


def describe(gear,a):
    chance="必出" if a["certain"] else f"估计{a['chance']:.1%}"
    if gear==HR:
        chance=f"优先1格至全格估计{a['chance']:.1%}至{a['allSlots']:.1%}，另留{a['purchase']}金买牌"
    return f"{gear}给{a['carrier']}，按{a['bond']}找{a['seek']}，{chance}"


def inventory_plan(q):
    raw=q.s.get("inventory") or []
    if isinstance(raw,str):
        raw=[raw]
    items=equipment_names(raw)
    enhanced=items.count(PHONE)>=2 or any(
        (u.get("name")==PHONE and (u.get("elite") or u.get("upgraded"))) if isinstance(u,dict)
        else u==PHONE+"★" for u in raw)
    return [dict(gear=g,**a) for g in sorted(set(items)&RECRUIT)
            if (a:=recommend(q,g,0,owned=True,upgraded=g==PHONE and enhanced))]
