"""本地收尾排阵。全员组合初筛，分阵容搜索合法格、朝向、换位和操作数。"""
import argparse
from collections import Counter, defaultdict
from stronghold.core.routes import flight, contacts
from stronghold.core.terrain import Terrain, warnings, can_receive
from stronghold.combat.boss_survival import load_boss, Survival, defense, blocking, kit
from stronghold.strategy.pepe import pack, opening, opportunities
from stronghold.strategy.ratings import role as rating_role
from stronghold.strategy.operator_traits import DEPLOY, deployment_count, trait_sale, triggers
from heapq import nlargest
from itertools import combinations, permutations
import json
from pathlib import Path
from time import perf_counter

from stronghold.core.board import Board, RULES, DIRECTIONS, blocker, is_healer, reach, role, panel, planner
from stronghold.combat.boss_position import encounter, hitbox, OUTPUTS, front_tip, scope_range
from stronghold.strategy.position_guard import blast_zone, support_stops, formation_key, ready_check, guard_seed
from stronghold.strategy.position_guard import ground_windows, confluence_seeds
from stronghold.strategy.opening_roster import SKIP
from stronghold.combat.estimate import cases, gate, plan
from stronghold.strategy.lineup_value import agility_bonus, blue_poison_bonus
from stronghold.strategy.finishers import BLAZE, BRANCHES, CHEN, MAGE, SWIFT_TARGET, main_plan
from stronghold.strategy import yu
from stronghold.combat.boss_aggro import covered_pairs
from stronghold.strategy.move_plan import shortest
from stronghold.strategy.operator_traits import member_bonds, own_casts, CAP_SOURCES, CAST, EVENT, BONDS, warfarin_gain, amiya_extra, capped, HIRES, END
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
    """比较道中保留休整末组件的确定收益。同名只取较高档，未知招募次数不补猜。"""
    gains=Counter()
    for i in ids:
        n=names[i]
        base,targets=rest_effect(n,hires,bonds[i] if bonds else ("灵巧","不屈"))
        for bond in targets:
            if have.get(bond,0)>=THRESHOLDS[bond][0] and BONDS[bond]["canStack"]:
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


def six_bonus(bond,layers):
    """仅用于排阵筛选。六伊增加持续伤害和控场，炎、谢拉格通常不值得为第六人腾位。"""
    if bond=="伊比利亚":
        return 78+min(25,layers*.2)
    if bond in ("炎","谢拉格"):
        return 5
    return 40+min(20,layers*.2)


MAGES={name:home for home,(name,_) in BRANCHES.items()}
FINISHERS=set(MAGES)|{CHEN,BLAZE}


