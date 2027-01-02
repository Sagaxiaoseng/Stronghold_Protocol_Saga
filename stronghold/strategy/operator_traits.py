"""卫戍特质的数值摘要。用于横向比较，单位是单次获取或一轮有条件的贡献。"""
from collections import Counter
from math import ceil, floor

from stronghold.core.board import planner, DIRECTIONS

DATA = {x["unit"]["name"]:x for k in ("operators","customCandidates","prototypes")
        for x in planner.DB[k]}
BONDS = {x["name"]:x for x in planner.DB["bonds"]}
CORE = tuple(b for b,x in BONDS.items() if x["type"]=="核心")
ADDON = tuple(b for b,x in BONDS.items() if x["type"]=="附加" and x["canStack"])

# 表中数值均为初始卡。获取层与在场层不能合并记账。
ACQUIRE = {"角峰":1,"灰喉":2,"摆渡人":1,"霜叶":2,"拜松":2,"拉普兰德":3,
           "雪猎":4,"哈洛德":4,"锡人":4,"忍冬":6,"仇白":6,"锏":8,
           "黍":{"炎":8,"远见":4},"逻各斯":{"奥术":10,"远见":5}}
END = {"慕斯":3,"深靛":3,"卡达":1,"折光":3,"Miss.Christine":3,"蛇屠箱":4,
       "W":12,"寒檀":3,"迷迭香":10,"隐德来希":12,"引星棘刺":16}
DEPLOY = {"幽灵鲨":(1,1),"野鬃":(1,2),"砾":(2,6),"斯卡蒂":(4,2),"瑕光":(3,3),
          "赫拉格":(4,3),"森蚺":(6,2),"赫德雷":(4,4),"史尔特尔":(4,4),"锏":(8,3)}
CAST = {"艾丝黛尔":(3,1),"陨星":(1,2),"泡泡":(5,1),"云迹":(3,2),
        "霍尔海雅":(4,2),"鸿雪":(4,4)}
# 触发类型、每次增量、初始上限。未知异常触发按 0，未指定击杀数时用场景假设。
EVENT = {"地灵":("nearKills",2,4),"安哲拉":("kills",3,9),"初雪":("freezes",1,16),
         "伺夜":("kills",2,8),"风丸":("falls",2,10),"黑键":("nearKills",1,14),
         "余":("bursts",1,8),"纯烬艾雅法拉":("nearKills",2,20),
         "圣聆初雪":("freezes",1,24),"烛煌":("bursts",1,12),
         "浊心斯卡蒂":("nearDeploys",2,20),"荒芜拉普兰德":("kills",2,20),
         "妮芙":("fears",4,20),"遥":("nearKills",1,12)}
LINK = {"渡桥":2,"帕拉斯":9,"空弦":3,"青枳":3,"旅骨":1}
# 只有写明“自身所属”或“各自已激活”的特质随转职增加叠层目标。
# 固定点名的特质照原文结算。外部赋予特质仍按 member_bonds 读取受益者。
OWN_BONDS = frozenset(LINK) | {"哈洛德","忍冬","锏","隐德来希","云迹","霍尔海雅",
                               "瑕光","余","夜莺","耀骑士临光","佩佩"}
REST = {"空弦","青枳","折桠","乌啾","铃兰"}
HIRES = {"风絮":8,"夕":12,"可露希尔":8}
BENCH = {"星源","夏栎","复奏"}
LIMIT_TO = {"角峰":["谢拉格"],"幽灵鲨":["阿戈尔"],"野鬃":["卡西米尔"],"斯卡蒂":["阿戈尔"],
            "初雪":["谢拉格"],"圣聆初雪":["谢拉格"],"纯烬艾雅法拉":["莱塔尼亚","聚合"],
            "烛煌":["炎","维多利亚"],"浊心斯卡蒂":["阿戈尔"],"荒芜拉普兰德":["叙拉古"],
            "妮芙":["迅捷"]}
COPYABLE = set(END) | set(HIRES) | {"罗比菈塔","星源","夏栎","溯光星源","魔王","淬羽赫默",
           "涤火杰西卡","安洁莉娜","棘刺","维娜·维多利亚","焰尾","镜匠","帕拉斯","渡桥","旅骨"}
