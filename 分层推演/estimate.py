"""按回合压缩特训分支。纯 Python，不连接游戏，不逐帧推进。"""
from collections import Counter, defaultdict
from math import ceil
from board import (RULES, OPS, Board, role, panel, is_healer, blocker, reach,
                   formation, planner, shop)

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
    own = Counter()
    for u in s["roster"]:
        name = u["name"]
        own[name] += u.get("copies", (OPS[name].get("upgradeCopies") or 3) if u.get("elite") else 1)
    market = shop.Shop(s.get("mode","个人20"),s["level"],own=dict(own),
                       others=s.get("others"), banned_bonds=s.get("bans"),
                       custom=s.get("custom"), banned=s.get("banned"))
    # 宽裕才优先留升级费，另两档优先补战力。
    reserve = s.get("upgradeReserve",0) if verdict == SAFE else 0
    coins = s["coins"]
    if not 0 <= reserve <= coins:
        raise ValueError("预留升级费应在本次可用金额内")
    row = market.quote(s["target"], coins-reserve, s.get("free",0))
    can = row["chance"] > 0 and coins-reserve >= row["price"]
    return {"name": row["target"], "price": row["price"], "upgrade": reserve,
            "paidCap": (coins-reserve-row["price"])//RULES["refreshPrice"] if can else 0,
            "buy": round(row["budgetBuy"],5), "poolLeft": row["remaining"],
            "reason": row["reason"] or ("" if can else "买入预留不足")}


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
    gear = {e.rstrip("★") for e in u.get("equipment",[])}
    flat = ((info.get("eliteModule") or {}).get("flat") or {}) if elite else {}
    bonds = OPS[name].get("bonds",[])
    ranged = info["position"] == "远程"
    ore = board.grid[pos]=="!"
    bonus = [0,0,0,.2,.3,.4][min(len(act),5)] if "阿米娅" in s.get("protocol","") else 0
    atk = 1 + bonus + .2*ore + .3*(elite and "绝技" in act)
    atk += sum(m for e,m in [("维式重锤",.15),("乌萨斯呼吸器",.2),("双模机械臂",.3)] if e in gear)
    speed = v["attackSpeed"] + flat.get("attackSpeed",0) + 20*ore
    if "灵巧" in act and any("灵巧" in OPS[a["name"]].get("bonds",[]) and
            sum(abs(i-j) for i,j in zip(a["pos"],pos)) <= 1 for a in team):
        speed += 10 + layers.get("灵巧",0)
    if "莱塔尼亚" in act and "莱塔尼亚" in bonds:
        atk += .30+layers.get("莱塔尼亚",0)*.01
    prec = "精准" in act and ("精准" in bonds or (act["精准"]>=3 and ranged))
    if prec:
        atk += .1+.012*layers.get("精准",0)
    if name == "蕾缪安":
        atk += .02*(layers.get("精准",0)//5 + layers.get("迅捷",0)//5)
    if name == "艾雅法拉":
        atk += .01*(layers.get("莱塔尼亚",0)//2)
    scale = s.get("scale",1.1)
    return dict(name=name, skill=equipped_name(u), pos=pos, box=reach(u,pos), med=is_healer(u),
                air=ranged or name=="霜叶", arts=info["profession"]=="术师",
                atk=(v["atk"]+flat.get("atk",0))*scale*atk,
                rate=speed/100/v["baseAttackTime"], pierce=.7 if prec and act["精准"]>=3 else 1,
                defense=(v["def"]+flat.get("def",0))*scale,
                hp=(v["maxHp"]+flat.get("maxHp",0))*scale*(1+bonus),
                block=(v["blockCnt"]+int("乌萨斯呼吸器" in gear)) if blocker(u) else 0)


def unit_work(team, enemy, lane, path):
    """把一种敌人换算成占用全队输出的秒数上下界，并检查阻挡和承伤短板。"""
    flags = set()
    guards = [a for a in team if a["pos"] in lane and a["block"] >= max(1,enemy["block"])]
    interval = planner.attack_interval(enemy)
    if enemy["fly"]:
        flags.add("空路需复核")
        guards = []
    elif not guards:
        flags.add("缺阻挡")
    elif interval:
        tank = min(guards,key=lambda a:path.index(a["pos"]))
        heal = sum(u["atk"]*u["rate"] for u in team if u["med"] and tank["pos"] in u["box"])
        hit = enemy["atk"]
        if "PHYSIC" in enemy["damage"]:
            hit = max(hit*.05, hit-tank["defense"])
        if hit >= tank["hp"] or hit/interval > heal + tank["hp"]/4:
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
        dps = max(.05*raw,dmg) * a["rate"]
        holds = any(g["pos"] in tiles for g in guards)
        contact = 1 if holds else min(1, len(tiles)/(3*max(.5,enemy["speed"])))
        k1,k2 = SKILLS.get(a["skill"],(.95,1.8))
        low += dps*contact*k1
        high += dps*min(1,contact+.25)*k2
    if not high:
        flags.add("无有效火力")
    # 8 秒出怪簇，加上地面通行时间和阻挡缓冲。每个有效阻挡位暂按 2 秒，上限 8 秒。
    travel = min(12, len(lane)/max(.5,enemy["speed"]))
    slots = sum(a["block"]//max(1,enemy["block"]) for a in guards)
    window = 8 + travel + min(8,2*slots)
    return enemy["hp"]/max(1,low), enemy["hp"]/max(1,high), flags, window


def assess(s, board, units, options, profile):
    r = s["round"]
    limit = s.get("limit",LIMIT[r])
    team = [fighter(u,s,board,units) for u in units]
    cache, rows = {}, []
    unhealed = any(board.grid[a["pos"]]=="!" and not any(
        h["med"] and a["pos"] in h["box"] for h in team) for a in team)
    for prob,kind,wave,acts in options:
        if r >= 14:
            rows.append((prob,MID,0,0,{"领袖机制"},(kind,wave,acts)))
            continue
        flags = set()
        if unhealed:
            flags.add("源石位缺治疗")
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
            token = (key,wave,lane)
            if token not in cache:
                cache[token] = unit_work(team,profile(key,wave),board.lanes[lane],board.paths[lane])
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
    return summary, chosen


def repair(board, units, loads):
    """某路无人阻挡时，先让冗余前排补空路，不能简单补位再尝试整阵重排。"""
    pos = [tuple(u["pos"]) for u in units]
    tanks = {i for i,u in enumerate(units) if blocker(u)}
    needed = {g for g in board.lanes if loads.get(g,0)>0}

    def held(points):
        return {g for g in needed if any(points[i] in board.lanes[g] for i in tanks)}

    if held(pos)!=needed:
        choices = []
        for i in sorted(tanks):
            for p,t in board.grid.items():
                if p in pos or t=="!" or not board.legal(units[i],p):
                    continue
                if held(pos[:i]+[p]+pos[i+1:]) == needed:
                    distance = sum(abs(a-b) for a,b in zip(p,pos[i]))
                    choices.append((distance,abs(p[0]-5),i,p))
        if choices:
            _,_,i,p = min(choices)
            return units[:i]+[dict(units[i],pos=list(p))]+units[i+1:]
    return formation(board,units,loads)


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


def plan(s):
    """只接受当时可见信息。返回紧凑摘要与可选细算用的单一分支。"""
    r = s["round"]
    planner.check_round(r)
    if s["life"] <= 0:
        raise ValueError("本局已结束")
    p = planner.Planner(s.get("mode","个人20"), types=s.get("types",[]),
                        boss=s.get("boss",""),hidden=s.get("hidden",""),players=s.get("players"))
    board = Board(s["map"], s.get("closed",[]))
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
    if len({u["uid"] for u in s["roster"]}) != len(s["roster"]) or len(units)>RULES["maxBoard"]:
        raise ValueError("uid 重复或上场超员")
    missing = len(pts) != len(units)
    if missing:
        units = formation(board,units,loads)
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
    out["shop"] = shopping(s,base["verdict"])
    out["positions"] = {f"{u['name']}#{u['uid']}": u["pos"] for u in units}
    if base["verdict"]!=SAFE and r<14 and not missing:
        alt = repair(board,units,loads)
        moves = {f"{a['name']}#{a['uid']}":a["pos"] for u,a in zip(units,alt) if u["pos"]!=a["pos"]}
        if moves and (len(moves)<=2 or base["verdict"]==RISK):
            second,_ = assess(s,board,alt,options,profile)
            # 只提出消除高危分支或提高宽裕占比的方案，禁止同档大搬家。
            if (second["mass"][RISK] < base["mass"][RISK]-.02 or
                (second["mass"][RISK] <= base["mass"][RISK] and
                 second["mass"][SAFE] > base["mass"][SAFE]+.02)):
                out["alternative"] = dict(moves=moves, **second)
    return out,branch
