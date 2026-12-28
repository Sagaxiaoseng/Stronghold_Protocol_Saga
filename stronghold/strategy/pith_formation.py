"""Pith 阿戈尔左场的开战核对。仅做离线估算，不接管游戏。
规则 https://prts.wiki/w/卫戍协议·规程/PRTS盟约记录/盟约报告
部署 https://prts.wiki/w/卫戍协议/帮助
战术 https://takina.moe/blog/stronghold-protocol/pith-casimir-aegir
"""
from collections import defaultdict
from stronghold.core.board import Board, DIRECTIONS, _box
from stronghold.combat.boss_position import hitbox
from stronghold.combat.boss_aggro import deployment_order
from stronghold.strategy.operator_traits import DATA, member_bonds, equipment_names
from stronghold.strategy.ratings import activated, counts
from stronghold.strategy.lineup_value import agility_sources, attack_bonus

PITH = "盟约·辅助干员"
CLEM = "克莱门莎"
SKADI = "浊心斯卡蒂"


def example(stage="mid"):
    """可直接传入 audit。示例是左场、无装备和假设层数，非实战读数。"""
    if stage == "mid":
        names = [PITH,"安哲拉","砾","幽灵鲨","角峰","褐果","云迹","卡达"]
        poses = "32上 33左 23右 34右 31右 12右 22右 21右"
        options = dict(round=7,level=4,pithFood=[2,3],layers={"阿戈尔":12,"灵巧":20},
                       airPaths=[[[4,4],[4,3],[4,2],[4,1]]])
    elif stage == "cloud":
        s = example("mid")
        s.update(round=8,layers={"奇迹":50,"灵巧":30,"阿戈尔":12})
        s["roster"][2].update(name="星源")
        s["roster"][6].update(elite=True)
        s["roster"][7].update(name="华法琳",facing="上")
        return s
    elif stage == "bridge":
        # 未开六阿时，水月不能指望吞噬后复活。改放侧后方共享灵巧。
        s = example("late")
        s["roster"][0].update(pos=[5,4])
        s["roster"][4].update(pos=[4,4],facing="上")
        s["roster"][7].update(name="星源")
        s["pithFood"] = [7]
        return s
    elif stage == "late":
        names = [PITH,CLEM,SKADI,"帕拉斯","水月","褐果","乌尔比安","安哲拉"]
        poses = "44右 53右 52左 41上 54右 32右 63右 34上"
        options = dict(round=14,level=6,pithFood=[5,7],layers={"阿戈尔":80,"灵巧":80,"聚合":40},
                       bossCenter=[8,3],bossSize=[3,5])
    else:
        raise ValueError("stage 应为 mid、cloud、bridge 或 late")
    roster = [dict(uid=i,name=name,pos=[int(p[0]),int(p[1])],facing=p[2],elite=False)
              for i,(name,p) in enumerate(zip(names,poses.split()),1)]
    return dict(map="m12",mode="个人20",roster=roster,laneLoads={"上":1,"下":1},**options)


def _marks(order, eaters, front):
    """按部署顺序分配标记。同一来源不重复，先标记者优先，不能反吃已标记自己的干员。"""
    marked = defaultdict(list)
    for source in order:
        if source not in eaters:
            continue
        target = front.get(source)
        while target is not None and target != source:
            if target in marked.get(source, ()) or source in marked.get(target, ()):
                break
            marked[source].append(target)
            if target not in eaters:
                break
            target = front.get(target)
    return dict(marked)


