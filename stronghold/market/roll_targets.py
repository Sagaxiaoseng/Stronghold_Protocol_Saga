"""分档刷新时，按已确认的持牌寻找只缺一名的关键盟约。"""
from stronghold.strategy.operator_traits import CORE, DATA, member_bonds, affiliations
from stronghold.strategy.miracle import market
from stronghold.strategy.roster_value import triple_score
from stronghold.strategy.stack_plan import legal


MODEL_SHARE=.35


def unit_priority(q, name, raw, weight):
    """把干员的边际评分与本轮可兑现的岗位、三连、叠层机会合并，再与名单混合。"""
    value=raw["buyScore"]
    profile=raw["lineup"]
    model=min(weight,profile["intent"])
    basis=""
    if weight>=60 and raw.get("courtyard"):
        row=raw["courtyard"]
        return min(row["cap"],max(weight,row["priority"])), value, row["reason"]
    # 低权值为本轮主动回避。中高意愿的牌允许按新组合升档，零分始终禁买。
    if weight>=60 and (raw.get("stackFit") or profile["seek"] or profile["routePriority"] or raw["elite"]
                       or set(profile["main"]).intersection(raw["newTiers"])):
        model=profile["intent"]
    if (not weight or raw.get("excluded") or raw.get("defer") or profile["rewardOnly"]
            or profile.get("triple",{}).get("rewardOnly")):
        return model,value,basis
    safe=(not raw["breaks"] and not {"减少前排","失去唯一治疗","失去唯一对空",
                                   "撤下叠层核心华法琳"}.intersection(raw["reasons"]))
    def opportunity(points,reason):
        nonlocal value,basis
        if points>value:
            value,basis=round(points,1),reason
    if safe and raw["elite"] and not raw.get("checkFit") and not profile.get("rewardOnly"):
        opportunity(80,"可三连")
    if safe and raw["use"]!="整备区" and not q.held[name] and not profile["filler"]:
        if "补前排" in raw["reasons"] or "缺治疗" in raw["reasons"]:
            opportunity(min(72,57+raw["combat"]*.22),"补实际岗位缺口")
        if q.s["round"]<14 and not profile.get("offRouteStack"):
            # 按单项最高有效增量计，避免多盟约和触发不稳的低收益牌反复加分。
            gains=raw["layers"]["gain"]
            best=max((layers for b,layers in gains.items() if b in q.active or b in raw["newTiers"]),default=0)
            if best>=6 and raw["stack"]>=45:
                opportunity(min(80,58+2*best),"本轮有效叠层")
    return model,value,basis


def unit_score(model,dynamic):
    return round(MODEL_SHARE*model+(1-MODEL_SHARE)*dynamic,1)


def reward_offer(card,order,cash):
    """已在手的对子可以直接兑现。按本次刷新后的现金重算，只交回复核。"""
    profile=card.get("lineup",{})
    t=profile.get("triple",{})
    if (not t.get("rewardOnly") or card.get("hireTrade") or card.get("opportunity")
            or card["reason"] or card["model"]==0):
        return card
    score=triple_score(t["rewardTier"],t["missing"],t["cost"],cash)+t.get("yanBonus",0)
    if t["missing"]!=1 or profile["filler"] or cash-t["cost"]<order.get("floor",3):
        return dict(card,score=0,reason=profile["why"])
    if card["model"] is not None or not order.get("dynamicTargets",True):
        score=min(card["score"],score)
    return dict(card,score=min(score,order.get("high",80)-.1),reviewOnly=profile["why"])


def shop_pair(card,store,low,*,for_lock=False):
    """同一店的两张空弦能互相叠层，单张的低分不能抹掉保留两张的价值。"""
    if (card["name"]=="空弦" and store.count("空弦")>=2 and (card.get("requested",card["model"]) or 0)>=low
            and (for_lock or card.get("lineup",{}).get("usable",True))
            and not card["merge"] and not card["reason"] and card["score"]<low):
        return dict(card,dynamic=low,score=low,basis="同店双空弦")
    return card


def combo_value(s,n,profile,total,cash,wind):
    """只评估已经能在本店凑齐的两笔买入。盟约之币计净价，不抵首付。"""
    from stronghold.core.board import RULES
    from stronghold.market.market_guards import investment
    from stronghold.market.yan_trade import on_purchase
    from stronghold.strategy.operator_traits import equipment_names
    t=profile.get("triple",{})
    if (t.get("owned")!=1 or t.get("missing")!=2 or total>cash or s["round"]>=14
            or s.get("remainingSeconds",99)<=6 or t.get("rewardOnly") and total>3):
        return
    _,tokens=on_purchase(n,investment(s)["orbs"])
    tokens=min(2*tokens,max(0,RULES["maxInventory"]-len(equipment_names(s.get("inventory")))))
    wind=wind or {}
    gain=min(2,wind.get("remaining") or 0)*sum(wind.get("nextGain",{}).values())
    net=total-tokens
    key=profile.get("routePriority") or profile.get("seek")
    if not key and (net>4 or (net>2 and not (gain and profile.get("main")))):
        return
    # 已有现货只消除追牌成本。升金有独立用途时才加主线分。
    points=triple_score(t["rewardTier"],1,net,cash)+min(16,gain)+min(8,4*tokens)+12*bool(key)
    if profile.get("main") and not t["rewardOnly"]:
        points+=6
    if points<60:
        return
    why=f"已有一张{n}，同店补两张共{total}金，可碰{t['rewardTier']}阶奖励"
    if tokens:
        why+=f"，另有最多{tokens}枚盟约之币待核销"
    return dict(total=total,net=net,tokens=tokens,tier=t["rewardTier"],score=min(100,points),why=why)


