"""按回合压缩特训分支。纯 Python，不连接游戏，不逐帧推进。"""
from stronghold.core.routes import flight
from stronghold.core.terrain import ORE_DPS, Terrain, blast_zone, can_receive
from stronghold.combat.boss_survival import Survival, load_boss, blocking
from collections import Counter, defaultdict
from math import ceil
from stronghold.strategy import miracle
from stronghold.strategy import yu
from stronghold.combat import bounty
from stronghold.combat import boss_position
from stronghold.market import economy
from stronghold.strategy import ratings
from stronghold.strategy.operator_traits import member_bonds, equipment_names
from stronghold.strategy import victoria
from stronghold.strategy.lineup_value import (attack_bonus, agility_bonus, agility_sources,
                                             blue_poison_bonus, iberia_dot)
from stronghold.combat.combat_rules import frenzy, leader, PARAMS
from stronghold.core.board import (RULES, OPS, Board, role, panel, is_healer, blocker, reach, wall_warnings,
                   formation, planner, coverage)

LIMIT = (0,45,45,55,55,55,70,85,85,95,95,115,115,115,150,150)
SAFE, MID, RISK = "宽裕", "临界", "高危"
BAND = (1.20, .82)   # 安全留余量；乐观估计还差近两成才判高危
MECHANICS = {"频次", "隐匿", "复苏", "元素", "折射"}
# 相对普攻的试算系数，涵盖技能空窗、爆发与多目标。只用于做粗筛。
SKILLS = {"回流":(1.1,2.1), "荒芜回响":(1.2,3.5), "霰射弹头":(1.05,2.7),
          "晨曦信标":(1.5,5), "食噬之印":(.55,5.5), "礼炮·强制追思":(1,4.5),
          "直到终曲":(1.12,2.6), "火山":(1.2,5.5), "热处理变色":(1,2.2)}


def equipped_name(u):
    skill = u.get("skill",role(u).get("skill"))
    return skill.get("name") if isinstance(skill,dict) else skill


def income(s, active_total, solo):
    """每回合从上次结算的实值重新算缺口，已经到手的层数只扣一次。"""
    r = s["round"]
    goal = s.get("goal", 351 if solo else None)
    if r == 15 or goal is None:
        return None
    if goal <= 0:
        raise ValueError("目标层数必须大于零")
    n = min(10, max(0, r-3))
    lo = ceil(goal*n*(n+1)/110)
    hi = ceil(goal*n*(n+1)/100)
    prev = s.get("previous", active_total)
    delta = lambda value: [max(0, x-value) for x in (lo,hi)]
    return dict(end=[lo,hi], gain=delta(prev), need=delta(active_total),
                gap=max(0,goal-active_total))


def shopping(s, verdict):
    """只计算本次休整。预留费不跨回合，已买到的所有副本都占池。"""
    if "coins" not in s or not s.get("target"):
        return None
    market = miracle.market(s)
    # 宽裕才优先留升级费，另两档优先补战力。
    reserve = s.get("upgradeReserve",0) if verdict == SAFE else 0
    coins = s["coins"]
    if not 0 <= reserve <= coins:
        raise ValueError("预留升级费应在本次可用金额内")
    return miracle.quote(s, market, s["target"], reserve)


def cases(s, p):
    """已侦察完整波次直接使用，否则调用原 planner 做条件枚举，合并等价波次。"""
    r = s["round"]
    if "groups" in s:
        wave = s.get("wave") or (planner.RULE["normalMaps"][r-1] if r<14 else None)
        if not wave or not s["groups"]:
            raise ValueError("已知波次须有敌人，领袖战还须给出 wave")
        if wave not in {w for w,_,_ in p.waves(r)}:
            raise ValueError("波次和当前回合、模式或指定领袖不一致")
        actions = []
        for g in s["groups"]:
            origin = g.get("gate")
            if origin not in ("上","下","中央",None) or (origin=="中央" and r<14):
                raise ValueError("出怪入口应为上、下或领袖战的中央")
            if "raw" in g:
                x,y = g["raw"]
            elif origin:
                x,y = 8, {"上":4 if r>=14 else 3, "下":0, "中央":2}[origin]
            else:
                raise ValueError("缺少出怪入口 gate")
            num = g["count"]
            dt = g.get("spacing",0 if num==1 else None)
            if not isinstance(num,int) or num<1 or g["first"]<0 or dt is None or dt<0:
                raise ValueError("请核对出怪数量 count、首发时间 first 和间隔 spacing")
            actions.append((planner.resolve(g["id"],r),num,g["first"],dt,g.get("route",0),
                            y,x,g.get("source","N")))
        yield 1., s.get("kind","未知"), wave, tuple(actions)
        return
    seen = {int(k):v for k,v in s.get("seen",{}).items() if int(k)<=r}
    extras = {int(k):v for k,v in s.get("extras",{}).items() if int(k)<=r}
    prior = p.prior(r,seen,extras)
    weights = defaultdict(float)
    for typ,prob,wave,_,acts in p.candidates(r,seen.get(r),extras.get(r)):
        if typ in prior:
            weights[planner.TYPES[typ],wave,acts] += prob*prior[typ]
    if not weights:
        raise ValueError("已知信息与可出波次矛盾")
    total = sum(weights.values())
    for (kind,wave,acts),weight in weights.items():
        yield weight/total,kind,wave,acts