def _panel(u, active, layers, aegir):
    # 使用策略特供面板。Pith 在普通补位库中是另一位术师。
    data = DATA[u["name"]]
    role = data["unit"]
    elite = bool(u.get("elite"))
    stats = role["elite" if elite else "normal"]
    flat = (role.get("eliteModule") or {}).get("flat",{}) if elite else {}
    bonds = member_bonds(u)
    gear = set(equipment_names(u.get("equipment")))
    # 速查表的策略专属特质只加自己。作为食材仍传出基础攻击，继承攻击也不再乘此倍率。
    personal = (.4 if elite else .2) if u["name"]==PITH else 0
    hp_inc = personal + ((.35 + .01*layers.get("阿戈尔",0)) if aegir else 0)
    if "乌萨斯" in active and set(bonds)&{"乌萨斯","调和"}:
        hp_inc += .10 + .003*layers.get("乌萨斯",0)
    hp_inc += .4*("蜂鸣器" in gear) + .15*("雪祀之衣" in gear) + .25*("歌利亚头盔" in gear)
    hp = (stats["maxHp"]+flat.get("maxHp",0))*(1+hp_inc)
    assist = .15+.012*layers.get("助力",0) if "助力" in active else 0
    df = (stats["def"]+flat.get("def",0))*(1+assist+.2*("坚守盾牌" in gear))
    block = max(0,stats["blockCnt"]+2*bool(gear&{"不退者力场","不退者卫护系统"})
                +int("乌萨斯呼吸器" in gear)-int("雪祀之衣" in gear))
    atk = stats["atk"] + flat.get("atk",0)
    before = atk*(1+personal+attack_bonus(bonds,active,layers,role["position"]=="远程"))
    return dict(name=u["name"],baseAtk=atk,baseBlock=block,atkBefore=u.get("currentAtk",before),
                hpBefore=u.get("currentHp",round(hp,2)),maxHp=u.get("maxHp",round(hp,2)),
                defense=u.get("currentDef",df),tier=data.get("tier",0),
                skill=(role.get("skill") or {}).get("index"))


