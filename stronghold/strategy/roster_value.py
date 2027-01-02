"""把本局主线、上场名额和同名实体的下一次有效叠层带入购买决策。"""
from stronghold.core.board import DIRECTIONS, reach, shop
from stronghold.strategy.operator_traits import BONDS, DATA, affiliations, member_bonds, trait_sale, deployment_count
from stronghold.strategy.stack_plan import legal
from stronghold.strategy.finishers import main_plan, CHEN, BLAZE, FIRE_LINES, QIU, qiu_fallback
from stronghold.strategy import yu


ROLE_LOSS={"减少前排","失去唯一治疗","失去唯一对空","撤下叠层核心华法琳"}
REPEATS=("空弦","霍尔海雅","旅骨","砾")
IBERIA_CORE=("旅骨","海沫","蓝毒")
PRECISION_STACK=("旅骨","空弦","霍尔海雅")
IBERIA_MEDICS=("瑰盐","流明")


def iberia_five(q):
    return (q.s["level"]==5 and 5<=q.s["round"]<14 and not q.danger
            and "伊比利亚" in q.primary_goals and q.s.get("route")!="关闭"
            and q.s.get("strategy") not in ("奇迹","miracle"))


def mech_healing(q):
    """R14 械前保住本家双聚合。只统计可部署的实体，阵容不完整仍可能有本家成员。"""
    return (12<=q.s["round"]<=14 and "伊比利亚" in q.primary_goals
            and q.s.get("route")!="关闭" and q.s.get("boss") in
            ("boss_11","假想敌：械","enemy_9029_acfnc")
            and any(u["name"]=="海沫" and not u.get("unavailable") for u in q.field))


def intentions(q):
    routes=q.routes or {}
    picks=routes.get("picks",[]) if routes.get("applied") else []
    goals=set(q.focus.need)
    if not picks:
        return goals,set(),set()
    main=goals.intersection(picks[0]["goals"])
    return main,goals-main,set(picks[0].get("seek",()))


def slot_options(q,n,field,spot):
    """只考虑本次换人能腾出的格，不把下一步可能再换掉的人当成空格。"""
    if not q.board or len(field)>=q.limit or any(not u.get("pos") for u in field):
        return []
    taken={tuple(u["pos"]) for u in field}
    return [p for p in ([tuple(spot)] if spot else q.board.grid)
            if p not in taken and legal(q,n,p)]


def stacking_fit(q,n,merge,bench,field,spot,active,layers,pair):
    """只给有实际触发窗口的同名卡加分。输出的一种合法放法留给收尾排阵复核。"""
    if n not in REPEATS or q.s["round"]>=14 or bench:
        return None
    gains=layers["gain"]
    if not gains:
        return None
    places=slot_options(q,n,field,spot)
    if not places:
        return None
    same=[u for u in field if u["name"]==n]
    pos=places[0]
    facing=None
    target=None
    gain=dict(gains)
    if n=="空弦":
        if not pair:
            return None
        move=pair["units"][-1]
        pos=tuple(move["pos"])
        if pos not in places:
            return None
        facing=move["facing"]
        target=pair["units"][0]["uid"]
        gain=pair["nextRest"]
    elif n=="旅骨":
        if spot and iberia_five(q) and len(same)==1 and same[0].get("elite"):
            # 换下挂件腾出的是人数，第二个旅骨也可以放在棋盘的其他空格。
            places=slot_options(q,n,field,None)
        best=None
        for u in field:
            if u["name"]!="海沫" or trait_sale(u)<=1:
                continue
            shared={b for b in member_bonds(u) if b in active and BONDS[b]["canStack"]}
            if not shared:
                continue
            x,y=u["pos"]
            for d,(dx,dy) in DIRECTIONS.items():
                adjacent=x-dx,y-dy
                if adjacent in places and (not best or trait_sale(u)>best[0]):
                    best=trait_sale(u),u,adjacent,d
        if not best:
            return None
        price,u,pos,facing=best
        target=u.get("uid")
        factor=2 if merge else 1
        gain={b:factor*(int(b in affiliations(n))+price*int(b in member_bonds(u)))
              for b in active if BONDS[b]["canStack"] and (b in affiliations(n) or b in member_bonds(u))}
    elif n=="霍尔海雅":
        loads=q.s.get("laneLoads")
        lanes=[lane for g,lane in q.board.lanes.items() if loads is None or loads.get(g,0)>0]
        def aim(p):
            return max(((sum(len(reach(dict(name=n,elite=merge,facing=d),p)&lane) for lane in lanes),d)
                        for d in DIRECTIONS),default=(0,None))
        options=[(*aim(p),p) for p in places]
        hits,facing,pos=max(options)
        if not hits or any(not (any(reach(u,tuple(u["pos"]))&lane for lane in lanes)
                               if u.get("fixed") else aim(tuple(u["pos"]))[0]) for u in same):
            return None
    elif n=="砾":
        if not active.get("卡西米尔"):
            return None
        # 候选尚无 uid。不得复用在场另一张砾的预估部署次数。
        if deployment_count(q.ctx)<1:
            return None
    waiting=not merge and any(u["name"]==n and not u.get("benchOnly") and not u.get("unavailable")
                              for u in q.bench)
    return dict(pos=list(pos),facing=facing,target=target,gain=gain,waiting=waiting,
                bodies=1+len(same),requiresSwap=bool(spot),pair=bool(pair))