def gate(row, r):
    return "上" if row == (4 if r>=14 else 3) else "下"


def fighter(u, s, board, team):
    act, layers = s["active"], s["layers"]
    name, pos = u["name"], tuple(u["pos"])
    info, v = role(u), panel(u)
    elite = u.get("elite",False)
    gear = set(equipment_names(u.get("equipment")))
    flat = ((info.get("eliteModule") or {}).get("flat") or {}) if elite else {}
    bonds = member_bonds(u)
    ranged = info["position"] == "远程"
    ore = board.grid[pos]=="!"
    bonus = [0,0,0,.2,.3,.4][min(len(act),5)] if "阿米娅" in s.get("protocol","") else 0
    atk = 1 + bonus + .2*ore + .3*(elite and "绝技" in act)
    atk += sum(m for e,m in [("维式重锤",.15),("乌萨斯呼吸器",.2),("双模机械臂",.3)] if e in gear)
    speed = v["attackSpeed"] + flat.get("attackSpeed",0) + 20*ore
    if "独行" in bonds and act.get("独行")==1:
        atk+=.6
    if any(agility_sources(pos,act,layers,team)):
        speed += agility_bonus(act,layers)
    atk += attack_bonus(bonds,act,layers,ranged)
    if name=="蓝毒":
        atk+=blue_poison_bonus(elite,act,layers)
    prec = "精准" in act and ("精准" in bonds or (act["精准"]>=3 and ranged))
    if name == "蕾缪安":
        atk += .02*(layers.get("精准",0)//5 + layers.get("迅捷",0)//5)
    if name == "艾雅法拉":
        atk += .01*((layers.get("莱塔尼亚",0)+layers.get("奥术",0))//(1 if elite else 2))
    if name == "逻各斯":
        speed += (2 if elite else 1)*((layers.get("奥术",0)+layers.get("远见",0))//3)
    extra_arts = (.2+.004*layers.get("奥术",0)) if "奥术" in act and "奥术" in bonds else 0
    vi_damage,knife=(victoria.attack_effects(u,act,layers) if victoria.enabled(s) else (1.,0.))
    scale = s.get("scale",1.1)
    return dict(name=name, victoriaDamage=vi_damage, skill=equipped_name(u), pos=pos, box=reach(u,pos), med=is_healer(u),
                elite=elite,baseAtk=(v["atk"]+flat.get("atk",0))*scale,bonus=atk-1,
                solo="独行" in bonds and act.get("独行")==1,
                air=ranged or info["branch"]=="领主", arts=info["profession"]=="术师" or info["branch"]=="术战者",
                atk=(v["atk"]+flat.get("atk",0))*scale*atk, extra_arts=extra_arts+knife,
                iberiaDot=iberia_dot(bonds,act,layers),
                rate=speed/100/v["baseAttackTime"], pierce=.7 if prec and act["精准"]>=3 else 1,
                defense=(v["def"]+flat.get("def",0))*scale,
                hp=(v["maxHp"]+flat.get("maxHp",0))*scale*(1+bonus+.6*("独行" in bonds and act.get("独行")==1)),
                block=blocking(u) if pos in board.walkable and blocker(u) else 0)


def boxer_pressure(enemy, defense):
    """拳师从接敌首击到解放的最快时间，以及解放前后单次物伤。面板已含回合与地形倍率。"""
    talent=enemy.get("talent") or {}
    pierce=talent.get("liberty.def_penetrate",0)
    hits=talent.get("confinement.times",0)
    if not pierce or not hits or "PHYSIC" not in enemy.get("damage",()):
        return
    initial=planner.attack_interval(dict(enemy,aspd=enemy["aspd"]+talent.get("confinement.attack_speed",0)))
    if not initial:
        return
    base=enemy["atk"]
    released=base*(1+talent.get("liberty.atk",0))
    return dict(earliest=(hits-1)*initial,initial=initial,hits=hits,
                before=max(base*.05,base-defense),
                after=max(released*.05,released-defense*(1-pierce)))


def unit_work(team, enemy, lane, path, seconds=45, terrain=None):
    """把一种敌人换算成占用全队输出的秒数上下界，并检查阻挡和承伤短板。"""
    flags = set()
    travel_tiles = len(lane)
    guards = [a for a in team if a["pos"] in lane and a["block"] >= max(1,enemy["block"])]
    interval = planner.attack_interval(enemy)
    boxer=None
    first = min((path.index(a["pos"]) for a in guards),default=len(path)-1)
    if terrain and not enemy["fly"]:
        if terrain.grass:
            # 敌方在隐匿格内也受保护，只有接敌后才恢复该处的选敌覆盖。
            lane = lane - (terrain.grass - set(path[max(first-1,0):first+1]) if guards else terrain.grass)
        if terrain.ore.intersection(path[1:first+1]):
            # 首次接敌前已经经过源石。敌方同样获得增伤和攻速，不预支尚未流完的血。
            enemy = dict(enemy,atk=enemy["atk"]*1.2,aspd=enemy.get("aspd",100)+20)
            interval = planner.attack_interval(enemy)
    if enemy["fly"]:
        flags.add("空路需复核")
        guards = []
    elif not guards:
        flags.add("缺阻挡")
    elif interval:
        tank = min(guards,key=lambda a:path.index(a["pos"]))
        heal = sum(u["atk"]*u["rate"] for u in team if u["med"] and tank["pos"] in u["box"]) if tank.get("healable",True) else 0
        heal += tank.get("regeneration", 0)
        hit = enemy["atk"]
        if "PHYSIC" in enemy["damage"]:
            hit = max(hit*.05, hit-tank["defense"])
            boxer=boxer_pressure(enemy,tank["defense"])
        hazard=tank.get("hazard")
        if hazard:
            # 接敌时同时吃一炮的风险，医疗量与同区其他受击者共享。
            heal=hazard["sustain"]
            if hazard["shotEstimate"] and hit+hazard["shotEstimate"]>=tank["hp"]:
                flags.add("炮击与接敌叠加")
        taken=1.
        if tank["name"]==yu.YU and any(t in enemy["damage"] for t in ("PHYSIC","MAGIC","ARTS")):
            taken-=yu.skill(tank["elite"])[4]
            hit*=taken
        incoming=hit/(boxer["initial"] if boxer else interval)+(hazard["terrainDps"] if hazard else 0)
        if hit >= tank["hp"] or incoming > heal + tank["hp"]/4:
            flags.add("前排承压")
    else:
        flags.add("特殊攻击")
    low = high = 0
    for a in team:
        if a["med"] or (enemy["fly"] and not a["air"]):
            continue
        tiles = a["box"] & lane
        if not tiles:
            continue
        pierce = a["pierce"]
        raw = a["atk"]
        dmg = raw*(1-pierce*enemy["res"]/100) if a["arts"] else raw-pierce*enemy["def"]
        extra = a["extra_arts"]*raw*max(.05,1-enemy["res"]/100)
        dps = (max(.05*raw,dmg)+extra)*a["rate"]*a.get("victoriaDamage",1.)
        holds = any((g is a or path[path.index(g["pos"])-1] in a["box"]) for g in guards)
        contact = 1 if holds else min(1, len(tiles)/(3*max(.5,enemy["speed"])))
        k1,k2 = SKILLS.get(a["skill"],(.95,1.8))
        if a["name"]==yu.YU and a in guards and path[first]==a["pos"]:
            lo,hi=yu.blocked_dps(a,enemy,seconds,dps,leader(enemy))
            low+=lo
            high+=hi
            continue
        low += dps*contact*k1
        upper = dps*min(1,contact+.25)*k2
        if a["name"]=="镜匠" and a["skill"]=="“多面镜”" and a in guards:
            x=frenzy(a["baseAtk"],a["rate"],a["elite"],leader(enemy),seconds,a["bonus"])
            skill=min(35,max(0,seconds-x["firstSkill"]))/max(seconds,1)
            buff=PARAMS["镜匠"][int(a["elite"])]["atk"]*a["baseAtk"]
            strike=max(.05*(raw+buff),raw+buff-enemy["def"])*a["rate"]
            upper=dps*(1-skill)+strike*skill+min(enemy["hp"],x["firstDamage"])/max(1,seconds)
        if a["name"]=="拉普兰德" and a["skill"]=="狼魂":
            i=int(a["elite"])
            skill=OPS[a["name"]]["unit"]["skill"]
            first_cast=(skill["spCost"][i]-(15 if a["solo"] else 0))/a["rate"]
            uptime=min(skill["duration"][i],max(0,seconds-first_cast))/max(seconds,1)
            arts=(raw+PARAMS["拉普兰德"][i]["atk"]*a["baseAtk"])*max(.05,1-enemy["res"]/100)
            upper=(dps*(1-uptime)+arts*a["rate"]*uptime)*min(1,contact+.25)
        high += max(dps*contact*k1,upper)
        if a.get("iberiaDot"):
            # 按普攻接敌时间估平均层数，单来源最多 10 层。未计减速、弹射和脱离后的伤害。
            window=min(seconds,10 if holds or leader(enemy) else len(tiles)/max(.5,enemy["speed"]))
            tick=raw*a["iberiaDot"]*max(.05,1-pierce*enemy["res"]/100)
            stacks=min(10,window*a["rate"]*.5)
            low+=tick*min(stacks,1)*contact
            high+=tick*stacks*contact
    if not high:
        flags.add("无有效火力")
    if boxer:
        # 用慢端集火耗时检查风险。全程连续接敌是保守情形，不能据此断言本次已解放。
        duration=min(seconds,enemy["hp"]/max(1,low))
        tail=duration-boxer["earliest"]
        if tail>=interval:
            flags.add("拳师解放穿甲风险")
            drain=(hazard["terrainDps"] if hazard else 0)-heal
            before=max(0,hit*boxer["hits"]+drain*boxer["earliest"])
            after=boxer["after"]*taken
            if after>=tank["hp"] or before+max(0,after/interval+drain)*tail>=tank["hp"]:
                flags.add("前排承压")
    # 8 秒出怪簇，加上地面通行时间和阻挡缓冲。每个有效阻挡位暂按 2 秒，上限 8 秒。
    travel = min(12, travel_tiles/max(.5,enemy["speed"]))
    slots = sum(a["block"]//max(1,enemy["block"]) for a in guards)
    window = 8 + travel + min(8,2*slots)
    return enemy["hp"]/max(1,low), enemy["hp"]/max(1,high), flags, window


def assess(s, board, units, options, profile):
    r = s["round"]
    limit = s.get("limit",LIMIT[r])
    team = [fighter(u,s,board,units) for u in units]
    cache, rows = {}, []
    occupied={tuple(u["pos"]):u for u in units if blocking(u)>0}
    exposed={g:first_unit for g,route in board.paths.items()
             if (first_unit:=next((occupied[p] for p in route[1:-1] if p in occupied),None))
             and not blocker(first_unit)}
    terrain = Terrain(s,board,{u["uid"]:u for u in units},s["active"])
    boxes = {u["uid"]:a["box"] for u,a in zip(units,team)}
    report = terrain.evaluate({a["pos"]:u["uid"] for u,a in zip(units,team)},boxes,True)
    by_pos={tuple(row["pos"]):row for row in report["exposed"]}
    for a,u in zip(team,units):
        a["healable"]=can_receive(u)
        a["regeneration"]=sum(rate for h,rate in terrain.passive.items() if a["pos"] in boxes[h])
        hazard=by_pos.get(a["pos"])
        if hazard:
            a["hp"]=u.get("currentHp",a["hp"])
            a["hazard"]=hazard
        if hazard and hazard["bleed"] and hazard["sustain"]<ORE_DPS:
            # 活性源石持续五分钟，按可存活时长折算本轮参与输出的时间。
            lifetime=a["hp"]/(ORE_DPS-hazard["sustain"])
            a["rate"]*=min(1,lifetime/min(limit,300))
    for prob,kind,wave,acts in options:
        if r >= 14:
            rows.append((prob,MID,0,0,{"领袖机制"},(kind,wave,acts)))
            continue
        flags = set()
        for row in report["exposed"]:
            if row["unsafe"]:
                flags.add("炮击区承伤风险" if row["artillery"] else "源石位缺治疗")
        if kind in MECHANICS:
            flags.add(kind+"机制")
        if s["life"] <= 3:
            flags.add("生命余量低")
        if kind=="未知" or s.get("uncertain"):
            flags.add("信息不全")
        # 每个出怪批次按登场时刻累积工作量，检查尾波与连续 8 秒的集中压力。
        starts = Counter()
        for key,count,first,dt,route,y,x,source in acts:
            lane = gate(y,r)
            if y is None or first is None or dt is None:
                flags.add("额外怪时序未知")
            enemy=profile(key,wave)
            if not enemy["fly"] and lane in exposed:
                # 单只弱敌即使先碰到远程也可能无压力，集中波次或承伤危险时才降档。
                unit=panel(exposed[lane])
                hit=enemy["atk"]
                if "PHYSIC" in enemy["damage"]:
                    hit=max(.05*hit,hit-unit["def"])
                if hit>unit["maxHp"]*.3 or (count>=2 and (dt or 0)<4):
                    flags.add(lane+"路后排先接敌")
            track=flight(wave,route,lane) if enemy["fly"] else ()
            token = (key,wave,lane,track)
            if token not in cache:
                path=track or board.paths[lane]
                cache[token] = unit_work(team,enemy,frozenset(path[1:-1]),path,
                                         s.get("waveSeconds") or limit,terrain)
            slow,fast,reasons,window = cache[token]
            flags.update(lane+"路缺阻挡" if reason=="缺阻挡" else reason for reason in reasons)
            for j in range(count):
                t = (first or 0) + j*(dt or 0)
                starts[t,0] += slow
                starts[t,1] += fast
                starts[t,2] += slow/window
                starts[t,3] += fast/(window+8)
        times = sorted({t for t,_ in starts},reverse=True)
        margins = []
        for k in (0,1):
            work = burst = end = 0
            margin = float("inf")
            for t in times:
                work += starts[t,k]
                burst += starts[t,k+2]
                while times[end] > t+8:
                    burst -= starts[times[end],k+2]
                    end += 1
                margin = min(margin,max(0,limit-t-1)/work,1/burst)
            margins.append(margin)
        lo,hi = margins
        label = MID
        if hi < BAND[1] or "无有效火力" in flags:
            label = RISK
        elif lo >= BAND[0] and not flags:
            label = SAFE
        if label != SAFE and not flags:
            flags.add("集中波次或时限压力" if hi < 1 else "技能收益决定结果")
        rows.append((prob,label,lo,hi,flags,(kind,wave,acts)))
    mass, warnings = Counter(), Counter()
    for prob,label,lo,hi,flags,_ in rows:
        mass[label] += prob
        for reason in flags:
            warnings[reason] += prob
    # 混合分布：保留长尾，绝不以平均战力掩盖高危分支。
    verdict = MID
    if mass[SAFE] >= .90 and mass[RISK] < .02:
        verdict = SAFE
    elif mass[RISK] >= .90 and mass[SAFE] < .02:
        verdict = RISK
    def quantile(idx, q):
        acc = 0
        for row in sorted(rows,key=lambda x:x[idx]):
            acc += row[0]
            if acc >= q:
                return round(row[idx],2)
    # 细算仅挑一个临界分支，其结果不得回填成全体胜率。
    chosen = max(rows,key=lambda x:(x[1]==MID,x[0],-abs(x[2]-1)))
    summary = dict(verdict=verdict, mass={k:round(mass[k],5) for k in (SAFE,MID,RISK)},
                   margin=[quantile(2,.1),quantile(3,.9)] if r<14 else None,
                   flags=[k for k,_ in sorted(warnings.items(),key=lambda kv:(-kv[1],kv[0]))[:5]])
    if terrain.enabled:
        summary["terrain"]=report
    return summary, chosen


def repair(board, units, loads, state=None):
    """某路无人阻挡时，先让冗余前排补空路，不能简单补位再尝试整阵重排。"""
    pos = [tuple(u["pos"]) for u in units]
    tanks = {i for i,u in enumerate(units) if blocker(u)}
    needed = {g for g in board.lanes if loads.get(g,0)>0}
    avoid = blast_zone(state or {},board) | {tuple(p) for p in (state or {}).get("avoidTiles",[])}

    def held(points):
        return {g for g in needed if any(points[i] in board.lanes[g] for i in tanks)}

    if held(pos)!=needed:
        choices = []
        for i in sorted(tanks):
            for p,t in board.grid.items():
                if p in pos or p in avoid or t=="!" or not board.legal(units[i],p):
                    continue
                if held(pos[:i]+[p]+pos[i+1:]) == needed:
                    distance = sum(abs(a-b) for a,b in zip(p,pos[i]))
                    choices.append((distance,abs(p[0]-5),i,p))
        if choices:
            _,_,i,p = min(choices)
            return units[:i]+[dict(units[i],pos=list(p))]+units[i+1:]
    return formation(board,units,loads,max(len(units), RULES["maxBoard"]),state=state)


def advice(label, need, r, life):
    if r>=14:
        return ("先补足层数并保住生命，再处理领袖" if need else
                "优先处理领袖机制，保住生命" if r==14 else "按隐秘核心机制调整输出位")
    if label == RISK:
        return "先补即时战力，暂停额外悬赏，换阵后重算"
    if label == SAFE:
        return "优先追叠层收益，接悬赏前重算" if need else "保留主阵，优先升级或补核心牌"
    if life<=3:
        return "优先生存，放弃高风险悬赏"
    return "检查换位与补强，暂缓新增悬赏"


def precision_pace(s,combat,board,units,options,profile):
    """有实际时长信息时才试撤一名精准。复核剩余阵容、断档和目标层净增。"""
    now=s.get("waveSeconds")
    if (not now or now<=0 or s["round"]>=14 or s["life"]<=3 or combat["verdict"]!=SAFE
            or s["active"].get("精准")!=3 or "level" not in s or s.get("benchFull")
            or (s.get("remainingSeconds") is not None and s["remainingSeconds"]<6)
            or s.get("uncertain") or s.get("setupPending")):
        return None
    limit=s.get("limit",LIMIT[s["round"]])
    stop=s.get("twoPrecisionSeconds")
    if stop is not None and (stop<=now or stop>=limit):
        return None
    # 若没有减员后的时长估计，只寻找下一次实际开技的门槛，绝不假定会打到该秒数。
    from stronghold.strategy.operator_traits import CAST,casts
    from stronghold.strategy.ratings import Ratings,counts,activated,stage
    from stronghold.core.board import DIRECTIONS
    field={tuple(u["pos"]):u for u in units}
    caps={u["uid"]:CAST[u["name"]][1] for u in units if u["name"] in CAST}
    for src in units:
        if src["name"]=="华法琳" and src.get("facing"):
            dx,dy=DIRECTIONS[src["facing"]]
            dst=field.get((src["pos"][0]+dx,src["pos"][1]+dy))
            if dst:
                caps[dst["uid"]]=max(7,caps.get(dst["uid"],0))
    def uses(u,t):
        return min(caps.get(u["uid"],0),casts(u["name"],u.get("elite",False),t))
    times=range(int(now)+1,int(stop if stop is not None else limit-1)+1)
    marks={}
    for u in units:
        if u["uid"] in caps:
            before=uses(u,now)
            t=next((t for t in times if uses(u,t)>before),None)
            if t is not None:
                marks[u["uid"]]=t
    if not marks:
        return None
    def gain(q):
        res=Counter()
        for v in q.hold.values():
            res.update(v["layers"]["gain"])
        return res
    base=Ratings(s,combat)
    if len(base.bench)>=RULES["maxDeck"] or base.raw["精准"]!=3:
        return None
    old=gain(base)
    goals=set(base.focus.need) if base.focus.on else set()
    picks=[]
    for u in units:
        if ("精准" not in member_bonds(u) or u.get("keep") or blocker(u) or is_healer(u)):
            continue
        others=[v for v in units if v is not u]
        roster=[dict(v,pos=None,deploy=False) if v is u else v for v in s["roster"]]
        active=activated(counts(roster))
        if active.get("精准")!=2 or any(stage(b,active.get(b,0))<stage(b,k)
                for b,k in s["active"].items() if b!="精准"):
            continue
        state=dict(s,roster=roster,active=active)
        check=assess(state,board,others,options,profile)[0]
        if check["verdict"]!=SAFE:
            continue
        for t in ([stop] if stop is not None else sorted(set(marks.values()))):
            extra=[a for a in others if a["uid"] in marks and marks[a["uid"]]<=t]
            if not extra:
                continue
            new=gain(Ratings(dict(state,waveSeconds=t),check))
            diff={b:new[b]-old[b] for b in sorted(set(new)|set(old)) if new[b]!=old[b]}
            score=sum(v for b,v in diff.items() if not goals or b in goals)
            if score<=0 or sum(diff.values())<=0 or any(diff.get(b,0)<0 for b in goals):
                continue
            picks.append((score,-t,dict(bench=u["name"],uid=u["uid"],seconds=now,
                         requiredSeconds=min(marks[a["uid"]] for a in extra),
                         scenarioSeconds=t,estimated=stop is not None,delta=diff,risk=check["verdict"],
                         casts=[dict(name=a["name"],before=uses(a,now),after=uses(a,t)) for a in extra])))
            break
    return max(picks,key=lambda x:x[:2])[2] if picks else None


def plan(s, *, combat_only=False):
    """只接受当时可见信息。返回紧凑摘要与可选细算用的单一分支。"""
    r = s["round"]
    planner.check_round(r)
    if s["life"] <= 0:
        raise ValueError("本局已结束")
    p = planner.from_state(s)
    board = Board(s["map"], s.get("closed",[]), s.get("opened",[]))
    solo = p.mode == planner.SOLO
    if s.get("limit",LIMIT[r])<=0 or s.get("scale",1.1)<=0 or not 0<=s.get("share",.75)<=1:
        raise ValueError("时限与面板系数必须大于零，传伤率应在 0 和 1 之间")
    layers = sum(s["layers"].get(b,0) for b in s["active"])
    target = income(s,layers,solo)
    options = list(cases(s,p))
    profiles,loads = {},Counter()

    def profile(key,wave):
        if (key,wave) not in profiles:
            profiles[key,wave] = p.stats(key,r,wave)
        return profiles[key,wave]

    for prob,kind,wave,acts in options:
        for key,count,first,dt,route,y,x,source in acts:
            if count<=0:
                raise ValueError("出怪数量必须为正")
            if r<14:
                e = profile(key,wave)
                if not e["fly"]:
                    loads[gate(y,r)] += prob*count*e["hp"]*max(.5,e["speed"])
    units = [u for u in s["roster"] if u.get("pos") or u.get("deploy")]
    if any(u.get("pos") and not board.legal(u,tuple(u["pos"])) for u in units):
        raise ValueError("阵容含不可部署坐标，请核对地图和占位物")
    pts = [tuple(u["pos"]) for u in units if u.get("pos")]
    if len(pts)!=len(set(pts)):
        raise ValueError("上场位置重叠")
    max_board = s.get("maxBoard", RULES["maxBoard"])
    if not isinstance(max_board, int) or not 1 <= max_board <= RULES["maxBoard"]+1:
        raise ValueError("请核对上场人数上限，默认 8，人事部文档增加 1")
    if len({u["uid"] for u in s["roster"]}) != len(s["roster"]) or len(units)>max_board:
        raise ValueError("uid 重复或上场超员")
    missing = len(pts) != len(units)
    if missing:
        units = formation(board,units,loads,max_board,state=s)
    base,branch = assess(s,board,units,options,profile)
    out = dict(round=r, cases=len(options), life=s["life"], effective=layers, target=target,
               **base, action=advice(base["verdict"],target and target["need"][0],r,s["life"]))
    if base["verdict"]==MID and len(options)>1 and r<14 and s["life"]>3:
        if base["mass"][RISK]>=.20:
            out["action"]="高危波次占比较大，预留补强费，侦察后再考虑悬赏"
        else:
            out["action"]="先看出怪预览，再决定是否追牌或接悬赏"
    if solo and r==14 and s["life"]<=1:
        out["action"] = "当前生命未达到隐秘核心门槛，先核对可恢复生命的手段"
    if not combat_only:
        out["shop"] = shopping(s,base["verdict"])
    out["positions"] = {f"{u['name']}#{u['uid']}": u["pos"] for u in units}
    contact = coverage(board,units,loads,s.get("stops"))
    if loads:
        out["flags"].extend(wall_warnings(board,units))
    if contact:
        out["coverage"] = contact
        for g in contact["unguarded"]:
            msg=g+"路没有近战先接敌"
            if msg not in out["flags"]:
                out["flags"].append(msg)
    if r>=14:
        spec=boss_position.encounter(s,options)
        leader=load_boss(s,options)
        if leader and units:
            field={u["uid"]:u for u in units}
            positions={i:(tuple(u["pos"]),u.get("facing")) for i,u in field.items()}
            areas={i:reach(u,positions[i][0]) for i,u in field.items()}
            out["survival"]=Survival(leader,board,field,s["active"],s.get("layers")).score(positions,areas,True)
            out["flags"]=[*out["flags"],*out["survival"]["flags"]]
        check=boss_position.coverage_checks(s,units,board,spec)
        if check["flags"]:
            out["supportCheck"]=check
            out["flags"]=[*out["flags"],*check["flags"]]
        if spec:
            check=boss_position.audit(s,units,[fighter(u,s,board,units) for u in units],spec)
            out["bossPosition"]=check
            out["flags"]=[*out["flags"],*check["flags"]]
        if agility_bonus(s["active"],s["layers"]):
            aura=boss_position.agility(s,units,out.get("bossPosition"))
            out["agility"]=aura
            if aura["miss"]:
                out["agilityWarning"]="、".join(aura["miss"])+f" 未吃灵巧（攻速 +{aura['bonus']}）"
                out["flags"].append(out["agilityWarning"])
    if combat_only:
        # 批内买牌只用战斗风险、覆盖和敌人组成，避免再完整计算整店及上本收益。
        out["enemyMix"] = ratings.enemy_mix(options,profile,r)
        return out,branch
    if s.get("bounties"):
        covered=()
        if r==3 and miracle.opening(s)==miracle.FUND:
            from stronghold.combat.early_bounty import covered_offers
            covered=covered_offers(s,out)
        out["bounty"] = bounty.rank(p,s["bounties"],r,verdict=base["verdict"],
                                    life=s["life"],capabilities=s.get("capabilities"),covered=covered)
    if base["verdict"]!=SAFE and r<14 and not missing:
        alt = repair(board,units,loads,s)
        moves = {f"{a['name']}#{a['uid']}":a["pos"] for u,a in zip(units,alt) if u["pos"]!=a["pos"]}
        if moves and (len(moves)<=2 or base["verdict"]==RISK):
            second,_ = assess(s,board,alt,options,profile)
            # 只提出消除高危分支或提高宽裕占比的方案，禁止同档大搬家。
            if (second["mass"][RISK] < base["mass"][RISK]-.02 or
                (second["mass"][RISK] <= base["mass"][RISK] and
                 second["mass"][SAFE] > base["mass"][SAFE]+.02)):
                out["alternative"] = dict(moves=moves, **second)
    if "level" in s and "coins" in s and (s.get("store") is not None or
            s.get("eliteChoices") or s.get("gearChoices") or s.get("targets") or s.get("rateNames") or s.get("bondGoals") or s.get("brief")
            or s.get("route")):
        out["enemyMix"] = ratings.enemy_mix(options,profile,r)
        out["economy"] = economy.evaluate(s,out)
        if not missing:
            pace=precision_pace(s,out,board,units,options,profile)
            if pace:
                out["precisionPace"]=pace
                out["economy"]["notes"].append(
                    f"可试暂撤{pace['bench']}降至二精准，复核能否打到{pace['scenarioSeconds']}秒，再决定是否换下")
    if miracle.enabled(s) and "level" in s:
        guide = out["miracle"] = miracle.decide_miracle(s, out)
        action = guide["next"]
        # 未点亮时允许顺手成型，不为一张云迹强制转整套奇迹路线。
        focus = out.get("economy",{}).get("focus",[])
        routes = out.get("economy",{}).get("routePlan") or {}
        auto_miracle = routes.get("applied") and routes["picks"] and routes["picks"][0]["name"]=="奇迹倒转"
        focused = bool(focus) and not auto_miracle
        generic = s.get("strategy","自动")=="自动" and ("奇迹" not in s["active"] or focused)
        if "economy" in out and (generic or s.get("eliteChoices") or s.get("gearChoices") or s.get("targets")) and (
                s.get("eliteChoices") or s.get("gearChoices") or action["op"] not in ("command","wait","defend","deploy")):
            action = guide["next"] = out["economy"]["next"]
            if generic:
                guide["phase"] = "按目标盟约备战" if focused else "通用备战，顺带补奇迹"
            guide.pop("quote",None)
        if action["op"] in ("wait", "defend", "pivot", "check", "command") or (
                "economy" in out and action is out["economy"]["next"] and r<14):
            out["action"] = action["text"]
        else:
            out["action"] = action["text"] + "。" + out["action"]
    elif miracle.requested(s) and not miracle.opening(s):
        out["miracleSkip"] = miracle.unavailable(s)
    if "economy" in out and "miracle" not in out:
        act = out["economy"]["next"]
        if act["op"]!="defend" or act.get("name"):
            out["action"] = act["text"] + ("。"+out["action"] if r>=14 else "")
    return out,branch
