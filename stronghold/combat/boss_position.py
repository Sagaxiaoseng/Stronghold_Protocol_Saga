"""领袖战的静态射程、治疗和共晕检查。判定框与技能落点独立计算。"""
from stronghold.core.board import DIRECTIONS, planner, role, is_healer, reach
from stronghold.strategy.lineup_value import agility_bonus, agility_sources
from stronghold.strategy.operator_traits import equipment_names
from math import isfinite, floor, ceil


def _pair(values, label):
    if (not isinstance(values,(list,tuple)) or len(values)!=2 or
            not all(isinstance(n,int) and not isinstance(n,bool) for n in values)):
        raise ValueError(label+"须为两个整数")
    return tuple(values)


def _center(values):
    """实测停留点允许半格。部署格、地图落点和判定尺寸仍只取整数。"""
    if (not isinstance(values,(list,tuple)) or len(values)!=2 or
            any(type(n) not in (float,int) or not isfinite(n) or n*2!=int(n*2) for n in values)):
        raise ValueError("首领中心须为两个整数或半格坐标")
    return tuple(values)


def hitbox(center, size):
    """输入坐标为 x,y，尺寸为行数、列数。保留棋盘外的可攻击范围。"""
    x,y=_center(center)
    rows,cols=_pair(size,"首领判定范围")
    if any(n<1 or n>15 or n%2==0 for n in (rows,cols)):
        raise ValueError("首领判定框行列须为 1 到 15 的正奇数")
    # 半格大体型只认相邻两个整数中心都能覆盖的格子，避免把边缘算成稳定命中。
    def axis(at,n):
        r=n//2
        return range(ceil(at)-r,floor(at)+r+1) if r else range(floor(at),ceil(at)+1)
    return {(i,j) for i in axis(x,cols) for j in axis(y,rows)}


# PRTS 各敌人页的「巨型单位」受击区域，4.95 × 2.95 近似为横 5、纵 3 格。
# 关卡坐标是出生点，bossCenter 是偏移后的实际判定中心。尺寸沿用 [行, 列]。
GIANTS={
    "boss_1","boss_8",    # 胄
    "boss_3","boss_10",   # 管
    "boss_4",             # 盐风主教昆图斯
    "boss_6",             # 卫戍协议版阿利斯泰尔
    "boss_7",             # 卫戍协议版萨米的意志
    "boss_11","boss_14",  # 械
    "boss_12","boss_15",  # 茧
}

def giant_box(key,spawn):
    """传入敌人 ID 和关卡落点，返回中心与 [行数, 列数]。"""
    code=planner.BOSS_BY_KEY.get(key)
    if code not in GIANTS:return None
    x,y=_pair(spawn,"首领落点")
    return [x+int(code=="boss_10"),y+1],[3,5]


def scope_range(pos,center):
    """命中由攻击范围和受击框相交决定。狙击镜独立比较双方中心，恰好三格不算。"""
    return sum((a-b)**2 for a,b in zip(pos,center))>9


def suzuran_covers(pos, area):
    """狐火渺然扩大范围近似为横纵各三格，按受击框相交估算，不代替普攻判定。"""
    x,y=pos
    return any(abs(x-a)<=3 and abs(y-b)<=3 for a,b in area)

def encounter(s,options):
    """只为已知或明确标为巨型的首领推断尺寸，手动中心与尺寸优先。"""
    leaders={(key,x,y) for _,_,_,actions in options for key,count,_,_,_,y,x,_ in actions
             if count and key in planner.BOSS_BY_KEY}
    known=len(leaders)==1
    key,x,y=next(iter(leaders)) if known else (None,None,None)
    armor=planner.BOSS_BY_KEY.get(key) in ("boss_1","boss_8")
    spawn=[x,y] if known and None not in (x,y) else None
    box=giant_box(key,spawn) if spawn else None
    size=s.get("bossSize",box[1] if box else [3,5] if s.get("largeBoss") or planner.BOSS_BY_KEY.get(key) in GIANTS else None)
    center=s.get("bossCenter",box[0] if box else spawn)
    if size is None or center is None:
        return None
    return center,size,armor


def unit_tags(units):
    names=[u["name"] for u in units]
    return [n if names.count(n)==1 else f"{n}#{units[i]['uid']}" for i,n in enumerate(names)]


