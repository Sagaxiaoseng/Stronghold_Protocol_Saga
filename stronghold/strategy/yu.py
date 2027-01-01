"""余的二技能与灼燃。战斗量按有限的接敌时间估算，显式事件数优先。"""
from functools import lru_cache

from stronghold.core.board import DIRECTIONS, RULES, reach
from stronghold.strategy.stack_plan import legal
from stronghold.strategy.operator_traits import DATA


YU = "余"
BLAZE = "烛煌"


@lru_cache(maxsize=32)
def windows(name, elite, seconds):
    """自动技从初动开始循环。烛煌按基础攻速连续打完初始弹药，忽略返技。"""
    unit = DATA[name]["unit"]
    skill = unit["skill"]
    k = int(elite)
    cd = skill["cd"][k]
    start = cd - skill["initSp"][k]
    duration = (skill["duration"][k] if name == YU else
                skill["ammo"][k] * (unit["elite" if elite else "normal"]["baseAttackTime"] - 1.3))
    spans = []
    while start < seconds:
        spans.append((start, min(seconds, start+duration)))
        start += cd + duration
    return tuple(spans)


def skill(elite):
    # 调配处核对为 S2，普通/精锐的初动、冷却对应 4/7 级。
    return (1.7, 1., .25, .08, .15) if not elite else (2., 1.3, .40, .12, .25)


def vigor(elite, seconds, env):
    """从实际开技时间和地面占比修正裸面板。纯空中波没有聚怪或阻挡收益。"""
    ground = 1-env["air"]
    up = sum(b-a for a,b in windows(YU,elite,seconds))/max(1,seconds)
    atk, hp, arts, _, shelter = skill(elite)
    return ground*(12*arts + 16*shelter + up*(5*atk + 4*hp + 6*env["crowd"]))


def blocked_dps(unit, enemy, seconds, physical, boss):
    """只在余实际第一阻挡时调用。普攻开技后转法伤，灼燃爆发按整次计。"""
    elite = unit["elite"]
    atk, _, arts, burn, _ = skill(elite)
    spans = windows(YU,elite,seconds)
    uptime = sum(b-a for a,b in spans)
    time = max(1, seconds)
    base, raw = unit["baseAtk"], unit["atk"]
    res = max(.05, 1-enemy["res"]/100)
    on = raw+base*atk
    passive = arts*res
    low = physical + raw*passive
    attack = (physical*(time-uptime) + on*res*(uptime*unit["rate"]+len(spans)))/time
    added = (raw*time + base*atk*uptime)*passive/time
    # 同一目标爆发后有冷却。短命小怪不预支整轮的灼燃伤害。
    window = min(time, enemy["hp"]/max(1, attack+added))
    gain = (raw + base*atk*uptime/time)*burn
    need = (2000 if boss else 1000)/max(.01,gain)
    bursts = int((window+10)/(need+10))
    return min(low,attack+added), attack+added+7000*bursts/max(1,window)


def contact(board, field, pos, loads=None):
    """只取地面首个阻挡点。已有人在前面接敌，后排的余不预支其爆发。"""
    if not board or not pos:
        return None
    pos = tuple(pos)
    if pos not in board.walkable:
        return ()
    stops = {tuple(u["pos"]) for u in field if u.get("pos") and
             DATA[u["name"]]["unit"]["position"]=="近战" and
             DATA[u["name"]]["unit"]["elite" if u.get("elite") else "normal"]["blockCnt"]>0}
    hits = set()
    for lane, path in board.paths.items():
        if loads is not None and not loads.get(lane):
            continue
        for j,cell in enumerate(path[1:-1],1):
            if cell == pos:
                hits.add(path[j-1])
                break
            if cell in stops:
                break
    return tuple(sorted(hits))


def open_contact(q, field):
    """空位试排也要有路可接，枚举到达现有阻挡位之前的合法格子。"""
    used={tuple(u["pos"]) for u in field if u.get("pos")}
    ally=next((u for u in field if u["name"]==BLAZE and u.get("pos")),None)
    area=reach(ally,tuple(ally["pos"])) if ally else set()
    options=[contact(q.board,field,p,q.s.get("laneLoads"))
             for p in sorted(q.board.walkable-used) if legal(q,YU,p)]
    return max(options,key=lambda pts:(bool(area.intersection(pts)),len(pts)),default=())


