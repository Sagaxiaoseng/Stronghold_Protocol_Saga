"""本地收尾排阵。全员组合初筛，分阵容搜索合法格、朝向、换位和操作数。"""
import argparse
from collections import Counter, defaultdict
from stronghold.core.routes import flight, contacts
from stronghold.combat.boss_survival import load_boss, Survival, defense, blocking, kit
from stronghold.strategy.pepe import pack, opening, opportunities
from stronghold.strategy.ratings import role as rating_role
from stronghold.strategy.operator_traits import triggers
from heapq import nlargest
from itertools import combinations
import json
from pathlib import Path
from time import perf_counter

from stronghold.core.board import Board, RULES, DIRECTIONS, blocker, is_healer, reach, role, panel, planner
from stronghold.combat.boss_position import encounter, hitbox, OUTPUTS, front_tip
from stronghold.strategy.position_guard import blast_zone, support_stops, formation_key, ready_check, guard_seed
from stronghold.strategy.opening_roster import SKIP
from stronghold.combat.estimate import cases, gate, plan
from stronghold.strategy.lineup_value import agility_bonus
from stronghold.strategy.move_plan import shortest
from stronghold.strategy.operator_traits import member_bonds, own_casts, CAP_SOURCES, CAST, EVENT, BONDS, warfarin_gain, capped, HIRES, END
from stronghold.strategy.ratings import Ratings, counts, activated, battle, THRESHOLDS, DECK, CORE


def wave(s):
    p=planner.Planner(s.get("mode","个人20"),types=s.get("types",[]),boss=s.get("boss",""),
                      hidden=s.get("hidden",""),players=s.get("players"))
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
    return ({g:v/total for g,v in loads.items() if v>0},
            encounter(s,opts) if s["round"]>=14 else None,load_boss(s,opts),
            pack(ground),[(k,v/air_total) for k,v in air.items()])


def rest_growth(names,rank,ids,have,hires):
    """比较道中保留休整末组件的确定收益。同名只取较高档，未知招募次数不补猜。"""
    gains=Counter()
    for i in ids:
        n=names[i]
        if n=="魔王":
            base=10
            targets=CORE
        elif n=="隐德来希":
            base=END[n]
            targets=("灵巧","不屈")
        elif n in ("风絮","夕") and hires is not None:
            base=2*min(hires,HIRES[n])
            targets=("炎","聚合") if n=="风絮" else ("炎","奥术")
        else:
            continue
        for bond in targets:
            if have.get(bond,0)>=THRESHOLDS[bond][0] and BONDS[bond]["canStack"]:
                gains[n,bond]=max(gains[n,bond],base*rank[i])
    return sum(gains.values())


