"""招募消耗品。携带者只取第一盟约，候选人可在任意一条原生盟约匹配。"""
from collections import defaultdict
from functools import lru_cache
from itertools import combinations, permutations
from math import comb

from stronghold.core.board import shop, OPS, RULES
from stronghold.market.market_guards import INVESTORS, investment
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
    return _odds(pool,carrier,gear,cards,[target],upgraded)


def _odds(pool,carrier,gear,cards,seek,upgraded):
    """只算至少命中一个可接受名字的事件，多个目标可同时出现。"""
    hits=cards.keys() & set(seek)
    if not hits:
        return None
    total=sum(cards.values())
    hit=sum(cards[n] for n in hits)
    if gear==PAGER:
        draws=min(3,len(cards))
        low=high=distinct_hit(tuple(sorted(v for n,v in cards.items() if n not in hits)),hit,draws)
    else:
        draws=min(total,pool.rows[pool.level-1]["charChessCount"] if gear==HR else 2 if upgraded else 1)
        high=shop.at_least_one(total,hit,draws)
        # 人事部记录只确认优先刷新，未确认有几格优先。给出 1 格和全格两种情景。
        low=hit/total if gear==HR else high
    return dict(carrier=carrier,bond=affiliations(carrier)[0],seek=next(n for n in seek if n in hits),draws=draws,
                chance=round(low,6),allSlots=round(high,6),names=len(cards),copies=hit,pool=total,
                certain=bool(low>=1 and gear!=HR))


def recruit_outcomes(cards,seek,gear,*,upgraded=False):
    """列出同时命中的不同目标名字。寻呼模块列出可选项，最终仍只取一人。"""
    names=sorted(cards.keys() & set(seek))
    if not names:
        return {():1.}
    total=sum(cards.values())
    miss=total-sum(cards[n] for n in names)
    if gear==PAGER:
        draws=min(3,len(cards))
        if len(names)==1:
            # 炎、谢拉格、灵巧各只能命中一名投资人，无需枚举整份名单的排列。
            n=names[0]
            hit=distinct_hit(tuple(sorted(w for t,w in cards.items() if t!=n)),cards[n],draws)
            return {():1-hit,(n,):hit}
        # 多目标只发生在首盟约为投资人时，至多 5×4×3 条路径。
        results=defaultdict(float,{():0.})
        for seq in permutations(cards,draws):
            left,prob=total,1.
            for n in seq:
                prob*=cards[n]/left
                left-=cards[n]
            results[tuple(n for n in names if n in seq)]+=prob
        return dict(results)
    if gear==PHONE and upgraded and total>=2:
        # 通讯机按剩余张数不放回抽两张，抽到两张同名只算补一人。
        pairs=comb(total,2)
        return {():comb(miss,2)/pairs,
                **{(n,):(comb(cards[n],2)+cards[n]*miss)/pairs for n in names},
                **{(a,b):cards[a]*cards[b]/pairs for a,b in combinations(names,2)}}
    # 人事部记录以一格优先作为估值基准，多格仅在 allSlots 中展示。
    return {():miss/total,**{(n,):cards[n]/total for n in names}}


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


def _pool(q):
    if not hasattr(q,"recruitPool"):
        q.recruitPool=market(dict(q.s,active=q.active,layers=q.layers))
    return q.recruitPool


def _score(desirability,prob,price,cost):
    # 招募替代了普通店购牌，特殊刷新仍要另付目标牌价。低概率不取代高优先级现货。
    return round(min(100,30+.18*min(100,desirability)+51*prob+2*(3-price)-3*cost),1)


