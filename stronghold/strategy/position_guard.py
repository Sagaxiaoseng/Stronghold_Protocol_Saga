"""备战末按实际观测核对，计划中的位置不能作为已落格的证据。"""
from stronghold.core.board import Board, DIRECTIONS, is_healer, blocker, reach
from stronghold.core.routes import contacts
from stronghold.combat.boss_survival import blocking, kit
from stronghold.combat.boss_position import coverage_checks, hitbox
from stronghold.strategy.lineup_value import copy_target


def blast_zone(s,board):
    centers=s.get("artilleryCenters",[[4,1]] if board.key=="m10" else [])
    return {p for center in centers for p in hitbox(center,(3,3)) if p in board.grid}


def support_stops(board,lanes,at,support,can_block,damage,area):
    """按第一名实际会阻挡的友方检查，区分高台和可通行的地面格。"""
    stalls=[]
    for gate in lanes:
        path=board.paths[gate]
        for k,p in enumerate(path[1:-1],1):
            i=at.get(p)
            if i not in can_block:
                continue
            if i in support:
                point=path[k-1]
                stalls.append((gate,i,point,any(point in area[j] for j in damage)))
            break
    return stalls


def formation_key(s,field):
    # OCR 重新枚举 uid 时顺序可能变化，因此用格子、干员、档位和朝向核对。
    return dict(round=s["round"],map=s["map"],
                field=sorted([[*u["pos"],u["name"],bool(u.get("elite")),u.get("facing")]
                              for u in field if u.get("pos")]))


def ready_check(s,expected,lanes,spec=None):
    field=[u for u in s["roster"] if u.get("pos")]
    board=Board(s["map"],s.get("closed",[]),s.get("opened",[]))
    issues=[]
    if s.get("postMoveVerified") is not True or s.get("issues"):
        issues.append("需要最后一次操作后的新截图确认")
    if not expected or not expected.get("field") or formation_key(s,field)!=expected:
        issues.append("当前回合、地图或实际落格、干员、精锐和朝向与目标不符")
    if (not field or any(u.get("deploy") and not u.get("pos") for u in s["roster"])
            or any(u.get("facing") not in DIRECTIONS or type(u.get("elite")) is not bool for u in field)):
        issues.append("场上信息不完整")
        return dict(ready=False,issues=issues)
    at={tuple(u["pos"]):i for i,u in enumerate(field)}
    if len(at)!=len(field) or any(not board.legal(field[i],p) for p,i in at.items()):
        issues.append("实际站位重叠或不可部署")
    areas={i:reach(u,tuple(u["pos"])) for i,u in enumerate(field)}
    med={i for i,u in enumerate(field) if is_healer(u)}
    healed=set().union(*(areas[i] for i in med))-{tuple(u["pos"]) for u in field if "虹彩活血饮料" in kit(u)}
    support=med|{i for i,u in enumerate(field) if u["name"]=="魔王"}
    blocks={i for i,u in enumerate(field) if blocking(u)>0}
    for gate,i,p,covered in support_stops(board,lanes,at,support,blocks,areas.keys()-support,areas):
        if not covered:
            issues.append(f"{gate}路{field[i]['name']}先挡怪，迎敌格{p}没有输出覆盖")
    for p in sorted((blast_zone(s,board)&at.keys())-healed):
        issues.append(f"{field[at[p]]['name']}{p}在炮击区且没有治疗覆盖")
    routes={g:board.paths[g] for g,v in lanes.items() if v>0}
    first=contacts(routes,at,blocks,{i for i,u in enumerate(field) if blocker(u)})
    for gate in routes:
        if gate in first and not first[gate][2]:
            issues.append(f"{gate}路后排{field[first[gate][0]]['name']}先接敌")
        elif gate not in first and len(routes)>1 and s["round"]<14:
            issues.append(f"{gate}路没有前排")
    check=coverage_checks(s,field,board,spec)
    issues.extend(check["flags"])
    if s.get("frozen") is not True and copy_target(s):
        if any((item.get("name") if isinstance(item,dict) else item)=="塞雷娅" for item in s.get("store") or ()):
            issues.append("塞雷娅可复制招募叠层，核对最后一店是否已冻结")
    return dict(ready=not issues,issues=issues)

def guard_seed(board,lanes,poses,fronts,pinned,legal,can_block):
    """让两路先找到各自的阻挡。只有一名前排时试共同路口，前方不放会挡怪的后排。"""
    if len(lanes)!=2 or not fronts:
        return None
    routes=[board.paths[g] for g in lanes]
    fixed={i:poses[i][0] for i in pinned}
    def options(g,path):
        common=set.intersection(*(set(q) for q in board.variants[g]))
        return [(i,p,k,(0 if p in common else 6)+abs(k-3)+(p!=poses[i][0]))
                for i in sorted(fronts) for k,p in enumerate(path[1:-1],1)
                if p in legal[i] and (fixed.get(i,p)==p)]
    a,b=[options(g,path) for g,path in zip(lanes,routes)]
    pairs=[]
    for i,p,idx,u in a:
        for j,q,n,v in b:
            if (i==j)!=(p==q):
                continue
            if i==j and len(fronts)>1:
                continue
            pairs.append((u+v,i,j,p,q,idx,n))
    for _,i,j,p,q,idx,n in sorted(pairs):
        locked={**fixed,i:p,j:q}
        if len(set(locked.values()))<len(locked):
            continue
        forbidden=set(routes[0][1:idx]+routes[1][1:n])
        if any(x in forbidden and k in can_block for k,x in locked.items()):
            continue
        for k in sorted(poses.keys()-locked.keys(),key=lambda k:(len(legal[k]),k)):
            avail=[x for x in legal[k] if x not in locked.values() and
                   (x not in forbidden or k not in can_block)]
            if not avail:
                break
            locked[k]=min(avail,key=lambda x:(x!=poses[k][0],x[0],x[1]))
        if len(locked)==len(poses):
            return {k:(x,poses[k][1]) for k,x in locked.items()}
    return None