REFERENCE = dict(hires=4,level=4,waveSeconds=65,rolls=3,spent=9,nearKills=6,kills=3,
                 freezes=3,falls=1,bursts=3,nearDeploys=3,fears=2,deploys=1,rowCount=3,
                 allies=6,benchSize=3,equipped=2,stuns=4,saleTotal=6,victoriaTiers=2,
                 temporary=4,ursus=2,coreCount=2,addonCount=3)


def affiliations(n):
    return DATA[n].get("bonds",())


def equipment_names(items):
    if isinstance(items,str):
        items=[items]
    return [(i.get("name","") if isinstance(i,dict) else i).rstrip("★") for i in items or () if i]


def material_bond(name):
    """商店只有基础锤，凯瑟琳和维多利亚结算还能给不能直接购买的特效锤。"""
    if name in ("战栗维式重锤", "坚固维式重锤", "加速维式重锤", "灼燃维式重锤", "电流维式重锤", "终极维式重锤"):
        return "维多利亚"
    from stronghold.core.board import shop
    return shop.GEAR.get(name, {}).get("mimicBond")


def extra_bond(u):
    """只有已确认的转职或同一人身上已成套的装备生效。"""
    if u.get("extraBond"):
        if u["extraBond"] not in BONDS:
            raise ValueError("未知转职盟约 "+str(u["extraBond"]))
        return u["extraBond"]
    kit = equipment_names(u.get("equipment"))
    if "变形同构体" in kit:
        return next((b for n in kit if (b := material_bond(n))), None)


def member_bonds(u):
    native = affiliations(u["name"])
    b = extra_bond(u) if u.get("equipment") or u.get("extraBond") else None
    return (*native,b) if b and b not in native else native


def trait_sale(u):
    """旅骨按触发时各自的实际售价叠层。未知海沫涨价进度时只计基础价。"""
    if u["name"]!="海沫":
        return 1
    value=u.get("sellPrice",u.get("salePrice"))
    if type(value) is not int or not 1<=value<=(8 if u.get("elite") else 4):
        return 1
    return value


def sale_refund(u):
    """只按能核实的实体售价筹款，未知海沫进度及未验证的金卡特例保守计 1 金。"""
    if u["name"]=="温蒂" and not u.get("elite"):
        return 3
    return trait_sale(u)


def deployment_count(ctx,uid=None):
    """包含首次部署的次数。重复干员按各自的 uid 读数，不预支撤退或复活。"""
    by_uid=ctx.get("deploysByUid") or {}
    if not isinstance(by_uid,dict):
        raise ValueError("deploysByUid 应为各干员编号对应的部署次数")
    value=ctx.get("deploys",1)
    if uid is not None:
        value=by_uid.get(uid,by_uid.get(str(uid),value))
    if type(value) is not int or value<0:
        raise ValueError("部署次数须为非负整数")
    return value


CAP_SOURCES = {"Mon3tr","薇薇安娜","凛御银灰"}


def cap_percent(pos, field):
    """pos 是获得特质并实际叠层的干员。华法琳的站位只决定赋予对象。"""
    if not pos:
        return 0
    return max((60 if u.get("elite") else 30 for u in field
                if u["name"]=="Mon3tr" and u.get("pos")
                and max(abs(a-b) for a,b in zip(pos,u["pos"]))==1),default=0)