def visible_combo(plan,card,store,cash):
    """仅执行第一笔，第二笔必须按回执重算。"""
    from stronghold.core.board import RULES
    o=plan["orders"]
    n=card["name"]
    if (store.count(n)<2 or not plan.get("economyState") or not card.get("lineup",{}).get("triple")
            or card["kind"]!="unit" or card.get("reason") or card.get("excluded")
            or card.get("reviewOnly") or card.get("opportunity") or card.get("cycleOnly")
            or not o.get("dynamicTargets",True) or card.get("model")==0
            or card.get("requested",100)<o.get("low",60) or plan["combat"]["verdict"]=="高危"
            or plan.get("pendingHire") or plan["bench"]>=RULES["maxDeck"]-1 or plan.get("closing")
            or 2*card["cost"]>cash-o.get("floor",3)):
        return card
    combo=combo_value(plan["economyState"],n,card["lineup"],2*card["cost"],cash,plan.get("hireProgress"))
    if not combo:
        return card
    why=combo["why"]
    updated=dict(card,visibleCombo=combo,basis=why,score=max(card["score"],combo["score"],o.get("low",60)))
    for k in ("cycle","retainHire","hireTrade","cycleRefund"):
        updated.pop(k,None)
    if card["model"] is None or not o.get("batch") or not o.get("autoMerge") or not o.get("autoEconomy"):
        updated["reviewOnly"]=why
    return updated


def cheap_triple(plan,card,cash):
    """本批开始前已持有的低费对子也要看第三张。只复核眼前现货，不为它追加刷新。"""
    order=plan["orders"]
    t=card.get("lineup",{}).get("triple",{})
    if (not card["merge"] or t.get("owned")!=2 or t.get("missing")!=1 or card["cost"]>2
            or card["reason"] or card.get("reviewOnly") or card.get("excluded")
            or card["model"] is not None or not order.get("dynamicTargets",True)
            or plan["round"]>=14 or plan["combat"]["verdict"]=="高危"
            or cash-card["cost"]<order.get("floor",3)):
        return card
    score=triple_score(t["rewardTier"],1,card["cost"],cash)+t.get("yanBonus",0)
    if score<60 and not (card["lineup"]["main"] and card["dynamic"]>=60):
        return card
    why=f"已有两张普通{card['name']}，再花{card['cost']}金三连，核对{t['rewardTier']}阶奖励"
    return dict(card,score=max(card["score"],order.get("low",60)),reviewOnly=why)


def missing_members(q):
    """按当前已生效档位寻找下一档。整备区可用成员只计一次，同名不补人数。"""
    held={b:{} for b in CORE}
    field={b:set() for b in CORE}
    for u in q.roster:
        if u.get("unavailable") or u.get("benchOnly"):
            continue
        for b in member_bonds(u):
            if b not in held:
                continue
            n=u["name"]
            held[b][n]=u
            if u.get("pos") or u.get("deploy"):
                field[b].add(n)
    gaps={}
    pending={}
    for b,roster in held.items():
        threshold=next((t for t in q.thresholds[b] if t>q.before[b]),None)
        if not threshold or not roster:
            continue
        # 调和只取当前已在场的贡献。同名金卡、白卡和转职重复全都去重。
        count=len(roster)+int(bool(q.raw["调和"]))
        anchors={n for n in roster if (DATA[n].get("tier") or q.s.get("custom",{}).get(n,0))>=4}
        key=b=="谢拉格" and {"凛御银灰","圣聆初雪"}<=roster.keys()
        main=b in q.primary_goals
        focused=main or b in q.secondary_goals or q.layers.get(b,0)>0
        if not (main or key or len(anchors)>=2 or (focused and anchors)):
            continue
        # 六人档要有目标，不能因碰巧在场五个同阵营就占满最后一个位置。
        if threshold>q.thresholds[b][0] and not main:
            continue
        if threshold==6 and b in ("炎","谢拉格"):
            # 仍可按个人战力、叠层和显式名单选牌，不为第六人自动抢占席位。
            continue
        if q.primary_goals and not focused and not key:
            continue
        bench=[n for n in roster if n not in field[b]]
        # 首领轮没有任何该阵营干员上场时，避免只为两个备选挂件提出整队换位。
        if q.s["round"]>=14 and not field[b] and not (key or q.layers.get(b,0) or b in (q.s.get("bondGoals") or {})):
            continue
        if count>=threshold:
            if b in q.reserves:
                pending[b]=list(q.reserves[b])
        elif count==threshold-1:
            gaps[b]=dict(held=sorted(roster),bench=bench,threshold=threshold,main=main,
                         priority=main or key or (focused and not q.primary_goals and len(anchors)>=2))
    return gaps,pending