def finisher_value(name,bonds,have,layers,route,cautious):
    """返回命中和额外灵巧覆盖的选位分。人数取候选队伍，层数沿用本局，不改战斗面板。"""
    if name==BLAZE:
        # 200 是这套打法的成型目标，迅捷的实际回技机制没有 200 档。
        ready=have.get("炎",0)>=3 and have.get("迅捷",0)>=2 and layers.get("迅捷",0)>=SWIFT_TARGET
        return (42+8*(route=="炎迅捷") if ready else 0),0
    agile=have.get("灵巧",0)>=2
    aura=8+min(14,layers.get("灵巧",0)*.1) if agile else 0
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
    scope_center=s.get("bossStop") or (spec[0] if spec else None)
    scoped={i for i,u in units.items() if late and scope_center and u["name"]==CHEN
            and "精准狙击镜" in kit(u)}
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
    mech=bool(leader and "add" in leader)
    regen_fronts={i for i in tank if not can_receive(units[i])}
    range_dps={i for i,u in units.items() if i not in heal and role(u)["position"]=="远程"}
    agile={i for i in units if "灵巧" in bonds[i]}
    current_uses={i:own_casts(u,q.ctx["waveSeconds"],q.active,q.layers) for i,u in units.items()}
    rank={i:2 if u.get("elite") else 1 for i,u in units.items()}
    sales={i:trait_sale(u) for i,u in units.items()}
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
    finishers={i for i,n in names.items() if n in FINISHERS}
    # 宽裕局保住休整末的叠层位，终端提前上场只看原有基础战力。
    finisher_weight=1 if late else 0 if spare else .65
    # 已确定终端且能上场时，跨路线的强卡仍有面板收益，不再叠加一整套主核分。
    order=[n for n in preferred if any(names[i]==n for i in eligible)]
    scale={i:finisher_weight*(1 if not order or names[i]==order[0] else
                             .8 if names[i] in order else .25) for i in finishers}
    def priorities(ids,have):
        result={}
        for i in ids&finishers:
            base,aura=finisher_value(names[i],bonds[i],have,layers,route,cautious)
            result[i]=(base*scale[i],aura*scale[i])
        return result
    # 已确认有余力时，普通输出位的面板、覆盖分都降权，最终仍需候选阵容通过同一轮快判。
    fight_weight=.18 if spare else .54
    if not cautious:
        core_values["聚合"]*=.2
    poison={i for i in units if names[i]=="蓝毒"}
    non_precision={i for i in range_dps if "精准" not in bonds[i]}
    care_ids={i for i in eligible if "聚合" in bonds[i]}
    wind_ids={i for i in care_ids if names[i]=="风絮"}
    # 风絮同一轮既能叠炎又能叠聚合。双路承压、元素波和低生命优先保留能实际补治疗的方案。
    care_pressure=cautious or len(load)>1 or s["life"]<=6 or "元素" in (s.get("types") or ())
    compare_care=bool(wind_ids and len({names[i] for i in care_ids})>=2)
    amiyas={i for i in units if names[i]=="阿米娅（医疗）"}
    medics={i for i in units if names[i]=="华法琳"}
    sarias={i for i in units if names[i]=="塞雷娅"}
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
        ids=set(ids)
        if not keep<=ids or len({names[i] for i in ids if "独行" in bonds[i]})>1:
            return -1e6,0,0
        have=Counter(b for b,n in {item for i in ids for item in tags[i]})
        if have["调和"]:
            have.update(CORE)
        score=sum(fight_weight*power[i]+6*(rank[i]-1)+2*(i in start) for i in ids)
        score+=sum(core_values[b] for b,k in have.items() if k>=THRESHOLDS[b][0])
        six=max((v for b,v in six_values.items() if have[b]>=6),default=0)
        if len(ids&tank)<min(len(tank),len(load)):
            six=0
        if have["伊比利亚"]>=3 and ids&poison:
            bonus=max(blue_poison_bonus(rank[i]==2,have,layers) for i in ids&poison)
            score+=min(34,bonus*17)*(1 if late else .6)
        if s["round"]==14 and have["聚合"]>=3:
            score+=10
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
                        score+=(9+4*rank[i]+6*(have["精准"]>=2))*(.65 if q.danger else 1)
            if have["迅捷"]>=2:
                gain=max((rank[i]*END["W"] for i in ids if names[i]=="W"),default=0)
                score+=gain*.55+4*(0<40-layers.get("迅捷",0)<=gain)
            if not ground or not load:
                score-=sum(15 for i in ids if names[i]=="佩佩" and len(tank)>1)
            score+=min(32,sum(16*rank[i] for i in ids if names[i]=="华法琳")) if any(current_uses[j]>=5 for j in ids-heal) else 0
            score+=sum(5 for i in ids if names[i] in ("空弦","云迹","风絮","霍尔海雅"))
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
        if compare_care and have["聚合"]>=2 and wind_ids&ids:
            potential+=22 if care_pressure else 10
        if ids&yu_ids and load:
            # 仅用于候选筛选，最终按真正接敌点和烛煌射程计分。
            potential+=8*(have["炎"]>=3)+14*bool(ids&blaze_ids)
        if dual_slow and len(ids&alchemy_ids)>=2:
            potential+=44
        if cautious and have["精准"]>=3:
            # 第三人只为原先没吃到加攻的远程输出预留席位，四、五人没有新档。
            potential+=min(35,12*len(ids&non_precision))*(1 if late else .5)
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
        potential*=.4 if cautious and not late else 1
        if finishers:
            potential+=sum(base+aura for base,aura in priorities(ids,have).values())
        return score+six,potential,six
    team_count=0
    fallback=None
    pair_option=care_option=None
    def candidates():
        nonlocal team_count,fallback,pair_option,care_option
        for ids in combinations(eligible,size):
            team_count+=1
            value,potential,six=team_score(ids)
            if value>-1e5:
                # 六人和双金的候选不能挤掉所有保命方案。保留一组不计这些收益的对照。
                if fallback is None or value-six>fallback[0]:
                    fallback=value-six,value,ids
                # 留一组不依赖六人档的双旅骨，避免入围前就被六伊的静态分筛掉。
                if dual_slow and len(alchemy_ids.intersection(ids))>=2 and not six:
                    if pair_option is None or value+potential>pair_option[0]:
                        pair_option=value+potential,value,ids
                # 即使初筛宽度很小，也实际排一次双聚合，不能只在名单上点亮。
                if (compare_care and wind_ids.intersection(ids)
                        and len({names[i] for i in ids if i in care_ids})>=2
                        and (care_option is None or value+potential>care_option[0])):
                    care_option=value+potential,value,ids
                yield value,ids,potential
    pool=[(value,ids) for value,ids,_ in nlargest(width,candidates(),key=lambda a:a[0]+a[2])]
    if not pool:
        raise ValueError("没有可用组合，请检查固定站位和独行约束")
    if not any(ids==fallback[2] for _,ids in pool):
        pool.append(fallback[1:])
    if pair_option and not any(ids==pair_option[2] for _,ids in pool):
        pool.append(pair_option[1:])
    if care_option and not any(ids==care_option[2] for _,ids in pool):
        pool.append(care_option[1:])
    if len(start)==size and set(start)<=set(eligible) and not any(set(v)==set(start) for _,v in pool):
        pool.append((team_score(start)[0],tuple(start)))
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
        priority=priorities(ids,active)
        poison_bonus={i:blue_poison_bonus(rank[i]==2,active,layers) for i in ids&poison
                      if "伊比利亚" in active}
        primary.extend(i for i in poison_bonus if i not in primary and poison_bonus[i]>=.5)
        precision=damage&non_precision if active.get("精准",0)>=3 else set()
        copied_effects={pair:{b:v for b,v in gains.items() if b in active}
                        for pair,gains in copy_options.items() if set(pair)<=ids}
        uses={i:own_casts(units[i],q.ctx["waveSeconds"],active,layers) for i in team}
        gain_tags={i:{b for b in bonds[i] if b in active and BONDS[b]["canStack"]} for i in team}
        stackable={i:len(gain_tags[i]) for i in team}
        # 权重只用于排序，各项明细仍按真实层数输出。
        importance={i:stackable[i]-(.8 if not cautious and "聚合" in gain_tags[i] else 0) for i in team}
        arch_ids=[i for i in team if names[i]=="空弦"]
        alchemists=[i for i in team if names[i]=="旅骨"]
        compare_slows=dual_slow and len(alchemists)>=2
        anchors=[i for i in team if sales[i]>1 and gain_tags[i]]
        casters={i for i in team if names[i]=="霍尔海雅"}
        terrain=Terrain(s,board,{i:units[i] for i in team},active)
        # 只用当前面板和已观测招募次数。未来叠层不写回现有面板或生命。
        care_gain=max((2*rank[i]*min(HIRES["风絮"],s.get("hires") or 0)
                       for i in ids&wind_ids if "聚合" in active),default=0)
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
        effective={i for i in team if team_blocks[i]>0}
        eligible_aim={i for i in team if names[i]=="华法琳"
                      and any(uses[j] and stackable[j] for j in ids-{i})}
        on_hit=set(arch_ids)|casters|{i for i in damage if (role(units[i]).get("skill") or {}).get("recovery")=="攻击"}
        support_amiya=ids&amiyas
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
            ground_area=contacts_area
            if arch_ids or casters or precision or priority or ids&amiyas or ids&medics:
                for g in load:
                    path=board.paths[g]
                    for point in path[1:-1]:
                        if point not in terrain.grass or at.get(point) in effective:
                            contacts_area.add(point)
                        if at.get(point) in effective:
                            break
                if flights and priority:
                    ground_area=contacts_area.copy()
                for track,_ in flights:
                    contacts_area.update(track)
            # 首领有实测停留点时优先验证该处。道中只奖励迎敌路径上的有效窗口。
            reached={i for i in priority if area[i] & (stop_area or boss or (
                     contacts_area if i in air_dps else ground_area))}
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
            if active.get("聚合",0)>=3 and (late or explain):
                shelter=[i for i in team if m[i][0] in protected]
                if late:
                    score+=sum(1+2*(i in fronts or i in primary) for i in shelter)*(1 if s["round"]==14 else .45)
            if survival:
                score+=survival.score(m,area,at=at)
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
                target_box=stop_area if i in priority and stop_area else boss
                if target_box:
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
                if i in scoped and scope_range(m[i][0],scope_center):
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
            caster_rows=[]
            redeploy=[]
            links=[]
            copies=[]
            extra_links=[]
            if s["round"]<=14 or support_amiya or any(names[i] in ("华法琳","塞雷娅","旅骨","霍尔海雅","砾") for i in team):
                sources=[make(m,i) for i in buffs]
                seen=set()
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
                        usable=uses[j]
                        if j in on_hit and (j in casters or contacts_area) and not area[j]&contacts_area:
                            usable=0
                        if i in support_amiya:
                            add=amiya_extra(make(m,j),rank[i],usable,aimed[j],sources,q.ctx)
                            if explain and add:
                                extra_links.append(dict(uid=i,target=j,warfarinRanks=sorted(aimed[j]),
                                                        gain={b:add for b in gain_tags[j]}))
                        else:
                            if (j,rank[i]) in seen:
                                continue
                            seen.add((j,rank[i]))
                            add=warfarin_gain(make(m,j),rank[i],usable,sources)
                            if explain and add:
                                links.append([i,j,add])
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
                        per=rank[i]*{"空弦":3,"渡桥":2,"帕拉斯":9,"青枳":3}[name]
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
            edits=sum(start.get(i)!=v for i,v in m.items())
            score-=.7*edits
            if explain:
                terrain_report=terrain.evaluate(at,area,True)
                return dict(score=round(score,2),unblocked=gaps,unhealed=sorted(unhealed),
                            chenLanes=windows,
                            contacts=cleared,sharedGuard=shared,backlineFirst=exposed,routeRisks=sorted(route_risks),
                            archers=archers,alchemy=alchemy,slowLanes=slow_lanes,casters=caster_rows,redeploy=redeploy,
                            pepe=pepper,visionLayers=future,visionGold=funds,
                            regeneration=care,windCareLayers=care_gain,
                            yuBursts=burn_count,
                            survival=survival.score(m,area,True,at) if survival else None,
                            miss=sorted(miss),noAgility=sorted(aura_miss),warfarin=links,active=active,
                            copies=copies,copyLayers=[dict(uid=i,target=j,gain=copied_effects[i,j]) for i,j,_ in copies],
                            amiya=extra_links,precisionTargets=sorted(hits),sheltered=shelter,
                            finishers=[dict(uid=i,name=names[i],hit=i in reached,
                                            agile=bool(factor and i not in aura_miss),
                                            scope=bool(i in scoped and i in reached and scope_range(m[i][0],scope_center)),
                                            score=finisher_scores.get(i,0))
                                       for i in sorted(priority)],
                            bluePoison=[dict(uid=i,attackBonus=v,precision=active.get("精准",0)>=3
                                             or "精准" in gain_tags[i],agile=bool(factor and i not in aura_miss),
                                             bossHit=i not in miss if boss else None) for i,v in poison_bonus.items()],
                            uncoveredStops=[g for g,_,_,ok in stalls if not ok],
                            terrain=terrain_report,
                            artilleryExposed=sorted(row["uid"] for row in terrain_report["exposed"] if row["artillery"]))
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
            # 同步试相邻干员的换格与转向。逐人挪动容易卡在“先挪谁都亏”的位置。
            if not late:
                for i in team:
                    if names[i] not in ("华法琳","空弦","佩佩","旅骨","阿米娅（医疗）") or i in pinned:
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
            if not late and (copied_effects or support_amiya or anchors and alchemists):
                best,top=poses,quality(poses)
                adjacent=[pair for pair,gains in copied_effects.items() if gains]
                adjacent.extend((i,j) for i in alchemists for j in anchors)
                for i,j in adjacent:
                    # 塞雷娅和海沫仍要承担阻挡。允许两人一起换位，避免只移动前排造成漏路。
                    pairs=((((x,y),d),((x+dx,y+dy),poses[j][1]))
                           for x,y in legal[i] for d,(dx,dy) in DIRECTIONS.items())
                    for linked in place_pair(poses,i,j,pairs,legal,pinned):
                        value=quality(linked)
                        if value>top+1e-6:
                            best,top=linked,value
                for a in support_amiya:
                    for w in eligible_aim:
                        targets=(i for i in team if uses[i] and stackable[i])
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
        if survival and survival.aggro and survival.aggro.code=="boss_7" and med:
            targets=result["survival"]["aggro"].get("half",[])
            if set(targets).intersection(result["survival"]["noHealing"]):
                top=result["score"]
                for option in covered_pairs(poses,targets,med,pinned,legal,boxes):
                    value=quality(option)
                    if value>top+1e-6:
                        poses,top=option,value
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
        if risk==0 and not audit['unblocked'] and not audit["terrain"]["unsafe"] and (not spare or surplus(check)):
            break
    _,_,audit,target,steps,check=min(verified,key=lambda v:(
        len(v[2]["unblocked"]) if (not late or leader) and tank else 0,
        v[2]["terrain"]["unsafe"] if not late else 0,
        spare and not surplus(v[5]),v[0],-v[1],len(v[4])))
    flags=list(check.get("flags",[]))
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
