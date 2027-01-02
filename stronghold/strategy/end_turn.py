"""本地收尾排阵。全员组合初筛，分阵容搜索合法格、朝向、换位和操作数。"""
import argparse
from collections import Counter, defaultdict
from stronghold.core.routes import flight, contacts
from stronghold.core.terrain import Terrain, warnings, can_receive
from stronghold.combat.boss_survival import load_boss, Survival, defense, blocking, kit
from stronghold.strategy.pepe import pack, opening, opportunities
from stronghold.strategy.ratings import role as rating_role
from stronghold.strategy.operator_traits import DEPLOY, LINK, deployment_count, trait_sale, triggers
from heapq import nlargest
from itertools import combinations, permutations
import json
from pathlib import Path
from time import perf_counter

from stronghold.core.board import Board, RULES, DIRECTIONS, blocker, is_healer, reach, role, panel, planner, contact_only
from stronghold.combat.boss_position import encounter, hitbox, OUTPUTS, front_tip, scope_range, suzuran_covers, project_binding
from stronghold.strategy import courtyard, reconstruction, victoria, victoria_formation
from stronghold.strategy.operator_traits import suzuran_gain
from stronghold.strategy.position_guard import blast_zone, support_stops, formation_key, ready_check, guard_seed
from stronghold.strategy.position_guard import (ground_windows, confluence_seeds, stacking_notes,
                                                rear_cells, rear_guard, guard_paths)
from stronghold.strategy.opening_roster import SKIP
from stronghold.combat.estimate import cases, gate, plan
from stronghold.combat.gun_shield import shield_window, yan_projection
from stronghold.strategy.lineup_value import agility_bonus, blue_poison_bonus, wind_settlement
from stronghold.strategy.finishers import BLAZE, BRANCHES, CHEN, MAGE, SWIFT_TARGET, QIU, QIU_RATIO, main_plan, courtyard_terminals
from stronghold.strategy import yu
from stronghold.combat.boss_aggro import covered_pairs
from stronghold.strategy.move_plan import NoDirectRoute, shortest
from stronghold.strategy.lane_support import RouteSupport, aim_changes, bends, short_moves, cover_air_exit
from stronghold.strategy.operator_traits import member_bonds, own_casts, CAP_SOURCES, CAST, EVENT, BONDS, warfarin_gain, amiya_extra, capped, HIRES, END
from stronghold.strategy.ratings import Ratings, counts, activated, battle, THRESHOLDS, DECK, CORE


def wave(s):
    p=planner.from_state(s)
    opts=list(cases(s,p))
    loads,air=Counter(),Counter()
    ground=defaultdict(list)
    stats={}
    for prob,_,key,actions in opts:
        for enemy,count,t,dt,route,y,_,_ in actions:
            if not count or enemy in planner.BOSS_BY_KEY:
                continue
            if (key,enemy) not in stats:
                stats[key,enemy]=p.stats(enemy,s["round"],key)
            v=stats[key,enemy]
            lane=gate(y,s["round"])
            if v["fly"]:
                track=flight(key,route,lane)
                if track:
                    air[frozenset(track)]+=prob*count*v["hp"]
                continue
            if s["round"]>=14 and y in (2,3):
                continue  # 中央出生的特殊物件不能并入下路
            loads[lane]+=prob*count*v["hp"]
            if "stun" not in v.get("immune",[]):
                ground[lane].append((prob*count,v["speed"],v["hp"],v["atk"],t or 0,
                                     (t or 0)+(dt or 0)*(count-1)))
    if s.get("laneLoads") is not None:
        loads=Counter(s["laneLoads"])
        if any(k not in ("上","下") or v<0 for k,v in loads.items()):
            raise ValueError("laneLoads 只支持非负的上、下路权重")
    total=sum(loads.values()) or 1
    air_total=sum(air.values()) or 1
    leader=load_boss(s,opts)
    shield=shield_window(s,p,opts,leader)
    if shield:
        leader["elementShield"]=shield
    if leader and leader.get("blockRequired"):
        starts={gate(y,s["round"]) for _,_,_,actions in opts
                for key,n,_,_,_,y,_,_ in actions if key==leader["key"] and n and y is not None}
        if len(starts)==1:
            leader["lane"]=starts.pop()
    return ({g:v/total for g,v in loads.items() if v>0},
            encounter(s,opts) if s["round"]>=14 else None,leader,
            pack(ground),[(k,v/air_total) for k,v in air.items()])


def rest_effect(name,hires,own):
    """返回每档休整末固定增量。复制“自身”按复制者盟约，点名的目标不变。"""
    if name=="魔王":
        return 10,CORE
    if name=="引星棘刺":
        return END[name],("伊比利亚","迅捷")
    if name=="隐德来希":
        return END[name],own
    if name in ("风絮","夕") and hires is not None:
        return 2*min(hires,HIRES[name]),("炎","聚合" if name=="风絮" else "奥术")
    return 0,()


def rest_growth(names,rank,ids,have,hires,*,bonds=None):
    """风絮和夕按实体独立结算，其他同名组件保守取较高档，未知招募次数不补猜。"""
    gains=Counter()
    for i in ids:
        n=names[i]
        base,targets=rest_effect(n,hires,bonds[i] if bonds else ("灵巧","不屈"))
        for bond in targets:
            if have.get(bond,0)>=THRESHOLDS[bond][0] and BONDS[bond]["canStack"]:
                if n in ("夕","风絮"):
                    gains[n,bond]+=base*rank[i]
                else:
                    gains[n,bond]=max(gains[n,bond],base*rank[i])
    return sum(gains.values())


def place_pair(poses, i, j, pairs, legal, pinned):
    """同步检查两人落格、转向和被交换出去的干员。固定者不能换格或调向。"""
    occupied={point:k for k,(point,_) in poses.items() if k not in (i,j)}
    vacated=(poses[i][0],poses[j][0])
    for first,second in pairs:
        a,h=first[0],second[0]
        if a==h or a not in legal[i] or h not in legal[j]:
            continue
        if (i in pinned and first!=poses[i]) or (j in pinned and second!=poses[j]):
            continue
        extra=[occupied[p] for p in (a,h) if p in occupied]
        if pinned.intersection(extra):
            continue
        for dest in permutations([p for p in vacated if p not in (a,h)],len(extra)):
            if any(p not in legal[k] for p,k in zip(dest,extra)):
                continue
            linked=poses.copy()
            linked[i],linked[j]=first,second
            for k,p in zip(extra,dest):
                linked[k]=(p,poses[k][1])
            yield linked


def contact_pairs(poses, gun, guard, lane, legal, pinned, boxes):
    """同时试挡位和狙击镜站位。首接敌距离必须大于三格，挡位本身也应可打。"""
    def candidates():
        for contact, block in zip(lane, lane[1:-1]):
            if block not in legal[guard]:
                continue
            # 只试已有朝向和正对来路，不为预期首领额外展开四向穷举。
            incoming = (contact[0] - block[0], contact[1] - block[1])
            fronts = [d for d, delta in DIRECTIONS.items() if tuple(delta) == incoming]
            for pos in legal[gun]:
                if pos == block or not scope_range(pos, contact):
                    continue
                for direction in DIRECTIONS:
                    hit = boxes[gun, (pos, direction)]
                    if contact in hit and block in hit:
                        for face in dict.fromkeys([poses[guard][1], *fronts]):
                            yield (pos, direction), (block, face)
    yield from place_pair(poses, gun, guard, candidates(), legal, pinned)


def split_finishers(poses, attackers, medics, boss, boxes, legal, pinned):
    """胄的刺骨之弹可能同时控制两名终端。把其中一人的命中格与华法琳对位一起换。"""
    for i in sorted(set(attackers)-pinned):
        for j in sorted(medics-pinned):
            def options():
                for x,y in legal[i]:
                    if any(max(abs(x-poses[k][0][0]),abs(y-poses[k][0][1]))<=1
                           for k in attackers if k!=i):
                        continue
                    for facing in DIRECTIONS:
                        hit=((x,y),facing)
                        if boxes[i,hit]&boss:
                            for d,(dx,dy) in DIRECTIONS.items():
                                yield hit,((x-dx,y-dy),d)
            yield from place_pair(poses,i,j,options(),legal,pinned)


def archer_links(poses, medic, archer, targets, legal, pinned):
    """固定受益者，联合移动华法琳和空弦。"""
    for j in targets:
        if j in (medic,archer):
            continue
        x,y=poses[j][0]
        for ad,(ax,ay) in DIRECTIONS.items():
            a=x-ax,y-ay
            if a not in legal[archer]:
                continue
            for md,(mx,my) in DIRECTIONS.items():
                h=a[0]-mx,a[1]-my
                if h==(x,y) or h not in legal[medic]:
                    continue
                yield from place_pair(poses,medic,archer,[((h,md),(a,ad))],legal,pinned)


def courtyard_links(poses, medics, rabbits, targets, rank, legal, pinned):
    """围绕能开技的中心同时调向。普通、金华法琳各取一人，留出第四面。"""
    sources = []
    for tier in (2, 1):
        same = [i for i in medics if rank[i] == tier]
        if same:
            sources.append(min(same, key=lambda i: (i in pinned, i)))
    if rabbits:
        sources.append(max(rabbits, key=lambda i: (rank[i], i not in pinned, i)))
    if len(sources) < 2:
        return  # 单辅助已有 archer_links 和单人搜索
    busy = {pos for i, (pos, _) in poses.items() if i not in sources}
    for center in targets:
        if center in sources:
            continue
        x, y = poses[center][0]
        options = [((x-dx, y-dy), face) for face, (dx, dy) in DIRECTIONS.items()
                   if (x-dx, y-dy) not in busy]
        for slots in permutations(options, len(sources)):
            if all(slot[0] in legal[i] and (i not in pinned or poses[i] == slot)
                   for i, slot in zip(sources, slots)):
                yield {**poses, **dict(zip(sources, slots))}


def courtyard_relay(poses, start, archers, medics, rabbits, hammers, rank, legal, pinned):
    """从现有空弦出发找一条直线。空弦朝医兔，医兔回头，佩佩再朝外，金白华分两侧。"""
    if not (rabbits and hammers and medics):
        return
    back={"右":"左","左":"右","上":"下","下":"上"}
    sources=[min(i for i in medics if rank[i]==k) for k in sorted({rank[i] for i in medics})]
    rabbit=max(rabbits,key=lambda i:(rank[i],-i))
    hammer=max(hammers,key=lambda i:(rank[i],-i))
    for archer in sorted(archers):
        if archer not in start:
            continue
        other=sorted(rabbits-{rabbit})
        helper=other[0] if other else None
        fixed=set(poses)-{archer,rabbit,hammer,helper,*sources}
        for base in (start,poses):
            rest={i:base.get(i,poses[i]) for i in fixed}
            if len({p for p,_ in rest.values()})!=len(rest):
                continue
            x,y=start[archer][0]
            for d,(dx,dy) in DIRECTIONS.items():
                mid=(x+dx,y+dy)
                head=(x+2*dx,y+2*dy)
                chain={archer:((x,y),d),rabbit:(mid,back[d]),hammer:(head,d)}
                around=[((x-u,y-v),f) for f,(u,v) in DIRECTIONS.items() if (x-u,y-v)!=mid]
                for slots in permutations(around,len(sources)):
                    seed={**rest,**chain,**dict(zip(sources,slots))}
                    # 第二名医兔优先覆盖佩佩，也可指向第一名医兔。不叠算同档同一目标。
                    options=[None] if helper is None else [((a-u,b-v),f)
                             for a,b in (head,mid) for f,(u,v) in DIRECTIONS.items()]
                    for slot in options:
                        proposal=seed if slot is None else {**seed,helper:slot}
                        if (len({p for p,_ in proposal.values()})==len(poses)
                                and all(p in legal[i] and (i not in pinned or poses[i]==(p,f))
                                        for i,(p,f) in proposal.items())):
                            yield proposal


def courtyard_safe(before, after):
    """辅助换位不能把守住的路线让给后排，也不能切断现有治疗。"""
    return (set(after["unblocked"]) <= set(before["unblocked"])
            and set(after["unhealed"]) <= set(before["unhealed"])
            and {g for g,_ in after.get("backlineFirst",())} <= {g for g,_ in before.get("backlineFirst",())}
            and after["terrain"]["unsafe"] <= before["terrain"]["unsafe"])


def paired_stacks(poses, archers, alchemists, targets, legal, pinned):
    """尝试两张空弦相向，或两张旅骨同时指向一位已涨价的海沫。"""
    opposite={"上":"下","下":"上","左":"右","右":"左"}
    for i,j in combinations(archers,2):
        options=((((x,y),d),((x+dx,y+dy),opposite[d]))
                 for x,y in legal[i] for d,(dx,dy) in DIRECTIONS.items())
        yield from place_pair(poses,i,j,options,legal,pinned)
    for i,j in combinations(alchemists,2):
        yield from face_together(poses,i,j,targets,legal,pinned)


def face_together(poses,i,j,targets,legal,pinned):
    """让两位来源同朝一个目标，检查两格占用和被换出的干员。"""
    for target in targets:
        if target in (i,j):
            continue
        x,y=poses[target][0]
        around=[((x-dx,y-dy),d) for d,(dx,dy) in DIRECTIONS.items()]
        yield from place_pair(poses,i,j,permutations(around,2),legal,pinned)


def front_link(poses, source, target, legal, pinned):
    """先腾出朝向格，再让被挤出的前排去空格。直接互换会让辅助走在前排前面。"""
    if source in pinned:
        return
    occupied={p:i for i,(p,_) in poses.items()}
    x,y=poses[target][0]
    for d,(dx,dy) in DIRECTIONS.items():
        point=x-dx,y-dy
        other=occupied.get(point)
        if point not in legal[source] or other in (None,source) or other in pinned:
            continue
        for dest in legal[other]:
            if dest not in occupied:
                yield {**poses,source:(point,d),other:(dest,poses[other][1])}


def six_bonus(bond,layers):
    """仅用于排阵筛选。六伊增加持续伤害和控场，炎、谢拉格通常不值得为第六人腾位。"""
    if bond=="伊比利亚":
        return 78+min(25,layers*.2)
    if bond=="炎":
        return 0
    if bond=="谢拉格":
        return 5
    return 40+min(20,layers*.2)


MAGES={name:home for home,(name,_) in BRANCHES.items()}
FINISHERS=set(MAGES)|{CHEN,BLAZE}


def finisher_value(name,bonds,have,layers,route,cautious):
    """返回命中和额外灵巧覆盖的选位分。人数取候选队伍，层数沿用本局，不改战斗面板。"""
    if name==QIU:
        if have.get("炎",0)<3:
            return 0,0
        base,aura=finisher_value(CHEN,bonds,have,layers,route,cautious)
        return QIU_RATIO*base,QIU_RATIO*aura
    if name==BLAZE:
        # 200 是这套打法的成型目标，迅捷的实际回技机制没有 200 档。
        ready=have.get("炎",0)>=3 and have.get("迅捷",0)>=2 and layers.get("迅捷",0)>=SWIFT_TARGET
        return (42+8*(route=="炎迅捷") if ready else 0),0
    agile=have.get("灵巧",0)>=2
    aura=8+min(14,layers.get("灵巧",0)*.1) if agile else 0
    if name=="维什戴尔":
        precision=have.get("精准",0)>=3
        return (26 + 10*(have.get("协防干员",0)>=2)
                + (12+min(18,layers.get("精准",0)*.08) if precision else 0)),aura
    if name==victoria.M and route==victoria.ROUTE:
        return 44+16*(have.get(victoria.VI,0)>=3),aura
    if name==CHEN:
        # 近战不靠三精准，谢拉格也只能在实际转职并点亮后计入。
        yan=have.get("炎",0)>=3
        value=6+yan*(12+min(15,layers.get("炎",0)*.08)+7*(route=="炎灵巧"))
        if "谢拉格" in bonds and have.get("谢拉格",0)>=3:
            value+=7+min(7,layers.get("谢拉格",0)*.05)
        return value,aura if yan else 0
    home=MAGES[name]
    arcane=have.get("奥术",0)
    value=6
    if arcane>=2:
        value+=9+min(12,layers.get("奥术",0)*.1)+5*(arcane>=3)
        if route in (MAGE,MAGE+home,"四合院"):
            value+=5
    if have.get(home,0)>=3:
        value+=8+min(12,layers.get(home,0)*.08)
    if cautious and have.get("精准",0)>=3:
        value+=6+min(10,layers.get("精准",0)*.1)
    return value,aura