def formation_plan(s,*,width=5,passes=2):
    t=perf_counter()
    if not 1<=width<=30 or not 1<=passes<=5:
        raise ValueError("搜索宽度 1–30，轮数 1–5")
    roster=[dict(u) for u in s["roster"]]
    if any(u.get("uid") is None or not u.get("name") or (u.get("deploy") and not u.get("pos")) for u in roster):
        raise ValueError("先确认场上和整备区的干员编号、名字及在场坐标")
    s=dict(s,roster=roster,active=activated(counts(roster)))
    if planner.personal_difficulty(s.get("actualDifficulty")):
        s["mode"]="个人20"
    forecast,_=plan(s,combat_only=True)
    board=Board(s["map"],s.get("closed",[]),s.get("opened",[]))
    q=Ratings(s,forecast)
    load,spec,leader,ground,flights=wave(s)
    boss=hitbox(*spec[:2]) if spec else set()
    late=s["round"]>=14
    def surplus(report):
        return (not late and s["life"]>3 and not s.get("uncertain") and report["verdict"]!="高危"
                and (report["verdict"]=="宽裕" or (s.get("confirmedSurplus") is True
                    and report["mass"].get("高危",0)<=forecast["mass"].get("高危",0))))
    spare=surplus(forecast)
    size_box=spec[1] if spec else s.get("bossSize",(3,5) if s.get("largeBoss") else (1,1))
    stop_area=(hitbox(s["bossStop"],size_box)
               if late and s.get("bossStop") is not None else set())
    blast=blast_zone(s,board)
    limit=s.get("maxBoard",RULES["maxBoard"])
    units={u["uid"]:u for u in roster}
    start={i:(tuple(u["pos"]),u.get("facing") or "右") for i,u in units.items() if u.get("pos")}
    keep={i for i in start if units[i].get("keep")}
    pinned={i for i in start if units[i].get("fixed")}
    keep.update(pinned)
    eligible=[i for i,u in units.items() if not u.get("benchOnly") and not u.get("unavailable")
              and (i in start or u["name"] not in SKIP)]
    size=min(limit,len(eligible))
    if not size:
        raise ValueError("尚无可部署干员")
    names={i:u["name"] for i,u in units.items()}
    bonds={i:set(member_bonds(u)) for i,u in units.items()}
    heal={i for i,u in units.items() if is_healer(u)}
    tank={i for i,u in units.items() if blocker(u) and blocking(u)>0}
    range_dps={i for i,u in units.items() if i not in heal and role(u)["position"]=="远程"}
    agile={i for i in units if "灵巧" in bonds[i]}
    current_uses={i:own_casts(u,q.ctx["waveSeconds"],q.active,q.layers) for i,u in units.items()}
    rank={i:2 if u.get("elite") else 1 for i,u in units.items()}
    power={i:battle(names[i],rank[i]==2,q.ctx["waveSeconds"],q.env,q.active,q.layers,
                    q.shortage,bonds=bonds[i])[0] for i in units}
    avoid={tuple(p) for p in s.get("avoidTiles",[])}
    legal={i:[p for p in sorted(board.grid) if board.legal(u,p) and p not in avoid] for i,u in units.items()}
    # 同名只点亮一次。整备区可计人数的盟约不会因换位丢失。
    tags={i:[(b,names[i]) for b in bonds[i] if b not in DECK] for i in units}
    layers=s.get("layers",{})
    need=set(q.focus.need)
    core_values={b:9+min(40,layers.get(b,0)*.22)+15*(b in need) for b in THRESHOLDS}
    def team_score(ids):
        ids=set(ids)
        if not keep<=ids or len({names[i] for i in ids if "独行" in bonds[i]})>1:
            return -1e6
        have=Counter(b for b,n in {item for i in ids for item in tags[i]})
        if have["调和"]:
            have.update(CORE)
        score=sum(.54*power[i]+6*(rank[i]-1)+2*(i in start) for i in ids)
        score+=sum(core_values[b] for b,k in have.items() if k>=THRESHOLDS[b][0])
        if have["精准"]>=3:
            score+=20
        if have["灵巧"]>=2:
            score+=min(45,layers.get("灵巧",0)*.2)
        if len(ids&tank)<min(len(tank),len(load)) and (not late or leader):
            score-=125
        if heal and not ids&heal and size>=3:
            score-=100 if late else 43
        if late and leader:
            if have["协防干员"]>=2:
                score+=52 if "add" in leader else 34
            if "add" in leader and ids&tank:
                score+=26
        if not late:
            # 空弦进休整时必定叠自身。远见在整备区即可点亮，但叠层需要本人上场。
            if q.active.get("远见",0)>=2:
                for i in ids:
                    if names[i]=="空弦":
                        score+=(9+4*rank[i])*(.45 if q.danger else 1)
            if not ground or not load:
                score-=sum(15 for i in ids if names[i]=="佩佩" and len(tank)>1)
            score+=min(32,sum(16*rank[i] for i in ids if names[i]=="华法琳")) if any(current_uses[j]>=5 for j in ids-heal) else 0
            score+=sum(5 for i in ids if names[i] in ("空弦","云迹","风絮","霍尔海雅"))
            if spare:
                score+=1.6*rest_growth(names,rank,ids,have,s.get("hires"))
                if {"仇白","华法琳","凛御银灰"}<={names[i] for i in ids}:
                    score+=14
        if ids&range_dps:
            score+=12
        return score
    team_count=0
    def candidates():
        nonlocal team_count
        for ids in combinations(eligible,size):
            team_count+=1
            value=team_score(ids)
            if value>-1e5:
                yield value,ids
    pool=nlargest(width,candidates(),key=lambda a:a[0])
    if not pool:
        raise ValueError("没有可用组合，请检查固定站位和独行约束")
    if len(start)==size and set(start)<=set(eligible) and not any(set(v)==set(start) for _,v in pool):
        pool.append((team_score(start),tuple(start)))
    tested=0
    choices=[]
    before=None
    for preliminary,team in pool:
        ids=set(team)
        out=ids-heal
        med=ids&heal
        fronts=ids&tank
        auras=ids&agile
        bards=[i for i in team if names[i]=="魔王"]
        support=med|set(bards)
        damage=ids-support
        binders=[i for i in team if names[i]=="仇白" and late and s.get("bossBindable") is not False]
        chens=[i for i in team if names[i]=="赤刃明霄陈"]
        tips={}
        primary=[j for j in team if names[j] in OUTPUTS or units[j].get("primary")]
        buffs=[i for i in team if names[i] in CAP_SOURCES]
        active=activated(counts([dict(u,pos=None,deploy=i in ids) for i,u in units.items()]))
        uses={i:own_casts(units[i],q.ctx["waveSeconds"],active,layers) for i in team}
        stackable={i:sum(BONDS[b]["canStack"] for b in bonds[i] if b in active) for i in team}
        factor=agility_bonus(active,layers)
        def make(poses,i):
            return dict(units[i],pos=list(poses[i][0]),facing=poses[i][1])
        threat={i:battle(names[i],rank[i]==2,q.ctx["waveSeconds"],q.env,active,layers,
                         q.shortage,bonds=bonds[i])[0] for i in team}
        survival=Survival(leader,board,{i:units[i] for i in team},active) if leader else None
        peps={}
        paths={g:board.paths[g] for g in load}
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
        disable_heal={i for i in team if "虹彩活血饮料" in kit(units[i])}
        team_blocks={i:blocking(units[i]) for i in team}
        effective={i for i in team if team_blocks[i]>0}
        eligible_aim={i for i in team if names[i]=="华法琳"
                      and any(uses[j] and stackable[j] for j in ids-{i})}
        common=preliminary+.5*sum(threat[i]-power[i] for i in team)
        # 预计算所有可用格和朝向的攻击范围、身前格及身后格。
        boxes={}
        front={}
        behind={}
        for i in team:
            for pos in legal[i]:
                for d,(dx,dy) in DIRECTIONS.items():
                    boxes[i,(pos,d)]=reach(dict(units[i],facing=d),pos)
                    if i in binders and chens and not stop_area:
                        tips[pos,d]=hitbox(front_tip(pos,d,boxes[i,(pos,d)]),size_box)
                    front[pos,d]=(pos[0]+dx,pos[1]+dy)
                    behind[pos,d]=(pos[0]-dx,pos[1]-dy)
        def quality(m,explain=False):
            nonlocal tested
            tested+=1
            at={v[0]:i for i,v in m.items()}
            area={i:boxes[i,m[i]] for i in team}
            score=common
            # 攻回干员必须能打到接敌前的路径，不能对着无怪方向虚算整轮开技。
            contacts_area=set(boss)
            if any(names[i]=="空弦" for i in team):
                for g in load:
                    path=board.paths[g]
                    for point in path[1:-1]:
                        contacts_area.add(point)
                        if at.get(point) in effective:
                            break
                for track,_ in flights:
                    contacts_area.update(track)
            # 覆盖奖励独立于调和的盟约计数和休整末层数。
            if bards:
                covered=sum(any(m[j][0] in area[i] for i in bards) for j in primary)
                score+=covered*(36 if late else 9)-len(primary)*(16 if late else 3)
            for i in binders:
                for j in chens:
                    point=stop_area or tips[m[i]]
                    if area[i]&point and not area[j]&point:
                        score-=80 if stop_area else 30
            if stop_area:
                for j in primary:
                    score+=threat[j]*(.45 if area[j]&stop_area else -.5)
            guards={m[i][0] for i in fronts}
            cleared=contacts(paths,at,effective,fronts)
            gaps=[]
            stops={}
            exposed=[]
            enforce_lanes=not late or bool(leader and len(fronts)>=len(load))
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
                if who:
                    stops[g]=tuple((s.get("stops") or {}).get(g,who[1]))
            shared=len(cleared)>1 and len({v[0] for v in cleared.values()})==1
            if shared and len(fronts)>=2:
                score-=125 if not late else 50
            route_risks=set()
            for g,path in alt:
                first=next((at[p] for p in path[1:-1] if p in at and at[p] in effective),None)
                if first not in fronts:
                    route_risks.add(g)
                    score-=(36 if first is None else 65)/len(board.variants[g])
            if flights:
                cells=set().union(*(area[i] for i in air_dps))
                score+=sum(w*min(20,len(cells&track)*2) for track,w in flights)
            healed=set().union(*(area[i] for i in med))-{m[i][0] for i in disable_heal}
            if survival:
                score+=survival.score(m,area)
            stalls=support_stops(board,load,at,support,effective,damage,area)
            for g,_,_,covered in stalls:
                score-=load[g]*(6 if covered else 110)
            for p in blast & at.keys():
                score-=3 if p in healed else 65
            unhealed=[]
            miss=[]
            aura_miss=[]
            for i in out:
                p=m[i][0]
                covered=p in healed
                if not covered:
                    unhealed.append(i)
                    score-=(13 if late else 7) if i in fronts or late else 2
                if board.grid[p]=="!" and not covered:
                    score-=55
                if boss:
                    if area[i]&boss:
                        score+=threat[i]*.45
                    else:
                        score-=threat[i]*.72
                        miss.append(i)
                else:
                    for g,w in load.items():
                        score+=w*(min(5,len(area[i]&board.lanes[g]))*2+8*(stops.get(g) in area[i]))
                    if (not late and stops and (i in primary or names[i]=="陨星")
                            and not any(p in area[i] for p in stops.values())):
                        score-=26
                    if late:
                        score+=1.4*len(area[i]&{(x,y) for x in (5,6,7,8) for y in (1,2,3,4)})
                if factor and i in range_dps:
                    if any((max if layers.get("灵巧",0)>=40 else sum)(
                           (abs(p[0]-m[j][0][0]),abs(p[1]-m[j][0][1])))<=1 for j in auras):
                        score+=.15*min(factor,200)
                    else:
                        aura_miss.append(i)
                        score-=.1*min(factor,200)
            if late and out and med:
                # 一名主力和所有治疗同时被控的代价高于局部少覆盖一格。
                main=max(out,key=lambda j:float(units[j].get("currentAtk",threat[j])))
                close=sum(max(abs(m[main][0][k]-m[h][0][k]) for k in (0,1))<=1 for h in med)
                score-=8*close+18*(close==len(med))
            stack=0
            foresight=0
            pepper=[]
            archers=[]
            links=[]
            copies=[]
            if s["round"]<=14 or any(names[i] in ("华法琳","塞雷娅") for i in team):
                sources=[make(m,i) for i in buffs]
                seen=set()
                for i in team:
                    name=names[i]
                    j=at.get((behind if name in ("佩佩","青枳") else front)[m[i]])
                    if i in eligible_aim and not late and (
                            j is None or not uses[j] or not stackable[j] or (j,rank[i]) in seen):
                        score-=14 if q.danger else 26
                    if name=="华法琳" and j is not None and (j,rank[i]) not in seen:
                        seen.add((j,rank[i]))
                        usable=uses[j]
                        if names[j]=="空弦" and contacts_area and not area[j]&contacts_area:
                            usable=0
                        add=warfarin_gain(make(m,j),rank[i],usable,sources)
                        benefit=add*stackable[j]
                        stack+=benefit
                        if "远见" in active and "远见" in bonds[j]:
                            foresight+=add
                        if explain and benefit:
                            links.append([i,j,add])
                    if name=="塞雷娅" and j is not None and names[j] in ("风絮","夕"):
                        src=names[j]
                        targets=sum(b in active for b in (("炎","聚合") if src=="风絮" else ("炎","奥术")))
                        copied=2*rank[j]*min(s.get("hires") or 0,HIRES[src])*targets
                        if copied:
                            score+=copied*(.6 if late else 1.15)
                            if explain:
                                copies.append([i,j,copied])
                    if name in ("空弦","渡桥","帕拉斯","青枳") and s["round"]<15:
                        per=rank[i]*{"空弦":3,"渡桥":2,"帕拉斯":9,"青枳":3}[name]
                        for dst in (i,j):
                            if dst is not None:
                                stack+=per*stackable[dst]
                                if "远见" in active and "远见" in bonds[dst]:
                                    foresight+=per
                        if explain and name=="空弦":
                            archers.append(dict(uid=i,target=j,each=per,
                                                own=sorted(bonds[i]&active.keys()),
                                                other=sorted(bonds[j]&active.keys()) if j is not None else []))
                    if i in peps and not late:
                        events,unsafe,details=opportunities(board,load,ground,peps[i],i,m,area,
                            damage,stops,guards,healed,approx)
                        lane=details["lane"]
                        contact=cleared.get(lane)
                        screen=(contact[0] if contact and contact[2] and contact[0]!=i
                                and stops.get(lane) in area[i] else None)
                        stuns=(s.get("events") or {}).get("stuns",events)
                        for dst in (i,j):
                            if dst is not None:
                                gain=capped(make(m,dst),9*rank[i],stuns*rank[i],sources)
                                stack+=gain*stackable[dst]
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
                        stack+=capped(make(m,i),inc*cap*rank[i],inc*rank[i]*uses[i],sources)*stackable[i]
                    if name in EVENT:
                        event,inc,cap=EVENT[name]
                        count=triggers(name,q.ctx)
                        if name=="伺夜" and not (s.get("events") or {}).get("siracusaKills"):
                            if not any(area[i]&board.lanes[g] for g in load) and not flights:
                                count=0
                        stack+=capped(make(m,i),cap*rank[i],inc*rank[i]*count,sources)*stackable[i]
                # 首领轮仍能在战斗中叠层。R14 还可为核心备战；R15 不预支下一次休整。
                weight=.10 if s["round"]==15 else .36 if late else .37 if q.danger else 1.
                score+=(min(105,stack)+.2*max(stack-105,0))*weight
            future=int(foresight) if s["round"]<15 else 0
            funds=2*((layers.get("远见",0)%10+future)//10)
            score+=(future*.6+funds*4)*(.3 if q.danger or late else 1)
            edits=sum(start.get(i)!=v for i,v in m.items())
            score-=.7*edits
            if explain:
                return dict(score=round(score,2),unblocked=gaps,unhealed=sorted(unhealed),
                            contacts=cleared,sharedGuard=shared,backlineFirst=exposed,routeRisks=sorted(route_risks),
                            archers=archers,pepe=pepper,visionLayers=future,visionGold=funds,
                            survival=survival.score(m,area,True) if survival else None,
                            miss=sorted(miss),noAgility=sorted(aura_miss),warfarin=links,active=active,
                            copies=copies,uncoveredStops=[g for g,_,_,ok in stalls if not ok],
                            artilleryExposed=sorted(at[p] for p in (blast & at.keys())-healed))
            return score

        poses={i:start[i] for i in team if i in start and start[i][0] in legal[i]}
        if not pinned<=poses.keys():
            continue
        for i in sorted(ids-poses.keys(),key=lambda i:len(legal[i])):
            empty=[p for p in legal[i] if p not in {v[0] for v in poses.values()}]
            if empty:
                poses[i]=(empty[0],units[i].get("facing") or "右")
        if len(poses)!=size:
            continue
        if set(start)==ids and poses==start:
            before=quality(poses,True)
            choices.append((before["score"],before,[make(start,i) for i in team],[]))
        if not late or leader:
            seed=guard_seed(board,load,poses,fronts,pinned,legal,effective)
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
            # 同步试相邻干员的换格与转向。逐人挪动容易卡在“先挪谁都亏”的位置。
            if not late:
                for i in team:
                    if names[i] not in ("华法琳","空弦","佩佩") or i in pinned:
                        continue
                    top=quality(poses)
                    best=poses
                    occupied={v[0]:j for j,v in poses.items()}
                    for j in team:
                        if i==j or not stackable[j] or (names[i]=="华法琳" and not uses[j]):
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
        target=[make(poses,i) for i in team]
        steps=shortest(board,roster,target,limit)
        choices.append((result["score"]-.5*len(steps),result,target,steps))
    if not choices:
        raise ValueError("地图没有足够的合法空格，需复核固定位置")
    verified=[]
    for value,audit,target,steps in sorted(choices,key=lambda x:(-x[0],len(x[-1]))):
        by_id={u["uid"]:u for u in target}
        proposed=[by_id.get(i,dict(u,pos=None,deploy=False)) for i,u in units.items()]
        check,_=plan(dict(s,roster=proposed,active=audit["active"]),combat_only=True)
        risk=check["mass"].get("高危",0)
        verified.append((risk,value,audit,target,steps,check))
        if risk==0 and not audit['unblocked'] and (not spare or surplus(check)):
            break
    _,_,audit,target,steps,check=min(verified,key=lambda v:(
        len(v[2]["unblocked"]) if (not late or leader) and tank else 0,
        spare and not surplus(v[5]),v[0],-v[1],len(v[4])))
    flags=list(check.get("flags",[]))
    if audit["unblocked"]:
        flags.append("缺少有效前排 " + "、".join(audit["unblocked"]))
    if audit["backlineFirst"]:
        flags.append("后排先接敌 " + "、".join(f"{g}路{names[i]}" for g,i in audit["backlineFirst"]))
    if audit["sharedGuard"]:
        flags.append("两路共用一名阻挡，复核并发接敌数")
    if audit["routeRisks"]:
        flags.append("等长岔路可能绕过前排 " + "、".join(audit["routeRisks"]))
    if audit["survival"]:
        flags.extend(audit["survival"]["flags"])
    for pep in audit["pepe"]:
        if pep["unsafe"] or pep["opportunities"]<1 or pep["earlyPressure"]>.8:
            flags.append("佩佩 "+pep["reason"])
    if late and not spec:
        flags.append("未指定首领判定框，需复核移动路线和射程")
    if any(not u.get("facing") for u in roster if u.get("pos")):
        flags.append("缺少原朝向，调位前核对")
    expected=formation_key(s,target)
    verification=ready_check(s,s.get("expectedFormation"),load,spec)
    return dict(round=s["round"],units=[[u["uid"],u["name"],*u["pos"],u["facing"]] for u in target],
                expectedFormation=expected,verification=verification,
                steps=steps,moves=len(steps),before=before,after=audit,lanes=load,
                paths={g:board.paths[g] for g in load},airPaths=len(flights),
                currentCheck=forecast.get("supportCheck"),
                risk=[forecast["verdict"],check["verdict"]],flags=list(dict.fromkeys(flags)),
                teams=team_count,layouts=tested,ms=round((perf_counter()-t)*1000,1))


def closing(s):
    """收尾只输出动作和主要风险。布局搜索不直接触碰游戏窗口。"""
    if not s.get("roster") or s.get("remainingSeconds")==0:
        return None
    quick=s.get("remainingSeconds",99)<=8
    try:
        result=formation_plan(s,width=2 if quick else 5,passes=1 if quick else 2)
    except (KeyError,ValueError,TypeError) as exc:
        return dict(review=str(exc))
    return dict(units=result["units"],moves=result["moves"],steps=result["steps"],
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