def audit(s):
    """审计左场开战快照。pithFood 是允许进入吞噬链的 uid 集合。未指定则要求复核。
    currentHp/Def/Atk 均为吞噬前读数。airPaths 为若干条格坐标序列。未读到时不声称已覆盖。
    combatStacks 仅控制战中获得的层数，默认领袖轮不叠，可按实际版本覆写。
    """
    board = Board(s["map"],s.get("closed",()),s.get("opened",()))
    field = {}
    at = {}
    poses = {}
    areas = {}
    flags = []
    for u in s["roster"]:
        if not u.get("pos"):
            if u.get("deploy"):
                raise ValueError("在场干员缺坐标")
            continue
        i = u["uid"]
        name = u["name"]
        if name == "Pith":
            raise ValueError("请使用策略卡名称盟约·辅助干员，Pith 在数据中指补位术师")
        role = DATA[name]["unit"]
        pos = tuple(u["pos"])
        tile = board.grid.get(pos,"#")
        if i is None or i in field or pos in at or u.get("facing") not in DIRECTIONS:
            raise ValueError("重复编号、重叠或朝向不明")
        if tile not in ".=!mgs" and not (tile=="^" and role["position"]=="远程"):
            raise ValueError(f"{name} 不可部署于 {pos}")
        if pos in map(tuple,s.get("avoidTiles",())):
            raise ValueError(f"{name} 占用避让格 {pos}")
        field[i] = u
        poses[i] = pos,u["facing"]
        at[pos] = i
        areas[i] = _box(role["rangeIds"][int(bool(u.get("elite")))],pos,u["facing"])
    if not field or len(field)>s.get("maxBoard",8):
        raise ValueError("检查场上人数")
    order = deployment_order(poses)
    active = activated(counts(s["roster"]))  # 奇迹、投资人和远见含整备区
    layers = s.get("layers",{})
    eaters = {i for i,u in field.items() if "阿戈尔" in active and
              set(member_bonds(u)) & {"阿戈尔","调和"}}
    front = {}
    for i,((x,y),d) in poses.items():
        dx,dy = DIRECTIONS[d]
        front[i] = at.get((x+dx,y+dy))
    marked = _marks(order,eaters,front)
    food = set(s.get("pithFood") or ())
    if food-field.keys():
        flags.append("预定食材不在场上，请核对编号和整备区")
    rows = {i:_panel(u,active,layers,i in eaters) for i,u in field.items()}
    for i,row in rows.items():
        targets = marked.get(i,())
        row["from"] = list(targets)
        row["extraAtk"] = sum(rows[j]["baseAtk"] for j in targets)
        row["atk"] = row["atkBefore"]+row["extraAtk"]
        row["block"] = row["baseBlock"]+sum(rows[j]["baseBlock"] for j in targets)
        row["hp"] = row["hpBefore"]
    down,revived,used,events = set(),[],set(),[]
    budget = 3 if active.get("阿戈尔",0)>=6 else 0
    for i,targets in marked.items():
        for j in targets:
            if j in down:
                continue  # 首次倒地清除该目标剩余标记，包括已立即复活者
            row = rows[j]
            used.add(j)
            damage = max(250,5000-row["defense"])
            row["hp"] = max(0,row["hp"]-damage)
            if not row["hp"]:
                down.add(j)
                if j in eaters and len(revived)<budget:
                    revived.append(j)
                    row["hp"] = row["maxHp"]
            events.append(dict(source=i,target=j,damage=damage,knockout=j in down,revive=j in revived))
    for i in order:
        if i in used-food:
            flags.append(f"未授权吞噬 {rows[i]['name']}#{i}")
        if i in food-used:
            flags.append(f"预定食材 {rows[i]['name']}#{i} 未入链")
    if food and not eaters:
        flags.append("三阿未激活")
    alive = {i:u for i,u in field.items() if i not in down or i in revived}
    main = {i for i,u in field.items() if u["name"] in (PITH,CLEM) or u.get("primary")}
    for i,u in field.items():
        if i not in alive and (i in main or u["name"]==SKADI):
            flags.append(u["name"]+"开战倒地")
    guards = {}
    for g,weight in s.get("laneLoads",{"上":1,"下":1}).items():
        if weight<=0:
            continue
        guards[g] = []
        for path in board.variants[g]:
            for k,pos in enumerate(path[1:-1],1):
                i = at.get(pos)
                if i in alive and rows[i]["block"]>0:
                    melee = DATA[rows[i]["name"]]["unit"]["position"]=="近战"
                    guards[g].append(dict(uid=i,point=path[k-1],front=melee))
                    break
            else:
                guards[g].append(dict(uid=None,point=None,front=False))
        if not all(contact["front"] for contact in guards[g]):
            flags.append(g+"路吞噬后无近战先接敌")
    agility,coverage = {},{}
    goal = hitbox(s["bossCenter"],s["bossSize"]) if s.get("bossCenter") and s.get("bossSize") else None
    medics = {i for i,u in alive.items() if DATA[u["name"]]["unit"]["profession"]=="医疗"}
    regen = {i for i,u in alive.items() if "聚合" in active and "聚合" in member_bonds(u)}
    for i,u in alive.items():
        pos = poses[i][0]
        agility[i] = [v["uid"] for v in agility_sources(pos,active,layers,alive.values())]
        skadi = [j for j in alive if rows[j]["name"]==SKADI and pos in areas[j] and j!=i]
        points = {g:all(h["point"] in areas[i] or h["uid"]==i for h in contacts)
                  for g,contacts in guards.items()}
        normal = [j for j in medics if i!=j and pos in areas[j] and rows[i]["name"]!=SKADI]
        sources = [j for j in regen if pos in areas[j]]
        hps = sum(rows[j]["atk"] for j in sources)*(.16+.0012*layers.get("聚合",0))
        # 本机浊蒂为二技能。仅报告开技后的鼓舞潜力，不把未开技时段算作常驻。
        inspire = max((rows[j]["atk"]*(.45 if alive[j].get("elite") else .30)
                       for j in skadi if rows[j]["skill"]==2),default=0)
        coverage[i] = dict(lanes=points,medics=normal,regen=sources,regenHps=round(hps,2),
                           boss=bool(goal & areas[i]) if goal else None,skadi=skadi,
                           s2InspireAtk=round(inspire,2))
        if i in main:
            if not agility[i] and (u["name"]==CLEM or "灵巧" in active):
                flags.append(u["name"]+"未获灵巧")
            if goal and not coverage[i]["boss"]:
                flags.append(u["name"]+"普攻未覆盖指定首领")
            if u["name"]==CLEM and any(rows[j]["name"]==SKADI for j in alive) and not skadi:
                flags.append("浊心斯卡蒂未覆盖克莱门莎")
            if u["name"]==PITH:
                air = [bool(areas[i]&set(map(tuple,path))) for path in s.get("airPaths",())]
                coverage[i]["air"] = air
                if not all(air):
                    flags.append("Pith未覆盖全部指定空中来路")
                if not goal and points and not all(points.values()):
                    flags.append("Pith未覆盖两路接敌区")
    for i in {h["uid"] for entries in guards.values() for h in entries if h["uid"] is not None}:
        if not coverage[i]["medics"] and not coverage[i]["regen"]:
            flags.append(rows[i]["name"]+"接敌位无明确回复")
    return dict(ok=not flags,flags=flags,active=active,order=order,units=rows,
                chains=[[*reversed(marked[i]),i] for i in order if marked.get(i)],
                events=events,revived=revived,revivesLeft=budget-len(revived),
                survivors=list(alive),guards=guards,agility=agility,coverage=coverage,
                gainedAegir=sum(rows[j]["tier"] for j in used) if s.get("combatStacks",s["round"]<14) else 0)
