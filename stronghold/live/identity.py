"""不依赖截图后端的同名副本核验。"""
from collections import Counter, defaultdict
from copy import deepcopy

from stronghold.core.board import OPS


def ambiguous_copies(units):
    """完全等价的普通副本可按已核验的起点移动。装备、等级或个体状态不同仍需复核。"""
    groups=defaultdict(list)
    for u in units:
        groups[u["name"]].append(u)
    ambiguous=set()
    for name,group in groups.items():
        if len(group)<2:
            continue
        if any(u.get("elite") is not False or u.get("equipment") or u.get("extraBond")
               or u.get("fixed") or u.get("keep") for u in group):
            ambiguous.add(name)
            continue
        comparable=[{k:v for k,v in u.items() if k not in ("uid","slot","pos","deploy","facing","equipment")}
                    for u in group]
        if any(row!=comparable[0] for row in comparable[1:]):
            ambiguous.add(name)
    return ambiguous


def ambiguous_moves(units, steps):
    """在首个输入前发现整条调位路径中无法由姓名唯一验证的副本。"""
    conflict = ambiguous_copies(units)
    name = {u["uid"]:u["name"] for u in units}
    result = set()
    for move in steps:
        a, b = name.get(move.get("uid")), name.get(move.get("other"))
        result.update({a,b} & conflict)
        if a and a == b:
            result.add(a)
    return sorted(result)


def deployment_checks(units,steps,targets):
    """阵型靠某一档同名干员留场时，即使原计划不动它，也先核实场上的是哪一张。"""
    names=set(ambiguous_moves(units,steps))
    for name in ambiguous_copies(units):
        group=[u for u in units if u["name"]==name]
        if (any(u["uid"] in targets for u in group)
                and any(u.get("elite")!=group[0].get("elite") or
                        u.get("equipment",[])!=group[0].get("equipment",[]) for u in group[1:])):
            names.add(name)
    return sorted(names)


def key(u):
    """同名内部的可见区别。装备顺序不影响识别，两件同名装备仍计两件。"""
    return u["elite"], tuple(sorted(u.get("equipment", ())))


# 《卫戍协议_盟约干员装备速查》逐阶训练等级。一本、二本三连后显示等级反而较低。
PANEL_LEVELS = {1:(55,50), 2:(60,55), **{i:(1,60) for i in range(3,7)}}


def verifiable(units, names, custom=None):
    """只放行能由详情还原的差异。不能从站位猜转职、保护标记或个体卖价。"""
    skip = {"uid","slot","pos","deploy","facing","equipment","elite","copies"}
    groups = {}
    for name in names:
        copies = [u for u in units if u["name"] == name]
        required = OPS.get(name,{}).get("upgradeCopies") or 3
        if (len(copies)<2 or name=="Mon3tr" or name not in OPS or
            any(type(u.get("elite")) is not bool or u.get("fixed") or u.get("keep") or u.get("extraBond")
                or not isinstance(u.get("equipment",[]),list) or len(u.get("equipment",[]))>2
                or any(type(e) is not str or not e for e in u.get("equipment",[]))
                or u.get("copies",required if u["elite"] else 1)!=(required if u["elite"] else 1) for u in copies)):
            return None
        details = [{k:v for k,v in u.items() if k not in skip} for u in copies]
        if any(x != details[0] for x in details[1:]):
            return None
        if len({u["elite"] for u in copies}) > 1:
            stats = OPS[name].get("unit",{})
            if sum(stats.get("normal",{}).get(k)!=stats.get("elite",{}).get(k)
                   for k in ("maxHp","atk","def")) < 2:
                return None
        if not OPS[name].get("tier") and custom and name in custom:
            # 携带干员用本局确认的阶级，只给核验候选附加信息，不回写持牌。
            tier=custom[name]
            if type(tier) is not int or tier not in PANEL_LEVELS:
                return None
            copies=[dict(u,panelTier=tier) for u in copies]
        groups[name]=copies
    return groups


