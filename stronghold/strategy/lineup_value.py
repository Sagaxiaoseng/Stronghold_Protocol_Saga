"""局面评分用到的盟约倍率、邻格配合与转职选择。只做假设，不改写已激活盟约。"""
from math import log2
from itertools import combinations

from stronghold.core.board import DIRECTIONS, planner, shop, OPS, RULES
from stronghold.market.market_guards import investment
from stronghold.market.yan_trade import QIU, SWIRE, turnover, yan_line
from stronghold.strategy.finishers import CHEN, TRIO, main_plan
from stronghold.strategy.operator_traits import (BONDS, DATA, HIRES, own_casts, equipment_names, extra_bond,
                             member_bonds, affiliations, warfarin_gain, CAP_SOURCES, faces, ACQUIRE,
                             OWN_BONDS, LINK, REST, estimate, capped)


def attack_bonus(bonds, active, layers, ranged):
    """只计可直接从人数和层数得到的常驻攻击加成，与快判共用。"""
    amount = 0.
    for b,base,per in (("炎",.23,.009),("莱塔尼亚",.30,.01),("乌萨斯",.35,.0075)):
        if b in active and (b in bonds or "调和" in bonds):
            amount += base+per*layers.get(b,0)
    if "精准" in active and ("精准" in bonds or (active["精准"]>=3 and ranged)):
        amount += .10+.012*layers.get("精准",0)
    return amount