def cap_gain(base, triggered, percent, flat=0):
    """先对上限向上取整，再按真实触发量截断。"""
    return min(triggered,(base*(100+percent)+99)//100+flat)


def faces(src, pos):
    if not src.get("pos") or not pos or src.get("facing") not in DIRECTIONS:
        return False
    dx,dy=DIRECTIONS[src["facing"]]
    x,y=src["pos"]
    return (x+dx,y+dy)==tuple(pos)


def suzuran_targets(src, field):
    """按实际落格返回铃兰正前方的单位。精锐多一格，不把第一格的触发翻倍。"""
    if src.get("name")!="铃兰" or not src.get("pos") or src.get("facing") not in DIRECTIONS:
        return []
    x,y=src["pos"]
    dx,dy=DIRECTIONS[src["facing"]]
    at={tuple(u["pos"]):u for u in field if u.get("pos")}
    return [at[p] for step in range(1,3 if src.get("elite") else 2)
            if (p:=(x+dx*step,y+dy*step)) in at]


def suzuran_gain(target, active, ctx):
    """只重放获得特质。余的灼燃、风絮的休整末及其他阶段都不由铃兰触发。"""
    n=target["name"]
    if ctx.get("round")==15 or (n not in ACQUIRE and n!="截云"):
        return {}
    return estimate(n,bool(target.get("elite")),active,ctx,[],bench=True,nested=True)["acquire"]


def capped(target, base, triggered, sources):
    """同类光环保守取高档，不同百分比暂相加，固定加成最后加。"""
    if triggered<=base or not sources:
        return min(base,triggered)
    pos=target.get("pos")
    pct=cap_percent(pos,sources)
    silver=flat=0
    for src in sources:
        if src["name"]=="Mon3tr" or not src.get("pos") or not pos:
            continue
        grade=2 if src.get("elite") else 1
        same=tuple(src["pos"])==tuple(pos)
        if src["name"]=="凛御银灰" and (same or
                faces(src,pos) and {"谢拉格","灵巧"}.intersection(member_bonds(target))):
            silver=max(silver,75*grade)
        if src["name"]=="薇薇安娜" and not same and set(member_bonds(src)).intersection(member_bonds(target)):
            flat=max(flat,7*grade)
    return cap_gain(base,triggered,pct+silver,flat)


def warfarin_gain(target, factor, uses, sources):
    # 身前一格的干员获得特质，只有其自身所在格参与上限计算。
    return capped(target,7*factor,uses*factor,sources)


def amiya_extra(target, factor, uses, warfarin_ranks=(), sources=(), ctx=None):
    """按实际成功触发次数加层。附加量不占原上限，不能把金华法琳的 +2 算成两次。"""
    n=target["name"]
    grade=2 if target.get("elite") else 1
    events=0
    if n=="佩佩":
        # 每次成功眩晕是一次触发，精锐改变每次层数，不能把两层计成两次。
        stuns=max(0,(ctx or {}).get("stuns",0))
        paid=capped(target,9*grade,stuns*grade,sources)
        events=paid/grade
    if n in CAST or n in EVENT:
        if n in CAST:
            inc,count=CAST[n]
            limit,attempts=inc*count,uses
        else:
            _,inc,limit=EVENT[n]
            attempts=triggers(n,ctx or {})
        step=inc*grade
        paid=capped(target,limit*grade,attempts*step,sources)
        events=(paid+step-1)//step
    for rank in set(warfarin_ranks):
        paid=warfarin_gain(target,rank,uses,sources)
        events+=(paid+rank-1)//rank
    return events*factor


def casts(n, elite, seconds, bonus_speed=0, *, five_elites=False):
    """首次及后续施放窗口。攻击回复以连续普攻近似，受击回复不推断受击次数。"""
    unit = DATA[n]["unit"]
    sk = unit.get("skill") or {}
    i = int(elite)
    # 五绝技降低精锐的技力消耗。初始技力与技能持续时间不打折。
    def cost(sp):
        return max(1,ceil(sp*7/10)) if elite and five_elites and sp else sp
    cd = sk.get("cd")
    if cd:
        interval = cost(cd[i])
        init = (sk.get("initSp") or (0,0))[i]
    elif sk.get("recovery")=="攻击" and sk.get("spCost"):
        panel = unit["elite" if i else "normal"]
        step = panel["baseAttackTime"]*100/max(1,panel["attackSpeed"]+bonus_speed)
        interval = cost(sk["spCost"][i])*step
        init = (sk.get("initSp") or (0,0))[i]*step
    else:
        return 0
    period = interval+(sk.get("duration") or (0,0))[i]
    times=max(0,1+floor((seconds-max(0,interval-init))/period)) if period>0 else 0
    return min(times,sk.get("uses",times))


def own_casts(u,seconds,active,layers):
    """灵巧成员本身处于光环内。只对攻回技能折算连续普攻的开技次数。"""
    bonus=10+layers.get("灵巧",0) if active.get("灵巧",0)>=2 and "灵巧" in member_bonds(u) else 0
    return casts(u["name"],bool(u.get("elite")),seconds,bonus,five_elites=active.get("绝技",0)>=5)


def triggers(n, ctx):
    key=EVENT[n][0]
    if n=="伺夜":
        # 其他人的击杀不会给伺夜叠层。没有单独读数时最多按一次补刀。
        return ctx.get("siracusaKills",min(1,ctx.get("kills",0)))
    return ctx.get(key,0)


def estimate(n, elite, active, ctx, field, *, bench=False, reference=False, nested=False):
    """本次获取和后续一轮分列。邻格按可搭配的在场对象估算，需实际安排。"""
    bonds = LIMIT_TO.get(n,affiliations(n))
    if not nested and n in OWN_BONDS and ctx.get("extraBond") and ctx["extraBond"] not in bonds:
        bonds = (*bonds,ctx["extraBond"])
    factor = 2 if elite else 1
    now, gain = Counter(), Counter()
    link, kind, support = None, "", 0
    copies = (3 if ctx.get("investor",0)>=100 else 2) if "投资人" in active and not reference else 1
    if n in ACQUIRE or n=="截云":
        value = ctx["level"] if n=="截云" else ACQUIRE[n]
        if n=="角峰":
            value = min(8,ctx.get("hornUses",0)+1)
        amounts = value if isinstance(value,dict) else {b:value for b in bonds if BONDS[b]["canStack"]}
        now.update({b:a*factor*copies for b,a in amounts.items()})
        kind = "获得"
    if bench and n not in BENCH and not (n=="镜匠" and elite):
        return dict(acquire=dict(now),gain={},link=None,phase=kind,support=0)

    def add(amount, targets=bonds, *, multiplier=factor):
        for b in targets:
            if b in active and BONDS[b]["canStack"] and amount>0:
                gain[b] += amount*multiplier

    def member(u):
        return [b for b in member_bonds(u) if b in active and BONDS[b]["canStack"]]

    def best(values):
        nonlocal link
        if values:
            need = ctx.get("focusNeed", {})
            def utility(option):
                weight = ctx.get("focusWeight",{})
                return option[0] + sum(2*min(a,need[b])*weight.get(b,1) for b,a in option[2].items() if b in need)
            value, target, levels = max(values,key=utility)
            if value:
                link = target
                gain.update(levels)

    seconds = ctx["waveSeconds"]
    sources = ctx.get("capSources",())
    actor = dict(name=n,pos=ctx.get("sourcePos"),extraBond=ctx.get("extraBond"),elite=elite)
    def uses(u):
        if reference:
            return casts(u["name"],bool(u.get("elite")),seconds)
        return own_casts(u,seconds,active,ctx.get("layers",{}))
    if n in END:
        add(END[n])
        kind = "休整末"
    elif n in HIRES:
        add(2*min(HIRES[n],ctx["hires"]))
        kind = "休整末"
    elif n in CAST:
        per,limit = CAST[n]
        amount=capped(actor,per*limit*factor,per*uses(actor)*factor,sources)
        add(amount,multiplier=1)
        kind = "开技能"
    elif n in DEPLOY:
        per,limit = DEPLOY[n]
        trips=deployment_count(ctx,ctx.get("sourceUid"))
        add(capped(actor,per*limit*factor,per*trips*factor,sources),multiplier=1)
        kind = "获得及部署" if now else "部署"
    elif n in EVENT:
        trigger,per,cap = EVENT[n]
        amount=capped(actor,cap*factor,per*triggers(n,ctx)*factor,sources)
        add(amount,multiplier=1)
        kind = {"nearKills":"范围内击倒","kills":"自身击倒","freezes":"冻结","falls":"倒下",
                "bursts":"元素爆发","nearDeploys":"范围内部署","fears":"恐惧"}[trigger]
    elif n in ("星源","夏栎"):
        top = [b for b in active if BONDS[b]["canStack"]]
        if top:
            add(2 if n=="星源" else 1,[max(sorted(top),key=lambda b:ctx.get("layers",{}).get(b,0))])
        kind = "休整末，含整备区"
    elif n in ("镜匠","魔王"):
        options = CORE if n=="魔王" else ADDON
        names = [b for b in options if b in active]
        if reference:
            names = names[:ctx["coreCount" if n=="魔王" else "addonCount"]]
        add(10 if n=="魔王" else 1/factor,names)
        kind = "休整末"
    elif n=="罗比菈塔":
        add(2*ctx["rowCount"])
        kind = "同排"
    elif n=="安洁莉娜":
        add(min(4,ctx["rolls"]),["奇迹"])
        add(2*min(4,ctx["rolls"]),["叙拉古"])
        kind = "刷新次数"
    elif n=="复奏":
        add(3 if ctx["rolls"] else 0,["莱塔尼亚","叙拉古"])
        kind = "首次刷新，含整备区"
    elif n=="溯光星源":
        add(min(18,2*(ctx["spent"]//3)),["奥术"])
        kind = "本轮花费"
    elif n=="涤火杰西卡":
        add(2*ctx["equipped"])
        kind = "已装备人数"
    elif n=="棘刺":
        add(min(16,ctx["saleTotal"]))
        kind = "在场售价合计"
    elif n=="维娜·维多利亚":
        add(2*ctx["victoriaTiers"])
        kind = "维多利亚等阶种类"
    elif n=="焰尾":
        add(2*ctx["benchSize"],["卡西米尔"])
        add(ctx["benchSize"],["迅捷"])
        kind = "整备区人数"
    elif n=="淬羽赫默":
        for u in ctx.get("bench",[]):
            add(1,member(u))
        if reference:
            add(ctx["benchSize"],["助力"])
        kind = "整备区盟约"
    elif n in ("夜莺","流明"):
        add(ctx.get("survivors",ctx["allies"]))
        kind = "战斗结束"
    elif n in ("折桠","乌啾"):
        add(min(ctx.get("temporary",0)/factor,2 if n=="折桠" else ctx["ursus"]),["乌萨斯"])
        kind = "临时转固定"
    elif n in ("烈夏","塔露拉"):
        support = 4*factor if n=="烈夏" else (6 if ctx["ursus"]>=6 else 4)*ctx.get("kills",0)
        if "乌萨斯" not in active:
            support = 0
        kind = "临时层"
    elif n=="冻河":
        add(min(16,ctx.get("nearKills",0)),["乌萨斯"])
        add(min(8,ctx.get("nearKills",0)),["迅捷"])
        kind = "范围击倒"
    elif n=="耀骑士临光" and ctx.get("falls"):
        add(6)
        kind = "倒下召唤"
    elif n in LINK or n in ("华法琳","佩佩","阿米娅（医疗）"):
        kind = "身后" if n in ("青枳","佩佩") else "身前"
        if n in ("空弦","青枳"):
            kind = "下轮"+kind
        own = LINK.get(n,0)
        if n=="佩佩":
            add(capped(actor,9*factor,ctx.get("stuns",0)*factor,sources),multiplier=1)
        else:
            add(own)
        values = []
        for u in field:
            name = u["name"]
            count = uses(u)
            if n=="华法琳":
                amount=warfarin_gain(u,factor,count,sources)
                if amount:
                    values.append((amount*len(member(u)),name,{b:amount for b in member(u)}))
                continue
            elif n=="佩佩":
                amount=capped(u,9*factor,ctx.get("stuns",0)*factor,sources)
                values.append((amount*len(member(u)),name,{b:amount for b in member(u)}))
                continue
            elif n=="旅骨":
                per = trait_sale(u)
            elif n=="阿米娅（医疗）":
                ranks=[2 if src.get("elite") else 1 for src in ctx.get("warfarins",())
                       if faces(src,u.get("pos"))]
                per=amiya_extra(u,1,count,ranks,sources,ctx)
            else:
                per = own
            levels = {b:per*factor for b in member(u)}
            values.append((sum(levels.values()),name,levels))
        best(values)
    elif n=="铃兰" and not nested:
        kind="下轮触发获得"
        # 未确定实际方向的候选不能把不同方位的干员合并为金铃兰的两格。
        fixed=bool(ctx.get("sourcePos") and ctx.get("sourceFacing") in DIRECTIONS)
        targets=suzuran_targets(dict(actor,facing=ctx.get("sourceFacing")),field) if fixed else field
        values=[]
        for u in targets:
            levels=suzuran_gain(u,active,ctx)
            if levels:
                values.append((sum(levels.values()),u["name"],levels))
        if fixed and values:
            link="、".join(name for _,name,_ in values)
            for _,_,levels in values:
                gain.update(levels)
        else:
            best(values)
    elif n=="塞雷娅" and not nested:
        kind = "复制休整末"
        values=[]
        for u in field:
            name = u["name"]
            if name not in COPYABLE:
                continue
            if name=="隐德来希":
                # “自身”改为复制者。只对塞雷娅已激活、可叠层的盟约结算。
                amount=END[name]*(2 if u.get("elite") else 1)
                levels={b:amount for b in bonds if b in active and BONDS[b]["canStack"]}
            else:
                other = estimate(name,u.get("elite",False),active,ctx,[],nested=True)
                levels = other["gain"]
            values.append((sum(levels.values()),name,levels))
        best(values)
    elif n in CAP_SOURCES:
        # 只给真实可溢出的目标计辅助分。华法琳给到谁，就检查谁的格子。
        used=set()
        impacts=[]
        for u in field:
            t=u["name"]
            k=2 if u.get("elite") else 1
            target=u
            if t in CAST:
                inc,limit=CAST[t]
                base,triggered=k*inc*limit,k*inc*uses(u)
            elif t in EVENT:
                event,inc,limit=EVENT[t]
                base,triggered=k*limit,k*inc*triggers(t,ctx)
            elif t=="华法琳":
                target=next((a for a in field if faces(u,a.get("pos"))),None)
                if not target or (id(target),k) in used:
                    continue
                used.add((id(target),k))
                base,triggered=k*7,k*uses(target)
            elif t=="佩佩":
                base,triggered=k*9,k*ctx.get("stuns",0)
                behind=next((a for a in field if a.get("pos") and faces(
                    dict(pos=a["pos"],facing=u.get("facing")),u.get("pos"))),None)
                if behind and triggered>base:
                    impacts.append((behind,base,triggered))
            else:
                continue
            if triggered>base and target.get("pos"):
                impacts.append((target,base,triggered))
        # 已在场按朝向计算。未落位时只估一个可用位置，不把多个朝向的收益相加。
        occupied={tuple(u["pos"]) for u in field if u.get("pos")}
        pos=actor["pos"]
        places=[pos] if pos else [p for p in ctx.get("capPlaces",()) if p not in occupied]
        directions=[ctx.get("sourceFacing")]
        if n=="凛御银灰" and not directions[0]:
            directions=list(DIRECTIONS)
        others=[u for u in field if u["name"] in CAP_SOURCES]
        limits=Counter()
        best_at=None
        if impacts:
            for spot in places:
                for facing in directions:
                    candidate=dict(actor,pos=spot,facing=facing,elite=elite)
                    levels=Counter()
                    for target,base,triggered in impacts:
                        old=capped(target,base,triggered,others)
                        extra=capped(target,base,triggered,[*others,candidate])-old
                        if extra:
                            levels.update({b:extra for b in member(target)})
                    if sum(levels.values())>sum(limits.values()):
                        limits=levels
                        best_at=dict(pos=list(spot),facing=facing)
                if n=="薇薇安娜":
                    break
        return dict(acquire={},gain={},link=None,phase="提高叠层上限",support=sum(limits.values()),
                    capExtra=dict(limits),positionKnown=bool(pos),capAt=best_at)
    if n in REST and ctx.get("round")==15:
        gain.clear()
        link = None
    return dict(acquire=dict(now),gain=dict(gain),link=link,phase=kind,support=round(support,2))
