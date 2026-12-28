"""炎队招募。分开记录已生效的获得特质、休整末叠层和须兑换的盟约之币。"""
from stronghold.core.board import DIRECTIONS, RULES
from stronghold.market.market_guards import INVESTORS, investment
from stronghold.market.investor_value import card_value, group_value, model
from stronghold.strategy.finishers import CHEN, FIRE_LINES, main_plan
from stronghold.strategy.operator_traits import ACQUIRE, HIRES, equipment_names


QIU="仇白"
SWIRE="诗怀雅"


def yan_line(q):
    if q.s.get("route")=="关闭":
        return False
    line=main_plan(q.routes).get("name")
    if line:
        return line in FIRE_LINES
    return "炎" in q.primary_goals or (not q.primary_goals and "炎" in q.active and
            any(q.held[n] for n in ("风絮",CHEN,QIU)))


def on_purchase(name,times):
    """只处理买入普通卡时的效果，合成、卖出及兑换都由外部核对。"""
    if name==QIU:
        return {b:ACQUIRE[QIU]*times for b in ("炎","灵巧")},0
    if name==SWIRE:
        return {},times
    return {},0


def turnover(q,name,cost,gain):
    """仇白与诗怀雅的短线收益。净价仅用于比较，不能代替首付。"""
    times=investment(q.s)["orbs"]
    acquire,tokens=on_purchase(name,times)
    if name==SWIRE:
        if (times<2 or len(equipment_names(q.s.get("inventory")))+tokens>RULES["maxInventory"]):
            return
    net=cost-1-tokens
    if not acquire and not gain and net>=0:
        return
    if name==QIU:
        # 同时推进两条主线。未开投资人也有收益，已有金仇白时不要求再占一个位置。
        pts=71+8*(times-1)+min(6,sum(gain.values()))-4*(net-2)
        text=f"获得时炎、灵巧各+{acquire['炎']}"
    else:
        pts=70+min(10,sum(gain.values()))+6*(times-2)
        text=f"先核对并兑换{tokens}枚盟约之币"
    if gain:
        text+="，休整末另计"+"、".join(f"{b}+{v}" for b,v in gain.items())
    balance=f"净花{net}金" if net>=0 else f"净赚{-net}金"
    return dict(net=net,nextRefund=0,gain=gain,acquire=acquire,investorTimes=times,
                tokenRefund=tokens,score=min(95,pts),yanTrade=True,
                why=f"{name}先付{cost}金，{text}，只卖新买的一张回收1金，{balance}")


def _links(s):
    """按已部署的位置计算下一次休整的基础值。金铃兰看前两格，金仇白单次翻倍。"""
    field={tuple(u["pos"]):u for u in s["roster"] if u.get("pos")}
    for (x,y),u in field.items():
        if u["name"]!="铃兰" or u.get("facing") not in DIRECTIONS:
            continue
        dx,dy=DIRECTIONS[u["facing"]]
        for step in range(1,3 if u.get("elite") else 2):
            target=field.get((x+dx*step,y+dy*step))
            if target and target["name"]==QIU:
                yield ACQUIRE[QIU]*(2 if target.get("elite") else 1)


def suzuran_qiu(s):
    return sum(_links(s))


def investor_candidates(s,pool):
    """只计当前本数能出的不同名投资人。同一干员再买一张不能补人数。"""
    held=set(investment(s)["names"])
    return sorted(n for n in INVESTORS-held if (c:=pool.cards.get(n)) and
                  not c.banned and c.remaining>0 and c.tier<=s["level"])


def investor_window(q,pool):
    """炎、奇迹以及有实际碰六机会的阵容，按有效名单和实际余池估计投资收益。"""
    s=q.s
    yan=yan_line(q) and (q.held["风絮"] or q.held[CHEN] or "炎" in q.active)
    miracle=(s.get("strategy") in ("奇迹","miracle") or "奇迹" in q.primary_goals
             or main_plan(q.routes).get("name")=="奇迹倒转")
    pair=bool(q.five and q.five["seek"] and s.get("transferTargets")!={} and s["round"]<14)
    if (s.get("route")=="关闭" or not (yan or miracle or pair)
            or q.danger or s["round"]>=15 or s["level"]<3
            or s.get("target") or s.get("targets") or s.get("benchFull")
            or s.get("setupPending") or s.get("remainingSeconds",99)<=6):
        return
    inv=investment(s)
    need=inv["need"]
    slots=RULES["maxDeck"]-len(q.bench)
    if not need or slots<need+1 or (s["round"]==14 and need>1):
        return
    choices=[n for n in investor_candidates(s,pool) if n not in getattr(q,"noRecruit",())]
    links=list(_links(s))
    base=sum(links)
    if len(choices)<need or not (base or miracle or pair or any(
            (c:=pool.cards.get(n)) and not c.banned and c.remaining>0 and c.tier<=s["level"]
            for n in (QIU,SWIRE))):
        return
    # 留一张主力牌的钱。最后一位投资人与获益牌同店时用其实际价格。
    hires=s.get("hires")
    # 同店先拿最后一名投资人也占一次招募。若这之后连风絮/夕都已封顶，平价周转没有收益。
    stack_room=type(hires) is int and any(u["name"] in HIRES and hires+need<HIRES[u["name"]]
                                         for u in q.field)
    window=dict(need=need,names=inv["names"],seek=choices,times=inv["ifActive"],stackRoom=stack_room,
                nextGain=base*(inv["ifActive"]-1),remainingTriggers=15-s["round"],
                links=len(links),floor=max(getattr(q,"investorFloor",0),
                    4 if yan and s["level"]>=5 and not q.held[CHEN] else 3),
                round=s["round"],slots=slots,tokenSpace=RULES["maxInventory"]-len(equipment_names(s.get("inventory"))))
    window["model"]=model(q,pool,window,yan=bool(yan),miracle=miracle)
    return window