def investor_phone(q,price,*,owned=False,upgraded=False):
    """一名投资人即可定向补第二名。只评当前抽取，缺钱或高危时只交回复核。"""
    from stronghold.market.yan_trade import yan_line
    s=q.s
    disabled=getattr(q,"noRecruit",())
    if (PHONE in disabled or not yan_line(q) or not 5<=s["round"]<=12
            or s["level"]<3 or s.get("life",0)<=3 or s.get("benchFull")
            or s.get("target") or s.get("targets") or s.get("setupPending")
            or s.get("remainingSeconds",99)<=6 or (s.get("recruitTargets") is not None
            and not getattr(q,"autoRecruitGoals",False))):
        return
    inv=investment(s)
    if inv["need"]!=2 or len(inv["names"])!=1 or len(q.bench)+3>RULES["maxDeck"]:
        return
    n=inv["names"][0]
    if not affiliations(n) or affiliations(n)[0]!="投资人":
        return
    u=next((u for u in q.roster if u["name"]==n and not u.get("unavailable")),None)
    if u is None:
        return
    pool=_pool(q)
    if not owned and (PHONE not in pool.gear or len(equipment_names(s.get("inventory")))>=RULES["maxInventory"]):
        return
    cards=candidates(pool,n,PHONE)
    seek=sorted((set(cards)&INVESTORS)-set(inv["names"])-set(disabled))
    # 不得将禁买的名字剔除分母。只有本机当前池中所有可出名字都可用，才做保底提示。
    if len(seek)<2 or len(seek)!=len(cards) or any(q.next_copy(t).get("excluded") for t in seek):
        return
    info=_odds(pool,n,PHONE,cards,seek,upgraded)
    price=0 if owned else price
    cash=s["coins"]-s.get("upgradeReserve",0)
    score=round(min(96,78+2*(12-s["round"])+min(8,8*cards.get("老鲤",0)/info["pool"])
                         +4*int(owned)+4*int(upgraded)-4*int(q.danger)),1)
    info.update(uid=u.get("uid"),directInvestor=True,seekAny=seek,candidates=seek,need=2,
                purchase=0,total=price,price=price,score=score,affordable=cash>=price,owned=owned)
    info["why"]=describe(PHONE,info)
    return info


def investor_recommend(q,gear,price,window,*,owned=False,upgraded=False):
    """比较各个首盟约下的招募结果对凑齐三投资人的增量收益。"""
    if not window or gear not in RECRUIT or not q.roster:
        return None
    s=q.s
    need=window["need"]
    gain=window.get("nextGain",0)
    if not need or need!=investment(s)["need"] or s["round"]>=15:
        return None
    if s["round"]==14 and (need>1 or not gain):
        return None
    pool=_pool(q)
    if not owned and (gear not in pool.gear or len(equipment_names(s.get("inventory")))>=RULES["maxInventory"]):
        return None
    # 至少能容纳所有缺名和这次实际获得的干员，另留一格给点亮后的仇白或诗怀雅。
    take_all=gear==PHONE and upgraded
    slots=RULES["maxDeck"]-len(q.bench)
    if s.get("benchFull") or min(slots,window.get("slots",slots))<max(need,1+int(take_all))+1:
        return None
    price=0 if owned else price
    floor=window["floor"]
    cash=s.get("coins",0)-s.get("upgradeReserve",0)
    budget=cash-floor-price
    if budget<0:
        return None
    held={u["name"] for u in q.roster}
    missing=INVESTORS.intersection(window["seek"]).difference(held,getattr(q,"noRecruit",()))
    costs={}
    for n in sorted(missing):
        card=pool.cards.get(n)
        if not card or card.banned or not card.remaining or card.tier>pool.level:
            continue
        if not q.next_copy(n).get("excluded"):
            costs[n]=fee(n,card.price,q.layers.get("远见",0)) if gear==HR else 0
    if len(costs)<need:
        return None
    from stronghold.market.investor_value import recruit_value
    context=dict(window,seek=list(costs),recruitAll=take_all)
    affordable={t for t,cost in costs.items() if cost<=budget}
    bonds={b for t in affordable for b in affiliations(t)}
    choices=[]
    values={}
    seen=set()
    for u in q.roster:
        n=u["name"]
        native=affiliations(n)
        if not native or native[0] not in bonds:
            continue
        # 只有电话会排除携带者同名，另外两件装备同一首盟约只需计算一次。
        key=n if gear==PHONE else native[0]
        if key in seen:
            continue
        seen.add(key)
        cards=candidates(pool,n,gear)
        # 同名、禁买或买不起的选项仍占抽取权重，只从命中名单去掉。
        seek=sorted(cards.keys() & affordable,key=lambda t:(-q.next_copy(t)["buyScore"],t))
        if not seek:
            continue
        outcomes=recruit_outcomes(cards,seek,gear,upgraded=upgraded)
        # 不同携带者可能给出完全相同的目标分布，只重算不同的收益。
        signature=tuple(outcomes.items())
        if signature not in values:
            values[signature]=recruit_value(context,outcomes,cash,price,hr=gear==HR,owned=owned)
        value=values[signature]
        if need>1 and (value["score"]<=0 or owned and value["score"]<60):
            continue
        info=_odds(pool,n,gear,cards,seek,upgraded)
        cost=max(costs[t] for t in seek)
        info.update(uid=u.get("uid"),investor=True,seekAny=seek,certain=False,nextGain=gain,need=need,
                    purchase=cost,total=price+cost,floor=floor,owned=owned,affordable=True,
                    score=value["score"],value=value,price=price,recruitAll=take_all,
                    outcomes=[[list(names),p] for names,p in outcomes.items() if p>0])
        if len(cards)<=6:
            info["candidates"]=sorted(cards)
        info["why"]=describe(gear,info)
        choices.append(info)
    return max(choices,key=lambda a:(a["score"],a["value"]["chance"],a["chance"],-a["total"]),default=None)