def agility(s,units,position):
    """核对命中首领的远程输出及近战火陈。框未知时单独核对站位。"""
    tags=unit_tags(units)
    at={tuple(u["pos"]):tag for u,tag in zip(units,tags)}
    sources={}
    for u,tag in zip(units,tags):
        if (is_healer(u) or (role(u)["position"]!="远程" and u["name"]!="赤刃明霄陈")
                or (position and tag not in position["hit"])):
            continue
        sources[tag]=[at[tuple(a["pos"])] for a in agility_sources(u["pos"],s["active"],s["layers"],units)]
    return dict(layers=s["layers"].get("灵巧",0),bonus=agility_bonus(s["active"],s["layers"]),
                hitChecked=position is not None,coveredBy=sources,miss=[n for n,v in sources.items() if not v])


OUTPUTS={"仇白","赤刃明霄陈","烛煌","新约能天使","维什戴尔","莫菲丝","圣聆初雪","艾雅法拉"}


def project_binding(s,spec):
    """茧按已知判定框核验。保留显式实测停点、开关和其他首领的束缚风险。"""
    if "bossBindable" in s:
        return s["bossBindable"] is not False
    code=s.get("hidden",s.get("boss")) if s["round"]==15 else s.get("boss")
    return s.get("bossStop") is not None or not spec or code not in ("boss_12","boss_15")


def front_tip(pos,direction,area):
    """无实测束缚点时取正前方最远格。相同距离优先直线，避免依赖集合迭代顺序。"""
    dx,dy=DIRECTIONS[direction]
    x,y=pos
    return max(area,key=lambda p:(p[0]*dx+p[1]*dy,-abs((p[0]-x)*dy-(p[1]-y)*dx),p))


def coverage_checks(s,units,board,spec=None):
    """按实际落格复核增益和可能的束缚点，不用假设点替换实际首领坐标。"""
    units=[u for u in units if u.get("pos")]
    tags=unit_tags(units)
    positions=[tuple(u["pos"]) for u in units]
    boxes=[reach(u,p) for u,p in zip(units,positions)]
    names=[u["name"] for u in units]
    mains=[i for i,u in enumerate(units) if u["name"] in OUTPUTS or u.get("primary")]
    bards=[i for i,n in enumerate(names) if n=="魔王"]
    flags=[]
    info={"flags":flags}
    if s["round"]>=14 and spec and "铃兰" in names:
        area=hitbox(s.get("bossStop") or spec[0],spec[1])
        info["suzuranMiss"]=[tags[i] for i,n in enumerate(names)
                             if n=="铃兰" and not suzuran_covers(positions[i],area)]
        if info["suzuranMiss"]:
            flags.append("铃兰三技能可能未覆盖首领，按横纵各三格近似")
    if bards and mains:
        missed=[tags[j] for j in mains if not any(positions[j] in boxes[i] for i in bards)]
        info["bardMiss"]=missed
        if missed:
            flags.append("魔王未覆盖"+"、".join(missed))
            # 只建议空格，不动固定干员，也不把移动当成已经执行。
            if len(bards)==1 and not units[bards[0]].get("fixed"):
                i=bards[0]
                taken=set(positions)|set(map(tuple,s.get("avoidTiles",[])))
                options=[p for p in board.grid if p not in taken and board.legal(units[i],p)
                         and all(positions[j] in reach(units[i],p) for j in mains)]
                if options:
                    pos=min(options,key=lambda p:(sum(abs(a-b) for a,b in zip(p,positions[i])),p))
                    info["bardMove"]=list(pos)
                    flags.append(f"可试魔王移到{pos}，重新截图核对落格和生存")
    if (s["round"]>=14 and "仇白" in names and "赤刃明霄陈" in names and project_binding(s,spec)):
        size=spec[1] if spec else s.get("bossSize",(3,5) if s.get("largeBoss") else (1,1))
        info["bindMeasured"]=s.get("bossStop") is not None
        # 没有实测点时，只检查仇白的正面最远普攻格，作为潜在风险。
        points=set()
        if s.get("bossStop") is not None:
            points.add(_center(s["bossStop"]))
        else:
            for i,n in enumerate(names):
                if n=="仇白" and units[i].get("facing"):
                    points.add(front_tip(positions[i],units[i]["facing"],boxes[i]))
        for p in sorted(points):
            area=hitbox(p,size)
            if not any(n=="仇白" and area & boxes[i] for i,n in enumerate(names)):
                continue
            missed=[tags[i] for i,n in enumerate(names) if n=="赤刃明霄陈" and not area & boxes[i]]
            if missed:
                info.setdefault("bindMiss",[]).append(dict(point=list(p),miss=missed))
                label="已标记停留点" if s.get("bossStop") is not None else "可能的束缚点"
                flags.append(f"仇白{label}{p}超出{'、'.join(missed)}普攻范围，复核技能射程")
    return info


