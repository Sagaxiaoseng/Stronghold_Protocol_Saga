"""佩佩三技能的初动与站位机会估计。晕眩事件给定时优先采用观测。"""
from math import ceil
from stronghold.core.board import role, is_healer
from stronghold.strategy.operator_traits import equipment_names,member_bonds

RATION="迅捷作战粮"


def opening(u,field,active,add_food=False):
    elite=int(bool(u.get("elite")))
    sk=role(u)["skill"]
    bonds=set(member_bonds(u))
    shared=sum(1 for v in field if v is not u and
               (u.get("uid") is None or v.get("uid")!=u["uid"]) and bonds.intersection(member_bonds(v)))
    items=u.get("equipment") or []
    if isinstance(items,str):
        items=[items]
    gear=[(x if isinstance(x,str) else x["name"]) for x in items if x]
    points=sk["cd"][elite]
    if elite and active.get("绝技",0)>=5:
        points=ceil(points*.7)
    sp=(6 if RATION+"★" in gear else 3 if add_food or RATION in gear else 0)*(1+shared)
    extra=.25 if "萨尔贡浓茶★" in gear else .15 if "萨尔贡浓茶" in gear else 0
    return round(max(0,points-sk["initSp"][elite]-sp)/(1+extra),2)


def ration_offer(q):
    if q.s["round"]>=14 or q.env["air"]>=.75 or RATION in equipment_names(q.s.get("inventory")):
        return None
    for u in q.field:
        if u["name"]!="佩佩":
            continue
        gear=equipment_names(u.get("equipment"))
        if RATION in gear or "变形同构体" in gear:
            continue
        note=""
        if len(gear)>=2:
            if gear.count("虹彩活血饮料")!=1 or not any(is_healer(v) for v in q.field):
                continue
            note="，满装需确认治疗覆盖后手动指定挤掉虹彩活血饮料"
        old=opening(u,q.field,q.active)
        new=opening(u,q.field,q.active,True)
        if old-new>=6 and new<q.ctx["waveSeconds"] and q.s.get("coins",0)>=2:
            return dict(name=RATION,target="佩佩",uid=u.get("uid"),buyScore=78,weight=1.,
                        focusDelta=0,reviewOnly=True,initial=[old,new],
                        reason=f"佩佩初动 {old:g}→{new:g} 秒，先确认能接触地面敌人{note}")
    return None


def pack(groups):
    """把同一路的候选批次压成小表，单位为概率加权敌人数。"""
    result={}
    for lane,rows in groups.items():
        count=sum(row[0] for row in rows)
        if count:
            result[lane]=tuple(sum(row[0]*row[j] for row in rows)/count for j in range(1,4)) + (min(r[4] for r in rows),max(r[5] for r in rows),count)
    return result


def opportunities(board,lanes,events,profile,actor,m,area,damage,stops,fronts,healed,power):
    """用到达时刻、提前清怪压力和接敌风险筛选机会，不能作为实际层数。"""
    pos=m[actor][0]
    start,hp,df,duration,window=profile
    best=0.
    reason="无可眩晕地面目标"
    best_lane=None
    risk=False
    lead=0
    for g in lanes:
        if g not in events:
            continue
        path=board.paths[g]
        stop=stops.get(g)
        speed,enemy_hp,hit,first,last,count_cap=events[g]
        # 危险取决于是否先接敌。转身打不到怪不能让承伤风险消失。
        unsafe=False
        if pos in fronts and pos in path and path[path.index(pos)-1]==stop:
            meet=first+max(0,path.index(pos)-1)/max(.1,speed)
            unsafe=start>meet and max(hit*.05,hit-df)*max(1,(start-meet)/2.5)>hp*(1.65 if pos in healed else .85)
            risk=risk or unsafe
        indices=[j for j,p in enumerate(path[1:-1],1) if p in area[actor]]
        if not indices:
            if best_lane is None: reason="攻击范围不经过敌路"
            continue
        idx=min(indices)
        if stop in path and path.index(stop)<idx and stop not in area[actor]:
            if best_lane is None: reason="前排在锤击范围外截停"
            continue
        arrival=idx/max(.1,speed)
        hold=stop in area[actor]
        early=first+arrival
        end=min(last+arrival+(4 if hold else 1),window,start+duration)
        # 各路前置输出按其实际覆盖的上游格数估算，远离路线的输出不罚。
        ahead=sum(power[j]*min(3,sum(p in area[j] for p in path[1:idx])) for j in damage if j!=actor)
        pressure=ahead/max(1,enemy_hp*speed)
        seconds=max(0,end-max(early,start))
        count=min(9,seconds/1.8,2*count_cap)*(1 if hold else .62)/(1+pressure)
        if unsafe:
            count*=.25
        if count>best or best_lane is None:
            best=count
            best_lane=g
            lead=round(pressure,2)
            reason=("开技前承压，安排队友垫伤或提前初动" if unsafe else
                    "开技前已过接敌窗口" if not seconds else
                    "前置火力过高，主输出后移" if pressure>.8 else "有近身锤击窗口")
    if risk:
        reason="开技前承压，安排队友垫伤或提前初动"
    result=dict(firstSkill=start,opportunities=round(best,1),lane=best_lane,
                unsafe=risk,earlyPressure=lead,reason=reason)
    return best,risk,result