def forecast(q, elite, active, field, spot, ctx):
    """在一个可落地的试排上估计余新增的灼燃。与其他来源的元素爆发分开。"""
    seconds, env = ctx["waveSeconds"], q.env
    points = (open_contact(q,field) if q.board and field and not spot else
              contact(q.board,field,spot,q.s.get("laneLoads")))
    ground = 1-env["air"] if points != () else 0
    unit=DATA[YU]["unit"]
    flat=unit["eliteModule"]["flat"]["atk"] if elite else 0
    base=unit["elite" if elite else "normal"]["atk"]+flat
    bonus=.23+.009*q.layers.get("炎",0) if "炎" in active else 0
    atk, _, _, burn, _=skill(elite)
    spans=windows(YU,elite,seconds)
    up=sum(b-a for a,b in spans)
    # 混合波以每秒阻挡的敌人数与有效接敌占比近似，首领保守按单体、双倍阈值。
    crowd=env["crowd"]
    limit=2000 if env["boss"] else 1000
    targets=1 if env["boss"] else 1+1.5*crowd
    share=ground*(.35+.32*crowd)*targets
    damage=base*burn*((1+bonus)*seconds + atk*up)
    possible=round(share*damage/limit)
    estimate=min(possible, int(seconds/10)+1 if env["boss"] else round(2+9*crowd))
    local=ctx.get("bursts",estimate)
    # bursts 是八格内全部元素爆发，不能将其全算成余带来的灼燃。
    burns=min(local,estimate)
    ally=next((u for u in field if u["name"]==BLAZE),None)
    result=dict(contacts=points, skillSeconds=up, localBursts=local, burns=burns,
                observed="bursts" in ctx, blaze=bool(ally), covered=False, ammo=0,
                blazeLayers=0, talentDamage=0, healPct=0)
    if not ally or not burns:
        return result
    gold=bool(ally.get("elite"))
    stats=DATA[BLAZE]["unit"]
    attack=stats["elite" if gold else "normal"]["atk"]+(stats["eliteModule"]["flat"]["atk"] if gold else 0)
    # 全场灼燃触发天赋，只有开技中的爆发才补子弹；不将天赋重复算到余的单体伤害中。
    blast=windows(BLAZE,gold,seconds)
    overlap=sum(max(0,min(y,b)-max(x,a)) for x,y in spans for a,b in blast)
    fraction=((1+bonus)*sum(b-a for a,b in blast)+atk*overlap)/max(1,(1+bonus)*seconds+atk*up)
    live=round(fraction*burns)
    covered=bool(ally.get("pos") and points and any(
        reach(dict(ally,facing=f),tuple(ally["pos"])).intersection(points)
        for f in ([ally["facing"]] if ally.get("facing") else DIRECTIONS)))
    result.update(covered=covered,ammo=live*2,
                  talentDamage=round(attack*(burns*(1+bonus)+live*(.85 if gold else .70))*(3.5 if gold else 2.5)),
                  healPct=burns*(12 if gold else 6),
                  blazeLayers=min(burns,12)*(1+gold) if covered and "炎" in active else 0)
    return result


def blaze_link(q, elite, active, field, spot, ctx, facing=None):
    """先有余再拿烛煌时，同样按能留下的前排与试排后的射程计。"""
    tank=next((u for u in field if u["name"]==YU and u.get("pos")),None)
    if not tank:
        return None
    rest=[a for a in field if a is not tank and a["name"]!=BLAZE]
    new=dict(name=BLAZE,elite=elite,pos=spot,facing=facing)
    if not spot and q.board:
        points=contact(q.board,rest,tank["pos"],q.s.get("laneLoads"))
        used={tuple(u["pos"]) for u in field if u.get("pos")}
        new["pos"]=next((p for p in sorted(q.board.grid.keys()-used)
                         if legal(q,BLAZE,p) and any(reach(dict(new,facing=f),p).intersection(points)
                                                    for f in DIRECTIONS)),None)
    return forecast(q,bool(tank.get("elite")),active,rest+[new],tank["pos"],ctx)