def identify(peers, observation):
    """详情必须有两项独立证据。同一列的未加成值与模组值最多合计一票。"""
    name=peers[0]["name"]
    if observation.get("name")!=name:
        raise ValueError("详情姓名与请求不一致")
    equipment = observation.get("equipment")
    if (not isinstance(equipment,(tuple,list)) or len(equipment)>2
            or any(type(item) is not str or not item for item in equipment)):
        raise ValueError("缺少装备核验")
    gear=tuple(sorted(equipment))
    possible={key(u) for u in peers if u["name"]==name and key(u)[1]==gear}
    if not possible:
        raise ValueError(f"{name}装备与名单不符")
    stats=OPS[name].get("unit",{})
    votes=Counter()
    levels=PANEL_LEVELS.get(OPS[name].get("tier") or peers[0].get("panelTier"))
    level=observation.get("panelLevel")
    if levels and level is not None:
        if type(level) is not int or level not in levels:
            raise ValueError(f"{name}详情等级不符合该阶干员")
        votes[level==levels[1]]+=1
    flat=(stats.get("eliteModule") or {}).get("flat") or {}
    for attr in ("maxHp","atk","def"):
        value=observation.get(attr)
        a,b=(stats.get(t,{}).get(attr) for t in ("normal","elite"))
        if type(value) is not int or a is None or b is None:
            continue
        regular=value==a
        upgraded=value in (b,b+flat.get(attr,0))
        if regular!=upgraded:
            votes[upgraded]+=1
    if len(votes)>1:
        raise ValueError(f"{name}详情属性指向不同精锐档位")
    possible={k for k in possible if votes[k[0]]>=2}
    if len(possible)!=1:
        raise ValueError(f"{name}无法按生命、攻防和装备唯一确认档位")
    return next(iter(possible))


def position(u):
    return tuple(u["pos"]) if u.get("pos") else u["slot"]


def promoted_uid(state,card,marks):
    """双上场三连只认唯一消失的原格，其余占位必须逐个保留。"""
    info=card["promotion"]
    units=state["roster"]
    peers=[u for u in units if u["name"]==card["name"]]
    if (info["field"]!=2 or state.get("reconstructions") or len(peers)!=2
            or {u["uid"] for u in peers}!=set(info["ids"])
            or any(not u.get("pos") for u in peers) or ambiguous_copies(peers)):
        raise ValueError("无法单独验证两名在场的普通副本")
    before={position(u) for u in units if u.get("pos")}
    seen=set(marks)
    if len(marks)!=len(seen) or not seen<before or len(before-seen)!=1:
        raise ValueError("合成后场上角标未稳定或无关位置有变化")
    alive=[u["uid"] for u in peers if position(u) in seen]
    if len(alive)!=1:
        raise ValueError("消失的位置不属于本次三连")
    return alive[0]


def reconcile(roster,groups,observations,targets=None):
    """只修正已证明的同名位置置换。每个 uid、起点和观测都只能消耗一次。"""
    result=deepcopy(roster)
    corrected=[]
    output={u["uid"]:u for u in result}
    if len(output)!=len(result) or len({position(u) for u in result})!=len(result):
        raise ValueError("同名核查前位置或编号不唯一")
    if {position(u) for rows in groups.values() for u in rows}!=set(observations):
        raise ValueError("并未核验所有相关同名干员")
    for name,rows in groups.items():
        detected={position(u):identify(rows,observations[position(u)]) for u in rows}
        if Counter(detected.values())!=Counter(map(key,rows)):
            raise ValueError(f"{name}各档位和装备数量与名单不一致")
        # 同档同装且其余个体字段均相同，原地满足目标优先，其次保留已有编号。
        # 所有目标只用来分配等价副本的本地编号，不能覆盖精锐或装备读数。
        remaining=detected.copy()
        assigned={}
        for u in rows:
            dst=(targets or {}).get(u["uid"])
            if remaining.get(dst)==key(u) and observations[dst].get("facing") in ("左","右","上","下"):
                assigned[u["uid"]]=dst
                del remaining[dst]
        for u in rows:
            p=position(u)
            if u["uid"] not in assigned and remaining.get(p)==key(u):
                assigned[u["uid"]]=p
                del remaining[p]
        for u in rows:
            src=position(u)
            dst=assigned.get(u["uid"])
            if dst is None:
                dst=next(p for p,signature in remaining.items() if signature==key(u))
                del remaining[dst]
            if src==dst:
                continue
            target=output[u["uid"]]
            target.pop("deploy",None)
            if type(dst) is int:
                target.update(pos=None,slot=dst)
            else:
                direction=observations[dst].get("facing")
                if direction not in ("左","右","上","下"):
                    raise ValueError("重认同名位置后还需核实朝向")
                target.update(pos=list(dst),facing=direction)
                target.pop("slot",None)
            corrected.append(dict(name=name,uid=u["uid"],src=src,dest=dst,
                                  equivalent=detected[src]==key(u)))
    return result,corrected