def audit(s, units, team, spec):
    """使用已展开的战斗面板。爆心逐格试算，不把未被拦截当作必然事件。"""
    center,size,armor=spec
    area=hitbox(center,size)
    indices=range(len(units))
    names=[u["name"] for u in units]
    tags=unit_tags(units)
    def labels(ids):
        return [tags[i] for i in sorted(ids)]
    med={i for i in indices if team[i]["med"]}
    atk=set(indices)-med
    hit={i for i in atk if team[i]["box"] & area}
    care={i:{m for m in med if team[i]["pos"] in team[m]["box"]}
          for i in atk if "虹彩活血饮料" not in equipment_names(units[i].get("equipment"))}
    missing={i for i in care if not care[i]}
    out=dict(center=list(center),size=list(size),hit=labels(hit),miss=labels(atk-hit),
             healers=labels(med),uncovered=labels(missing),noHeal=labels(atk-set(care)),
             healing={tags[m]:labels(i for i in care if m in care[i]) for m in sorted(med)},
             unknownFacing=labels(i for i in indices if not units[i].get("facing")),support={})
    # 只看常态面板与直接治疗，不能把多名队友同时当作独享治疗量。
    out["sustain"]=[dict(unit=tags[i],hp=round(team[i]["hp"]),defense=round(team[i]["defense"]),
                          healers=labels(care.get(i,set()))) for i in sorted(atk)]
    out["healRate"]={tags[i]:round(team[i]["atk"]*team[i]["rate"],1) for i in sorted(med)}
    flags=[]
    if out["miss"]:
        flags.append("普攻碰不到首领 " + "、".join(out["miss"]))
    if not med:
        flags.append("无常规医疗，核对自疗或其他续航")
    elif missing:
        flags.append("未覆盖治疗 " + "、".join(out["uncovered"]))
    if out["unknownFacing"]:
        flags.append("朝向缺失，暂按右向核对")
    for i,u in enumerate(units):
        if names[i]!="华法琳" or not u.get("facing"):
            continue
        dx,dy=DIRECTIONS[u["facing"]]
        x,y=team[i]["pos"]
        out["support"][tags[i]]=next((tags[j] for j in indices if team[j]["pos"]==(x+dx,y+dy)),None)
    if armor and units:
        # 可用画面实际攻击力覆盖估算，避免把开技能后的仇恨当成静态常量。
        power=[float(u.get("currentAtk",a["atk"])) for u,a in zip(units,team)]
        if not all(isfinite(p) and p>=0 for p in power):
            raise ValueError("攻击力应为非负有限数值")
        out["priority"]=labels(i for i in indices if power[i]==max(power))
        if s["round"]==15:
            out["lowPriority"]=labels(i for i in indices if power[i]==min(power))
        spots=[]
        for i,u in enumerate(units):
            x,y=team[i]["pos"]
            splash={j for j in indices if max(abs(x-team[j]["pos"][0]),abs(y-team[j]["pos"][1]))<=1}
            lost=hit & splash
            exposed={j for j in atk-splash if care.get(j) and not (care[j]-splash)}
            spots.append(dict(target=tags[i],pos=[x,y],stunned=labels(splash),lost=labels(lost),
                              healers=labels(med & splash),loseHealing=labels(exposed),
                              allHealersDown=bool(med) and med<=splash))
        out["blasts"]=spots
        priority=out["priority"]+out.get("lowPriority",[])
        out["coStun"]=[v["target"] for v in spots if v["lost"] and v["healers"]]
        out["maxLost"]=max(len(v["lost"]) for v in spots)
        out["maxStunned"]=max(len(v["stunned"]) for v in spots)
        if out["coStun"]:
            flags.append("输出与医疗可能共晕，核对落点 " + "、".join(out["coStun"]))
        if any(x in out["coStun"] for x in priority):
            flags.append("当前预估索敌点会同时控住输出与医疗")
        out["notes"]=["刺胄之弹命中时按落点周围九格检查，逐个假设技能期间索敌改变",
                      "低血阶段有减伤及额外弹体，须留出拦截和续航余量"]
    out["flags"]=flags
    return out


def brief(report):
    obj={k:v for k,v in report.items() if k not in ("blasts","sustain")}
    if "blasts" in report:
        targets=report["priority"]+report.get("lowPriority",[])
        obj["blasts"]=[x for x in report["blasts"] if x["target"] in targets]
    return obj