def blue_poison_bonus(elite, active, layers):
    """蓝毒个人特质，初始每两层、精锐每层伊比利亚加 1% 攻击。"""
    return (layers.get("伊比利亚",0)//(1 if elite else 2))*.01 if active.get("伊比利亚",0)>=3 else 0.


def iberia_dot(bonds, active, layers):
    """每个来源独立的每层每秒法伤系数。六人只翻倍持续法伤。"""
    count=active.get("伊比利亚",0)
    if count<3 or not ("伊比利亚" in bonds or "调和" in bonds):
        return 0.
    return (.11+.0006*layers.get("伊比利亚",0))*(2 if count>=6 else 1)


def agility_bonus(active, layers):
    return 10+layers.get("灵巧",0) if active.get("灵巧",0)>=2 else 0


def agility_sources(pos, active, layers, field):
    """只看已部署的灵巧来源。40 层增加四个斜角，不延长直线距离。"""
    if not pos or not agility_bonus(active,layers):
        return
    distance=max if layers.get("灵巧",0)>=40 else sum
    for u in field:
        p=u.get("pos")
        if p and distance((abs(p[0]-pos[0]),abs(p[1]-pos[1])))<=1 and "灵巧" in member_bonds(u):
            yield u


def output_factor(n, elite, active, layers, seconds, bonds, agile=False):
    """输出参照倍数，保留攻速持续时间。只用于排序，不替代护甲结算。"""
    unit=DATA[n]["unit"]
    atk=1+attack_bonus(bonds,active,layers,unit["position"]=="远程")
    if n=="蓝毒":
        atk+=blue_poison_bonus(elite,active,layers)
    speed=unit["elite" if elite else "normal"]["attackSpeed"]
    inc=agility_bonus(active,layers) if agile or "灵巧" in bonds else 0
    if "叙拉古" in active and ("叙拉古" in bonds or "调和" in bonds):
        lev=layers.get("叙拉古",0)
        inc+=(25+.8*lev)*min(1,(32+.4*lev)/max(1,seconds))
    if "奥术" in active and "奥术" in bonds:
        atk*=1.2+.004*layers.get("奥术",0)
    factor=atk*(1+inc/max(1,speed))
    # 寒冷和冻结覆盖率未知，只给本家及已转谢的干员计算常驻伤害倍率。
    if active.get("谢拉格",0)>=3 and ("谢拉格" in bonds or "调和" in bonds):
        factor*=1.25
    # 排序时以短接敌或长时间打单体的平均有效层数估算，不把医疗的治疗算成命中。
    dot=iberia_dot(bonds,active,layers)
    if dot and unit["profession"]!="医疗":
        rate=(speed+inc)/100/unit["elite" if elite else "normal"]["baseAttackTime"]
        factor*=1+dot*min(10/max(.01,rate),4 if seconds>=90 else 1.5)
    return factor


def layered_power(score, multiplier):
    # 分数使用递减增益，乘数完整保留。高基础分也有上升空间。
    raw=score+20*log2(max(1,multiplier))
    return raw if raw<=72 else 72+28*(raw-72)/(raw-72+28)


def hire_increment(field, active, count):
    """只算下一次获取带来的增量。复制必须真的面对目标，不能看见塞雷娅就翻倍。"""
    sources={}
    for u in field:
        src=u["name"]
        if src not in HIRES or count>=HIRES[src]:
            continue
        inc=4 if u.get("elite") else 2
        sources[src]=max(sources.get(src,0),inc)
        if any(a["name"]=="塞雷娅" and faces(a,u.get("pos")) for a in field):
            sources["复制"+src]=max(sources.get("复制"+src,0),inc)
    gain={}
    for key,inc in sources.items():
        for bond in affiliations(key.removeprefix("复制")):
            if bond in active and BONDS[bond]["canStack"]:
                gain[bond]=gain.get(bond,0)+inc
    return gain


def pending_hire(q):
    """整备区有叠层组件时，提示可以调入的站位条件。只算潜在收益，不能假设已经上场。"""
    count=q.s.get("hires")
    if (q.danger or not q.field or not q.board or type(count) is not int or count<0
            or q.s.get("remainingSeconds",99)<=6 or len(q.bench)>=RULES["maxDeck"]):
        return
    from stronghold.strategy.ratings import counts, activated
    occupied={tuple(u["pos"]) for u in q.field if u.get("pos")}
    avoid=set(map(tuple,q.s.get("avoidTiles",[])))
    for src in q.bench:
        n=src["name"]
        if (n not in ("风絮","夕") or count>=HIRES[n] or src.get("benchOnly") or src.get("unavailable")
                or any(u["name"]==n for u in q.field)):
            continue
        choices=[]
        if len(q.field)<q.limit and any(q.board.legal(src,p) for p in q.board.grid.keys()-occupied-avoid):
            choices.append(None)
        choices.extend(u for u in q.field if u.get("pos") and not u.get("keep") and not u.get("fixed")
                       and q.board.legal(src,tuple(u["pos"])))
        for old in choices:
            team=[dict(u,pos=None,deploy=False) if u is old else
                  dict(u,deploy=True) if u is src else u for u in q.roster]
            actual=activated(counts(team))
            if q.active.keys()-actual.keys()-{"绝技"}:
                continue
            gain=hire_increment([src],actual,count)
            if gain:
                return dict(name=n,ifDeployed=gain,why=f"{n}仍在整备区，核对调入与叠层后再刷新")


def copy_target(s):
    """下轮能否让塞雷娅与休整末叠层干员同时上场。不能提前计作实际层数。"""
    if s["round"]>=15 or s["level"]<5 or s.get("autoFreeze") is False:
        return
    roster=s["roster"]
    if any(u["name"]=="塞雷娅" for u in roster):
        return
    from stronghold.strategy.ratings import counts, activated
    field=[u for u in roster if u.get("pos") or u.get("deploy")]
    limit=s.get("maxBoard",8)
    targets=[]
    for src in roster:
        if src["name"] not in ("风絮","夕","引星棘刺") or src.get("benchOnly") or src.get("unavailable"):
            continue
        # 只需检查是否有可替换的席位；确切邻格在排阵时再检验。
        need=max(0,len(field)+1+int(src not in field)-limit)
        removable=[u for u in field if u is not src and not u.get("fixed") and not u.get("keep")]
        for drop in combinations(removable,need):
            team=[dict(u,deploy=True) for u in field if u not in drop and u is not src]
            team.extend((dict(src,deploy=True),dict(name="塞雷娅",deploy=True)))
            active=activated(counts(team))
            if any(b in active for b in affiliations(src["name"])):
                targets.append(src["name"])
                break
    if targets:
        return "塞雷娅下轮可面向"+"或".join(dict.fromkeys(targets))+"复制休整末叠层"


def ethan_candidates(q):
    """核对人数最多的可叠层盟约。额外搜索一次临时换人能打开的三连机会。"""
    from stronghold.strategy.miracle import market
    from stronghold.strategy.ratings import counts, activated
    pool=market(q.s)
    def leaders(active):
        levels={b:k for b,k in active.items() if BONDS[b]["canStack"]}
        return [b for b,k in levels.items() if k==max(levels.values())]
    def options(b):
        return sorted(n for n,c in pool.cards.items() if c.remaining and c.tier<=q.s["level"]
                      and n!="伊桑" and b in affiliations(n))
    now={b:options(b) for b in leaders(q.active)}
    # 手里没有对子就不建议临时换人。并列第一也不当作指定盟约。
    plans={}
    if q.board and q.s.get("remainingSeconds",99)>9 and 2 in q.plain.values():
        for old in sorted(q.field,key=lambda u:(u["name"] in (*HIRES,"华法琳"),bool(u.get("elite")),q.hold[id(u)]["score"])):
            if not old.get("pos") or old.get("fixed") or old.get("keep"):
                continue
            for new in sorted(q.bench,key=lambda u:(q.plain[u["name"]]!=2,bool(u.get("elite")))):
                if new.get("benchOnly") or new.get("unavailable") or new["name"] in (old["name"],"伊桑"):
                    continue
                if not q.board.legal(new,tuple(old["pos"])):
                    continue
                trial=[dict(u,pos=None,deploy=False) if u is old else
                       dict(u,pos=old["pos"]) if u is new else u for u in q.roster]
                raw=counts(trial)
                lead=leaders(activated(raw))
                if len(lead)!=1 or raw["独行"]>1 or lead[0] in plans or list(now)==lead:
                    continue
                b=lead[0]
                triples=[n for n in options(b) if q.plain[n]==2]
                if triples:
                    plans[b]=dict(out=old["name"],into=new["name"],pos=old["pos"],triples=triples)
    return now,plans


def hire_trade(q, name, cost, available):
    """只估算新买的普通牌卖回 1 金这条路径。实际出售仍需核对实体。"""
    count=q.s.get("hires")
    if (cost<=0 or cost>available or q.danger or q.s.get("benchFull")
            or len(q.bench)>=RULES["maxDeck"] or q.plain[name]>=2
            or q.s.get("remainingSeconds",99)<=4 or q.s["round"]<=2):
        return None
    known=type(count) is int and count>=0
    if name in (QIU,SWIRE) and yan_line(q):
        # 缺首次仇白时优先保留本体，不能拆掉在场的炎或灵巧。只有新买的普通卡可卖。
        if name==QIU and not q.held[name] and not {"炎","灵巧"}<=q.active.keys():
            return
        return turnover(q,name,cost,hire_increment(q.field,q.active,count) if known else {})
    if not known:
        return
    later=int(name=="波登可" and q.s["round"]<15)
    net=cost-1
    if net-later>1 and name!="伊桑":
        return None
    gain=hire_increment(q.field,q.active,count)
    if not gain:
        return None
    # 投资人只放大当次获得特质，不能再乘风絮、夕的休整末增量。
    now=ACQUIRE.get(name,0)
    acquire={b:now*investment(q.s)["orbs"] for b in affiliations(name) if b in q.active and BONDS[b]["canStack"]
             and type(now) is int and now and name!="角峰"}
    extra={}
    if name=="伊桑":
        choices,pivots=ethan_candidates(q)
        if not any(choices.values()) and not pivots:
            return
        extra=dict(candidates=choices,swaps=pivots,ifRecruited=hire_increment(q.field,q.active,count+1),
                   triples=sorted({n for group in choices.values() for n in group if q.plain[n]==2}))
    bonus=min(7,.6*sum(extra.get("ifRecruited",{}).values())+3*bool(extra.get("triples") or extra.get("swaps")))
    score=round(min(95,63+1.9*sum(gain.values())+min(5,sum(acquire.values()))
                    +8*(1-net)+5*later+bonus),1)
    text="、".join(f"{b}+{v}" for b,v in gain.items())
    why=f"{name}买{cost}卖1，本轮净花{net}金"+("，下轮返1" if later else "")
    why+=f"，第{count+1}次招募预计{text}"
    if acquire:
        why+="，获得另加"+"、".join(f"{b}+{v}" for b,v in acquire.items())
    if extra:
        why+="，卖前核对人数最多的盟约和余池"
        if extra["triples"]:
            why+="，有机会碰"+"、".join(extra["triples"])
        if extra["swaps"]:
            why+="，可临时换人控制候选，卖后复原"
    return dict(net=net,nextRefund=later,gain=gain,acquire=acquire,score=score,**extra,
                why=why+"，仅复核新买的一张")


def hire_outlook(s,n,elite,actual,active,danger):
    """本轮已有和未来可能的雇佣分开。只折现尚未发生的部分。"""
    if n not in HIRES or danger or s["round"]>=14:
        return None
    known=s.get("hires")
    current=(known or 0)+1
    price=next((a.get("price",a.get("cost")) for a in s.get("store") or ()
                if isinstance(a,dict) and a.get("name")==n),None)
    if price is None:
        price=DATA[n].get("price") or 4
    budget=max(0,s.get("coins",0)-price-(s.get("upgradeReserve") or 0))
    time=s.get("remainingSeconds")
    future=min(3,budget//3,3 if time is None else max(0,(time-3)//4))
    targets=[b for b in affiliations(n) if b in active and BONDS[b]["canStack"]]
    per=4 if elite else 2
    possible={b:per*min(current+future,HIRES[n]) for b in targets}
    extra=sum(max(0,v-actual.get(k,0)) for k,v in possible.items())
    # 将来一轮按两次雇佣作保守比较。未知的过去雇佣数始终保留为空。
    carry=min(2,13-s["round"])*2*per*len(targets)
    points=round(min(14,.55*extra+.35*carry),1)
    return dict(known=known,includingPurchase=current,additional=future,possible=possible,bonus=points)


def transfer_layers(q, field, u, bond):
    """在既定站位下，只估受益者新增那一条盟约。首轮获得特质不追溯。"""
    if (u not in field or not BONDS[bond]["canStack"] or bond in member_bonds(u)
            or extra_bond(u)):
        return {}
    count=q.before[bond]+1
    if bond not in q.active and count not in q.thresholds[bond]:
        return {}
    active={**q.active,bond:count}
    sources=[a for a in field if a["name"] in CAP_SOURCES]
    target=dict(u,extraBond=bond)
    ctx=dict(q.ctx,sourcePos=u.get("pos"),extraBond=bond,capSources=sources)
    parts={}
    if u["name"] in OWN_BONDS:
        own=estimate(u["name"],u.get("elite",False),active,ctx,[])["gain"].get(bond,0)
        if own:
            parts["自身"]=own
    if not u.get("pos"):
        return parts
    seen=set()
    for src in field:
        n=src["name"]
        if n not in LINK and n not in ("华法琳","佩佩"):
            continue
        if n in ("佩佩","青枳"):
            linked=faces(dict(pos=u["pos"],facing=src.get("facing")),src.get("pos"))
        else:
            linked=faces(src,u["pos"])
        if not linked:
            continue
        grade=2 if src.get("elite") else 1
        if n=="华法琳":
            if grade in seen:
                continue
            seen.add(grade)
            uses=own_casts(target,ctx["waveSeconds"],active,q.layers)
            amount=warfarin_gain(target,grade,uses,sources)
        elif n=="佩佩":
            amount=capped(target,9*grade,ctx.get("stuns",0)*grade,sources)
        elif n in REST and ctx["round"]==15:
            continue
        else:
            amount=LINK[n]*grade
        if amount:
            parts[n]=parts.get(n,0)+amount
    return parts


def layer_credit(parts):
    """候选转职间的小幅加分，避免单凭条件层数压过点亮收益。"""
    return min(6,round(.35*sum(parts.values()),1))


FINISHER_BOND={CHEN:"谢拉格","艾雅法拉":"谢拉格","圣聆初雪":"莱塔尼亚"}


def transfer_fit(q,n,b,*,orb_owned=False):
    """None 排除配方，0 沿用普通转职评分。手填名单优先于自动路线。"""
    if b in q.core and b in shop.parts(q.s.get("bans")):
        return None
    targets=q.s.get("transferTargets")
    if targets is not None:
        return 0 if targets.get(n)==b else None
    if n==CHEN and b in ("精准","奥术"):
        return None
    if n in ("圣聆初雪","艾雅法拉") and b=="精准" and q.active.get("精准",0)>=3:
        return None
    if FINISHER_BOND.get(n)!=b:
        return 0
    if b not in q.active and (q.before[b]+1!=q.thresholds[b][0] or
            any(u["name"]==n and extra_bond(u)==b for u in q.field)):
        return None
    speed_kill=(q.s.get("speedKill") is True and planner.MODES.get(q.s.get("mode"))==planner.COOP
                and q.s.get("players")!=1)
    if n==CHEN and not (orb_owned or speed_kill):
        return 0  # 没球时不为单人火陈追球，免费奖励仍可比较。
    required=("炎","灵巧") if n==CHEN else TRIO
    if any(k not in q.active for k in required):
        return 0
    finishers=main_plan(q.routes).get("finishers",[])
    # 三谢的常驻伤害加成在零层也生效。联机速杀另加权，寒冷覆盖不预支。
    base=5 if n==CHEN and not speed_kill else 8
    return base+(2 if finishers and n==finishers[0] else 0)


def finisher_reason(q,b):
    reason=f"，主输出共享{b}{q.layers.get(b,0)}层"
    if b=="谢拉格":
        reason+="，转职生效后常驻伤害+25%（未计寒冷或冻结）"
    return reason


def transfer(q,field,*,orb_owned=False):
    """仅查可直接装配的组合，已有转职、重复盟约、无空位均跳过。"""
    bag=equipment_names(q.s.get("inventory"))
    orb="变形同构体"
    if not orb_owned and orb in bag:
        return dict(bonus=0,reason="已有未使用的转职球，先分配现有材料")
    if field!=q.field:
        # 缪尔赛思替换了场上干员时，不能继续把下场者算进第三人或灵巧门槛。
        from copy import copy
        from stronghold.strategy.ratings import counts, activated
        q=copy(q)
        q.before=q.before.copy()
        q.before.subtract(q.raw)
        q.before.update(counts([*field,*q.bench]))
        q.active=activated(q.before)
        q.field=field
    choices=[]
    for u in field:
        n=u["name"]
        eq=equipment_names(u.get("equipment"))
        free=(DATA[n].get("gearSlots") or [2,2])[int(bool(u.get("elite")))]-len(eq)
        wearing=orb in eq
        if free<1 or extra_bond(u) or (wearing and not orb_owned):
            continue
        if orb_owned and not wearing and orb not in bag:
            continue
        materials=bag if wearing else eq+(bag if free>=2 else [])
        for gear in sorted(set(materials)):
            b=shop.GEAR.get(gear,{}).get("mimicBond")
            if not b or b in affiliations(n):
                continue
            fit_bonus=transfer_fit(q,n,b,orb_owned=orb_owned)
            if fit_bonus is None:
                continue
            count=q.before[b]
            next_at=next((x for x in q.thresholds[b] if x>count),None)
            lights=count+1==next_at
            live=b in q.active or lights
            tier=DATA[n].get("tier") or 1
            fit=b in q.focus.need
            fourth=n=="锏" and b in q.core
            pts=(5+13*lights+5*fit+4*fourth+fit_bonus+
                 (min(8,q.layers.get(b,0)/22)+.8*tier if live else 0))
            if not live and not fit:
                pts*=.4
            reason=f"{n}配{gear}转{b}，"+("可点亮或升档" if lights else "已激活" if live else "尚缺成员")
            if fit_bonus:
                reason+=finisher_reason(q,b)
            optional=n==CHEN and b=="谢拉格" and not fit_bonus and q.s.get("transferTargets") is None
            if optional:
                reason+="，可选搭配，不追材料、不换输出装"
                pts=min(pts,8)
            parts=transfer_layers(q,field,u,b)
            if parts:
                reason+=f"，预计额外叠{sum(parts.values())}层{b}"
            choices.append(dict(bonus=round(min(34,pts+layer_credit(parts)),1),finisherBonus=fit_bonus,optional=optional,
                                layerSources=parts,layerDelta=sum(parts.values()),target=n,uid=u.get("uid"),bond=b,
                                material=gear,unlock=lights,reason=reason))
    return max(choices,key=lambda x:(x["bonus"],x["finisherBonus"],x["layerDelta"]),default=dict(bonus=2 if q.s["round"]<14 else 0,
                     reason="当前没有可直接搭配的转职材料与空位"))


def orb_reward(q,field):
    """普通缪尔赛思的一次获得。球数和当前可完成的转职分开估值。"""
    option=transfer(q,field)
    inv=investment(q.s)
    orbs=inv["orbs"]
    if orbs>1:
        # 只按一个可核实的配方计全值。其余球为可选材料，不能把同一件装备配两次。
        extra=0 if q.danger or (q.s["round"]>=14 and not option.get("target")) else 5*(orbs-1)
        option["bonus"]+=extra
        option["reason"]=f"投资人已亮，获得{orbs}颗转职球。"+option["reason"]
    return dict(option,orbs=orbs)


def warfarin_value(q,n,elite,field,active,slot,bench,duplicate):
    """已有华法琳时，按目标能多触发几次估值。方向未落实的方案只给预期分。"""
    if n=="华法琳" or q.danger or q.s["round"]>=14:
        return None
    uses=own_casts(dict(name=n,elite=elite),q.ctx["waveSeconds"],active,q.layers)
    if not uses:
        return None
    relevant=[b for b in affiliations(n) if BONDS[b]["canStack"]]
    if not relevant:
        return None
    live=[b for b in relevant if b in active]
    occupied={tuple(a["pos"]) for a in field if a.get("pos")}
    # 同一格可以分别获得初始和精锐各一次。同档取额外收益较高者。
    groups={}
    sources=[u for u in field if u["name"] in CAP_SOURCES]
    for src in [*field,*q.bench]:
        if src["name"]!="华法琳":
            continue
        pos=src.get("pos")
        facing=src.get("facing")
        opts=[]
        if pos and not bench:
            for direct,(dx,dy) in DIRECTIONS.items():
                dest=(pos[0]+dx,pos[1]+dy)
                if (facing and facing!=direct) or (slot and tuple(slot)!=dest):
                    continue
                if dest in occupied or not(1<=dest[0]<=7 and 1<=dest[1]<=4):
                    continue
                if q.board and n in OPS and not q.board.legal({"name":n},dest):
                    continue
                opts.append(dest)
        if not opts:
            opts=[None]
        factor=2 if src.get("elite") else 1
        old=q.hold.get(id(src),{}).get("layers",{}).get("gain",{})
        for aim in opts:
            gain=warfarin_gain(dict(name=n,pos=aim),factor,uses,sources)
            extra=max(0,gain*len(live)-sum(old.values()))
            latent=(len(relevant)-len(live))*.25*gain
            value=(extra+latent)*(1 if aim else .32)*(.25 if duplicate else 1)
            tier=groups.setdefault(aim,{})
            if factor not in tier or value>tier[factor][0]:
                tier[factor]=(value,extra,gain)
    best=None
    for aim,tier in groups.items():
        # 整备区和未落实站位的华法琳只给单张转型预期。
        if aim is None:
            f=max(tier,key=lambda k:tier[k])
            tier={f:tier[f]}
        value=sum(row[0] for row in tier.values())
        score=round(20*value/(4+value),1)
        effective=max((row[2]+k-1)//k for k,row in tier.items())
        item=dict(unit="华法琳",casts=effective,aim=list(aim) if aim else None,
                  grades=sorted(tier),conditional={b:sum(row[2] for row in tier.values()) for b in live},
                  extra=sum(row[1] for row in tier.values()) if aim else 0,bonus=score)
        if best is None or (score,bool(aim))>(best["bonus"],bool(best["aim"])):
            best=item
    return best