def adjust_trial(q,n,merge,bench,field,spot,active,row):
    """在比较替换方案之前计入组合，不能先挑一个高分但打不到人的位置。"""
    if (n in IBERIA_MEDICS and not bench and not q.held[n] and mech_healing(q)
            and active.get("聚合",0)>=2 and not row["breaks"]
            and row["replace"] not in (*IBERIA_CORE,"空弦") and not ROLE_LOSS.intersection(row["reasons"])
            and any(u["name"] in IBERIA_MEDICS for u in field)):
        # 道中常有华法琳+流明。补本家后，首领轮才有空位让第三精准上场。
        frees_slot=(q.before["伊比利亚"]>=6 and q.before["精准"]<3 and
                    any("精准" in member_bonds(u) and not u.get("unavailable") and not u.get("benchOnly")
                        and all(u["name"]!=v["name"] for v in field) for u in q.bench))
        sea=next((u for u in field if u["name"]=="海沫" and u.get("pos")),None)
        if (q.before["聚合"]<2 or frees_slot) and sea and any(tuple(sea["pos"]) in reach(dict(name=n,facing=d),p)
                       for p in slot_options(q,n,field,None) for d in DIRECTIONS):
            row["mechRegen"]=True
            row["buyScore"]=max(row["buyScore"],84)
    if n not in REPEATS or q.s["round"]>=14:
        return
    fit=stacking_fit(q,n,merge,bench,field,spot,active,row["layers"],row["pairPlan"])
    if not fit or ROLE_LOSS.intersection(row["reasons"]):
        return
    # 只有第二实体实际能朝向涨价海沫、第一实体也有位置时，才比较降六伊的打法。
    double=(n=="旅骨" and iberia_five(q) and fit["bodies"]==2 and q.held[n]-q.plain[n]==1
            and active.get("伊比利亚",0)>=3 and row["replace"] not in (*IBERIA_CORE,"空弦")
            and any(u["name"]==n and u.get("elite") for u in field))
    if double:
        sea=next(u for u in field if u.get("uid")==fit["target"] and u["name"]=="海沫")
        first=next(u for u in field if u["name"]==n)
        occupied={tuple(u["pos"]) for u in field if u is not first}
        occupied.add(tuple(fit["pos"]))
        x,y=sea["pos"]
        double=any((x-dx,y-dy) not in occupied and legal(q,n,(x-dx,y-dy))
                   and (not first.get("fixed") or (tuple(first["pos"])==(x-dx,y-dy) and first.get("facing")==d))
                   for d,(dx,dy) in DIRECTIONS.items())
        if not double:
            return
    if row["breaks"] and not (double and q.before["伊比利亚"]>=6
                              and set(row["breaks"])=={"伊比利亚"}):
        return
    if fit["bodies"]==1 and n not in ("旅骨","砾"):
        return
    live={b:v for b,v in fit["gain"].items() if v>0 and b in active}
    if not live:
        return
    pointed=set(live)&(q.primary_goals|q.secondary_goals)
    amount=max((live[b] for b in pointed),default=max(live.values()))
    if n=="砾" and amount<4 and not pointed:
        return
    # 目标是第二份可独立触发的效果，不把同名者再算成另一个盟约成员。
    score=min(88,65+1.6*amount+6*bool(pointed))
    if n=="砾" and deployment_count(q.ctx)<2:
        score=min(score,61)
    if n=="空弦":
        score=max(score,77)
    elif not merge and q.plain[n] and not any(u.get("elite") and u["name"]==n for u in field):
        # 两张普通卡的独立产量只持续到三连。不能按长期双金的收益留本追牌。
        score=min(score,72)
    if q.danger or spot or fit["bodies"]>2 or fit["waiting"]:
        score=min(score,65)
    if double:
        fit["doubleIberia"]=True
        if q.front_pressure and row["breaks"]:
            row["checkFit"]="前排承压，先复核双旅骨减速能否代替六伊，再决定换人"
        score=max(score,91 if merge else 76 if fit["waiting"] else 77 if row["breaks"] else 82)
    fit.update(value=round(score,1),focused=sorted(pointed))
    row["stackFit"]=fit
    row["buyScore"]=max(row["buyScore"],fit["value"])
    if fit["waiting"]:
        row["reasons"].append("整备区已有同名干员可用此格，新增一张仅作留对考虑")
        fit["gain"]={}
    else:
        row["reasons"].append(f"{n}有叠层位置{tuple(fit['pos'])}，预计可上{fit['bodies']}张")