def room_for(q, names):
    """只验证互不冲突的合法空格存在。站位、射程和朝向仍需部署时规划。"""
    if not q.board or len(q.field)+len(names)>q.limit or any(not a.get("pos") for a in q.field):
        return False
    empty=set(q.board.grid)-{tuple(a["pos"]) for a in q.field}
    choices=sorted(([p for p in empty if legal(q,n,p)] for n in names),key=len)
    def assign(i,used):
        return i==len(choices) or any(assign(i+1,used|{p}) for p in choices[i] if p not in used)
    return assign(0,set())


def reweight(previous,table):
    """比较本批开始时的局面与此刻，避免每次买入后反复加同一笔分。"""
    for n,v in table.items():
        old=previous["table"].get(n)
        if not old or v["model"]==0 or v["reason"] or v["firstPart"]:
            continue
        if v["kind"]=="unit" and v["model"] is not None:
            continue
        base=old.get("baseline",old["dynamic"])
        delta=v["dynamic"]-base
        if abs(delta)<.01:
            continue
        v["baseline"]=base
        # 干员已按本次局面直接重算，不能再把上一次分差加回去。装备沿用原规则。
        if v["model"] is not None:
            move=max(-25,min(25,.85*delta))
            v["score"]=round(min(100,max(0,v["score"]+move)),1)
        elif delta>=15 and v["kind"]=="unit" and v["dynamic"]>=60:
            v["score"]=max(v["score"],round(min(74,v["dynamic"]),1))


def update_targets(q,orders,table):
    """在本批次基础分上重建候选，上一笔的临时加分不传给下一笔。"""
    if not orders.get("dynamicTargets",True) or q.s["round"]<=2:
        return {},{}
    gaps,pending=missing_members(q)
    if not gaps:
        return {},pending
    pool=market(q.s)
    for b,need in gaps.items():
        candidates=[]
        for n,card in pool.cards.items():
            if (n not in table or n in need["held"] or card.tier>q.s["level"] or not card.remaining
                    or b not in affiliations(n)):
                continue
            v=table[n]
            if v["model"]==0 or v["reason"] or v["merge"] or q.held[n]:
                continue
            if v.get("lineup",{}).get("filler") and not need["priority"]:
                continue
            fit=room_for(q,[*need["bench"],n])
            if not fit and q.field and all(u.get("keep") or u.get("fixed") for u in q.field):
                continue
            if not fit and need["main"] and need["threshold"]>q.limit+int(bool(q.raw["调和"])):
                continue
            auto=bool(fit and need["priority"] and not q.danger and q.s["round"]<14
                      and not q.s.get("setupPending") and q.s.get("remainingSeconds",99)>5
                      and not (q.s.get("target") or q.s.get("targets")))
            benefit=round(min(8,.08*v["dynamic"])-1.5*(v["cost"]-2),1)
            low,high=orders.get("low",60),orders.get("high",80)
            lift=round((86 if auto else 69)+benefit,1)
            if not auto:
                lift=max(low,min(high-.1,lift))
            why=f"{'、'.join(need['held'])}已持有，补{n}可开{need['threshold']}人{b}"
            if need["bench"]:
                why+="，需调入"+"、".join(need["bench"])
            why+="，需确认换位" if not fit else "，部署后生效"
            candidates.append(n)
            if (v.get("lineup",{}).get("routePriority") and v["lineup"]["role"]=="输出核心"
                    and need["threshold"]==3 and v["score"]>=high and not auto and fit):
                continue  # 有合法空位的主输出不因兼任羁绊补位而降分。满场仍需复核。
            if lift>v["score"] or (need["main"] and not v.get("opportunity") and not v.get("stackFit")):
                points=max(v["score"],lift)
                v.update(initial=v.get("initial",v["score"]),score=points if auto else min(points,high-.1),
                         opportunity=dict(bond=b,threshold=need["threshold"],auto=auto,why=why))
        need["candidates"]=sorted(candidates,key=lambda n:(-table[n]["score"],table[n]["cost"],n))
    return gaps,pending


def changes(old,new):
    """只展示跨越档位的变化，完整表留在本地。"""
    low,high=new["orders"].get("low",60),new["orders"].get("high",80)
    def band(x):
        return int(x>=low)+int(x>=high)
    result=[]
    for n,v in new["table"].items():
        before=old["table"].get(n,{}).get("score",0)
        if band(before)!=band(v["score"]):
            result.append([n,before,v["score"]])
    return sorted(result,key=lambda x:-abs(x[2]-x[1]))
