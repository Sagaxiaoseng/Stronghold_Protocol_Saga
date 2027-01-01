"""备战末按实际观测核对，计划中的位置不能作为已落格的证据。"""
from stronghold.core.board import Board, DIRECTIONS, is_healer, blocker, reach, wall_warnings
from stronghold.core.routes import contacts
from stronghold.combat.boss_survival import blocking
from stronghold.combat.boss_position import coverage_checks
from stronghold.core.terrain import blast_zone, field_report, warnings
from stronghold.strategy.lineup_value import copy_target, wind_settlement
from stronghold.strategy.operator_traits import faces, suzuran_targets
from stronghold.strategy.reconstruction import observed


def rear_cells(s,board,lanes):
    """蓝门前的共同可走格。m05 单路也经过同一末段，只取最后三个可走格。"""
    if not 6<=s["round"]<=13 or not lanes:
        return ()
    if board.key=="m05":
        if s.get("life",23)>9 and s.get("round",0)<7:
            return ()
    elif board.key!="m04" or len(lanes)<2:
        return ()
    paths=[path for g in lanes for path in board.variants[g]]
    cells=[]
    for group in zip(*(reversed(path[1:-1]) for path in paths)):
        if len(set(group))!=1 or group[0] not in board.walkable:
            break
        cells.append(group[0])
    return tuple(cells[:3] if board.key=="m05" else cells)


def rear_guard(cells,at,first,sturdy):
    """已在任一路首接敌的干员不能再充当第二道阻挡。围墙格不在路径里。"""
    engaged={v[0] for v in first.values()}
    return next((p for p in cells if at.get(p) in sturdy and at[p] not in engaged),None)


def guard_paths(board, loads):
    """实际有地面敌人的分路。只在每条可行路径上统计能接敌的格子。"""
    paths={}
    for gate,weight in loads.items():
        if weight<=0:
            continue
        variants=board.variants[gate]
        for path in variants:
            for previous,pos in zip(path,path[1:-1]):
                if pos not in board.walkable or pos in board.walls:
                    continue
                row=paths.setdefault(pos,dict(lanes=set(),incoming=set(),share=0.))
                row["lanes"].add(gate)
                row["incoming"].add(previous)
                row["share"]+=weight/len(variants)
    return paths


def ground_windows(board,lanes,at,blocks,uid,area,stops):
    """逐条等长地面路线验射程。怪物在前排前一格停下，不能预支被挡后的路程。"""
    covered={}
    for gate in lanes:
        paths=board.variants[gate]
        if gate in stops:
            # 观测接敌点优先于估算，其他岔路不虚构额外目标。
            covered[gate]=int(tuple(stops[gate]) in area)
            continue
        hits=0
        for path in paths:
            for cell in path[1:-1]:
                occupant=at.get(cell)
                if occupant in blocks and occupant!=uid:
                    break
                # 自己阻挡的敌人也可攻击。别人挡住时只算走到阻挡位之前的格子。
                if cell in area:
                    hits+=1
                    break
                if occupant==uid and uid in blocks:
                    break
        covered[gate]=hits/len(paths)
    return covered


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


def stacking_notes(s,field,active):
    """用实际在场者重审，不把可改进的叠层方向当成必须阻止开战的理由。"""
    if s["round"]>=15:
        return []
    notes=[]
    for fox in (u for u in field if u["name"]=="铃兰"):
        targets=suzuran_targets(fox,field)
        if any(u["name"]=="余" for u in targets):
            text="铃兰对余的叠层为0，余靠元素爆发触发"
            if any(u["name"]=="仇白" and u not in targets for u in field):
                text+="，可让铃兰和华法琳分别朝向仇白" if any(u["name"]=="华法琳" for u in field) else "，可改朝仇白"
            notes.append(text)
    if not any(u["name"]=="风絮" for u in s["roster"]):
        return notes
    wind=wind_settlement(field,active,s.get("hires"))
    if not wind["deployed"]:
        notes.append("风絮未上场，本轮不计招募叠层")
    elif not wind["perHire"]:
        notes.append("风絮已上场，炎和聚合均未点亮，本轮不计招募叠层")
    elif wind["triggers"]:
        gold=[u for u in field if u["name"]=="风絮" and u.get("elite")]
        copiers=[u for u in field if u["name"]=="塞雷娅"]
        if gold and copiers and not any(faces(a,u["pos"]) for a in copiers for u in gold):
            notes.append("塞雷娅没有朝向金风絮，未计其复制收益")
    return notes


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
    try:
        tracked=observed(s,board)
        for u in field:
            if u["name"]=="Mon3tr" and not isinstance(tracked.get(u["uid"]),tuple):
                issues.append("Mon3tr 重构体尚未核实落格，检查当前朝向和范围")
    except ValueError as exc:
        issues.append(str(exc))
    areas={i:reach(u,tuple(u["pos"])) for i,u in enumerate(field)}
    med={i for i,u in enumerate(field) if is_healer(u)}
    from stronghold.strategy.ratings import activated, counts
    active=activated(counts(s["roster"]))
    terrain=field_report(s,board,field,active)
    support=med|{i for i,u in enumerate(field) if u["name"]=="魔王"}
    blocks={i for i,u in enumerate(field) if blocking(u)>0}
    for gate,i,p,covered in support_stops(board,lanes,at,support,blocks,areas.keys()-support,areas):
        if not covered:
            issues.append(f"{gate}路{field[i]['name']}先挡怪，迎敌格{p}没有输出覆盖")
    issues.extend(warnings(terrain))
    routes={g:board.paths[g] for g,v in lanes.items() if v>0}
    if routes:
        issues.extend(wall_warnings(board,field))
    first=contacts(routes,at,blocks,{i for i,u in enumerate(field) if blocker(u)})
    tail=rear_cells(s,board,routes)
    if tail and s.get("life",99)<=3 and not rear_guard(tail,at,first,
            {i for i,u in enumerate(field) if blocker(u) and blocking(u)>=2}):
        issues.append("濒危双路合流处没有独立二挡，复核蓝门前的阻挡与补伤")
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
    notes=stacking_notes(s,field,active)
    return dict(ready=not issues,issues=issues,terrain=terrain,**({"stackWarnings":notes} if notes else {}))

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


def confluence_seeds(board,lanes,poses,chens,fronts,pinned,legal,blocks):
    """联合尝试火陈挡一路并朝向另一路的接敌点。先挪一人会卡在两路都被远端拦住的布局。"""
    if board.key!="m12" or len(lanes)!=2:
        return
    for i in chens:
        if i not in fronts:
            continue
        for gate,other in (("下","上"),("上","下")):
            route=board.paths[other]
            for point in board.paths[gate][1:-1]:
                if point not in legal[i]:
                    continue
                x,y=point
                for d,(dx,dy) in DIRECTIONS.items():
                    if i in pinned and poses[i]!=(point,d):
                        continue
                    contact=x+dx,y+dy
                    if contact not in route[1:-2]:
                        continue
                    block=route[route.index(contact)+1]
                    for j in sorted(fronts-{i}):
                        if block not in legal[j] or (j in pinned and poses[j][0]!=block):
                            continue
                        trial={**poses,i:(point,d),j:(block,poses[j][1])}
                        # 仅使用指定的两个前排生成候选，其余人同样不能挡在接敌点之前。
                        seed=guard_seed(board,lanes,trial,{i,j},pinned|{i,j},legal,blocks)
                        if seed:
                            yield seed