def recommend(q,gear,price,*,owned=False,upgraded=False):
    if not q.roster or gear not in RECRUIT:
        return None
    pool=_pool(q)
    goals=targets(q)
    disabled=getattr(q,"noRecruit",())
    choices=[]
    if hasattr(q,"investorWindow"):
        window=q.investorWindow
    elif q.s.get("recruitTargets") is None:
        from stronghold.market.yan_trade import investor_plan
        window=investor_plan(q)
    else:
        window=None
    investor=investor_recommend(q,gear,price,window,owned=owned,upgraded=upgraded)
    if investor:
        choices.append(investor)
    # 已算完整三投资预算时沿用其资金和刷新限制。
    if gear==PHONE and not window:
        direct=investor_phone(q,price,owned=owned,upgraded=upgraded)
        if direct:
            choices.append(direct)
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
            if window and target in window["seek"]:
                # 自动名单不能用单人检索绕开联合预算或重复计算同一个缺口。
                continue
            if target in disabled or q.next_copy(target).get("excluded"):
                continue
            info=odds(pool,n,gear,target,upgraded=upgraded)
            cost=fee(target,pool.cards[target].price,q.layers.get("远见",0)) if gear==HR else 0
            total=price+cost
            score=_score(potential[target],info["chance"],price,cost)
            info.update(uid=u.get("uid"),purchase=cost,total=total,score=score,owned=owned,
                        affordable=total<=q.s.get("coins",0)-q.s.get("upgradeReserve",0))
            if len(cards)<=6:
                info["candidates"]=sorted(cards)
            choices.append(info)
    return max(choices,key=lambda a:(a["affordable"],a["score"],-a["total"],a["seek"],a["carrier"]),default=None)


def recruit_available(offer,visible,cash):
    """每次刷新后检查实际余额和能直接买到的目标，避免为同一缺口再买装备。"""
    return (offer["total"]+offer.get("floor",0)<=cash and
            not visible.intersection(offer.get("seekAny",[offer["seek"]])))


def brief_offer(offer):
    """完整结果分布只用于脚本重算，模型读取命中率和预计成型率即可。"""
    return {k:v for k,v in offer.items() if k!="outcomes"}


def describe(gear,a):
    if a.get("directInvestor"):
        return (f"{gear}给{a['carrier']}，当前卡池必得不同名投资人（{'、'.join(a['seekAny'])}），"
                "至少补至两名，保留携带者，第三名另计")
    chance="必出" if a["certain"] else f"估计{a['chance']:.1%}"
    if gear==HR:
        chance=f"按优先1格至全格估计{a['chance']:.1%}至{a['allSlots']:.1%}，另留{a['purchase']}金买牌"
    if a.get("investor"):
        gain=f"，若本轮凑齐且铃兰继续朝向仇白，下次休整炎、灵巧各多{a['nextGain']}层" if a["nextGain"] else ""
        action="，最多选一人" if gear==PAGER else "，招募两次，同名只计一人" if a.get("recruitAll") else ""
        why=a.get("value",{}).get("why","")
        return (f"投资人缺{a.get('need',1)}名，{gear}给{a['carrier']}，按{a['bond']}找{'、'.join(a['seekAny'])}{action}，"
                f"至少命中一名的概率{chance}，保留{a['floor']}金，以实际候选和点亮为准{gain}。{why}")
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