def investor_plan(q):
    if not hasattr(q,"investorPlan"):
        from stronghold.strategy.miracle import market
        q.investorPlan=investor_window(q,market(dict(q.s,active=q.active)))
    return q.investorPlan


def investor_pick(window,offers,cash):
    """按每一刷的现货和余额重算，不默认下一刷有目标，也不预支卖牌回款。"""
    if not window:
        return
    need=window["need"]
    eligible=[a for a in offers if not (a.get("excluded") or a.get("merge") or a.get("avoidSale")
              or a.get("defer") or a.get("model")==0 or a.get("rating",{}).get("elite"))]
    choices=[a for a in eligible if a["name"] in window["seek"]]
    values={a["name"]:card_value(window,a["name"],cash,a["cost"]) for a in choices}
    choices.sort(key=lambda a:(-values[a["name"]]["score"],-values[a["name"]]["net"],
                               -a.get("dynamic",a.get("rating",{}).get("buyScore",0)),a["cost"]))
    payoffs=[a for a in eligible if a["name"]==QIU or
             (a["name"]==SWIRE and window["tokenSpace"]>=window["times"]
              and (window["stackRoom"] or a["cost"]<1+window["times"]))]
    payoffs.sort(key=lambda a:a["name"]!=QIU)
    # 同一刷若能从一名甚至零名直接补齐，只给出第一步。后续仍按已核实的购买逐次重算。
    if window["model"]["yan"] and payoffs and need>1 and window["round"]<14:
        from itertools import combinations
        distinct={}
        for a in choices:
            distinct.setdefault(a["name"],a)
        bundles=[]
        for target in payoffs:
            for group in combinations(distinct.values(),need):
                if sum(x["cost"] for x in group)+target["cost"]>cash:
                    continue
                estimate=group_value(window,group,cash,target)
                if estimate["score"]>=60:
                    bundles.append((estimate,group,target))
        if bundles:
            estimate,group,target=max(bundles,key=lambda b:(b[0]["score"],b[0]["net"]))
            first=group[0]
            names="、".join(x["name"] for x in group)
            return dict(name=first["name"],cost=first["cost"],slot=first["slot"],value=estimate,
                        then=target["name"],why=f"本店可先补{names}，确认投资人点亮后再买{target['name']}")
    for card in choices:
        left=cash-card["cost"]
        if left<0:
            continue
        target=next((a for a in payoffs if window["model"]["yan"] and need==1 and a["cost"]<=left),None)
        gain=window.get("nextGain",0) if need==1 else 0
        value=group_value(window,[card],cash,target) if target else values[card["name"]]
        if not target and (not value["affordable"] or value["score"]<60 or (window["round"]>=14 and not gain)):
            continue
        why=f"先拿{card['name']}补投资人，放整备区即可"
        if target:
            why+=f"，确认点亮后再买{target['name']}，获得效果执行{window['times']}次"
        else:
            why+=f"，购入后剩{left}金，"+(f"还缺{need-1}名" if need>1 else "可开三投资人")
        if gain:
            why+=f"，若保持铃兰朝向仇白，下次休整炎、灵巧各多{gain}层"
        if not target:
            why+="，"+value["why"]
        return dict(name=card["name"],cost=card["cost"],slot=card["slot"],why=why,nextGain=gain,value=value,
                    then=target["name"] if target else None)


def swire_first(offers,cash):
    """先做不亏钱的周转，再核对实际回款。不要为此挤掉可买的核心或三连。"""
    return next((a for a in offers if a["name"]==SWIRE and a.get("hireTrade")
                 and a["hireTrade"]["net"]<=0 and a["cost"]<=cash
                 and not a.get("defer")),None)
