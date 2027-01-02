"""炎队招募。分开记录已生效的获得特质、休整末叠层和须兑换的盟约之币。"""
from stronghold.core.board import DIRECTIONS, RULES
from stronghold.market.market_guards import INVESTORS, investment
from stronghold.market.investor_value import card_value, group_value, model
from stronghold.strategy.finishers import CHEN, FIRE_LINES, main_plan, QIU, qiu_fallback
from stronghold.strategy.operator_traits import ACQUIRE, equipment_names, suzuran_targets, suzuran_gain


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
    if name==QIU and not q.held[QIU] and qiu_fallback(q):
        return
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
    if s.get("round")==15:
        return
    for u in s["roster"]:
        for target in suzuran_targets(u,s["roster"]):
            if target["name"]==QIU:
                # 这里计算基础触发，投资人增量由 investor_window 另算。
                yield suzuran_gain(target,{},s)["炎"]


def suzuran_qiu(s):
    return sum(_links(s))


def suzuran_offer(q):
    """首张铃兰能否在下一次休整触发在场仇白。相邻格只作候选，购买前仍核对换人。"""
    if (q.s["round"]>=15 or q.held["铃兰"] or q.danger or not yan_line(q)
            or not {"炎","灵巧"}<=q.active.keys() or q.s.get("remainingSeconds",99)<=4):
        return
    targets=[u for u in q.field if u["name"]==QIU and u.get("pos")]
    if not targets or not q.s.get("map"):
        return
    from stronghold.core.board import Board
    board=Board(q.s["map"],q.s.get("closed",[]),q.s.get("opened",[]))
    avoid={tuple(p) for p in q.s.get("avoidTiles",())}
    avoid.update(tuple(u["pos"]) for u in q.field if u.get("pos") and u.get("fixed"))
    avoid.update(tuple(u["pos"]) for u in q.s.get("reconstructions",[]) if u.get("pos"))
    for target in sorted(targets,key=lambda u:not u.get("elite")):
        x,y=target["pos"]
        if not any((x-dx,y-dy) not in avoid and board.legal({"name":"铃兰"},(x-dx,y-dy))
                   for dx,dy in DIRECTIONS.values()):
            continue
        gain=ACQUIRE[QIU]*(2 if target.get("elite") else 1)
        return dict(target=target["uid"],gain=gain,
                    why=f"若能让铃兰正对仇白#{target['uid']}，下次休整炎、灵巧基础各+{gain}，先核对可替换的上场位")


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
    court=getattr(q,"court",None)
    courtyard=bool(court and court["online"] and court["visionLayers"]>=80
                   and s["round"]<=12 and s["level"]>=4)
    # R11 起允许分步建仓。四本本轮只能拿已开放的卡，五本留到下一轮计入。
    staging=bool(court and court["online"] and 11<=s["round"]<=13
                 and court["visionLayers"]>=100 and s["level"] in (4,5)
                 and s.get("transferTargets")!={} and not q.held["缪尔赛思"]
                 and not (court.get("transfer") or {}).get("orb")
                 and "缪尔赛思" in pool.cards and not pool.cards["缪尔赛思"].banned
                 and pool.cards["缪尔赛思"].remaining>0)
    courtyard=courtyard or staging
    if (s.get("route")=="关闭" or not (yan or miracle or pair or courtyard)
            or q.danger or s["round"]>=15 or s["level"]<3
            or s.get("target") or s.get("targets") or s.get("benchFull")
            or s.get("setupPending") or s.get("remainingSeconds",99)<=6):
        return
    inv=investment(s)
    need=inv["need"]
    slots=RULES["maxDeck"]-len(q.bench)
    if staging and s["round"]==13 and need>1:
        staging=False
    if not need or slots<(1 if staging else need+1) or (s["round"]==14 and need>1):
        return
    choices=[n for n in investor_candidates(s,pool) if n not in getattr(q,"noRecruit",())]
    future=None
    if staging and s["level"]==4:
        cost=s.get("upgradeCost")
        if not cost or s["coins"]<cost or s["round"]>=13:
            return
        from stronghold.strategy.miracle import market
        projected=dict(s,level=5,active=q.active)
        future=market(projected)
        future_names=[n for n in investor_candidates(projected,future) if n not in getattr(q,"noRecruit",())]
        if len(future_names)<need:
            return
    links=list(_links(s))
    base=sum(links)
    if (not choices or (not future and len(choices)<need)) or not (base or miracle or pair or courtyard or any(
            (c:=pool.cards.get(n)) and not c.banned and c.remaining>0 and c.tier<=s["level"]
            for n in (QIU,SWIRE))):
        return
    # 留一张主力牌的钱。最后一位投资人与获益牌同店时用其实际价格。
    hires=s.get("hires")
    # 同店先拿最后一名投资人也占一次招募。若这之后连风絮/夕都已封顶，平价周转没有收益。
    from stronghold.strategy.lineup_value import hire_increment
    stack_room=type(hires) is int and hires>=0 and bool(hire_increment(q.field,q.active,hires+need))
    window=dict(need=need,names=inv["names"],seek=choices,times=inv["ifActive"],stackRoom=stack_room,
                nextGain=base*(inv["ifActive"]-1),remainingTriggers=15-s["round"],
                links=len(links),floor=max(getattr(q,"investorFloor",0),
                    4 if yan and s["level"]>=5 and not q.held[CHEN] else 3),
                round=s["round"],slots=slots,tokenSpace=RULES["maxInventory"]-len(equipment_names(s.get("inventory"))))
    if courtyard:
        window["courtyard"]=True
        # 只给后续回合保守估算远见收入。按预期上界的一半折算，未上场不预支。
        if any(u["name"]=="空弦" for u in q.field) and any(u["name"]=="华法琳" for u in q.field):
            gain=court.get("window",{}).get("total",0)
            window["futureVision"]=min(5,gain//10)
    if staging:
        window["staging"]=True
        window["slotDebt"]=max(0,need+1-slots)
        if future:
            # 扣掉升级费用后再算未来店。明确区分现有候选和升级后才解锁的候选。
            window["floor"]=max(window["floor"],cost)
            window["futureNames"]=future_names
    window["model"]=model(q,pool,window,yan=bool(yan),miracle=miracle)
    if future:
        from stronghold.market.investor_odds import snapshot
        window["nextPool"]=snapshot(future,future_names)
    return window


def investor_plan(q):
    if not hasattr(q,"investorPlan"):
        from stronghold.strategy.miracle import market
        q.investorPlan=investor_window(q,market(dict(q.s,active=q.active)))
    return q.investorPlan


def investor_setup(q,pool):
    """提前留一张只作复核。五本候选不能当作四本商店的命中概率。"""
    s=q.s
    r,lv=s["round"],s["level"]
    if (not 5<=r<=12 or not 3<=lv<=5 or q.danger or not yan_line(q)
            or s.get("target") or s.get("targets") or s.get("benchFull")
            or s.get("setupPending") or s.get("remainingSeconds",99)<=6):
        return
    inv=investment(s)
    need=inv["need"]
    if not need or len(q.bench)+need+1>RULES["maxDeck"]:
        return
    missing=INVESTORS-set(inv["names"])-getattr(q,"noRecruit",set())
    possible={n:c.tier for n in missing if (c:=pool.cards.get(n))
              and not c.banned and c.remaining and c.tier<=5}
    if len(possible)<need:
        return
    current=sorted(n for n,t in possible.items() if t<=lv)
    later=len(current)<need
    if not current or (later and r+5-lv>11):
        return
    from stronghold.strategy.lineup_value import wind_progress
    progress=wind_progress(q)
    wind=(progress or {}).get("nextGain",{}).get("炎",0)
    link=suzuran_qiu(s)*(inv["ifActive"]-1)
    if not (link or (wind and q.held[QIU])):
        return
    return dict(need=need,seek=current,later=later,link=link,wind=wind,
                reserve=4 if lv>=5 and not q.held[CHEN] else 3)


def setup_review(ctx,offers,cash,floor):
    """不预扣未见牌，不透支售卡款。只有合适的余钱或确定的整组收益才提示。"""
    if not ctx:
        return
    choices={}
    for a in offers:
        if (a["name"] in ctx["seek"] and a.get("model")!=0 and not a.get("merge")
                and not a.get("reason") and not a.get("excluded") and a["cost"]<=cash):
            choices.setdefault(a["name"],a)
    if not choices:
        return
    cards=sorted(choices.values(),key=lambda a:(a["cost"],a["name"]!="老鲤",a["slot"]))
    group=cards[:ctx["need"]]
    cost=sum(a["cost"] for a in group)
    if (len(group)==ctx["need"] and ctx["link"] and cash-cost>=floor):
        names="、".join(a["name"] for a in group)
        why=(f"同店补{names}共{cost}金，剩{cash-cost}金。确认开三投资且铃兰仍对着仇白，"
             f"下次休整炎、灵巧各额外+{ctx['link']}，先比较终端预算")
    else:
        # 只为有招募增量的低价散牌留位，保留一张主力和一次刷新的现金。
        first=cards[0]
        if (ctx["need"]<2 or not ctx["wind"] or first["cost"]>3
                or cash-first["cost"]<max(floor,ctx["reserve"]+1)
                or not (ctx["later"] or ctx["link"])):
            return
        tail="第三名要上五本找" if ctx["later"] else "成型后可放大铃兰对仇白的触发"
        why=(f"可留{first['name']}兼顾风絮招募，购后剩{cash-first['cost']}金，"
             f"还缺{ctx['need']-1}个不同名投资人，{tail}")
    return dict(cards[0],op="review",reviewInvestor=True,why=why)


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