def lineup_profile(q,n,row):
    """所有可买干员共用的机会成本判断。预设只表达追牌意愿，不改实际伤害、人数或层数。"""
    bonds=set(affiliations(n))
    main=bonds&q.primary_goals
    side=bonds&q.secondary_goals
    seek=n in q.route_seek
    tags=set(row["reasons"])
    safe=not (row["breaks"] or tags&ROLE_LOSS)
    usable=safe and row["use"] not in ("整备区","跳过")
    stage=set(row["newTiers"])
    key=main&stage
    repeat=row.get("stackFit")
    middle=5<=q.s["round"]<14
    useful=bool(row["strong"] or row.get("openingPick"))
    useful=useful or bool(tags&{"补前排","补对空","缺治疗"} or row.get("swiftDelta")
                          or (row["linkDelta"]>=8 and (main or row["stack"]>=40 or row["combat"]>=45)))
    effective=max(row["layers"]["gain"].values(),default=0)
    stacking=usable and effective>=6 and row["stack"]>=45
    targets=q.s.get("targets") or ()
    requested=n==q.s.get("target") or (n==targets if isinstance(targets,str) else n in targets)
    copies=sum(int(u.get("copies") or (3 if u.get("elite") else 1)) for u in q.roster if u["name"]==n)
    # 每张新牌都与实有可部署数量比较，合成不再占用两张原白卡的位置。
    repeated=bool(copies and not row["elite"])
    covered=bool(set(row["unlocks"]).intersection(q.reserves))
    reserve_only=bool(row["layers"]["acquire"] or row["layers"]["phase"] in ("整备区","首次刷新，含整备区"))
    if row["elite"]:
        intent,why=98,"三连与高阶奖励"
    elif repeat and repeat["waiting"]:
        intent,why=68,"已有待上场的同名牌，仅留对子"
    elif repeat:
        intent,why=96 if repeat["value"]>=70 else 79,"可实际部署叠层"
    elif requested:
        intent,why=100,"指定目标"
    elif not middle:
        intent,why=100,"开局或首领战按战力评估"
    elif not usable and not reserve_only and not stage:
        intent,why=35,"无可用位置或替换损失过高"
    elif repeated and n in REPEATS:
        intent,why=50,"缺少额外叠层位置或触发条件"
    elif repeated and not q.plain[n] and getattr(q,"court",None):
        intent,why=49,"只有精锐，下一张普通卡尚不成对"
    elif repeated:
        intent,why=72 if main or useful or stacking else 49,"仅留对子，人数不变"
    elif stacking or useful:
        intent,why=100,"有效叠层或能补实战缺口"
    elif key and usable:
        intent,why=95,"可推进主线档位"
    elif main and usable:
        intent,why=(82 if seek else 72),"主线搭档或后续成型"
    elif side and usable:
        intent,why=68,"备选阵容"
    elif reserve_only or stage.intersection({"远见","投资人","奇迹"}):
        intent,why=85,"获得或整备区也有效"
    elif row["combat"]>=60 and usable:
        intent,why=74,"即战力补强"
    elif row["combat"]>=35 or row["stack"]>=40:
        intent,why=68,"过渡牌"
    else:
        intent,why=42,"无独立收益的挂件"
    # 对已有可调入成员的档位只保留本人的独立用途。
    filler=(middle and not requested and not row["elite"] and not repeat and not useful
            and not stacking and not reserve_only and not key and not row.get("swiftDelta")
            and not stage.intersection({"远见","投资人","奇迹"})
            and (not main or covered) and row["combat"]<45 and row["stack"]<40)
    if middle and not requested and not row.get("excluded") and not row.get("defer"):
        if repeat and repeat["value"]<70:
            row["buyScore"]=min(row["buyScore"],repeat["value"])
            if not (repeat["pair"] and repeat["requiresSwap"] and not repeat["waiting"]
                    and repeat["bodies"]==2 and not q.danger):
                row["checkFit"]=("先上整备区同名干员，再核对留对预算" if repeat["waiting"] else
                                 "核对叠层位置、换人代价和触发次数")
        elif copies>=3 and n in REPEATS and not repeat and not tags.intersection({"补前排","补对空","缺治疗"}):
            row["buyScore"]=min(row["buyScore"],66 if row["elite"] else 54)
            if row["elite"]:
                row["checkFit"]="合成第二张金卡后尚未找到有效叠层位置，核对奖励与上场方案"
        elif (main and usable and not q.danger and not row["replace"] and not row["swapPlan"]
              and slot_options(q,n,q.field,None)):
            if key.intersection(q.core):
                row["buyScore"]=max(row["buyScore"],72)
            elif seek and not copies and not covered and main.intersection(q.core).intersection(row["layers"]["gain"]):
                # 已开三人档后，仍可评估缺少的主线引擎，不用先等到五缺一。
                row["buyScore"]=max(row["buyScore"],54)
    if filler and not (n=="空弦" and iberia_five(q) and 0<copies<3 and field_archer(q)):
        intent=min(intent,49 if covered or not usable else 68)
        row["buyScore"]=min(row["buyScore"],42)
        row["reasons"].append("优先保留刷新费，不为低收益盟约单独买牌")
    profile=dict(intent=intent,why=why,main=sorted(main),secondary=sorted(side),
                 seek=seek,ownedCopies=copies,usable=usable,filler=filler,covered=covered)
    purchase_role(q,n,row,profile,requested)
    if n==yu.YU:
        yu.priority(q,row,profile)
        # 已经有金余时，两张赠送的白余只差一张便可兑现奖励，不能再算一次首个主力升金。
        if (row["elite"] and not requested and q.held[n]>q.plain[n]
                and (not q.shortage["front"] or yu.reserve_blocker(q))):
            profile.update(rewardOnly=True,routePriority=False)
    if middle and not requested and not q.danger and not row.get("excluded") and not row.get("defer"):
        discount_off_route_stacking(q,n,row,profile)
    triple_value(q,n,row,profile,requested)
    return profile