def link_points(fire):
    """全场天赋与同期弹药独立有用，覆盖阻挡点再计入对爆发中目标的追击。"""
    if not fire or not fire["talentDamage"]:
        return 0
    return min(10,fire["burns"]+fire["ammo"]*.5+3*fire["covered"])


def reserve_blocker(q):
    """只把能在缺口接敌的整备区三挡算作替代。两路都空时不靠一人兜底。"""
    lanes=q.unguarded
    if isinstance(lanes,(list,tuple,set)) and len(lanes)>1:
        return
    if q.board:
        occupied={tuple(u["pos"]) for u in q.field if u.get("pos")}
        cells=set()
        for lane,path in q.board.paths.items():
            if lanes and isinstance(lanes,(list,tuple,set)) and lane not in lanes:
                continue
            for pos in path[1:-1]:
                if pos in occupied:
                    break
                if pos in q.board.walkable:
                    cells.add(pos)
    for u in q.bench:
        if u.get("benchOnly") or u.get("unavailable"):
            continue
        name=u["name"]
        unit=DATA[name]["unit"]
        if unit["position"]!="近战" or unit["elite" if u.get("elite") else "normal"]["blockCnt"]<3:
            continue
        if not q.board or any(legal(q,name,p) for p in cells):
            return name


def repeat_defer(q,row):
    """只限制另付钱买普通余。首张、当场三连和指定目标由调用方单独处理。"""
    held="已有金余" if q.held[YU]>q.plain[YU] else "已有余"
    if not q.shortage["front"] or q.env["air"]>=.9:
        return held+"，没有额外阻挡需求，留钱找输出和叠层"
    spare=reserve_blocker(q)
    if spare:
        return f"{held}，先调入整备区的{spare}补前排，不卖牌追余"
    if row["use"]=="整备区" or (row.get("yu") or {}).get("contacts")==():
        return held+"，第二名余暂时没有有效接敌位"
    row["checkFit"]=held+"，先核对缺口能否换位解决，再考虑买余补防"


def priority(q, row, profile):
    """只提升有合法上场方案的首张，保留现有的同名、合成及保岗位规则。"""
    if row.get("defer"):
        profile.update(intent=0,why=row["defer"],seek=False,routePriority=False)
        return
    if profile["ownedCopies"] or row.get("excluded"):
        return
    yan="炎" in q.primary_goals
    pair=row.get("yu")
    if not pair or not profile["usable"]:
        if (yan and row["use"]=="整备区" and len(q.bench)<RULES["maxDeck"]
                and q.s["round"]<13 and not q.danger and q.env["air"]<.9):
            row["checkFit"]="余暂缺安全上场位置，先核对能否腾出前排"
            row["buyScore"]=max(65,row["buyScore"])
            profile.update(intent=68,why=row["checkFit"])
        return
    if (row["replace"] in ("风絮","仇白","赤刃明霄陈",BLAZE,"华法琳") or
            pair["contacts"]==() or q.env["air"]>=.9):
        return
    need=q.shortage["front"]
    if not yan and not need:
        return
    # 战力、预计叠层和烛煌增益分别计价。高层炎不额外重复乘攻击系数。
    combat=row["combat"]
    stacks=row["layers"]["gain"].get("炎",0)
    value=round(43+.43*combat,1)
    if not yan:
        value=min(75,41+.35*combat)
    else:
        value+=min(7,stacks*1.15) if q.s["round"]<14 else 0
        if need:
            value+=9
        if pair["talentDamage"]:
            value+=min(10,4+pair["burns"]+.6*pair["ammo"]+int(pair["covered"]))
    value=round(min(95,value),1)
    why=f"余三挡，预计触发{pair['burns']}次灼燃，炎+{stacks}"
    if pair["blaze"] and pair["burns"]:
        why+=f"，烛煌天赋约{pair['talentDamage']}伤、补{pair['ammo']}发，覆盖内炎+{pair['blazeLayers']}"
    profile.update(intent=value,role="战斗叠层" if stacks else "主力战斗",routePriority=True,
                   filler=False,why=why)
    row["buyScore"]=max(value,row["buyScore"])
    row["reasons"].append(why)