def formation_plan(s,*,width=5,passes=2,_exact=None):
    t=perf_counter()
    if not 1<=width<=30 or not 1<=passes<=5:
        raise ValueError("搜索宽度 1–30，轮数 1–5")
    roster=[dict(u) for u in s["roster"]]
    # 旧快照偶尔把整备槽 b10 的末位 0 写进朝向。未部署者没有实际朝向，
    # 只给搜索副本一个初值，部署时仍搜索合法方向并读取落格回执。
    for u in roster:
        if not u.get("pos") and u.get("slot") and u.get("facing") in (0,"0"):
            u["facing"]="右"
    if any(u.get("uid") is None or not u.get("name") or (u.get("deploy") and not u.get("pos")) for u in roster):
        raise ValueError("先确认场上和整备区的干员编号、名字及在场坐标")
    s=dict(s,roster=roster,active=activated(counts(roster)))
    if planner.personal_difficulty(s.get("actualDifficulty")):
        s["mode"]="个人20"
    forecast,_=plan(s,combat_only=True)
    board=Board(s["map"],s.get("closed",[]),s.get("opened",[]))
    q=Ratings(s,forecast)
    load,spec,leader,ground,flights=wave(s)
    shield=leader and leader.get("elementShield")
    # m05 的两路在首个可站格前就已合流。按实际可阻挡的路径去重，敌量仍按原路计算。
    front_demand=len({frozenset(tuple(p for p in path[1:-1] if board.grid[p]!="_")
                                for path in board.variants[g]) for g in load})
    boss=hitbox(*spec[:2]) if spec else set()
    late=s["round"]>=14
    court=not late and courtyard.enabled(s)
    # BP 的特训标签只限定可出现的敌群。明确侦察为隐匿，或剩余候选均为隐匿时才要求破隐。
    reveal=False
    if court and not s.get("uncertain"):
        reveal=s.get("kind")=="隐匿"
        if not reveal and s.get("seen",{}).get(str(s["round"])) and not s.get("groups"):
            facts={kind for _,kind,_,_ in cases(s,planner.from_state(s))}
            reveal=facts=={"隐匿"}
    def surplus(report):
        return (not late and s["life"]>3 and not s.get("uncertain") and report["verdict"]!="高危"
                and (report["verdict"]=="宽裕" or (s.get("confirmedSurplus") is True
                    and report["mass"].get("高危",0)<=forecast["mass"].get("高危",0))))
    spare=surplus(forecast)
    # 低血量或尚未渡过中期且战力紧张时，才为合流处单独腾阻挡位。
    # 已经能守住的健康阵容优先保留华法琳、铃兰等定向叠层关系。
    reserve_needed=(s["life"]<=9 or forecast["verdict"]=="高危" or s["round"]<=8 and not spare)
    rear_path=rear_cells(s,board,load) if reserve_needed else ()
    corners=bends(board,load) if 7<=s["round"]<=13 else ()
    # 已查明的空路从前期开始检验，未侦察的特训标签本身不足以推断当轮有飞机。
    observed_air=bool(s.get("groups") or s.get("seen",{}).get(str(s["round"])))
    air_check=flights if board.key=="m05" and not late and (observed_air or 7<=s["round"]<=13) else ()
    # 未侦察时要防备候选飞机，但不因为推测存在重盾就拆掉正常的叠层站位。
    known_ground=bool(s.get("groups") or s.get("seen",{}).get(str(s["round"])) or s.get("laneLoads"))
    urgent=s["life"]<=9 or forecast["verdict"]=="高危"
    size_box=spec[1] if spec else s.get("bossSize",(3,5) if s.get("largeBoss") else (1,1))
    stop_area=(hitbox(s["bossStop"],size_box)
               if late and s.get("bossStop") is not None else set())
    if boss and stop_area:
        boss=stop_area
    moving=leader and leader.get("blockRequired") and leader.get("lane") and not (boss or stop_area)
    boss_path=board.paths[leader["lane"]][1:-1] if moving else ()
    blast=blast_zone(s,board)
    limit=s.get("maxBoard",RULES["maxBoard"])
    units={u["uid"]:u for u in roster}
    scope_center=s.get("bossStop") or (spec[0] if spec else None)
    scoped={i for i,u in units.items() if late and (scope_center or moving) and (
            u["name"] in (CHEN,QIU,"维什戴尔") or q.victoria and u["name"]==victoria.M)
            and "精准狙击镜" in kit(u)}
    start={i:(tuple(u["pos"]),u.get("facing") or "右") for i,u in units.items() if u.get("pos")}
    keep={i for i in start if units[i].get("keep")}
    pinned={i for i in start if units[i].get("fixed")}
    if s.get("birdcages"):
        pinned.update(i for i in start if units[i]["name"]=="夜莺")
    keep.update(pinned)
    eligible=[i for i,u in units.items() if not u.get("benchOnly") and not u.get("unavailable")
              and (i in start or u["name"] not in SKIP)]
    if (_exact is None and s["round"]==15 and courtyard.enabled(s)
            and len(roster)>=limit+RULES["maxDeck"]):
        # 末轮即使把出战位全用完也没有召唤物整备槽。先比较能实际换入的前排，
        # 避免刚召回 Mon3tr 又要求把它从满仓换回。已在场的主人仍可留场。
        eligible=[i for i in eligible if i in start or units[i]["name"] not in ("机械师","Mon3tr")]
    size=min(limit,len(eligible))
    if not size:
        raise ValueError("尚无可部署干员")
    names={i:u["name"] for i,u in units.items()}
    bonds={i:set(member_bonds(u)) for i,u in units.items()}
    # 换人后可能持有两种独行。即使还有空位也只能派一类，不能因此让整队无解。
    solo_counts=Counter(names[i] for i in eligible if "独行" in bonds[i])
    if len(solo_counts)>1:
        pinned_solo={names[i] for i in keep if "独行" in bonds[i]}
        slots=max((k for n,k in solo_counts.items() if not pinned_solo or n in pinned_solo),default=0)
        size=min(size,len(eligible)-sum(solo_counts.values())+slots)
    max_team_size=size
    heal={i for i,u in units.items() if is_healer(u)}
    tank={i for i,u in units.items() if blocker(u) and blocking(u)>0}
    rear_needed=bool(rear_path and board.key=="m05" and s["life"]<=9 and len(tank)>=2)
    air_only=bool(flights and not load and not late)
    anti_air={i for i in units if flights and i not in heal and names[i]!="魔王"
              and rating_role(names[i],bool(units[i].get("elite")))[5]}
    mech=bool(leader and "add" in leader)
    regen_fronts={i for i in tank if not can_receive(units[i])}
    range_dps={i for i,u in units.items() if i not in heal and role(u)["position"]=="远程"}
    agile={i for i in units if "灵巧" in bonds[i]}
    current_uses={i:own_casts(u,q.ctx["waveSeconds"],q.active,q.layers) for i,u in units.items()}
    rank={i:2 if u.get("elite") else 1 for i,u in units.items()}
    if air_only:
        # 能对空的近卫同样参与。纯地面阻挡在全空波保留盟约价值，不按满额战力计分。
        ground_only={i for i in units if i not in heal and i not in anti_air and names[i]!="魔王"}
    sales={i:trait_sale(u) for i,u in units.items()}
    # 五绝技只给能多开技能的精锐加分。例如三技力折后向上取整仍是三。
    elite_gain={}
    if sum(rank[i]==2 for i in eligible)>=5:
        def casts_at(i,k):
            return own_casts(units[i],q.ctx["waveSeconds"],dict(q.active,绝技=k),q.layers)
        elite_gain={i:min(5,2*max(0,casts_at(i,5)-casts_at(i,4))) for i in eligible if rank[i]==2}
    # 海沫的增值要等休整结束并卖出才有现金。满价不再奖励，危险局服从战斗和阻挡。
    earners={i for i in units if names[i]=="海沫" and sales[i]<4*rank[i] and spare}
    summons=reconstruction.observed(s,board)
    owners={i for i in units if names[i]=="Mon3tr"}
    foxes={i for i in units if names[i]=="铃兰"}
    trips={i:deployment_count(s.get("events") or {},i) for i in units if names[i]=="砾"}
    # 组合入围按可达到的收益估算，比较布局时重新核对真实落格、命中和触发。
    copies_to_check={i for i,n in names.items() if n in ("旅骨","砾","霍尔海雅")}
    alchemy_ids={i for i in copies_to_check if names[i]=="旅骨"}
    dual_slow=bool(not late and load and len(alchemy_ids)>=2)
    yu_ids={i for i in units if names[i]==yu.YU}
    blaze_ids={i for i in units if names[i]==BLAZE}
    power={i:battle(names[i],rank[i]==2,q.ctx["waveSeconds"],q.env,q.active,q.layers,
                    q.shortage,bonds=bonds[i])[0] for i in units}
    avoid={tuple(p) for p in s.get("avoidTiles",[])}
    avoid.update(tuple(p) for p in s.get("birdcages",[]))
    avoid.update(p for p in summons.values() if isinstance(p,tuple))
    legal={i:[p for p in sorted(board.grid) if board.legal(u,p) and p not in avoid] for i,u in units.items()}
    # 同名只点亮一次。整备区可计人数的盟约不会因换位丢失。
    tags={i:[(b,names[i]) for b in bonds[i] if b not in DECK] for i in units}
    layers=s.get("layers",{})
    need=set(q.focus.need)
    core_values={b:9+min(40,layers.get(b,0)*.22)+15*(b in need) for b in THRESHOLDS}
    # 道中让位给输出叠层。真实的危险地形、掉血及医疗缺口仍按覆盖另算。
    cautious=late or (q.danger and (bool(start) or s["life"]<=3))
    pick=main_plan(q.routes)
    route=pick.get("name",s.get("route"))
    preferred=pick.get("finishers") or []
    luo=victoria_formation.Formation(s,units,bonds,rank) if q.victoria else None
    if luo:
        route,preferred=victoria.ROUTE,[victoria.M]
    qius={i for i in eligible if names[i]==QIU}
    fire_team=route in ("炎灵巧","炎","炎灵")
    chens_available={i for i in eligible if names[i]==CHEN}
    # 只有缺少可用火陈时才把仇白按替补终端计，避免两者叠加同一份主核收益。
    backup=qius if fire_team and not chens_available else set()
    finishers={i for i,n in names.items() if n in FINISHERS}|backup
    court_targets=courtyard_terminals(q) if late else {}
    if "维什戴尔" in court_targets:
        finishers.update(i for i in eligible if names[i]=="维什戴尔")
        preferred=["维什戴尔", *preferred]
    # 持有但还没穿的镜子只参与选位，不能计入已命中和实战伤害。
    scope_plan=set()
    if court_targets and "精准狙击镜" in (s.get("inventory") or ()):
        from stronghold.market.closing_shop import _carrier, SCOPE
        pending_scope=_carrier(s,SCOPE)
        if pending_scope:
            scope_plan.add(pending_scope["targetUid"])
    # 宽裕局保住休整末的叠层位，终端提前上场只看原有基础战力。
    if luo and luo.terminal(eligible) is not None:
        finishers=luo.morphis
    finisher_weight=1 if late else .48 if spare and luo else 0 if spare else .65
    # 已确定终端且能上场时，跨路线的强卡仍有面板收益，不再叠加一整套主核分。
    order=[n for n in preferred if any(names[i]==n for i in eligible)]
    scale={i:finisher_weight*(1 if not order or names[i]==order[0] else
                             .8 if names[i] in order else .25) for i in finishers}
    def priorities(ids,have):
        result={}
        eligible_qiu=ids&backup
        if have.get("炎",0)<3:
            eligible_qiu=set()
        effective=((ids&finishers)-backup) | eligible_qiu
        if luo and effective & luo.morphis:
            effective={luo.terminal(ids)}
        for i in effective:
            base,aura=finisher_value(names[i],bonds[i],have,layers,route,cautious)
            weight=scale[i]/len(eligible_qiu) if i in backup else scale[i]
            result[i]=(base*weight,aura*weight)
        return result
    # 已确认有余力时，普通输出位的面板、覆盖分都降权，最终仍需候选阵容通过同一轮快判。
    fight_weight=.18 if spare else .54
    if not cautious:
        core_values["聚合"]*=.2
    poison={i for i in units if names[i]=="蓝毒"}
    gold_blues={i for i in poison if rank[i]==2 and i in eligible}
    # 双金旅骨仍有减速、叠层收益。高压时多比较一组保住伊比利亚档位的双金蓝毒。
    compare_blues=(11<=s["round"]<=13 and not spare and len(gold_blues)>=2
                   and q.active.get("伊比利亚",0)>=3 and layers.get("伊比利亚",0)>=80)
    non_precision={i for i in range_dps if "精准" not in bonds[i]}
    care_ids={i for i in eligible if "聚合" in bonds[i]}
    wind_ids={i for i in care_ids if names[i]=="风絮"}
    # 风絮同一轮既能叠炎又能叠聚合。双路承压、元素波和低生命优先保留能实际补治疗的方案。
    care_pressure=cautious or len(load)>1 or s["life"]<=6 or "元素" in (s.get("types") or ())
    care_names={names[i] for i in care_ids}
    compare_care=bool(wind_ids and len(care_names)>=2)
    compare_shelter=late and bool(leader) and len(care_names)>=3
    compare_winds=len(wind_ids)>=2 and bool(s.get("hires")) and s["round"]<15
    amiyas={i for i in units if names[i]=="阿米娅（医疗）"}
    court_archers={i for i in units if names[i]=="空弦"} if court else set()
    vision_peers={i for i in units if "远见" in bonds[i]}-court_archers if court else set()
    medics={i for i in units if names[i]=="华法琳"}
    sarias={i for i in units if names[i]=="塞雷娅"}
    guard_map=guard_paths(board,load) if sarias and not late else {}
    yan_focus=route=="炎灵巧" or {"炎","灵巧"}<=need
    dual_support=bool(not late and yan_focus and qius and foxes and medics)
    pallas={i for i in eligible if names[i]=="帕拉斯" and not late}
    bard_ids={i for i in eligible if names[i]=="魔王"}
    heavy_guards={i for i in tank if moving and blocking(units[i])>=leader["blockRequired"]}
    fin=bool(moving and leader.get("needsContact"))
    # 末轮满整备区边缘时，选向还需要一次撤回、再部署。先搜索能保留朝向的接敌方案。
    tight_turns=(fin and court_targets and
                 len(roster)-len(start)+sum(isinstance(p,int) for p in summons.values()) >= RULES["maxDeck"]-1)
    compare_bard=bool(moving and bard_ids and chens_available)
    # 初筛只保留可能组成的联动，最终必须按真实格子、朝向、射程重算。
    copy_options={}
    for i in sarias:
        for j in units:
            amount,targets=rest_effect(names[j],s.get("hires"),bonds[i])
            if amount:
                copy_options[i,j]={b:amount*rank[j] for b in targets if BONDS[b]["canStack"]}
    # 六伊的持续法伤、减速和弹射不会体现在基础面板。明确经营的核心也要比较六人档。
    # 这里只给组合分，不伪造敌方血量或我方伤害。缺前排的损失必须高于这项加分。
    target_cores={row["name"] for row in q.focus.summary}
    six_values={b:six_bonus(b,layers.get(b,0)) for b in CORE
                if b=="伊比利亚" or b in target_cores or b==s.get("route") or q.active.get(b,0)>=6}
    def team_score(ids):
        nonlocal rejected_yan
        ids=set(ids)
        if not keep<=ids or len({names[i] for i in ids if "独行" in bonds[i]})>1:
            return -1e6,0,0,False
        have=Counter(b for b,n in {item for i in ids for item in tags[i]})
        if have["调和"]:
            have.update(CORE)
        # 包含转职、调和，金卡和同名卡只计一人。旧阵型也必须经过这道检查。
        if have["炎"]>=6:
            rejected_yan=True
            if not shield:
                return -1e6,0,0,False
        score=sum(fight_weight*power[i]+6*(rank[i]-1)+2*(i in start) for i in ids)
        score+=8*len(earners&ids)
        if moving and not ids&heavy_guards:
            score-=130
        if fire_team and have["炎"]>=3 and not late:
            if not cautious and ids&wind_ids:
                score+=12
            if ids&blaze_ids and (have["迅捷"]<2 or layers.get("迅捷",0)<SWIFT_TARGET):
                # 未形成迅捷时仍按面板参战，道中不挤掉有收益的叠层位。
                score-=6 if cautious else 16
            if not spare:
                score+=.65*rest_growth(names,rank,(i for i in ids if names[i]=="夕"),have,s.get("hires"))
        score+=sum(core_values[b] for b,k in have.items() if k>=THRESHOLDS[b][0])
        six=max((v for b,v in six_values.items() if have[b]>=6),default=0)
        if len(ids&tank)<min(len(tank),front_demand):
            six=0
        if have["伊比利亚"]>=3 and ids&poison:
            bonus=max(blue_poison_bonus(rank[i]==2,have,layers) for i in ids&poison)
            score+=min(34,bonus*17)*(1 if late else .6)
            if compare_blues and len(ids&gold_blues)>=2:
                score+=min(34,bonus*16)
        if s["round"]==14 and have["聚合"]>=3:
            score+=10
        if have["灵巧"]>=2:
            score+=min(45,layers.get("灵巧",0)*.2)
        if reveal and have["奥术"]>=3:
            score+=112
        if len(ids&tank)<min(len(tank),front_demand) and (not late or leader):
            score-=125
        if rear_needed and len(ids & tank)<2:
            score-=74 if s["life"]<=3 else 34
        if air_only:
            score-=sum(fight_weight*power[i] for i in ids & ground_only)
            score+=13*min(len(ids&anti_air),6)
            if len(ids&anti_air)<min(3,len(anti_air)):
                score-=40
        if heal and not ids&heal and size>=3:
            score-=100 if late else 43
        if late and leader:
            if have["协防干员"]>=2:
                score+=52 if "add" in leader else 34
            if "add" in leader and ids&tank:
                score+=26
        if not late:
            # 空弦进休整时必定叠自身。远见在整备区即可点亮，但叠层需要本人上场。
            if court and ids&court_archers:
                # 为阵容搜索保留一条连线。最终加分要等射程、朝向和实得触发量都能满足。
                grades={rank[j] for j in ids&medics}
                score+=(12+13*len(grades)+16*bool(grades and ids&amiyas))*(.6 if cautious else 1)
                if not medics and ids&vision_peers:
                    score+=12
            if q.active.get("远见",0)>=2:
                for i in ids:
                    if names[i]=="空弦":
                        score+=(9+4*rank[i]+6*(have["精准"]>=2))*(.65 if q.danger else 1)
            if have["迅捷"]>=2:
                gain=max((rank[i]*END["W"] for i in ids if names[i]=="W"),default=0)
                score+=gain*.55+4*(0<40-layers.get("迅捷",0)<=gain)
            if not ground or not load:
                score-=sum(15 for i in ids if names[i]=="佩佩" and len(tank)>1)
            score+=min(32,sum(16*rank[i] for i in ids if names[i]=="华法琳")) if any(current_uses[j]>=5 for j in ids-heal) else 0
            score+=sum(5 for i in ids if names[i] in ("空弦","云迹","霍尔海雅"))
            if ids&wind_ids and (have["炎"]>=3 or have["聚合"]>=2):
                score+=5
                if not spare:
                    score+=.55*rest_growth(names,rank,ids&wind_ids,have,s.get("hires"),bonds=bonds)
            if spare:
                score+=1.6*rest_growth(names,rank,ids,have,s.get("hires"),bonds=bonds)
                if {"仇白","华法琳","凛御银灰"}<={names[i] for i in ids}:
                    score+=14
            elif not cautious:
                score+=.7*rest_growth(names,rank,[i for i in ids if names[i]=="引星棘刺"],have,None)
        if ids&range_dps:
            score+=12
        # 有聚合来源才预留组合名额。实际覆盖和回复叠加按最终位置计算。
        potential=55 if mech and ids&regen_fronts and have["聚合"]>=2 else 0
        if elite_gain and len(ids & elite_gain.keys())>=5:
            # 只用于入围，落格时按同场成员的实际开技次数结算，不能再加一次。
            potential+=sum(benefit for i,benefit in elite_gain.items() if i in ids)
        if compare_care and have["聚合"]>=2 and wind_ids&ids:
            potential+=22 if care_pressure else 10
        if ids&foxes:
            if s["round"]==15:
                potential+=15*bool(boss)
            else:
                potential+=max((12*rank[i] for i in ids&qius),default=0)
        if ids&yu_ids and load:
            # 仅用于候选筛选，最终按真正接敌点和烛煌射程计分。
            potential+=8*(have["炎"]>=3)+14*bool(ids&blaze_ids)
        if dual_slow and len(ids&alchemy_ids)>=2:
            potential+=10 if compare_blues and have["伊比利亚"]>=6 else 44
        if cautious and have["精准"]>=3:
            # 第三人只为原先没吃到加攻的远程输出预留席位，四、五人没有新档。
            potential+=min(35,12*len(ids&non_precision))*(1 if late else .5)
        if compare_bard and ids&bard_ids and ids&chens_available:
            potential+=28+14*bool(ids&qius)+10*(have["聚合"]>=3)
        if ids&pallas and ids&qius and have["炎"]>=3 and have["灵巧"]>=2:
            potential+=LINK["帕拉斯"]*3
        if not late:
            if copy_options:
                potential+=max((sum(v for b,v in gains.items() if have[b]>=THRESHOLDS[b][0])
                                for (i,j),gains in copy_options.items() if i in ids and j in ids),default=0)
            if amiyas&ids and medics&ids:
                potential+=max((min(7,current_uses[i])*sum(
                                (b in DECK and b in q.active or have[b]>=THRESHOLDS[b][0])
                                and BONDS[b]["canStack"] for b in bonds[i]) for i in ids-heal),default=0)
        if not late and copies_to_check:
            for i in ids & copies_to_check:
                active_count=sum(have[b]>=THRESHOLDS[b][0] and BONDS[b]["canStack"] for b in bonds[i])
                if not active_count:
                    continue
                if names[i]=="旅骨":
                    target=max((sales[j] for j in ids if names[j]=="海沫" and have["伊比利亚"]>=3),default=0)
                    potential+=rank[i]*(active_count+target)
                elif names[i]=="霍尔海雅":
                    amount,cap=CAST[names[i]]
                    potential+=rank[i]*amount*min(cap,current_uses[i])*active_count
                else:
                    amount,cap=DEPLOY[names[i]]
                    potential+=rank[i]*amount*min(cap,trips[i])*active_count
        if luo:
            direct,links=luo.team_score(ids,have)
            score+=direct
            potential+=links
        potential*=.4 if cautious and not late else 1
        if finishers:
            potential+=sum(base+aura for base,aura in priorities(ids,have).values())
        return score+six,potential,six,have["炎"]>=6
    team_count=0
    rejected_yan=False
    fallback=None
    pair_option=care_option=final_option=yan_option=None
    alternatives={}
    def nominate(label,ids,value,extra=0):
        if label not in alternatives or value+extra>alternatives[label][0]:
            alternatives[label]=(value+extra,value,ids)
    final_cores={i for i in eligible if names[i] in preferred or units[i].get("primary")}
    compare_final=s["round"]==15 and owners&set(start) and final_cores-set(start)
    def candidates():
        nonlocal team_count,fallback,pair_option,care_option,final_option,yan_option
        for ids in combinations(eligible,size):
            team_count+=1
            value,potential,six,six_yan=team_score(ids)
            if six_yan:
                # 单独试排一组，不挤占常规阵容的搜索名额。最终必须通过实际朝向检查。
                nominate("铳元素盾",ids,value,potential)
                continue
            if value>-1e5:
                if (court and court_archers.intersection(ids) and medics.intersection(ids)
                        and len(tank.intersection(ids))>=min(front_demand,len(tank))):
                    kinds={rank[i] for i in medics.intersection(ids)}
                    # 双档华法琳、医兔同场的候选单独试排，避免面板战力在入围前就筛掉辅助。
                    nominate("四合院",ids,value,potential+110*len(kinds)+75*bool(amiyas.intersection(ids)))
                    if len(kinds)==2:
                        nominate("双华",ids,value,potential)
                        if amiyas.intersection(ids):
                            nominate("双华医兔",ids,value,potential)
                        if owners.intersection(ids):
                            nominate("双华上限",ids,value,potential)
                # 伪双路可在合流处共用前排。只新增候选，仍须同样的路线、治疗和风险验收。
                if (court and not urgent and len(amiyas.intersection(ids))>=2 and load
                        and len(court_archers.intersection(ids))==1 and medics.intersection(ids)
                        and {rank[i] for i in medics.intersection(ids)}=={rank[i] for i in medics}
                        and any(names[i]=="佩佩" for i in ids)):
                    arcane=len({names[i] for i in ids if "奥术" in bonds[i]})
                    if all(i in start or i in amiyas for i in ids) and arcane>=min(2,q.active.get("奥术",0)):
                        nominate("双医兔原阵",ids,value,potential)
                    nominate("双医兔佩佩",ids,value,potential+60*sum(i in start for i in ids)
                             +100*(arcane>=2 and "奥术" in q.active))
                if (court and not medics and court_archers.intersection(ids) and vision_peers.intersection(ids)
                        and len(tank.intersection(ids))>=min(front_demand,len(tank))):
                    nominate("双远见",ids,value,potential)
                # 六人和双金的候选不能挤掉所有保命方案。保留一组不计这些收益的对照。
                if fallback is None or value-six>fallback[0]:
                    fallback=value-six,value,ids
                # 终局没有下一轮。额外比较撤下 Mon3tr 换入输出核心的方案，不强拆医疗。
                if compare_final and not owners.intersection(ids) and final_cores.intersection(ids)-set(start):
                    if final_option is None or value+potential>final_option[0]:
                        final_option=value+potential,value,ids
                # 留一组不依赖六人档的双旅骨，避免入围前就被六伊的静态分筛掉。
                if dual_slow and len(alchemy_ids.intersection(ids))>=2 and not six:
                    if pair_option is None or value+potential>pair_option[0]:
                        pair_option=value+potential,value,ids
                # 即使初筛宽度很小，也实际排一次双聚合，不能只在名单上点亮。
                if (compare_care and wind_ids.intersection(ids)
                        and len({names[i] for i in ids if i in care_ids})>=2
                        and (care_option is None or value+potential>care_option[0])):
                    care_option=value+potential,value,ids
                # 双风絮分别结算，但不把普通和金风絮当成两种聚合成员。
                if compare_winds and len(wind_ids.intersection(ids))>=2:
                    nominate("双风絮",ids,value,potential)
                    if (yan_focus and qius.intersection(ids) and medics.intersection(ids)
                            and chens_available.issubset(ids) and (not sarias or sarias.intersection(ids))):
                        nominate("双风絮华法琳仇白",ids,value,potential)
                if (yan_focus and medics and qius and medics.intersection(ids) and qius.intersection(ids)
                        and chens_available.issubset(ids) and (not wind_ids or wind_ids.intersection(ids))):
                    nominate("华法琳仇白",ids,value,potential)
                    if (compare_winds and len(wind_ids.intersection(ids))>=2
                            and (not sarias or sarias.intersection(ids))
                            and (not anti_air or anti_air.intersection(ids))):
                        # 兼顾原有对空火力，不能将两个保命方案都交给同一支纯地面队。
                        nominate("叠层兼顾对空",ids,value,potential+sum(
                            24*rank[k] for k in ids if k in anti_air and k in start and k not in chens_available))
                if (court_targets and late and final_cores.intersection(ids) and tank.intersection(ids)
                        and foxes.intersection(ids) and medics.intersection(ids)
                        and len({names[i] for i in ids if "精准" in bonds[i]}) >= 3
                        and len({names[i] for i in ids if "灵巧" in bonds[i]}) >= 2):
                    nominate("聚合与狐火保终端", ids, value, potential)
                if compare_shelter and len({names[i] for i in ids if i in care_ids})>=3:
                    nominate("三聚合",ids,value,potential)
                    if court_targets and final_cores.intersection(ids) and tank.intersection(ids):
                        kinds={names[i] for i in ids if "精准" in bonds[i]}
                        if len(kinds)>=3 and len({names[i] for i in ids if "灵巧" in bonds[i]})>=2:
                            nominate("三聚合三精准保终端",ids,value,potential)
                    if chens_available and chens_available.issubset(ids):
                        nominate("三聚合保火陈",ids,value,potential)
                        if qius.intersection(ids) and (not sarias or sarias.intersection(ids)):
                            nominate("三聚合保火陈仇白",ids,value,potential)
                # 即使搜索宽度只有一，也试排保留两种辅助和仇白的方案。这里不提前给层数。
                if (dual_support and qius.intersection(ids) and medics.intersection(ids)
                        and foxes.intersection(ids) and (not wind_ids or wind_ids.intersection(ids))
                        and (yan_option is None or value+potential>yan_option[0])):
                    yan_option=value+potential,value,ids
                if compare_blues and len(gold_blues.intersection(ids))>=2 and alchemy_ids.intersection(ids):
                    nominate("双蓝毒",ids,value,potential)
                if compare_bard and bard_ids.intersection(ids) and chens_available.intersection(ids):
                    # 单核受增益和双核输出各评一次，避免把两个候选都选成双火陈。
                    if len(chens_available.intersection(ids))==1:
                        nominate("魔王",ids,value,potential)
                if moving and len(chens_available.intersection(ids))>=2:
                    nominate("双火陈",ids,value,potential)
                if pallas and yan_focus and pallas.intersection(ids) and qius.intersection(ids):
                    nominate("帕拉斯",ids,value,potential)
                yield value,ids,potential
    if _exact is not None:
        ids=tuple(_exact)
        if (len(ids)!=size or not set(ids)<=set(eligible) or not keep<=set(ids)
                or team_score(ids)[0]<=-1e5 or len({p for p,d in _exact.values()})!=size
                or any(p not in legal[i] or d not in DIRECTIONS for i,(p,d) in _exact.items())
                or any(_exact.get(i)!=start[i] for i in pinned)):
            raise ValueError("试算结果与部署限制不符")
        fallback=None
        pool=[(team_score(ids)[0],ids)]
    else:
        while True:
            pool=[(value,ids) for value,ids,_ in nlargest(width,candidates(),key=lambda a:a[0]+a[2])]
            if pool or size<=max(1,len(keep)) or not rejected_yan:
                break
            # 无人可换时少上一人，不强行开六炎或拆掉已固定的位置。
            size-=1
            rejected_yan=False
    if not pool and not alternatives:
        raise ValueError("没有可用组合，请检查固定站位、六炎和独行约束")
    for _,value,ids in alternatives.values():
        if not any(team==ids for _,team in pool):
            pool.append((value,ids))
    if fallback and not any(ids==fallback[2] for _,ids in pool):
        pool.append(fallback[1:])
    if pair_option and not any(ids==pair_option[2] for _,ids in pool):
        pool.append(pair_option[1:])
    if care_option and not any(ids==care_option[2] for _,ids in pool):
        pool.append(care_option[1:])
    if yan_option and not any(ids==yan_option[2] for _,ids in pool):
        pool.append(yan_option[1:])
    if final_option and not any(ids==final_option[2] for _,ids in pool):
        pool.append(final_option[1:])
    if _exact is None and compare_shelter and len(start)==size and set(start)<=set(eligible):
        # 仅替换同名聚合副本的低成本解。避免三聚合只能靠拆两名主力才能入围。
        for source in sorted(care_ids-set(start)):
            if names[source] in {names[k] for k in start}:
                continue
            for old in sorted((care_ids&set(start))-keep):
                ids=tuple(source if i==old else i for i in start)
                if (len({names[k] for k in ids if k in care_ids})<3
                        or not any(k!=old and names[k]==names[old] for k in start)):
                    continue
                value=team_score(ids)[0]
                if value>-1e5 and not any(set(v)==set(ids) for _,v in pool):
                    pool.append((value,ids))
    if _exact is None and len(start)==size and set(start)<=set(eligible) and not any(set(v)==set(start) for _,v in pool):
        original=team_score(start)[0]
        if original>-1e5:
            pool.append((original,tuple(start)))
    tested=0
    choices=[]
    single_swap=None
    before=None
    fixed_pins = pinned
    for preliminary,team in pool:
        ids=set(team)
        # 已放重构体时保留主人原格和朝向。撤下主人的另一组候选须先完成召回复核。
        pinned = fixed_pins | {i for i in team if court_targets and i in start and isinstance(summons.get(i), tuple)}
        out=ids-heal
        med=ids&heal
        fronts=ids&tank
        contact_fronts={i for i in fronts if board.walls and load and contact_only(units[i])}
        auras=ids&agile
        bards=[i for i in team if names[i]=="魔王"]
        support=med|set(bards)
        damage=ids-support
        # 已知大型首领的固定判定框优先，不能凭仇白射程末端捏造另一个停留点。
        project_bind=late and project_binding(s,spec)
        binders=[i for i in team if names[i]=="仇白" and late and project_bind]
        chens=[i for i in team if names[i]=="赤刃明霄陈"]
        tips={}
        primary=[j for j in team if names[j] in OUTPUTS or units[j].get("primary")]
        if luo and luo.terminal(ids) is not None and luo.terminal(ids) not in primary:
            primary.append(luo.terminal(ids))
        buffs=[i for i in team if names[i] in CAP_SOURCES]
        active=activated(counts([dict(u,pos=None,deploy=i in ids) for i,u in units.items()]))
        monsters=sorted(ids&owners)
        fox=sorted(ids&foxes)
        next_acquire={}
        if fox and s["round"]<15:
            for j in ids:
                gain=suzuran_gain(units[j],active,q.ctx)
                if gain:
                    next_acquire[j]=gain
        priority=priorities(ids,active)
        poison_bonus={i:blue_poison_bonus(rank[i]==2,active,layers) for i in ids&poison
                      if "伊比利亚" in active}
        primary.extend(i for i in poison_bonus if i not in primary and poison_bonus[i]>=.5)
        precision=damage&non_precision if active.get("精准",0)>=3 else set()
        copied_effects={pair:{b:v for b,v in gains.items() if b in active}
                        for pair,gains in copy_options.items() if set(pair)<=ids}
        layout=victoria_formation.Layout(luo,ids,active,copied_effects) if luo else None
        saria_guards=sorted(sarias & fronts) if guard_map else []
        wind_links=[(i,j) for i in saria_guards for j in sorted(ids&wind_ids)
                    if set(active)&{"炎","聚合"} and s.get("hires")!=0 and i!=j]
        uses={i:own_casts(units[i],q.ctx["waveSeconds"],active,layers) for i in team}
        gain_tags={i:{b for b in bonds[i] if b in active and BONDS[b]["canStack"]} for i in team}
        stackable={i:len(gain_tags[i]) for i in team}
        # 权重只用于排序，各项明细仍按真实层数输出。
        importance={i:stackable[i]-(.8 if not cautious and "聚合" in gain_tags[i] else 0) for i in team}
        if court:
            focus={"精准","奥术","灵巧"}
            if layers.get("奇迹",0)<100:
                focus.add("奇迹")
            for i in team:
                importance[i]+=(.16 if cautious else .38)*len(gain_tags[i]&focus)
        # 叠主线才有加权。两位辅助机制独立，不能为“同朝一人”再虚构一次触发。
        focus_qiu={i for i in ids&qius if yan_focus and {"炎","灵巧"}<=gain_tags[i]}
        # 与 estimate 的按需权重一致。这里只给已落位、仍有需求的部分，明细仍是原始触发量。
        fox_value={}
        for j,gain in next_acquire.items():
            bonus=sum(2*min(v,q.focus.need.get(b,0))*q.ctx.get("focusWeight",{}).get(b,1)
                      for b,v in gain.items()) if j in focus_qiu and not late else 0
            fox_value[j]=min(30,sum(gain.values()))+min(48,bonus)
        arch_ids=[i for i in team if names[i]=="空弦"]
        alchemists=[i for i in team if names[i]=="旅骨"]
        compare_slows=dual_slow and len(alchemists)>=2
        anchors=[i for i in team if sales[i]>1 and gain_tags[i]]
        casters={i for i in team if names[i]=="霍尔海雅"}
        terrain=Terrain(s,board,{i:units[i] for i in team},active)
        # 只用当前面板和已观测招募次数。未来叠层不写回现有面板或生命。
        care_gain=sum(2*rank[i]*min(HIRES["风絮"],s.get("hires") or 0)
                      for i in ids&wind_ids if "聚合" in active)
        care_targets=fronts|set(primary)|terrain.weak|terrain.regen
        # 有首领模型时已逐格估算承伤与回复。地形模型也单独评价危险格，避免重复加分。
        care_weight=0 if leader or (terrain.hazards and not care_gain) else .55 if spare else 1
        care_weight*=1 if care_pressure else .65
        factor=agility_bonus(active,layers)
        def make(poses,i):
            return dict(units[i],pos=list(poses[i][0]),facing=poses[i][1])
        threat={i:battle(names[i],rank[i]==2,q.ctx["waveSeconds"],q.env,active,layers,
                         q.shortage,bonds=bonds[i])[0] for i in team}
        survival=Survival(leader,board,{i:units[i] for i in team},active,layers) if leader else None
        peps={}
        paths={g:board.paths[g] for g in load}
        burns={i:yu.forecast(q,rank[i]==2,active,[],None,q.ctx) for i in team if i in yu_ids}
        alt=[(g,path) for g in load for path in board.variants[g][1:]]
        field=[units[i] for i in team]
        # 只在有佩佩时估算路径上的提前击杀压力，按普攻量级计，非精确战斗。
        approx={}
        if any(names[i]=="佩佩" for i in team):
            for i in damage:
                u=units[i]
                stats=panel(u)
                boost=1+(10+1.2*layers.get("精准",0))/100 if (
                    active.get("精准") and ("精准" in bonds[i] or
                    (active["精准"]>=3 and i in range_dps))) else 1.
                approx[i]=float(u.get("currentAtk",stats["atk"]*boost))/stats["baseAttackTime"]
                if names[i]=="佩佩":
                    idx=int(bool(u.get("elite")))
                    hp,df,_=defense(u,active)
                    peps[i]=(opening(u,field,active),hp,df,role(u)["skill"]["duration"][idx],q.ctx["waveSeconds"])
        air_dps={i for i in damage if rating_role(names[i],rank[i]==2)[5]}
        team_blocks={i:blocking(units[i]) for i in team}
        sturdy={i for i in fronts if team_blocks[i]>=2}
        support_check=(RouteSupport(board,corners,damage,med,air_dps,fronts,team_blocks,
                                    units,air_check,urgent,known_ground,s["life"]<=3,"飞行" in s.get("types",()))
                       if corners or air_check else None)
        effective={i for i in team if team_blocks[i]>0}
        eligible_aim={i for i in team if names[i]=="华法琳"
                      and any(uses[j] and stackable[j] for j in ids-{i})}
        on_hit=set(arch_ids)|casters|{i for i in damage if (role(units[i]).get("skill") or {}).get("recovery")=="攻击"}
        support_amiya=ids&amiyas
        # 攻回次数按实际落点选择有/无灵巧两档，未覆盖来敌仍然归零。
        fast_casts={i:courtyard.attack_uses(units[i],q.ctx["waveSeconds"],active,layers,in_aura=True)
                    for i in on_hit & range_dps} if court and factor else {}
        court_scale=.54 if cautious else 1.
        center_ids=set(arch_ids) if court else set()
        detectors=[i for i in team if "奥术" in bonds[i]] if reveal and active.get("奥术",0)>=3 else []
        common=preliminary+(fight_weight-.04)*sum(threat[i]-power[i] for i in team)
        if active.get("精准",0)>=3 and not cautious:
            # 不让“给所有远程加攻”在道中以满值挤掉叠层位，快判仍用真实三精准复核。
            for i in ids:
                if "精准" not in bonds[i] and role(units[i])["position"]=="远程":
                    base=battle(names[i],rank[i]==2,q.ctx["waveSeconds"],q.env,dict(active,精准=2),
                                layers,q.shortage,bonds=bonds[i])[0]
                    common-=.8*(fight_weight-.04)*max(0,threat[i]-base)
        # 预计算所有可用格和朝向的攻击范围、身前格及身后格。
        boxes={}
        reserve_options={}
        front={}
        behind={}
        for i in team:
            for pos in legal[i]:
                for d,(dx,dy) in DIRECTIONS.items():
                    boxes[i,(pos,d)]=reach(dict(units[i],facing=d),pos)
                    if i in owners:
                        reserve_options[i,(pos,d)]=reconstruction.options(board,boxes[i,(pos,d)],avoid,load)
                    if i in binders and chens and not stop_area:
                        tips[pos,d]=hitbox(front_tip(pos,d,boxes[i,(pos,d)]),size_box)
                    front[pos,d]=(pos[0]+dx,pos[1]+dy)
                    behind[pos,d]=(pos[0]-dx,pos[1]-dy)
        projection=None
        if shield and active.get("炎",0)>=6:
            attackers={i for i in damage if "炎" in bonds[i]}
            projection=yan_projection(shield,s,board,units,active,attackers,boxes)
        def quality(m,explain=False):
            nonlocal tested
            tested+=1
            at={v[0]:i for i,v in m.items()}
            area={i:boxes[i,m[i]] for i in team}
            score=common
            if projection:
                score+=projection(m)
            recon=[]
            if owners:
                reserved=set(at)
                for i in monsters:
                    seen_pos=summons.get(i)
                    if isinstance(seen_pos,tuple):
                        if seen_pos not in area[i]:
                            score-=1e6
                        pos,status=seen_pos,"placed"
                    else:
                        pos=next((p for p in reserve_options[i,m[i]] if p not in reserved),None)
                        status="deploy" if seen_pos is not None else "verify"
                        if pos:
                            reserved.add(pos)
                        # 仅奖励存在可放位置，不把未落格的重构体当作阻挡或确定伤害。
                        if s["round"]<15:
                            score+=5 if pos else -10
                    if explain:
                        recon.append(dict(owner=i,status=status,pos=list(pos) if pos else None,
                                          slot=seen_pos if isinstance(seen_pos,int) else None))
                if explain:
                    recon.extend(dict(owner=i,status="withdraw") for i in summons if i not in ids)
            suzuran=[]
            for i in fox:
                p,d=m[i]
                covers=suzuran_covers(p,stop_area or boss) if stop_area or boss else None
                if covers is not None:
                    score+=(15 if covers else -10)*(1 if s["round"]==15 else .5)
                # 普通看前一格，精锐看前两格。只计下次休整，不改写已结算层数。
                dx,dy=DIRECTIONS[d]
                for k in range(1,rank[i]+1):
                    j=at.get((p[0]+dx*k,p[1]+dy*k))
                    if j in next_acquire:
                        score+=fox_value[j]*(.45 if late or cautious else 1)
                        if explain:
                            suzuran.append(dict(uid=i,target=j,nextRest=next_acquire[j]))
                if explain and covers is not None:
                    suzuran.append(dict(uid=i,skill3Hit=covers,approxRadius=3))
            # 攻回干员必须能打到接敌前的路径，不能对着无怪方向虚算整轮开技。
            contacts_area=set(boss)
            ground_area=contacts_area
            if arch_ids or casters or precision or priority or ids&amiyas or ids&medics:
                for g in load:
                    path=board.paths[g]
                    for point in path[1:-1]:
                        if point not in terrain.grass or at.get(point) in effective:
                            contacts_area.add(point)
                        if at.get(point) in effective:
                            break
                if flights:
                    ground_area=contacts_area.copy()
                for track,_ in flights:
                    contacts_area.update(track)
            reveal_cells={}
            if reveal:
                sight=set().union(*(area[i] for i in detectors))
                for g in load:
                    reveal_cells[g]=len(board.lanes[g]&sight&ground_area)
                    score+=10*min(4,reveal_cells[g]) if reveal_cells[g] else -48
            # 首领有实测停留点时优先验证该处。道中只奖励迎敌路径上的有效窗口。
            # 移动矩兽按路径上第一名过载后也能拦住的前排估算。格子用于近战覆盖，
            # 非实测中心，不能据此给狙击镜加伤，也不假设提前被束缚的位置。
            guard_at=next((p for p in boss_path if at.get(p) in heavy_guards),None) if moving else None
            # 鳍的接触点按挡位朝红门的前一格估计，脚下与再退一格只计容错。
            # 矩兽仍按原过载规则。实测 bossStop 永远优先于两种估计。
            boss_point=guard_at
            fallback=()
            if fin and guard_at:
                idx=boss_path.index(guard_at)
                boss_point=board.paths[leader["lane"]][idx]
                fallback=boss_path[idx:idx+2]
            contact={boss_point} if boss_point else set()
            if moving:
                if not guard_at:
                    score-=145
                else:
                    # 低阻挡输出摆在重装外侧，会先接触杂兵并吃践踏。即便能回头打，也有生存代价。
                    forward=boss_path[:boss_path.index(guard_at)]
                    score-=sum(36 for p in forward if at.get(p) in priority or at.get(p) in med)
            reached={i for i in priority if (not moving or guard_at) and area[i] & (stop_area or boss or contact or (
                     contacts_area if i in air_dps else ground_area))}
            if fin and guard_at:
                # 在重构体之后才接敌会把它误当成空地，无法预知它延迟首领的时间。
                # 起点之后尽早拦截，保留第二段攻击窗口，避免压到出口。
                score-=5*max(0,idx-3)
                if any(p in boss_path[:idx] for p in summons.values() if isinstance(p,tuple)):
                    score-=27
                for i in priority:
                    if i in reached:
                        score+=9*sum(p in area[i] for p in fallback)
                        if (i in scoped or i in scope_plan) and scope_range(m[i][0],boss_point):
                            score+=18
                    else:
                        score-=56
                for i in fox:
                    covers=suzuran_covers(m[i][0],contact)
                    score+=16 if covers else -14
                    if explain:
                        suzuran.append(dict(uid=i,skill3Hit=covers,approxRadius=3,estimated=True))
                # 链式伤害不宜同时波及所有直接治疗与终端。三聚合仍单独核算覆盖。
                for i in reached:
                    near=sum(sum((a-b)**2 for a,b in zip(m[i][0],m[h][0]))<=2.25 for h in med)
                    score-=4*near+10*bool(med and near==len(med))
            if layout:
                fixed_area=stop_area or boss or contact
                extra_score,luo_report=layout.score(m,area,reached,fixed_area or ground_area,
                                                     fixed_area or contacts_area,air_dps,explain)
                score+=extra_score
            windows={}
            if not late and board.key=="m12" and chens and load:
                # 伪双路左侧合流。候选格按两路实际可见的路径比例比较，不能穿过前排或对墙计分。
                for i in chens:
                    cover=ground_windows(board,load,at,effective,i,area[i],s.get("stops") or {})
                    windows[i]=cover
                    if any(cover.values()):
                        reached.add(i)
                    else:
                        reached.discard(i)
                    score+=14*sum(w*cover[g] for g,w in load.items())
                    if len(load)==2:
                        score+=22*min(cover.values())
                    if front[m[i]] not in board.walkable:
                        score-=8
            # 三精准的新增覆盖只计实际有输出窗口的人，蓝毒也必须打得到。
            hits=(precision&reached)|{i for i in precision if i not in priority and area[i]&(boss or contacts_area)}
            if mech and active.get("精准",0)>=2:
                # 即使腾位开聚合，仍要保住能持续打到首领的精准成员已有的攻层。
                direct_hits=sum("精准" in bonds[i] and bool(area[i]&boss) for i in damage)
                score+=min(24,layers.get("精准",0)*.12*direct_hits)
            if hits and cautious:
                value=sum(8+8*(i in primary) for i in hits)
                score+=min(38,value)*(1 if s["round"]==15 else .65 if late else .3)
            # 覆盖奖励独立于调和的盟约计数和休整末层数。
            if bards:
                bard_targets=[j for j in primary if (not moving or guard_at in area[j])
                              and any(m[j][0] in area[i] for i in bards)]
                score+=len(bard_targets)*(36 if late else 9)-len(primary)*(16 if late else 3)
            for i in binders:
                for j in chens:
                    point=stop_area or tips[m[i]]
                    if area[i]&point and not area[j]&point:
                        score-=80 if stop_area else 30
            if stop_area:
                for j in primary:
                    score+=threat[j]*(.45 if area[j]&stop_area else -.5)
            guards={m[i][0] for i in fronts if m[i][0] in board.walkable}
            # 即使已有其他前排接敌，镜匠等脚下普攻也不能靠围墙贡献阻挡或输出。
            stranded=[i for i in contact_fronts if m[i][0] in board.walls]
            score-=60*len(stranded)
            cleared=contacts(paths,at,effective,fronts)
            # 守护者即使站在墙上也能治疗、复制。将这些收益和能否在敌路拦截分开计算。
            saria_defense=[]
            for i in saria_guards:
                pos=m[i][0]
                entry=guard_map.get(pos)
                aimed=at.get(front[m[i]])
                paired=(i,aimed) in wind_links
                exposed_wind=bool(entry and paired and front[m[i]] in entry["incoming"])
                if entry:
                    score+=9+10*entry["share"]+(16 if paired else 0)
                    # 同样能复制时，避免把风絮摆在塞雷娅身前的来敌格。
                    if exposed_wind:
                        score-=12
                else:
                    score-=26 if cautious else 16
                if explain:
                    saria_defense.append(dict(uid=i,pos=pos,block=team_blocks[i] if entry else 0,
                        lanes=sorted(entry["lanes"]) if entry else [],
                        first=sorted(g for g,hit in cleared.items() if hit[0]==i),
                        wind=aimed if paired else None,windBeforeGuard=exposed_wind))
            gaps=[]
            stops={}
            exposed=[]
            enforce_lanes=not late or bool(leader and len(fronts)>=front_demand)
            for g,w in load.items():
                who=cleared.get(g)
                if not who or not who[2]:
                    gaps.append(g)
                    if who:
                        exposed.append([g,who[0]])
                    # 低权重分路也不能把首个接敌格交给后排。
                    if enforce_lanes:
                        score-=(140+85*w if who is None else 190+80*w)
                    else:
                        score-=18+24*w if who is None else 65
                else:
                    score+=w*(20+3*team_blocks[who[0]]-1.8*who[3])
                    # 两路在可部署前汇合，前期镜匠只有先接敌才能稳定触发狂躁损伤。
                    if board.key=="m05" and s["round"]<=5 and names[who[0]]=="镜匠":
                        score+=w*18
                if who:
                    stops[g]=tuple((s.get("stops") or {}).get(g,who[1]))
            if compare_blues and len(ids&gold_blues)>=2:
                for i in ids&gold_blues:
                    # 核对接敌格与射程，不能仅凭第二张金卡在场就预支输出。
                    covered_load=sum(w for g,w in load.items() if stops.get(g) in area[i])
                    score+=18*covered_load if covered_load else -24
            shared=len(cleared)>1 and len({v[0] for v in cleared.values()})==1
            if shared and len(fronts)>=2 and front_demand>=2:
                score-=125 if not late else 50
            reserve=None
            if rear_path:
                reserve=rear_guard(reversed(rear_path) if corners else rear_path,at,cleared,sturdy)
                # 优先保证两路前排。剩余生命很少时，再用独立阻挡和能覆盖末段的输出防漏。
                urgency=1 if s["life"]<=3 else .38
                if reserve and not gaps and (not shared or front_demand==1):
                    score+=urgency*(42+6*team_blocks[at[reserve]]+
                                    9*any(reserve in area[i] for i in med))
                elif not reserve:
                    score-=urgency*22
                rear_cover=sum(any(p in area[i] for p in rear_path) for i in damage if i!=at.get(reserve))
                score+=urgency*(min(2,rear_cover)*6 if rear_cover else -15)
            route_risks=set()
            for g,path in alt:
                first=next((at[p] for p in path[1:-1] if p in at and at[p] in effective),None)
                if first not in fronts:
                    route_risks.add(g)
                    score-=(36 if first is None else 65)/len(board.variants[g])
            if flights:
                cells=set().union(*(area[i] for i in air_dps))
                score+=sum(w*min(20,len(cells&track)*2) for track,w in flights)
                if air_only:
                    # 两个射手覆盖同一格仍是两个独立攻击来源，不能只看所有射程的并集。
                    score+=sum(w*min(5,len(area[i]&track)) for track,w in flights for i in air_dps)
                if air_only and not air_check:
                    # 黑云会让部分主力短时间无法输出。保留前段火力，同时为蓝门末段寻找独立射手。
                    for track,w in flights:
                        tail={p for p in track if 0<p[0]<=2 and 1<=p[1]<=2}
                        if tail:
                            cover=sum(bool(area[i]&tail) for i in air_dps)
                            score+=w*(10*min(2,cover) if cover else -20)
            lane_support=None
            if support_check:
                engaged={v[0] for v in cleared.values()}
                if explain:
                    bonus,lane_support=support_check.evaluate(m,area,at,True,engaged)
                    score+=bonus
                else:
                    score+=support_check.evaluate(m,area,at,engaged=engaged)
            if (flights and not late and (observed_air or
                    s.get("scouted")=="unresolved" and s["round"]<=4 and "飞行" in s.get("types",()))):
                # 逐航线相交。不能把 m05 的 (1,1) 当成所有地图的出口，也不能用地面火力抵消缺口。
                uncovered=sum(w for track,w in flights if not cells.intersection(track))
                score-=120*uncovered
                if explain:
                    lane_support=lane_support or {}
                    lane_support["uncertainAir"]=not observed_air
                    lane_support["flightPaths"]=[dict(shooters=sorted(i for i in air_dps if area[i]&track),
                                                      weight=round(w,4)) for track,w in flights]
            burn_count={}
            if burns:
                for lane,point in stops.items():
                    source=cleared[lane][0]
                    if source not in burns:
                        continue
                    info=burns[source]
                    # 同一前排守两路不重复计同一批灼燃。
                    burn_count[source]=info["localBursts"]
                    for ally in ids&blaze_ids:
                        if point in area[ally] and info["burns"]:
                            burn_count[ally]=max(burn_count.get(ally,0),info["burns"])
                if ids&blaze_ids and any(burns[i]["burns"] for i in ids&yu_ids if i in burn_count):
                    score+=8+min(12,3*max((burn_count.get(i,0) for i in ids&blaze_ids),default=0))
            slow_lanes={}
            if compare_slows:
                # 触礁作用于地面。只比较迎敌前的可选目标，不能把攻击范围当成常驻减速区。
                for g,w in load.items():
                    path=paths[g]
                    until=cleared[g][3] if g in cleared else len(path)-1
                    visible=set(path[1:until])-terrain.grass
                    if g in stops:
                        visible.add(stops[g])
                    covered=[i for i in alchemists if uses[i] and area[i]&visible]
                    if explain:
                        slow_lanes[g]=covered
                    if len(covered)>=2:
                        # 已有六伊的减速时边际收益较小。道中两张都能投到、并能兼顾叠层才有优势。
                        value=14 if active.get("伊比利亚",0)>=6 else 40
                        if not cautious and 3<=active.get("伊比利亚",0)<6:
                            # 仅给已覆盖地面路线的替代方案补回部分六人档控场收益。
                            value+=six_values["伊比利亚"]*(.55 if spare else .25)
                        score+=w*(value+4*sum(sorted((rank[i] for i in covered),reverse=True)[:2]))
            protected=set().union(*(area[i] for i in terrain.regen))
            care=[]
            if terrain.regen and (care_weight or explain):
                # 直接治疗与聚合相互独立。优先照顾接敌位和输出，医疗自身优先由另一来源交叉覆盖。
                bonus=0.
                for i in team:
                    p=m[i][0]
                    if p not in protected or (not explain and i not in care_targets):
                        continue
                    hps=sum(rate for j,rate in terrain.passive.items() if p in area[j])
                    if i in care_targets:
                        other=hps-(terrain.passive.get(i,0) if p in area[i] else 0)
                        weight=1.5 if i in fronts or i in primary or i in terrain.weak else 1
                        bonus+=weight*min(6,other/22)
                    if explain:
                        care.append(dict(uid=i,sources=sorted(j for j in terrain.regen if p in area[j]),
                                         hpPerSecond=round(hps,1),elementPerSecond=round(hps/2,1)))
                score+=care_weight*min(34,bonus)*(1+min(.3,care_gain/100))
            healed=(set().union(*(area[i] for i in med))-{m[i][0] for i in terrain.banned}) | protected
            shelter=[]
            if court_targets and priority and active.get("聚合",0)>=2 and med:
                score+=10
            if active.get("聚合",0)>=3 and (late or explain):
                shelter=[i for i in team if m[i][0] in protected]
                if late and court_targets and priority:
                    score+=(4 if fin else 2)*len(shelter)+12*sum(i in priority for i in shelter)
                if late and not survival:
                    score+=sum(1+2*(i in fronts or i in primary) for i in shelter)*(1 if s["round"]==14 else .45)
            if survival:
                rest_care=care_gain
                if care_gain and survival.shelter:
                    rest_care+=max((g.get("聚合",0) for (i,j),g in copied_effects.items()
                                    if j in wind_ids and at.get(front[m[i]])==j),default=0)
                score+=survival.score(m,area,at=at,rest_care=rest_care)
            stalls=support_stops(board,load,at,support,effective,damage,area)
            for g,_,_,covered in stalls:
                score-=load[g]*(6 if covered else 110)
            if terrain.enabled:
                score-=terrain.evaluate(at,area)
            # m10 的落点也是敌人可能被送到的位置。前置堵门后仍需守住通往蓝门的末段。
            if board.key=="m10" and (4,1) in blast and "下" in load and not late:
                tail=((4,1),(3,1),(2,1),(1,1))
                tail_tanks=[at[p] for p in tail if at.get(p) in fronts]
                score-=0 if tail_tanks else (54 if len(fronts)>=len(load) else 12)
                if len(fronts)>len(load) and load["下"]>=.40:
                    score+=13*min(2,len(tail_tanks))
                if not any((4,1) in area[i] or (3,1) in area[i] for i in damage):
                    score-=18
                if terrain.early and "下" in cleared:
                    guard,contact,_,_=cleared["下"]
                    if len(damage)>1 and not any(contact in area[j] for j in damage if j!=guard):
                        score-=36
                    if med and not any(m[guard][0] in area[h] for h in med):
                        score-=27
                    if tail_tanks:
                        score+=4*team_blocks[tail_tanks[0]]
            unhealed=[]
            miss=[]
            aura_miss=[]
            for i in out:
                p=m[i][0]
                coverage_weight=.25 if spare and i not in primary else 1
                covered=p in healed
                if not covered:
                    unhealed.append(i)
                    score-=(13 if late else 7) if i in fronts or late else 2
                target_box=(stop_area or contact) if (i in priority or fin and i in range_dps) and (stop_area or moving) else boss
                if target_box and i in fox:
                    # 狐火渺然期间停止普攻，技能覆盖另算，不和火陈等主输出抢近身格。
                    if not area[i]&target_box:
                        miss.append(i)
                elif target_box:
                    if area[i]&target_box:
                        score+=threat[i]*.45
                    else:
                        score-=threat[i]*.72
                        miss.append(i)
                else:
                    for g,w in load.items():
                        tiles=area[i]&board.lanes[g]
                        if terrain.grass:
                            tiles=tiles-terrain.grass
                        score+=coverage_weight*w*(min(5,len(tiles))*2+8*(stops.get(g) in area[i]))
                    if (not late and stops and (i in primary or names[i]=="陨星")
                            and not any(p in area[i] for p in stops.values())):
                        score-=26
                    if late:
                        score+=1.4*len(area[i]&{(x,y) for x in (5,6,7,8) for y in (1,2,3,4)})
                if factor and (i in range_dps or i in chens):
                    extra=min(12,poison_bonus.get(i,0)*6)
                    score_aura=i not in priority or (not spare and i in reached)
                    if any((max if layers.get("灵巧",0)>=40 else sum)(
                           (abs(p[0]-m[j][0][0]),abs(p[1]-m[j][0][1])))<=1 for j in auras):
                        if score_aura:
                            score+=coverage_weight*.15*min(factor,200)+extra
                    else:
                        aura_miss.append(i)
                        if score_aura:
                            score-=.1*min(factor,200)+extra
            finisher_scores={} if explain else None
            for i in reached:
                base,aura=priority[i]
                bonus=base+(0 if i in aura_miss else aura)
                if i in scoped and scope_center and scope_range(m[i][0],scope_center):
                    bonus+=base*.30
                score+=bonus
                if explain:
                    finisher_scores[i]=round(bonus,2)
            if late and out and med:
                # 一名主力和所有治疗同时被控的代价高于局部少覆盖一格。
                main=max(out,key=lambda j:float(units[j].get("currentAtk",threat[j])))
                close=sum(max(abs(m[main][0][k]-m[h][0][k]) for k in (0,1))<=1 for h in med)
                score-=8*close+18*(close==len(med))
            stack=0
            foresight=0
            pepper=[]
            archers=[]
            alchemy=[]
            pallas_links=[]
            caster_rows=[]
            redeploy=[]
            links=[]
            copies=[]
            extra_links=[]
            if s["round"]<=14 or support_amiya or any(names[i] in ("华法琳","塞雷娅","旅骨","霍尔海雅","砾") for i in team):
                sources=[make(m,i) for i in buffs]
                # 同一候选站位只估一次锤击窗口，给阿米娅和佩佩共用，避免按技能次数虚算眩晕。
                impacts={i:opportunities(board,load,ground,peps[i],i,m,area,
                                          damage,stops,guards,healed,approx) for i in peps if not late}
                seen=set()
                enhanced=set()
                aimed=defaultdict(set)
                if support_amiya:
                    for w in eligible_aim:
                        aimed[at.get(front[m[w]])].add(rank[w])
                for i in team:
                    name=names[i]
                    j=at.get((behind if name in ("佩佩","青枳") else front)[m[i]])
                    if i in eligible_aim and not late and (
                            j is None or not uses[j] or not stackable[j] or (j,rank[i]) in seen):
                        score-=14 if q.danger else 26
                    if (name=="华法琳" or i in support_amiya) and j is not None and stackable[j]:
                        usable=fast_casts[j] if j in fast_casts and j not in aura_miss else uses[j]
                        if j in on_hit and (j in casters or contacts_area or s.get("laneLoads") is not None) and not area[j]&(
                                contacts_area if j in air_dps else ground_area):
                            usable=0
                        if i in support_amiya:
                            if (j,rank[i]) in enhanced:
                                continue
                            enhanced.add((j,rank[i]))
                            context=q.ctx
                            if j in impacts:
                                opportunities_now=(s.get("events") or {}).get("stuns",impacts[j][0])
                                context=dict(context,stuns=opportunities_now)
                            add=amiya_extra(make(m,j),rank[i],usable,aimed[j],sources,context)
                            if court and add and j in center_ids and aimed[j]:
                                score+=court_scale*(10+3*len(aimed[j]))
                            if explain and add:
                                extra_links.append(dict(uid=i,target=j,warfarinRanks=sorted(aimed[j]),
                                                        gain={b:add for b in gain_tags[j]}))
                        else:
                            if (j,rank[i]) in seen:
                                continue
                            seen.add((j,rank[i]))
                            add=warfarin_gain(make(m,j),rank[i],usable,sources)
                            # 道中优先把输出盟约交给有攻击窗口的快技能。战斗收益仍单独计算。
                            if not late:
                                score+=min(10,add)*(.35+.24*len(gain_tags[j]&need)) if add else -10
                                if j in focus_qiu:
                                    score+=min(10,add)*(1.25 if not cautious else .45)
                            if explain and add:
                                links.append([i,j,add])
                        if court and add:
                            if j in center_ids:
                                # 每个真实受益的盟约单独计价。已封顶的辅助不会再拿一遍上限分。
                                score+=court_scale*(14+2*add*min(3,stackable[j])+3*(rank[j]-1))
                            elif not center_ids and "灵巧" in gain_tags[j] and i in eligible_aim:
                                score+=court_scale*min(22,3*add)
                        stack+=add*importance[j]
                        if "远见" in active and "远见" in bonds[j]:
                            foresight+=add
                    if name=="塞雷娅" and copied_effects.get((i,j)):
                        gains=copied_effects[i,j]
                        value=sum(gains.values())-(0 if cautious else .8*gains.get("聚合",0))
                        score+=value*(.6 if late else .45 if cautious else 1.15)
                        if explain:
                            copies.append([i,j,sum(gains.values())])
                    if name=="旅骨":
                        # 休整末分别按两位干员自己的售价和激活盟约结算。两张旅骨可指向同一格。
                        gain=Counter() if explain else None
                        for dst in (i,j):
                            if dst is None:
                                continue
                            per=rank[i]*sales[dst]
                            stack+=per*importance[dst]
                            if "远见" in gain_tags[dst]:
                                foresight+=per
                            if explain:
                                gain.update({b:per for b in gain_tags[dst]})
                        if explain:
                            alchemy.append(dict(uid=i,target=j,front=list(front[m[i]]),factor=rank[i],
                                                targetPrice=sales.get(j),restEnd=dict(gain)))
                    if name in ("空弦","渡桥","帕拉斯","青枳") and s["round"]<15:
                        per=rank[i]*LINK[name]
                        if name=="帕拉斯" and explain:
                            gain=Counter()
                            for dst in (i,j):
                                if dst is not None:
                                    gain.update({b:per for b in gain_tags[dst]})
                            pallas_links.append(dict(uid=i,target=j,nextRest=dict(gain)))
                        for dst in (i,j):
                            if dst is not None:
                                stack+=per*importance[dst]
                                if "远见" in active and "远见" in bonds[dst]:
                                    foresight+=per
                        if name=="空弦":
                            # 身前格独立结算，不能把无层数的独行/绝技当成有效目标。
                            target=gain_tags.get(j,set())
                            useful=bool(target)
                            reachable=not contacts_area or bool(area[i]&contacts_area)
                            if court and useful:
                                if not eligible_aim and "远见" in target:
                                    score+=court_scale*per*10
                                elif eligible_aim:
                                    goal=(q.court["transfer"] or {}).get("bond")
                                    if goal and goal in target:
                                        score+=court_scale*per*2
                                    elif target & {"奥术","谢拉格","维多利亚","灵巧","远见"}:
                                        score+=court_scale*per
                            if not late:
                                if any(gain_tags[k] for k in team if k!=i):
                                    score+=(5*min(2,len(target)) if useful else -9)
                                    score+=3*len(target & (need|{"精准","远见"}))
                                if not reachable:
                                    score-=32
                            if explain:
                                archers.append(dict(uid=i,target=j,each=per,canAttack=reachable,
                                                    own=sorted(gain_tags[i]),other=sorted(target),
                                                    front=list(front[m[i]]),wasted=not useful,
                                                    nextRest=dict(Counter({b:per for b in gain_tags[i]})+
                                                                  Counter({b:per for b in target}))))
                    if i in peps and not late:
                        events,unsafe,details=impacts[i]
                        lane=details["lane"]
                        contact=cleared.get(lane)
                        screen=(contact[0] if contact and contact[2] and contact[0]!=i
                                and stops.get(lane) in area[i] else None)
                        stuns=(s.get("events") or {}).get("stuns",events)
                        if court and j is not None and stuns>0 and not unsafe:
                            useful=gain_tags[j]&{"奇迹","灵巧","远见","奥术","谢拉格","维多利亚"}
                            score+=court_scale*min(9,stuns)*min(3,len(useful))
                        for dst in (i,j):
                            if dst is not None:
                                gain=capped(make(m,dst),9*rank[i],stuns*rank[i],sources)
                                stack+=gain*importance[dst]
                                if "远见" in active and "远见" in bonds[dst]:
                                    foresight+=gain
                        if not q.danger:
                            score+=min(events,stuns)*1.7-12*unsafe
                            if ground and load and not events:
                                score-=9
                            if events>0 and stuns>0:
                                # 同样能守住时，让前排把怪留在锤击范围里，给主输出留出延迟。
                                score+=5*(screen is not None)-min(14,8*details["earlyPressure"])
                                if j is not None:
                                    score+=2*stackable[j]
                        if explain:
                            details.update(uid=i,behind=j,screenedBy=screen,withRation=opening(units[i],field,active,True))
                            pepper.append(details)
                    if name in CAST:
                        inc,cap=CAST[name]
                        count=uses[i]
                        if i in casters:
                            # S1 自回自启，蓄好技力仍需实际命中才释放。按每张卡独立计算。
                            reachable=bool(area[i]&contacts_area)
                            if not reachable:
                                count=0
                                if not late and contacts_area:
                                    score-=24
                        gain=capped(make(m,i),inc*cap*rank[i],inc*rank[i]*count,sources)
                        stack+=gain*importance[i]
                        if explain and i in casters:
                            caster_rows.append(dict(uid=i,canAttack=reachable,castWindows=count,
                                                    gain={b:gain for b in gain_tags[i] if gain}))
                    if name=="砾":
                        inc,cap=DEPLOY[name]
                        gain=capped(make(m,i),inc*cap*rank[i],inc*rank[i]*trips[i],sources)
                        stack+=gain*importance[i]
                        if explain:
                            redeploy.append(dict(uid=i,deploys=trips[i],
                                                 gain={b:gain for b in gain_tags[i] if gain}))
                    if name in EVENT:
                        event,inc,cap=EVENT[name]
                        count=triggers(name,q.ctx)
                        if i in burn_count and (i in yu_ids or "bursts" not in q.ctx):
                            count=burn_count[i]
                        if name=="伺夜" and not (s.get("events") or {}).get("siracusaKills"):
                            if not any(area[i]&board.lanes[g] for g in load) and not flights:
                                count=0
                        stack+=capped(make(m,i),cap*rank[i],inc*rank[i]*count,sources)*importance[i]
                # 首领轮仍能在战斗中叠层。R14 还可为核心备战；R15 不预支下一次休整。
                weight=.10 if s["round"]==15 else .36 if late else .37 if cautious else 1.6 if spare else 1.
                score+=(min(105,stack)+.2*max(stack-105,0))*weight
            future=int(foresight) if s["round"]<15 else 0
            funds=2*((layers.get("远见",0)%10+future)//10)
            score+=(future*.6+funds*4)*(.3 if cautious else 1)
            if court and future:
                # 远见越早过档，可用的轮数越多。这笔钱不进入本轮钱包。
                vision=layers.get("远见",0)
                discounts=sum(vision<t<=vision+future for t in (80,150))
                score+=court_scale*(min(5,14-s["round"])*(funds+future*.35)+12*discounts)
                if any((j,1) in seen and (j,2) in seen for j in center_ids):
                    score+=16*court_scale
            edits=sum(start.get(i)!=v for i,v in m.items())
            # 转向要撤回再部署，轻微的评分差不值得搬动整队。濒危时仍以保命为先。
            score-=(3.0 if urgent else 5.0)*edits if support_check else .7*edits
            if explain:
                terrain_report=terrain.evaluate(at,area,True)
                wind=wind_settlement([make(m,i) for i in team],active,s.get("hires"))
                return dict(score=round(score,2),unblocked=gaps,unhealed=sorted(unhealed),
                            **({"victoria":luo_report} if layout else {}),
                            **({"reveal":reveal_cells} if reveal else {}),
                            laneSupport=lane_support,
                            sariaDefense=saria_defense,
                            rearGuard=dict(cells=rear_path,pos=reserve,cover=rear_cover) if rear_path else None,
                            chenLanes=windows,wallStranded=sorted(stranded),pallas=pallas_links,
                            bardTargets=sorted(bard_targets) if bards else [],
                            movingBoss=(dict(required=leader["blockRequired"],lane=leader["lane"],
                                        blocker=at.get(guard_at),estimatedContact=boss_point,
                                        guard=guard_at, fallback=list(fallback),
                                        fallbackHits={i:sum(p in area[i] for p in fallback) for i in sorted(priority)},
                                        scopePossible=sorted(i for i in reached if (i in scoped or i in scope_plan) and boss_point
                                                             and scope_range(m[i][0],boss_point))) if moving else None),
                            scopePossible=sorted(i for i in reached if (i in scoped or i in scope_plan)
                                                 and (scope_center or boss_point)
                                                 and scope_range(m[i][0], scope_center or boss_point)),
                            contacts=cleared,sharedGuard=shared,backlineFirst=exposed,routeRisks=sorted(route_risks),
                            archers=archers,alchemy=alchemy,slowLanes=slow_lanes,casters=caster_rows,redeploy=redeploy,
                            pepe=pepper,visionLayers=future,visionGold=funds,
                            regeneration=care,windCareLayers=care_gain,windSettlement=wind if wind_ids else None,
                            saleGrowth=sorted(ids&earners),reconstructions=recon,suzuran=suzuran,
                            yuBursts=burn_count,
                            yanShield=projection(m,True) if projection else None,
                            survival=survival.score(m,area,True,at,rest_care) if survival else None,
                            miss=sorted(miss),noAgility=sorted(aura_miss),warfarin=links,active=active,
                            copies=copies,copyLayers=[dict(uid=i,target=j,gain=copied_effects[i,j]) for i,j,_ in copies],
                            amiya=extra_links,precisionTargets=sorted(hits),sheltered=shelter,
                            finishers=[dict(uid=i,name=names[i],hit=i in reached,
                                            agile=bool(factor and i not in aura_miss),
                                            scope=bool(i in scoped and i in reached and scope_center and scope_range(m[i][0],scope_center)),
                                            score=finisher_scores.get(i,0))
                                       for i in sorted(priority)],
                            bluePoison=[dict(uid=i,attackBonus=v,precision=active.get("精准",0)>=3
                                             or "精准" in gain_tags[i],agile=bool(factor and i not in aura_miss),
                                             bossHit=i not in miss if boss else None) for i,v in poison_bonus.items()],
                            uncoveredStops=[g for g,_,_,ok in stalls if not ok],
                            terrain=terrain_report,
                            artilleryExposed=sorted(row["uid"] for row in terrain_report["exposed"] if row["artillery"]))
            if tight_turns:
                # 只影响搜索方向。完整评分在上面的 explain 分支返回，最终按实际步骤计费一次。
                score -= 14 * sum(m[i][1] != start[i][1] for i in ids if i in start)
            return score

        if _exact is not None:
            audit=quality(_exact,True)
            target=[make(_exact,i) for i in team]
            choices.append((audit["score"],audit,target,shortest(board,roster,target,limit)))
            continue
        poses={i:start[i] for i in team if i in start and start[i][0] in legal[i]}
        if not pinned<=poses.keys():
            continue
        for i in sorted(ids-poses.keys(),key=lambda i:len(legal[i])):
            empty=[p for p in legal[i] if p not in {v[0] for v in poses.values()}]
            if empty:
                poses[i]=(empty[0],units[i].get("facing") or "右")
        if len(poses)!=len(team):
            continue
        if (len(start)==size and len(ids-start.keys())==1 and (compare_winds or compare_shelter)):
            # 从现阵原格换入一人，保留已有部署和朝向。仅为新入场者选择方向。
            new=next(iter(ids-start.keys()))
            old=next(iter(start.keys()-ids))
            if start[old][0] in legal[new] and all(start[i][0] in legal[i] for i in ids-{new}):
                base={i:start[i] for i in team if i!=new}
                minimal=max(({**base,new:(start[old][0],f)} for f in DIRECTIONS),key=quality)
                trial=quality(minimal,True)
                direct=[make(minimal,k) for k in team]
                choices.append((trial["score"]-.5,trial,direct,shortest(board,roster,direct,limit)))
                if quality(minimal)>quality(poses):
                    poses=minimal
        if set(start)==ids and poses==start:
            before=quality(poses,True)
            choices.append((before["score"],before,[make(start,i) for i in team],[]))
            if support_check or (boss and board.key=="m05"):
                simple=list(short_moves(start,legal,pinned,units,quality))
                can_turn=len(roster)-len(start)+sum(isinstance(p,int) for p in summons.values())<RULES["maxDeck"]
                if air_check:
                    origin=simple[-1] if simple else start
                    simple.extend(cover_air_exit(origin,air_dps,pinned,legal,boxes,quality,can_turn))
                if can_turn:
                    simple.extend(aim_changes(start,damage-pinned,quality))
                if survival and survival.net:
                    for origin in (start, *simple):
                        repair=survival.web_repair(origin,boxes,legal,pinned,quality,can_turn)
                        if repair and repair not in simple:
                            simple.append(repair)
                for rotated in simple:
                    trial=quality(rotated,True)
                    target=[make(rotated,k) for k in team]
                    try:
                        steps=shortest(board,roster,target,limit)
                    except NoDirectRoute:
                        continue
                    choices.append((trial["score"]-.5*len(steps),trial,target,steps))
            # 从原阵额外保留一条只移动塞雷娅、风絮及其交换对象的解，避免全队重排丢掉安全的补位。
            def add_wind_guard(origin,minimum,protected):
                for i,j in wind_links:
                    candidates=((((x,y),direction),((x+dx,y+dy),origin[j][1]))
                                for x,y in guard_map for direction,(dx,dy) in DIRECTIONS.items())
                    best_link=None
                    for linked in place_pair(origin,i,j,candidates,legal,protected):
                        value=quality(linked)
                        if value<=minimum or best_link and value<=best_link[0]:
                            continue
                        trial=quality(linked,True)
                        if trial["unblocked"] or trial["backlineFirst"] or trial["terrain"]["unsafe"]:
                            continue
                        best_link=value,trial,linked
                    if best_link:
                        value,trial,linked=best_link
                        # 把腾出的格子也交给空弦比较。她既要面对有效目标，又要能攻击到敌人。
                        freed={p for p,_ in origin.values()}-{p for p,_ in linked.values()}
                        improved=None
                        for k in arch_ids:
                            if k in protected:
                                continue
                            for pos in sorted(freed):
                                if pos not in legal[k]:
                                    continue
                                for face in DIRECTIONS:
                                    alt_poses={**linked,k:(pos,face)}
                                    score=quality(alt_poses)
                                    if score<=value:
                                        continue
                                    check_alt=quality(alt_poses,True)
                                    if not (check_alt["unblocked"] or check_alt["backlineFirst"] or
                                            check_alt["terrain"]["unsafe"]):
                                        improved=score,check_alt,alt_poses
                                        value=score
                        if improved:
                            value,trial,linked=improved
                        target=[make(linked,k) for k in team]
                        try:
                            steps=shortest(board,roster,target,limit)
                        except NoDirectRoute:
                            continue
                        choices.append((value-.5*len(steps),trial,target,steps))
            add_wind_guard(start,before["score"],pinned)
            # 保留一条只让前排腾格的修复。全局局部搜索可能把华法琳挪走，
            # 或使重排后的风险升高，不能因此放弃原阵容也能做到的双辅助朝向。
            if not late and fox and focus_qiu:
                for target_id in sorted(focus_qiu):
                    if not any(j==target_id for _,j,_ in before["warfarin"]):
                        continue
                    for source in fox:
                        if any(row.get("uid")==source and row.get("target")==target_id for row in before["suzuran"]):
                            continue
                        best={}
                        for linked in front_link(start,source,target_id,legal,pinned):
                            trial=quality(linked,True)
                            if (trial["score"]<=before["score"] or trial["backlineFirst"] or trial["unblocked"]
                                    or trial["terrain"]["unsafe"] or trial["uncoveredStops"]
                                    or trial["warfarin"]!=before["warfarin"] or trial["copies"]!=before["copies"]):
                                continue
                            # 让位距离相同的方案只留最高分，两步之内的候选再走同一轮战力复核。
                            distance=sum(abs(start[i][0][a]-pos[a]) for i,(pos,_) in linked.items() for a in (0,1))
                            if distance not in best or trial["score"]>best[distance][0]["score"]:
                                best[distance]=trial,linked
                        for distance in sorted(best)[:2]:
                            trial,linked=best[distance]
                            target=[make(linked,k) for k in team]
                            try:
                                steps=shortest(board,roster,target,limit)
                            except NoDirectRoute:
                                continue
                            choices.append((trial["score"]-.5*len(steps),trial,target,steps))
                            # 同时保留双辅助对仇白的朝向，给塞雷娅和风絮再找一组能守路的相邻格。
                            add_wind_guard(linked,trial["score"],pinned|{source,target_id}|medics)
            # 首领轮先找一个不破坏原有安全阵形的最小改动。整队重排仍参与后面的快判。
            if (s["round"]==15 and boss and not before["unblocked"] and before["finishers"]
                    and not before["terrain"]["unsafe"] and not before["backlineFirst"]
                    and all(x["hit"] for x in before["finishers"])):
                for item in before["suzuran"]:
                    i=item["uid"]
                    if item.get("skill3Hit") is not False or i in pinned:
                        continue
                    a,d=start[i]
                    for j in sorted(ids-pinned-{i}):
                        b,e=start[j]
                        if b not in legal[i] or a not in legal[j] or not suzuran_covers(b,stop_area or boss):
                            continue
                        swap={**start,i:(b,d),j:(a,e)}
                        trial=quality(swap,True)
                        if (trial["score"]<=before["score"] or trial["unblocked"] or trial["backlineFirst"]
                                or trial["terrain"]["unsafe"] or trial["uncoveredStops"]
                                or any(not x["hit"] for x in trial["finishers"])
                                or any(x.get("skill3Hit") is False for x in trial["suzuran"])
                                or any(not set(trial[k])<=set(before[k]) for k in ("noAgility","miss","unhealed"))
                                or trial["copies"]!=before["copies"]
                                or sum(x[2] for x in trial["warfarin"])<sum(x[2] for x in before["warfarin"])
                                or (trial["survival"] or {}).get("flags")):
                            continue
                        target=[make(swap,k) for k in team]
                        try:
                            steps=shortest(board,roster,target,limit)
                        except NoDirectRoute:
                            continue
                        if len(steps)==1 and (not single_swap or trial["score"]>single_swap[1]["score"]):
                            single_swap=(trial["score"]-.5,trial,target,steps)
        if (yan_focus and not late and focus_qiu and medics&ids and len(ids&wind_ids)>=2
                and ids&chens_available and len(start)==size and set(start)&sarias):
            # 满整备区仍可原位替换。先保留高阶风絮与塞雷娅的朝向，联合部署新来的
            # 华法琳、仇白和另一位风絮，避免单人局部搜索被原有输出位挡住。
            from itertools import permutations
            arriving=sorted(ids-set(start))
            outgoing=sorted(set(start)-ids)
            if len(arriving)<=3 and all(start[i][0] in legal[i] for i in ids&set(start)):
                seed={i:start[i] for i in ids&set(start)}
                best_local=None
                for perm in permutations(outgoing):
                    if any(start[j][0] not in legal[i] for i,j in zip(arriving,perm)):
                        continue
                    option={**seed,**{i:(start[j][0],"右") for i,j in zip(arriving,perm)}}
                    for source in sorted(eligible_aim-pinned):
                        for dest in sorted(focus_qiu):
                            candidates_for_link=[*front_link(option,source,dest,legal,pinned)]
                            # 原先占据对位格的干员可以回填辅助腾出的合法空位。
                            pairs=((((x-dx,y-dy),f),((x,y),option[dest][1]))
                                   for x,y in legal[dest] for f,(dx,dy) in DIRECTIONS.items())
                            candidates_for_link.extend(place_pair(option,source,dest,pairs,legal,pinned))
                            for linked in candidates_for_link:
                                if any(k in start and v[1]!=start[k][1] for k,v in linked.items()):
                                    continue
                                current=quality(linked)
                                if not best_local or current>best_local[0]:
                                    best_local=current,linked
                if best_local:
                    current,linked=best_local
                    # 锁住已找到的辅助朝向，只让火力位在合法空格调整覆盖。
                    for j in sorted(ids&chens_available-pinned):
                        used={p for k,(p,_) in linked.items() if k!=j}
                        for p in legal[j]:
                            if p in used:
                                continue
                            for f in DIRECTIONS:
                                candidate={**linked,j:(p,f)}
                                adjusted=quality(candidate)
                                if adjusted>current:
                                    current,linked=adjusted,candidate
                    alternative=[make(linked,k) for k in team]
                    try:
                        path=shortest(board,roster,alternative,limit)
                    except NoDirectRoute:
                        path=None
                    if path is not None:
                        choices.append((current-.5*len(path),quality(linked,True),alternative,path))
                        if current>quality(poses):
                            poses=linked
        if not late or leader:
            seed=guard_seed(board,load,poses,fronts,pinned,legal,effective) if front_demand>=2 else None
            if seed and quality(seed)>quality(poses):
                poses=seed
            if chens and not late and board.key=="m12" and len(load)==2:
                seeds=confluence_seeds(board,load,poses,chens,fronts,pinned,legal,effective)
                poses=max([poses,*seeds],key=quality)
            if terrain.hazards and not late:
                safe={i:[p for p in legal[i] if i in pinned or p not in terrain.hazards] for i in team}
                seed=guard_seed(board,load,poses,fronts,pinned,safe,effective)
                if seed and quality(seed)>quality(poses):
                    poses=seed
        for iteration in range(passes):
            changed=False
            for i in sorted(ids-pinned,key=lambda j:(j not in fronts,j in med,team.index(j))):
                old=poses[i]
                taken={v[0] for j,v in poses.items() if i!=j}
                top=quality(poses)
                chosen=old
                for p in legal[i]:
                    if p in taken:
                        continue
                    for d in DIRECTIONS:
                        poses[i]=(p,d)
                        value=quality(poses)
                        if value>top+1e-6:
                            top,chosen=value,(p,d)
                poses[i]=chosen
                changed|=chosen!=old
            for i,j in combinations([i for i in team if i not in pinned],2):
                a,b=poses[i],poses[j]
                if b[0] not in legal[i] or a[0] not in legal[j]:
                    continue
                old=quality(poses)
                poses[i],poses[j]=(b[0],a[1]),(a[0],b[1])
                if quality(poses)<=old:
                    poses[i],poses[j]=a,b
                else:
                    changed=True
            if layout and layout.gains:
                linked=layout.paired(poses,legal,pinned,place_pair,quality)
                changed|=linked!=poses
                poses=linked
            # 同步试相邻干员的换格与转向。逐人挪动容易卡在“先挪谁都亏”的位置。
            if not late:
                for i in team:
                    if names[i] not in ("华法琳","空弦","佩佩","旅骨","阿米娅（医疗）","铃兰") or i in pinned:
                        continue
                    top=quality(poses)
                    best=poses
                    occupied={v[0]:j for j,v in poses.items()}
                    for j in team:
                        if i==j or not stackable[j] or (names[i]=="华法琳" and not uses[j]):
                            continue
                        if i in fox and j not in next_acquire:
                            continue
                        x,y=poses[j][0]
                        sign=1 if names[i]=="佩佩" else -1
                        for d,(dx,dy) in DIRECTIONS.items():
                            pos=x+sign*dx,y+sign*dy
                            if pos not in legal[i]:
                                continue
                            other=occupied.get(pos)
                            if other in pinned:
                                continue
                            altpos=poses.copy()
                            if other is not None and other!=i:
                                if poses[i][0] not in legal[other]:
                                    continue
                                altpos[other]=(poses[i][0],poses[other][1])
                            altpos[i]=(pos,d)
                            result=quality(altpos)
                            if result>top+1e-6:
                                top,best=result,altpos
                    changed|=poses!=best
                    poses=best
            # 单独挪华法琳或 Mon3tr 都可能损失收益。一起尝试让高频目标享受上限加成。
            if monsters and eligible_aim and not late:
                best,top=poses,quality(poses)
                for w in sorted(eligible_aim-pinned):
                    for j in team:
                        if j==w or uses[j]<=7 or not stackable[j]:
                            continue
                        x,y=poses[j][0]
                        for owner in monsters:
                            if owner in (w,j) or owner in pinned:
                                continue
                            options=((((x-dx,y-dy),d),(p,poses[owner][1]))
                                     for d,(dx,dy) in DIRECTIONS.items()
                                     for p in legal[owner] if max(abs(p[0]-x),abs(p[1]-y))==1)
                            for linked in place_pair(poses,w,owner,options,legal,pinned):
                                value=quality(linked)
                                if value>top+1e-6:
                                    best,top=linked,value
                changed|=best!=poses
                poses=best
            if not late and (copied_effects or wind_links or support_amiya or anchors and alchemists
                             or (fox or eligible_aim) and focus_qiu):
                best,top=poses,quality(poses)
                adjacent=[pair for pair,gains in copied_effects.items() if gains]
                adjacent.extend(pair for pair in wind_links if pair not in adjacent)
                adjacent.extend((i,j) for i in alchemists for j in anchors)
                adjacent.extend((i,j) for i in fox for j in sorted(focus_qiu))
                adjacent.extend((i,j) for i in sorted(eligible_aim) for j in sorted(focus_qiu) if uses[j])
                for i,j in adjacent:
                    # 塞雷娅和海沫仍要承担阻挡。允许两人一起换位，避免只移动前排造成漏路。
                    pairs=((((x,y),d),((x+dx,y+dy),poses[j][1]))
                           for x,y in legal[i] for d,(dx,dy) in DIRECTIONS.items())
                    for linked in place_pair(poses,i,j,pairs,legal,pinned):
                        value=quality(linked)
                        if value>top+1e-6:
                            best,top=linked,value
                for a in sorted(support_amiya|set(fox)):
                    if court and a in support_amiya and peps:
                        for j in sorted(peps):
                            for linked in front_link(poses,a,j,legal,pinned):
                                value=quality(linked)
                                if value>top+1e-6:
                                    best,top=linked,value
                    if a in fox:
                        for j in sorted(focus_qiu):
                            for linked in front_link(poses,a,j,legal,pinned):
                                value=quality(linked)
                                if value>top+1e-6:
                                    best,top=linked,value
                    for w in eligible_aim:
                        targets=(i for i in team if uses[i] and stackable[i] and
                                 (a in support_amiya or i in focus_qiu))
                        for linked in face_together(poses,a,w,targets,legal,pinned):
                            value=quality(linked)
                            if value>top+1e-6:
                                best,top=linked,value
                changed|=best!=poses
                poses=best
            if not late and (len(arch_ids)>1 or (anchors and len(alchemists)>1)):
                best,top=poses,quality(poses)
                for linked in paired_stacks(poses,arch_ids,alchemists,anchors,legal,pinned):
                    result=quality(linked)
                    if result>top+1e-6:
                        best,top=linked,result
                changed|=best!=poses
                poses=best
            if arch_ids and not late:
                for w in sorted(eligible_aim-pinned):
                    for i in arch_ids:
                        if i in pinned or not uses[i]:
                            continue
                        best,top=poses,quality(poses)
                        for linked in archer_links(poses,w,i,(j for j in team if gain_tags[j]),legal,pinned):
                            result=quality(linked)
                            if result>top+1e-6:
                                best,top=linked,result
                        changed|=best!=poses
                        poses=best
            if court and eligible_aim and (support_amiya or len(eligible_aim)>1):
                centers=(i for i in team if uses[i] and stackable[i] and i not in heal)
                # 原中心四周已经被辅助占满，直接互换两名输出的位置，避免逐步挪动失去原有连线。
                for a in sorted(center_ids-pinned):
                    at_now={v[0]:k for k,v in poses.items()}
                    aimed={at_now.get(front[poses[w]]) for w in eligible_aim|support_amiya}
                    for j in sorted(ids.intersection(aimed)-pinned-center_ids):
                        if poses[j][0] not in legal[a] or poses[a][0] not in legal[j]:
                            continue
                        swapped={**poses,a:poses[j],j:poses[a]}
                        if quality(swapped)>quality(poses) and courtyard_safe(quality(poses,True),quality(swapped,True)):
                            poses=swapped
                            changed=True
                best,top=poses,quality(poses)
                baseline=None
                for linked in courtyard_links(poses,eligible_aim,support_amiya,centers,rank,legal,pinned):
                    value=quality(linked)
                    if value>top+1e-6:
                        if baseline is None:
                            baseline=quality(poses,True)
                        if courtyard_safe(baseline,quality(linked,True)):
                            best,top=linked,value
                changed|=best!=poses
                poses=best
            if court and arch_ids and not medics:
                # 没华法琳时把另一远见作为休整目标。两人可以一起移到合法相邻格。
                for i in arch_ids:
                    for j in sorted(ids&vision_peers):
                        links=((((x,y),d),((x+dx,y+dy),poses[j][1])) for x,y in sorted(legal[i])
                               for d,(dx,dy) in DIRECTIONS.items())
                        trial=max(place_pair(poses,i,j,links,legal,pinned),key=quality,default=None)
                        if trial and quality(trial)>quality(poses) and courtyard_safe(quality(poses,True),quality(trial,True)):
                            poses=trial
                            changed=True
            # 炮区内的干员可能锁住医疗朝向。把该干员撤到安全空格与医疗转向一起比较。
            if blast and not late:
                for w in sorted(eligible_aim-pinned):
                    at={v[0]:k for k,v in poses.items()}
                    if at.get(front[poses[w]]) in team:
                        continue
                    best=poses
                    top=quality(poses)
                    for i in team:
                        if i in pinned or i==w or poses[i][0] not in blast:
                            continue
                        for p in legal[i]:
                            if p in at or p in blast:
                                continue
                            for d in DIRECTIONS:
                                j=at.get(front[poses[w][0],d])
                                if j is None or j==i or not uses[j] or not stackable[j]:
                                    continue
                                candidate=poses.copy()
                                candidate[i]=(p,poses[i][1])
                                candidate[w]=(poses[w][0],d)
                                result=quality(candidate)
                                if result>top+1e-6:
                                    best,top=candidate,result
                    changed|=best!=poses
                    poses=best
            if not changed:
                break
        result=quality(poses,True)
        if court and support_amiya and peps and load and _exact is None and s["round"]<=13:
            options=courtyard_relay(poses,start,arch_ids,eligible_aim,support_amiya,peps,rank,legal,pinned)
            relay=max(options,key=quality,default=None)
            if relay and relay!=poses:
                linked=quality(relay,True)
                aimed=[make(relay,k) for k in team]
                try:
                    path=shortest(board,roster,aimed,limit)
                except NoDirectRoute:
                    pass
                else:
                    choices.append((linked["score"]-.5*len(path),linked,aimed,path))
        if layout and layout.gains and not late:
            relay=layout.relay(poses,legal,pinned,fronts,guard_map,place_pair,quality)
            if relay:
                # 作为独立候选比较步数和战力，原阵仍参加最后的守路与风险核对。
                linked=quality(relay,True)
                if (set(linked["unblocked"])<=set(result["unblocked"])
                        and linked["terrain"]["unsafe"]<=result["terrain"]["unsafe"]
                        and (not result["victoria"]["agile"] or linked["victoria"]["agile"])):
                    aimed=[make(relay,k) for k in team]
                    try:
                        path=shortest(board,roster,aimed,limit)
                    except NoDirectRoute:
                        pass
                    else:
                        choices.append((linked["score"]-.5*len(path),linked,aimed,path))
        if (survival and survival.spikes and len(chens)>=2 and eligible_aim and boss
                and any(len(row["cores"])>=2 for row in result["survival"]["spikes"])):
            # 先找能同时命中、吃到灵巧的分散解，再修一名医疗的覆盖。旧解仍参与复核。
            options=split_finishers(poses,chens,eligible_aim,boss,boxes,legal,pinned)
            split=max(options,key=quality,default=None)
            if split:
                top=quality(split)
                improved=split
                occupied={p for p,_ in split.values()}
                for j in sorted(med-pinned-eligible_aim):
                    for p in legal[j]:
                        if p in occupied and p!=split[j][0]:
                            continue
                        for d in DIRECTIONS:
                            linked={**split,j:(p,d)}
                            v=quality(linked)
                            if v>top:
                                top,improved=v,linked
                trial=quality(improved,True)
                if (not trial["backlineFirst"] and not trial["unblocked"]
                        and all(row["hit"] and row["agile"] for row in trial["finishers"])
                        and set(trial["unhealed"])<=set(result["unhealed"])
                        and not any(row["allMedics"] for row in trial["survival"]["spikes"])):
                    option=[make(improved,k) for k in team]
                    try:
                        path=shortest(board,roster,option,limit)
                    except NoDirectRoute:
                        pass
                    else:
                        choices.append((trial["score"]-.5*len(path),trial,option,path))
        if survival and survival.aggro and survival.aggro.code=="boss_7" and med:
            targets=result["survival"]["aggro"].get("half",[])
            if (set(targets).intersection(result["survival"]["noHealing"])
                    or court_targets and len(set(result["survival"]["aggro"].get("columns", ()))) < 2):
                top=result["score"]
                for option in covered_pairs(poses,targets,med,pinned,legal,boxes):
                    value=quality(option)
                    if value>top+1e-6:
                        poses,top=option,value
                result=quality(poses,True)
        if fin and court_targets and s.get("remainingSeconds",99)>8:
            # 只动一人时经常无法同时满足射程和距离。以合法摆法为种子，仍按完整阵容比较。
            for gun in sorted(priority.keys() & (scoped | scope_plan)):
                seeds = {}
                for guard in sorted((heavy_guards & ids) - {gun}):
                    for trial in contact_pairs(poses, gun, guard, board.paths[leader["lane"]], legal, pinned, boxes):
                        value = quality(trial)
                        key = (guard, trial[guard][0])
                        if key not in seeds or value > seeds[key][0]:
                            seeds[key] = value, trial
                # 每个挡位仅取一个方案，最多为三个不同接敌点重排灵巧、治疗和脆弱。
                for (guard, _), (value, candidate) in nlargest(3, seeds.items(), key=lambda row: row[1][0]):
                    for i in sorted(ids - pinned - {guard, gun}, key=lambda k: (k not in auras, k in med, k)):
                        taken = {v[0] for j, v in candidate.items() if i != j}
                        chosen = candidate[i]
                        for p in legal[i]:
                            if p in taken:
                                continue
                            for direction in DIRECTIONS:
                                candidate[i] = p, direction
                                score = quality(candidate)
                                if score > value + 1e-6:
                                    value, chosen = score, (p, direction)
                        candidate[i] = chosen
                    report = quality(candidate, True)
                    if (gun in report["scopePossible"] and not report["backlineFirst"]
                            and gun in report["precisionTargets"]
                            and not report["unblocked"] and set(report["unhealed"]) <= set(result["unhealed"])):
                        alt_target = [make(candidate, i) for i in team]
                        try:
                            alt_steps = shortest(board, roster, alt_target, limit)
                        except NoDirectRoute:
                            continue
                        choices.append((report["score"]-.5*len(alt_steps), report, alt_target, alt_steps))
        target=[make(poses,i) for i in team]
        try:
            steps=shortest(board,roster,target,limit)
        except NoDirectRoute:
            # 一个候选无法按顺序调位，保留原阵和其余可执行候选。
            continue
        # 整备已满时无槽撤回转向。同一阵容另算保留在场者朝向的版本，
        # 实际换入者仍按目标方向部署。不能把没转成功的朝向写进结果。
        if (len(roster)-len(start)+sum(isinstance(p,int) for p in summons.values())>=RULES["maxDeck"]
                and any(t["op"]=="turn" for t in steps)):
            unchanged={t["uid"] for t in steps if t["op"]=="turn"}
            natural={k:(p,start[k][1] if k in unchanged else d) for k,(p,d) in poses.items()}
            original_target=[make(natural,k) for k in team]
            natural_result=quality(natural,True)
            natural_steps=shortest(board,roster,original_target,limit)
            choices.append((natural_result["score"]-.5*len(natural_steps),natural_result,
                            original_target,natural_steps))
        choices.append((result["score"]-.5*len(steps),result,target,steps))
        # 同名不同精锐不可直接互认。另试保留二者的原身份，重新计算伤害和救援范围。
        for step in steps:
            if step.get("otherName") != step["name"]:
                continue
            i,j=step["uid"],step["other"]
            if j not in poses or i in pinned or j in pinned:
                continue
            alternate={**poses,i:poses[j],j:poses[i]}
            alt_result=quality(alternate,True)
            alt_target=[make(alternate,k) for k in team]
            try:
                alt_steps=shortest(board,roster,alt_target,limit)
            except NoDirectRoute:
                continue
            choices.append((alt_result["score"]-.5*len(alt_steps),alt_result,alt_target,alt_steps))
    if not choices:
        raise ValueError("地图没有足够的合法空格，需复核固定位置")
    verified=[]
    if single_swap:
        choices.append(single_swap)
    # 旧阵型、固定站位、换位和精确试算均须过同一道门槛，不能靠战力分抵消。
    choices=[c for c in choices if c[1]["active"].get("炎",0)<6 or
             (c[1]["yanShield"] or {}).get("canBreak")]
    if not choices:
        raise ValueError("六炎无法确认击破碎铳之簧元素盾，需复核固定站位")
    if _exact is None:
        from stronghold.strategy.move_plan import mechanic_slot, reserve_last, space_ok
        reserved=sum(isinstance(p,int) for p in summons.values())+len(mechanic_slot(s))
        final=s["round"]==15
        if final:
            choices=[(v,a,t,reserve_last(board,roster,path)) for v,a,t,path in choices]
        # 有重构体待召回的只是阵容意图，召回后按实际落格重算执行顺序。
        feasible=[c for c in choices if space_ok(roster,c[3],reserved=reserved,
                  final=final and not any(r["status"]=="withdraw" for r in c[1]["reconstructions"]))]
        if feasible:
            choices=feasible
    if (corners or air_check or (boss and board.key=="m05") or (late and court_targets)) and _exact is None:
        # 大致等价的布局优先少动，首接敌与重排后的风险仍在最终核对中优先。
        step_cost=4 if urgent or late else 7
        def workload(steps):
            # 原地选向实际需要撤回、再部署。互换同名卡还要逐格辨认。
            return sum(1+(step["op"]=="turn")+5*(step.get("otherName")==step["name"]) for step in steps)
        choices=[(v-step_cost*workload(steps),a,t,steps) for v,a,t,steps in choices]
        if court_targets:
            # 相同射程和保命条件下优先能直接落地的方案。离场召回仍须独立核验。
            def reserve_cost(a):
                cost = 24 * any(row["status"] != "placed" for row in a["reconstructions"])
                aggro = (a.get("survival") or {}).get("aggro") or {}
                cols = aggro.get("columns", ())
                if len(cols) == 2 and cols[0] == cols[1]:
                    cost += step_cost   # 与安全分列相差一次调位以内时，优先分列
                return cost
            choices=[(v-reserve_cost(a),a,t,steps) for v,a,t,steps in choices]
    def web_risk(a):
        # 解茧优先级只在有网的首领上生效。保留核心得到治疗且能命中的方案。
        web=(a.get("survival") or {}).get("web")
        if not web:
            return (0,0,0)
        return (sum(not u["hit"] for u in a["finishers"]),
                sum(not u["rescuers"] for u in web if u["core"]),
                sum(not u["healed"] for u in web if u["core"]))
    for value,audit,target,steps in sorted(choices,key=lambda x:(-x[0],len(x[-1]))):
        by_id={u["uid"]:u for u in target}
        proposed=[by_id.get(i,dict(u,pos=None,deploy=False)) for i,u in units.items()]
        check,_=plan(dict(s,roster=proposed,active=audit["active"]),combat_only=True)
        risk=check["mass"].get("高危",0)
        verified.append((risk,value,audit,target,steps,check))
        if (not single_swap and not (court and amiyas and medics) and risk==0 and not audit['unblocked'] and not audit["terrain"]["unsafe"]
                and (not spare or surplus(check)) and not any(web_risk(audit))):
            break
    selected_risk,_,audit,target,steps,check=min(verified,key=lambda v:(
        len(v[2]["unblocked"]) if (not late or leader) and tank else 0,
        v[2]["terrain"]["unsafe"] if not late else 0,
        spare and not surplus(v[5]),v[0],web_risk(v[2]),
        bool(single_swap and v[0]==0 and v[2] is not single_swap[1]),-v[1],len(v[4])))
    # 中期快判的高危占比是候选波次的质量分布，并非本轮实际死亡概率。
    if (court and not urgent and not s.get("uncertain") and not spare
            and check["verdict"]!="高危" and _exact is None and not single_swap):
        current=next(row for row in verified if row[2] is audit)
        selected_risk,_,audit,target,steps,check=courtyard.prefer_stack(verified,current,reveal=reveal,
            healthy=s["life"]>10 and 8<=s["round"]<=13 and bool(amiyas and medics))
    # 仅健康、同风险档、守路和对空不退步时，在相邻预测区间比较第二位风絮。
    if (compare_winds and yan_focus and not late and not urgent and not s.get("uncertain")
            and check["verdict"]!="高危" and _exact is None and not single_swap):
        def yan_total(a):
            return (((a.get("windSettlement") or {}).get("total") or {}).get("炎",0))
        best=next(row for row in verified if row[2] is audit)
        low_risk=selected_risk
        base_gain=yan_total(audit)
        best_value=best[1]
        for row in verified:
            risk,value,trial,members,path,report=row
            extra=yan_total(trial)-base_gain
            if (extra<=0 or risk>low_risk+.08 or report["verdict"]!=check["verdict"]
                    or sum(u["name"]=="风絮" for u in members)<2 or trial["unblocked"]
                    or trial["backlineFirst"] or trial["uncoveredStops"] or trial["terrain"]["unsafe"]
                    or trial["routeRisks"] or any(not u["hit"] for u in trial["finishers"])
                    or audit["active"].get("灵巧",0)>=2 and trial["active"].get("灵巧",0)<2):
                continue
            air_now=(audit.get("laneSupport") or {}).get("air") or {}
            air_next=(trial.get("laneSupport") or {}).get("air") or {}
            if air_now.get("end") and not air_next.get("end"):
                continue
            # 层数可沿用至核心，封顶防止为了叠层撤掉大量有效战力。
            utility=value+min(36,extra*2.2)-100*max(0,risk-low_risk)
            if utility>best_value:
                best_value,best=utility,row
        selected_risk,_,audit,target,steps,check=best
    if (luo and luo.jessica and luo.saria and not late and not urgent and not s.get("uncertain")
            and check["verdict"]!="高危" and _exact is None and not single_swap):
        current=next(row for row in verified if row[2] is audit)
        selected_risk,_,audit,target,steps,check=victoria_formation.prefer_copy(verified,current,luo)
    # 保留被战力复核淘汰的最安全双辅助方案，只供复核，不能写进实际收益或操作序列。
    if dual_support and not any(row.get("target") in qius for row in audit["suzuran"]):
        for risk,_,alternative,_,actions,_ in sorted(verified,key=lambda v:(v[0],-v[1])):
            if (risk<=selected_risk or alternative["unblocked"] or alternative["backlineFirst"]
                    or alternative["terrain"]["unsafe"] or alternative["uncoveredStops"]):
                continue
            aimed={j for _,j,_ in alternative["warfarin"]}
            link=next((row for row in alternative["suzuran"] if row.get("target") in aimed&qius),None)
            if link:
                audit["supportAlternative"]=dict(**link,moves=len(actions),risk=risk,chosenRisk=selected_risk,
                                                reason="双辅助同朝仇白的估计高危占比更高，未计入本次收益")
                break
    flags=list(check.get("flags",[]))
    if audit["yanShield"]:
        flags.append("六炎预计能在首次末日布道前击破 SP14 元素盾，仅该分身失去护盾，铳本体减伤另算")
    elif q.active.get("炎",0)>=6 or size<max_team_size:
        flags.append("排阵避开六炎，保留叠层、辅助或有效输出位")
    if any(row["uid"] in backup for row in audit["finishers"]):
        flags.append("本阵由仇白承接输出，按火陈的一半估算终端站位价值，需核对实际射程")
    flags.extend(stacking_notes(s,target,audit["active"]))
    flags.extend(reconstruction.warnings(audit["reconstructions"]))
    if any(a.get("skill3Hit") is False for a in audit["suzuran"]):
        flags.append("铃兰三技能可能未覆盖首领，按横纵各三格近似")
    flags.extend(warnings(audit["terrain"]))
    if before and before["terrain"]["unsafe"]>audit["terrain"]["unsafe"]:
        flags.append(f"调位前有{before['terrain']['unsafe']}人处在危险地形，调位后{audit['terrain']['unsafe']}人")
    for archer in audit["archers"]:
        if archer["wasted"]:
            flags.append("空弦身前一格未叠到有效盟约，复核相邻目标和射程")
        if not archer["canAttack"]:
            flags.append("空弦未覆盖迎敌路径，无法稳定攻回")
    if any(not row["canAttack"] for row in audit["casters"]):
        flags.append("霍尔海雅未确认能打到敌人，不预支该卡开技叠层")
    if audit["redeploy"]:
        flags.append("砾按每张已提供的部署次数估算，默认只计首次。再次部署须另行核实费用、冷却和落位")
    if audit["unblocked"]:
        flags.append("缺少有效前排 " + "、".join(audit["unblocked"]))
        if court and (audit["warfarin"] or audit["amiya"]):
            flags.insert(0,"四合院先保 " + "、".join(audit["unblocked"]) + " 路，再保辅助连线")
    if audit["backlineFirst"]:
        flags.append("后排先接敌 " + "、".join(f"{g}路{names[i]}" for g,i in audit["backlineFirst"]))
    if audit["sharedGuard"] and front_demand>=2:
        flags.append("两路共用一名阻挡，复核并发接敌数")
    support_report=audit.get("laneSupport") or {}
    if any(not p["shooters"] for p in support_report.get("flightPaths",())):
        flags.append("实见空路缺少有效对空射线")
    if (air:=support_report.get("air")) and not air["end"]:
        flags.append("缺少覆盖蓝门末格的对空火力，检查最后两格射线")
    if (ground_report:=support_report.get("ground")) and known_ground:
        if not ground_report["bendFire"]:
            flags.append(f"上弯{ground_report['bend']}缺少侧面火力")
        if urgent and not ground_report["crossFire"]:
            flags.append(f"末段{ground_report['tail']}和迎敌格缺少连续补伤")
        if ground_report["rear"] and not ground_report["rearFire"]:
            flags.append(f"尾防{ground_report['rear']}迎敌格没有其他干员补伤")
    if audit["rearGuard"] and not audit["rearGuard"]["pos"]:
        flags.append("双路合流处缺少独立二挡，检查蓝门前补位和输出覆盖")
    if any(not row["block"] for row in audit["sariaDefense"]):
        flags.append("塞雷娅未处在本轮地面路径上，无法阻挡。核对能否与风絮一起移到接敌格或合流处")
    if audit["routeRisks"]:
        flags.append("等长岔路可能绕过前排 " + "、".join(audit["routeRisks"]))
    if audit["survival"]:
        flags.extend(audit["survival"]["flags"])
    for pep in audit["pepe"]:
        if pep["unsafe"] or pep["opportunities"]<1 or pep["earlyPressure"]>.8:
            flags.append("佩佩 "+pep["reason"])
    if moving:
        contact=audit["movingBoss"]["estimatedContact"]
        need="鳍需要前排接敌以解除减伤" if fin else f"矩兽过载需要阻挡{leader['blockRequired']}"
        flags.append(need+"，"+(f"按接敌格{contact}估算射程，位移后复核" if contact else "缺少可持续阻挡的前排"))
    elif late and not spec and not stop_area:
        flags.append("未指定首领判定框，需复核移动路线和射程")
    if any(not u.get("facing") for u in roster if u.get("pos")):
        flags.append("缺少原朝向，调位前核对")
    if court:
        audit["courtyard"]=courtyard.audit(q,target,audit)
        flags.extend(audit["courtyard"]["warnings"])
        if reveal and (audit["active"].get("奥术",0)<3 or not all(audit.get("reveal",{}).values())):
            flags.insert(0,"已确认隐匿波，复核三奥术与各路实际破隐范围")
        if not reveal and "隐匿" in s.get("types",()) and not known_ground:
            flags.append("本局可能出现隐匿波，敌情未确认，先预览再判断是否补三奥术")
    if luo:
        audit["gearPlan"]=victoria.gear_plan(s,target)
    expected=formation_key(s,target)
    verification=ready_check(s,s.get("expectedFormation"),load,spec)
    return dict(round=s["round"],units=[[u["uid"],u["name"],*u["pos"],u["facing"]] for u in target],
                expectedFormation=expected,verification=verification,
                steps=steps,moves=len(steps),before=before,after=audit,lanes=load,
                paths={g:board.paths[g] for g in load},airPaths=len(flights),
                currentCheck=forecast.get("supportCheck"),
                risk=[forecast["verdict"],check["verdict"]],flags=list(dict.fromkeys(flags)),
                teams=team_count,layouts=tested,ms=round((perf_counter()-t)*1000,1))


def _check_wave(s,result):
    """仅在预览、回合时限和部署信息齐全时试算。再按新阵容核对地形、朝向和移动路径。"""
    if (s["round"]>=14 or not s.get("groups") or not s.get("wave") or s.get("uncertain")
            or s.get("remainingSeconds",99)<12 or result["risk"][-1]=="宽裕"
            or not s.get("dangerTrials",48)):
        return result
    from stronghold.strategy.danger_lineup import refine_lineup
    start=perf_counter()
    # 个人模式普通波次的战斗时限，预览如有单独配置则优先采用。
    limit=s.get("combatTimeLimit",(45,45,55,55,55,70,85,85,95,95,115,115,115)[s["round"]-1])
    if isinstance(limit,dict):
        limit=limit.get(str(s["round"]))
    goals={i:([x,y],d) for i,n,x,y,d in result["units"]}
    team=[]
    for u in s["roster"]:
        pos,d=goals.get(u["uid"],(None,u.get("facing","右")))
        team.append(dict(u,pos=pos,facing=d,deploy=False))
    if (not isinstance(limit,(int,float)) or not 0<limit<=300
            or any(not {"elite","equipment"}<=u.keys() for u in team)
            or any(not {"gate","source","raw","first","spacing"}<=g.keys() for g in s["groups"])):
        return result
    board=Board(s["map"],s.get("closed",[]),s.get("opened",[]))
    sim=refine_lineup(dict(s,roster=team),board,planner.from_state(s),limit,
                      max_trials=min(64,s.get("dangerTrials",48)))
    final=sim.pop("roster")
    sim["applied"]=False
    if sim["changed"]:
        exact={u["uid"]:(tuple(u["pos"]),u["facing"]) for u in final if u.get("pos")}
        trial=formation_plan(s,_exact=exact)
        a,b=result["after"],trial["after"]
        if (b["terrain"]["unsafe"]<=a["terrain"]["unsafe"]
                and set(b["unblocked"])<=set(a["unblocked"])
                and not (trial["risk"][-1]=="高危" and result["risk"][-1]!="高危"
                         and sim["after"]["loss"]>=sim["before"]["loss"])):
            trial["ms"]=result["ms"]
            result=trial
            sim["applied"]=True
        else:
            sim["reason"]="复核地形、分路或战力风险未通过，保留原阵"
    result["ms"]=round(result["ms"]+1000*(perf_counter()-start),1)
    result["waveCheck"]=sim
    return result


def closing(s):
    """收尾只输出动作和主要风险。布局搜索不直接触碰游戏窗口。"""
    if not s.get("roster") or s.get("remainingSeconds")==0:
        return None
    quick=s.get("remainingSeconds",99)<=8
    try:
        result=formation_plan(s,width=2 if quick else 5,passes=1 if quick else 2)
    except (KeyError,ValueError,TypeError) as exc:
        return dict(review=str(exc))
    try:
        result=_check_wave(s,result)
    except (KeyError,ValueError,TypeError) as exc:
        result["waveCheck"]=dict(applied=False,reason="跳过战前复核，保留原阵。"+str(exc))
    return dict(units=result["units"],moves=result["moves"],steps=result["steps"],
                **({"waveCheck":result["waveCheck"]} if result.get("waveCheck") else {}),
                expectedFormation=result["expectedFormation"],verification=result["verification"],
                ms=result["ms"],flags=result["flags"],risk=result["risk"],
                **({"currentCheck":result["currentCheck"]} if result["currentCheck"] else {}),
                **{k:v for k,v in result["after"].items() if k not in ("score","active") and v})


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("snapshot",type=Path)
    cli.add_argument("--width",type=int,default=5)
    cli.add_argument("--passes",type=int,default=2)
    a=cli.parse_args()
    data=json.loads(a.snapshot.read_text(encoding="utf-8-sig"))
    print(json.dumps(formation_plan(data.get("state",data),width=a.width,passes=a.passes),ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