def discount_off_route_stacking(q,n,row,profile):
    """炎队只折价与主输出无关的叠层和联动，不改变面板、实算产量和持有价值。"""
    line=main_plan(q.routes).get("name")
    if line not in FIRE_LINES or row["strong"] or {"补前排","缺治疗","补对空"}.intersection(row["reasons"]):
        return
    # 双空弦实际对向时用这套站位的收益，不能同时假定空弦还对着另一位灵巧干员。
    fit=row.get("stackFit")
    layers=row["layers"]
    gain=fit["gain"] if fit and not fit["waiting"] else layers["gain"]
    live={b for source in (gain,layers["acquire"],layers.get("capExtra",{}))
          for b,v in source.items() if v>0}
    keep={"炎","灵巧"}|q.primary_goals
    if (keep.intersection(affiliations(n)) or
            (keep|{"远见","投资人","奇迹"}) & (live|set(row["newTiers"]))):
        return
    if not live.intersection({"精准","奥术"}) and n not in ("空弦","霍尔海雅","薇薇安娜"):
        return
    # 仅折去叠层和联动分的四成。薇薇安娜首张还可能拿到五本抬上限的加分。
    source=row["stack"]*q.weights[1]/100+row["linkDelta"]
    if layers.get("capExtra") and not profile["ownedCopies"]:
        source+=min(18,row["bonus"])
    combat=row["combat"]*q.weights[0]/100
    cut=round(min(22,.4*source,max(0,row["buyScore"]-combat)),1)
    if cut<=0:
        return
    why=f"{line}主线，精准和奥术叠层对当前输出帮助有限，购买分下调{cut:g}"
    row["buyScore"]=round(row["buyScore"]-cut,1)
    if fit:
        fit["value"]=min(fit["value"],row["buyScore"])
    profile.update(offRouteStack=cut,intent=max(0,round(profile["intent"]-cut,1)),why=why,routePriority=False)
    row["reasons"].append(why)


def triple_score(tier,missing,cost,available):
    """单次随机三选一的启发式分数。只扣尚未支付的成本和不能立即兑现的风险。"""
    score={6:70,5:55,4:48}.get(tier,40)
    score-=10*max(0,cost-3)+12*(missing-1)
    if available<cost:
        score-=20
    elif available-cost<3:
        score-=12
    return max(0,score)


def triple_value(q,n,row,profile,requested):
    """只给已确认的普通卡抵扣成本。金卡、商店现货和未兑现的电话都不抵扣。"""
    owned=q.plain[n]
    required=DATA[n].get("upgradeCopies") or 3
    if not 0<owned<required:
        return
    from stronghold.strategy.miracle import fee
    price=DATA[n].get("price")
    if price is None:
        custom=(q.s.get("custom") or {}).get(n,6)
        price=shop.RULES["customPool"]["price"][str(custom)]
    level=q.s["level"]
    tier=shop.promotion_tier(level)
    missing=required-owned
    cost=missing*fee(n,price,q.layers.get("远见",0))
    available=getattr(q,"tripleCash",max(0,q.s.get("coins",0)-(q.s.get("upgradeReserve") or 0)))
    score=triple_score(tier,missing,cost,available)
    triple=dict(owned=owned,missing=missing,cost=cost,rewardTier=tier,score=score,rewardOnly=False)
    if (level==4 and missing==1 and not requested and not row.get("excluded") and not row.get("defer")
            and not row.get("checkFit") and not row["breaks"] and not ROLE_LOSS.intersection(row["reasons"])):
        from stronghold.market.yan_four import third_bonus
        bonus=third_bonus(q,n,cost)
        if bonus:
            score+=bonus
            triple.update(score=score,yanBonus=bonus)
            for key in ("buyScore","plainBuyScore"):
                row[key]=min(100,row[key]+bonus)
    profile["triple"]=triple
    # 名单明确限制所有合成素材只留整备区时，不能把第三张当作一名能上场的新精锐。
    # 指定目标、入手效果和转职仍单独比较。未受限的便宜对子不受此规则影响。
    if (missing==1 and not requested and q.s["round"]>=14 and q.court
            and not (row.get("excluded") or row["transfer"] or row.get("gearOnHire") or row["layers"]["acquire"])
            and sum(u["name"]==n and not u.get("elite") and not u.get("pos")
                    and bool(u.get("benchOnly")) for u in q.roster)==owned):
        profile.update(usable=False,seek=False,rewardOnly=True,routePriority=False)
        triple["benchOnly"]=True
    if (requested or q.s["round"]<5 or level<3
            or row.get("excluded") or row.get("defer") or row.get("checkFit")
            or profile["routePriority"] or (row.get("stackFit") and not triple.get("benchOnly"))):
        return
    # 面板分高但需挤掉现有主力的整备区工具人，不能仅靠精锐面板绕过三连成本。
    combat_use=(row["combat"]>=80 and profile["usable"] and
                (q.danger or not row["replace"] or any(u["name"]==n for u in q.field)))
    # 只处置无独立增益的过渡牌。主力升金、有效叠层和明确岗位缺口仍按实战收益评估。
    if not profile["rewardOnly"] and (
            profile["role"] not in ("羁绊补位","过渡") or profile["seek"]
            or row["transfer"] or row.get("gearOnHire") or row["layers"]["acquire"] or row["layers"]["support"]
            or combat_use or set(row["newTiers"])-{"绝技"}
            or set(row["reasons"])&{"补前排","补对空","缺治疗"}):
        return
    triple["rewardOnly"]=True
    reason=f"已有{owned}张普通{n}，还差{missing}张共{cost}金，主要收益为{tier}阶随机三选一"
    if triple.get("benchOnly"):
        reason+="，合成素材限整备区，不计精锐上场收益"
    if triple.get("yanBonus"):
        reason+="，可碰"+"、".join(q.yanRewards["targets"])
    # 能当场兑现且不挤占下一张主力的预算时，才把高阶奖励放回一般候选。
    consider=missing==1 and score>=60 and not row["breaks"] and not ROLE_LOSS.intersection(row["reasons"])
    profile.update(rewardOnly=missing==1,filler=not consider,intent=score,why=reason)
    for key in ("buyScore","plainBuyScore"):
        row[key]=score if consider else min(row[key],score)
    row["reasons"].append(reason)


def field_archer(q):
    return (("精准" in q.active or "远见" in q.active)
            and any(u["name"]=="空弦" for u in q.field))


def purchase_role(q,n,row,profile,requested):
    """区分招募目的和合成奖励。保留整张卡的面板，但购买只计下一张能带来的变化。"""
    r=q.s["round"]
    iberia="伊比利亚" in q.primary_goals
    core=iberia and n in IBERIA_CORE
    bonds=set(affiliations(n))
    joint=row["jointSupport"]
    copies=profile["ownedCopies"]
    plan=main_plan(q.routes)
    carries=plan.get("finishers",[])
    primary=bool(carries and n==carries[0])
    live={b for b,a in row["layers"]["gain"].items() if a>0}
    survival=q.danger or q.shortage["heal"] or "聚合" in q.primary_goals or r==14
    defense_only=bool("聚合" in bonds and not survival and not live-{"聚合"}
                      and not (bonds-{"聚合"})&q.primary_goals and n not in ("华法琳","风絮"))
    offensive=live-{"聚合"} if not survival else live
    if n in carries:
        role="输出核心" if primary else "备选输出"
    elif core:
        role={"蓝毒":"输出核心","海沫":"叠层搭档","旅骨":"叠层核心"}[n]
    elif joint or row.get("stackFit") or offensive or n in ("华法琳","空弦","霍尔海雅"):
        role="叠层辅助" if row["layers"]["link"] else "叠层"
    elif row["strong"] or (profile["seek"] and row["combat"]>=65 and not defense_only):
        role="主力战斗"
    elif not defense_only and ({"补前排","缺治疗","补对空"} & set(row["reasons"])):
        role="临时补位"
    elif row["newTiers"] or defense_only or "精准" in bonds:
        role="羁绊补位"
    else:
        role="过渡"
    profile.update(role=role,rewardOnly=False,jointSupport=joint,routePriority=False)
    if row.get("excluded") or row.get("defer") or r<5 or q.s["level"]<3:
        return

    def prioritize(intent,points,why):
        profile.update(intent=max(intent,profile["intent"]),why=why,routePriority=True,filler=False)
        row["buyScore"]=max(row["buyScore"],points)
        row["reasons"].append(why)

    def discount(limit,why,reward=False):
        profile.update(intent=min(profile["intent"],limit),why=why,rewardOnly=reward,filler=True)
        row["buyScore"]=min(row["buyScore"],limit)
        row["reasons"].append(why)

    if (n=="风絮" and not copies and r<=13 and plan.get("name") in FIRE_LINES and
            ("炎" in q.active or "炎" in row["unlocks"]) and not row.get("checkFit")):
        profile["role"]="叠层核心"
        prioritize(99,98 if r<=11 else 89,"先补第一张风絮，部署并点亮炎后再算招募叠层")
        return
    if (n==QIU and copies<3 and qiu_fallback(q) and "炎" in q.active
            and not row.get("checkFit") and (r<14 or not copies or row["elite"])):
        profile["role"]="备选输出"
        if not copies or row["elite"]:
            prioritize(94,95 if row["elite"] else 91,
                       "未有火陈，仇白承接炎灵巧输出，优先保留首张和首金")
            return
    # 买入整备区与立刻替换上场分开。只保护已成型路线的首张终端。
    if (role=="输出核心" and not copies and (primary or core)
            and (len(q.field)<q.limit or any(not (u.get("fixed") or u.get("keep")) for u in q.field)) and
            (set(profile["main"]) & set(q.active) or (core and "伊比利亚" in q.active))):
        profile["reserveFinisher"]=True
        prioritize(99,96,"主线首张终端先留整备区，回合结束再评估换位")
        return
    if (n in ("风絮","夕") and "炎" in q.primary_goals and 0<copies<3 and r<15 and (row["elite"] or not q.danger)
            and any(u["name"]==n and not u.get("elite") for u in q.field)):
        profile["role"]="叠层核心"
        prioritize(98 if row["elite"] else 82,94 if row["elite"] else 72,
                   "在场叠炎核心升金，按后续招募收益保留" if row["elite"] else "在场叠炎核心留对，不计重复部署收益")
        return
    if requested:
        return
    if row.get("mechRegen"):
        profile["role"]="首领续航"
        prioritize(97,84,"械前补本家双聚合，确认海沫在回复范围内")
        return
    if iberia_five(q):
        if n=="空弦" and 0<copies<3 and field_archer(q):
            prioritize(94,92 if row["elite"] else 79,"五本继续追首金空弦，留对不额外占场上名额")
            return
        if n=="旅骨" and 3<=copies<6:
            if (row.get("stackFit") or {}).get("doubleIberia"):
                prioritize(94,91 if row["elite"] else 77,"追第二金旅骨，两人可同时对着海沫，复核道中减速和前排")
                return
            deployed=[u for u in q.field if u["name"]==n and u.get("pos")]
            def faces(v,sea):
                delta=tuple(a-b for a,b in zip(sea["pos"],v["pos"]))
                return (delta in DIRECTIONS.values() and (not v.get("fixed")
                        or DIRECTIONS.get(v.get("facing"))==delta))
            if (copies==4 and len(deployed)==2 and "伊比利亚" in q.active
                    and any(trait_sale(u)>1 and u.get("pos") and all(faces(v,u) for v in deployed)
                            for u in q.field)):
                prioritize(90,76,"已有两张旅骨邻接涨价海沫，留对追第二金，不预支第三份叠层")
                return
    # 满场也可以留对升级已经上场的实体，不能把新白卡当作第二份实战产量。
    field_copy=any(u["name"]==n and not u.get("elite") for u in q.field)
    replaceable=any(not (u.get("fixed") or u.get("keep")) for u in q.field)
    room=field_copy or profile["usable"] or (len(q.field)<q.limit and
         (not q.board or slot_options(q,n,q.field,None))) or (replaceable and row["replace"])
    # 一名主输出可以提前留对。不上场的副本不重复享受首张与首金加分。
    if (n in carries and not q.danger and copies<3 and room and not row["breaks"]
            and not ROLE_LOSS.intersection(row["reasons"]) and not row.get("checkFit")
            and (profile["usable"] or field_copy) and (r<14 or row["elite"] or not copies)):
        if n==CHEN:
            ready="炎" in q.active and ("灵巧" in q.active or q.before["灵巧"]>=1)
        elif n==BLAZE:
            ready=plan["name"]=="炎迅捷"
        else:
            ready="奥术" in q.active or (q.before["奥术"] and "灵巧" in q.active)
        if ready and (primary or not copies or row["elite"]):
            points=96 if row["elite"] else 76 if copies else 91
            if not primary:
                points-=12
            why=plan["name"]+("追首金" if row["elite"] else "留对" if copies else "补主输出" if primary else "补副输出")+n
            if primary:
                prioritize(97,points,why)
            else:
                row["buyScore"]=max(row["buyScore"],points)
                profile.update(intent=max(profile["intent"],80),why=why,filler=False)
            return
    if (r==15 and q.before["精准"]==2 and "精准" in row["newTiers"] and profile["usable"]
            and not copies and not q.precisionReserves):
        # 核心轮专门检查第三人到底能覆盖谁，换下的射手不能继续算。
        targets=[u["name"] for u in q.field if "精准" not in member_bonds(u)
                 and u["name"]!=row["replace"] and DATA[u["name"]]["unit"]["position"]=="远程"
                 and DATA[u["name"]]["unit"]["profession"]!="医疗"
                 and (q.hold[id(u)]["combat"]>=60 or (iberia and u["name"]=="蓝毒"))]
        if targets:
            preferred=n in PRECISION_STACK
            prioritize(94 if preferred else 80,84 if preferred else 65,
                       "核心三精准覆盖"+"、".join(targets)+"，开战前复核射程和灵巧")
            return
    if core and copies<3 and not q.danger and room and not profile["covered"]:
        pair=bool(q.held["旅骨"] and q.held["海沫"])
        underway=q.active.get("伊比利亚",0)>=3 or pair
        if n=="蓝毒" and underway and (r<14 or profile["usable"]):
            strength=min(16,q.layers.get("伊比利亚",0)//6)
            if r<14 or row["elite"] or not copies:
                prioritize(94,min(96,(89 if row["elite"] else 70)+strength),
                           "保留蓝毒作终端，精锐每层伊比利亚加1%攻击")
        elif n!="蓝毒" and r<14 and (underway or q.held["海沫" if n=="旅骨" else "旅骨"]):
            # 四本内优先把一对做成第一张金卡。已有金卡后交回实体与朝向检查。
            if row["elite"] or copies or q.s["level"]<=4:
                points=94 if row["elite"] else 84 if q.s["level"]<=4 else 78
                if not field_copy and (row["breaks"] or not profile["usable"]):
                    points=min(points,63)
                prioritize(97,points,"追首金旅骨，提高售价叠层倍率" if n=="旅骨" else
                           "追首金海沫，提高旅骨可用的售价上限")
        if profile["routePriority"]:
            return
    if q.danger or r>=14:
        return
    if (joint and not copies and not set(row["breaks"])-{"精准","聚合"}
            and ("精准" not in row["breaks"] or q.before["精准"]>=3)
            and not ROLE_LOSS.intersection(row["reasons"])):
        prioritize(96,80,"阿米娅与华法琳共同面向"+row["layers"]["link"])
        return
    if (not requested and qiu_fallback(q) and q.held[QIU] and "炎" in q.active
            and any(u["name"]=="风絮" for u in q.field) and row["newTiers"]
            and set(row["newTiers"])<={"不屈","协防干员"} and not row["strong"]
            and not row["elite"] and not (bonds|offensive)&{"炎","灵巧","聚合","投资人"}
            and not row["layers"]["acquire"] and not row["layers"]["support"]
            and (not q.front_pressure or q.frontline>=3 and row["replace"] in ("夕","风絮"))
            and not {"补对空","补前排","缺治疗"}.intersection(row["reasons"])):
        discount(44,"有仇白与风絮，防线足够时不为次要防御档挤掉周转预算")
        return
    if defense_only and not (set(row["newTiers"])-{"聚合","绝技","协防干员"}):
        discount(48 if row["elite"] else 42,"不为聚合单追精锐，保留输出叠层预算",row["elite"])
        return
    precision_only=("精准" in bonds and n not in PRECISION_STACK and q.before["精准"]>=2
                    and not (bonds-{"精准"})&(q.primary_goals|q.secondary_goals)
                    and not (set(row["newTiers"])-{"精准","绝技"}) and not row["strong"]
                    and not row.get("stackFit") and not (offensive-{"精准"})
                    and not {"补对空","补前排"}.intersection(row["reasons"]))
    if precision_only:
        discount(48 if row["elite"] else 42,"二精准已亮，不为道中第三人消耗刷新费",row["elite"])
        return
    if (row["elite"] and role in ("羁绊补位","过渡","临时补位") and not profile["seek"]
            and not (bonds&q.primary_goals) and not row["transfer"] and not row["layers"]["acquire"]
            and not row["layers"]["support"] and not row["strong"] and not row["stack"]
            and not (set(row["newTiers"])-{"绝技"}) and row["combat"]<55
            and n not in REPEATS and not (set(row["reasons"])&{"补前排","补对空","缺治疗"})):
        discount(52,"只剩三连奖励，优先为主力和叠层牌留钱",True)
