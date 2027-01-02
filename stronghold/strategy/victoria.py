"""洛洛「自发制造」的可用性、边际招募价值和穿装计划。只读当前已核实的状态。"""
from collections import Counter

from stronghold.core.board import shop

from stronghold.strategy.operator_traits import DATA, affiliations, equipment_names, member_bonds

ROUTE = "洛洛维"
VI, AG, GUARD = "维多利亚", "灵巧", "坚守"
M, J, STAINLESS, S, W = "莫菲丝", "涤火杰西卡", "白铁", "塞雷娅", "水灯心"
HAMMER, KNIFE, TONIC, SPEED = "维式重锤", "伊比利亚骨刺刀", "多功能补剂", "加速维式重锤"
CORE = (M, J, STAINLESS, W, "凯瑟琳", "慕斯")
SUPPORT = (S, "华法琳", "云迹", "承曦格雷伊", "空弦", "渡桥", "青枳", "隐德来希")
BAND = {"洛洛", "自发制造", "洛洛「自发制造」", "洛洛（自发制造）", "band_victoria", ROUTE}
# 只把能留在身上的常规装备当廉价填空。一次性道具、合成组件和副作用装备不在内。
FILL = {"坚守盾牌", HAMMER, "萨尔贡浓茶", "聚合急救箱", "灵巧涡轮手套",
        "奥术法阵", "莱塔尼亚小鼓", "炎国短刀", "卫戍推荐信", "护盾无人机"}
TOY = "见钱眼开玩偶"
# 获得时产出背包物品。实际种类、槽位和合成结果须在游戏中核实，不能凭特质写入库存。
GEAR_GIVERS = {"承曦格雷伊", "凯瑟琳", "车尔尼", "卡涅利安", "耶拉", "奥尔佳", "缪尔赛思", "诗怀雅"}
CONSUMED = frozenset(n for n,g in shop.GEAR.items() if g.get("effects") and g["effects"][0].startswith("消耗"))
SPECIAL = {KNIFE, TONIC, "精准狙击镜", "不退者之盾", "迅捷作战粮", "佣兵名牌", "瓶装烈性反应"}


def enabled(s):
    """不凭自选池猜测开局。明确的其他协议优先于旧快照里的路线名。"""
    protocol = s.get("openingProtocol") or s.get("protocol")
    if s.get("route") == "关闭":
        return False
    return protocol in BAND if protocol else s.get("route") == ROUTE


def usable(u):
    return not (u.get("unavailable") or u.get("benchOnly"))


def candidates(s, pool):
    own = {u["name"] for u in s.get("roster", []) if usable(u)}
    available = {n for n,c in pool.cards.items() if c.remaining} | own
    banned = set(s.get("banned") or [])
    live = available - banned
    homes = sorted(n for n in live if VI in affiliations(n))
    missing = [n for n in (M, J, STAINLESS) if n not in live]
    reasons = ["缺少" + "、".join(missing)] if missing else []
    if VI in pool.bonds or len(homes) < 6:
        reasons.append("六维名单不足")
    for b in (AG, GUARD):
        if sum(b in affiliations(n) for n in live) < 2:
            reasons.append(b + "不足两名")
    early = [n for n in homes if (DATA[n].get("tier") or 5) <= 4]
    score = 100 - 30*len(reasons) - 8*sum(n not in live for n in (W,S,"华法琳","云迹","凯瑟琳"))
    if len(early) < 5:
        score -= 12
    return dict(viable=not reasons, score=max(0,score), missing=reasons, members=homes,
                early=early, live=sorted(live.intersection(CORE + SUPPORT)))


def route(s, pool):
    bp = candidates(s, pool)
    held = {u["name"] for u in s["roster"] if usable(u)}
    missing = [n for n in (M,J,STAINLESS,W,S,"凯瑟琳","慕斯","华法琳") if n not in held]
    if s["level"] < 4:
        missing = ["云迹","承曦格雷伊","空弦","渡桥"] + missing
    seek = [n for n in missing if n in bp["live"]]
    goals = {VI:None, AG:180, GUARD:None}
    if s["round"] < 11 and "云迹" in bp["live"]:
        goals["奇迹"] = 100
    have = sorted(held.intersection(bp["live"]))
    pick = dict(name=ROUTE,score=bp["score"],bp=bp["score"],goals=goals,held=have,
                seen=[],seek=seek,depth=3+len(have),finishers=[M] if M in bp["live"] else [],
                viability=bp)
    # 已锁定洛洛时继续给出残阵的备选解，但不会承诺能拿到池外卡。
    return dict(picks=[pick],blocked={},alternatives=[],pivot=False,previous=ROUTE,
                applied="bondGoals" not in s)


def names_of_gear(s):
    result = Counter(equipment_names(s.get("inventory")))
    for u in s.get("roster", ()):
        result.update(equipment_names(u.get("equipment")))
    return result


def advanced(raw):
    if isinstance(raw,dict):
        return bool(raw.get("elite") or raw.get("advanced") or raw.get("name","").endswith("★"))
    return isinstance(raw,str) and raw.endswith("★")


def worn(items):
    """已穿装备不局限于主动采购名单。身份牌、玩偶等消耗品不会形成持装者。"""
    return [n for n in equipment_names(items) if n not in CONSUMED and (n in shop.GEAR or n.endswith(HAMMER))]


def attack_effects(u,active,layers):
    """按本体实装估计伤害，不把增伤变成面板攻击，不预支共享或卡尔顿的碰撞。"""
    raw=u.get("equipment") or []
    if isinstance(raw,str):
        raw=[raw]
    if not worn(raw):
        return 1.,0.
    bonus=1.25+.008*layers.get(VI,0) if active.get(VI,0)>=3 and VI in member_bonds(u) else 1.
    arts=sum(.50 if advanced(x) else .25 for x in raw if KNIFE in equipment_names([x]))
    return bonus,arts


def wearable(n):
    return n in FILL or n in SPECIAL or n.endswith(HAMMER)


def acquisition_gift(state,name):
    """区分干员自带的赠品和洛洛制造。两者可在同一笔购买各产生一件。"""
    if enabled(state) and name in GEAR_GIVERS:
        state["victoriaPending"]=state.get("victoriaPending",0)+1


def purchase(state,name):
    """仅由已核实的商店买人回执推进。三选一、赠牌、卖人不推进制造计数。"""
    acquisition_gift(state,name)
    if not enabled(state) or VI not in affiliations(name):
        return
    value=state.get("victoriaPurchases",0 if state["round"]==1 else None)
    if type(value) is int and value>=0:
        state["victoriaPurchases"]=value+1
        if (value+1)%3==0:
            state["victoriaPending"]=state.get("victoriaPending",0)+1


def snapshot(q):
    members = {u["name"] for u in q.roster if usable(u) and VI in member_bonds(u)}
    equipped = sum(bool(worn(u.get("equipment"))) for u in q.field if usable(u))
    bag = len({n for n in equipment_names(q.s.get("inventory")) if wearable(n)})
    solos = Counter(u["name"] for u in q.roster if usable(u) and "独行" in member_bonds(u))
    capacity = sum(usable(u) for u in q.roster) - sum(solos.values()) + max(solos.values(), default=0)
    missing = max(0, min(q.limit,capacity)-equipped-bag)
    gear = names_of_gear(q.s)
    speed = 30 if gear[SPEED] else 0
    count=q.s.get("victoriaPurchases",0 if q.s["round"]==1 else None)
    progress=count%3 if type(count) is int and count>=0 else None
    return dict(members=members,equipped=equipped,bag=bag,missing=missing,gear=gear,progress=progress,
                agility=max(0,210-speed-q.layers.get(AG,0)))


def support_value(q, n):
    """首张辅助在当前阵容仍能提供的价值。单次获得的赠品单独报价。"""
    r = q.s["round"]
    agility = q.victoria["agility"]
    if n == "承曦格雷伊" and r <= 10:
        # 敌群密度、尚缺的灵巧以及已有终端决定是否还需要过渡群攻。
        crowd = min(1., max(0., q.env["crowd"]))
        score = 44 + round(32*crowd) + 12*bool(agility)
        score -= 9*bool(q.held[M]) + 6*max(0, r-8)
        return score, "群攻覆盖密集波次、补灵巧"
    if n == "云迹" and r <= 10 and (agility or q.layers.get("奇迹",0)<100):
        return (94 if q.s["level"] <= 2 else 78), "灵巧和奇迹双线成长"
    if n == "华法琳" and agility and r < 15:
        return 86, "搭高频技能叠灵巧，兼顾治疗"
    if n in ("空弦", "渡桥") and r <= 9:
        partner = "渡桥" if n == "空弦" else "空弦"
        return (88 if q.held[partner] else 73 if n=="空弦" else 51), "两人面对面，按远见档位获取资金"
    if n == "隐德来希" and agility and r < 15:
        return 77, "补灵巧后让位给终盘共享者"


def adjust(q,n,row):
    """基于持牌、可用槽、已有精锐和时点修正购买收益，不改基础战力。"""
    if row.get("excluded") or n == q.s.get("target") or n in (q.s.get("targets") or []):
        return
    v = q.victoria
    r, lv = q.s["round"], q.s["level"]
    owned, merged = q.held[n], row["elite"]
    elite = owned > q.plain[n]
    need = n not in v["members"] and len(v["members"]) < 6
    last = r == 15
    profile = row["lineup"]
    base = row["buyScore"]
    pts, why, role = None, "", "叠层辅助"
    if n == M:
        pts, why, role = (100 if not owned or merged else 91), "莫菲丝主输出，优先到手和精锐", "输出核心"
    elif n == J:
        pts = 99 if not owned or merged else 92
        why, role = "按场上持装人数叠维和坚守，优先精锐", "叠层核心"
    elif n == STAINLESS:
        pts = (96 if not owned and not last else 85 if need else 80 if merged else 64 if q.held[J] else 43)
        why = "升级装备，核心成型前优先第一张" if not last else "终局只计六维与开技共享"
    elif n == W:
        pts = (94 if need and (q.held[J] or q.held[M]) else 82 if need else 86 if merged else 65)
        why = "补维和灵巧，六维开技后才计共享"
        if row.get("soloSwap") and (row["soloSwap"]["field"] or row["soloSwap"].get("extraOut")):
            # 退下旧前排有部署与战力成本，不能按空位招募的满分计算。
            pts -= min(10, round(row["penalty"]*.35))
            why += "，已扣换人代价"
    elif n == S and q.held[J]:
        pts = (96 if not owned else 81 if merged else 54)
        why = "面向涤火杰西卡复制持装叠层并开坚守"
    elif n == "凯瑟琳" and (lv>=3 or q.held[J]):
        pts = (87 if need else 81 if merged else 63 if v["missing"] else 44)
        why = "获得重锤，补充持装人数和本家"
    elif n == "慕斯" and lv>=3:
        pts = (83 if need and len(v["members"])>=4 else 72 if need else 53)
        why = "低价凑维，攻回开技共享"
    elif VI in affiliations(n) and need and lv>=4:
        pts = 81 if len(v["members"])==5 else 63
        why = "补齐不同名本家，缺六人时可替补"
    elif (support := support_value(q,n)) and (not owned or n in ("云迹","华法琳","承曦格雷伊")):
        pts, why = support
        if n == "承曦格雷伊":
            if owned and not merged:
                pts = min(65, pts)
            if v["missing"] and not last:
                pts += 8
                why += "，附赠装备仅在获得时估一次"
        elif n == "云迹" and merged:
            pts = 94
        elif n == "华法琳" and owned and not merged:
            pts = 66
    elif n in ("星源","复奏","星极") and r<=7 and not owned and q.held["云迹"] and "奇迹" not in q.active:
        pts, why = 80, "配云迹点亮奇迹"
    elif n == "铃兰" and not owned and q.held["凯瑟琳"] and r<=12:
        pts, why = 69, "可朝向凯瑟琳再拿锤子"
    elif n in ("陨星","卡达","霜叶") and not owned and r<=6:
        pts, why = 81 if n!="霜叶" else 72, "过渡兼叠灵巧"
    elif n == "伊桑" and not owned and lv==4 and not q.held[J] and len(v["members"])>=2:
        pts, why = 73, "复核场上最多盟约后检索本家"
    if elite and n in CORE + SUPPORT:
        pts, why = (64 if merged and lv==4 and not q.held[M] else 27), "已有精锐，额外副本不增加六维人数"
    elif last and owned and not merged and pts is not None:
        pts, why = 24, "最后回合不留无后续的对子"
    elif merged and lv==4 and not last and not (q.held[M]>q.plain[M]) and not row.get("defer"):
        tier = DATA[n].get("tier") or 5
        if not row.get("checkFit") and (pts or 0)<78 and tier<=3:
            pts, why = 78, "只差一张可在四本碰五阶莫菲丝"
    if pts is None:
        if (lv>=4 and not q.danger and not merged and not row.get("strong") and
                not set(row["reasons"]) & {"补前排","缺治疗","补对空"} and not profile.get("requested")):
            row["buyScore"] = min(base, 39)
            profile.update(intent=min(45,profile["intent"]),routePriority=False)
        return
    if row.get("defer") and n not in CORE:
        return
    if pts>=70 and n in CORE and not elite:
        row.pop("defer",None)
    # 保留低本首发与实际救场价值，晚期无用副本不保底。
    if not owned and (row.get("openingPick") or q.danger and row.get("strong")):
        pts = max(base,pts)
    if (v["progress"]==2 and VI in affiliations(n) and pts>=45 and not elite
            and n not in (q.s.get("eliteChoices") or ()) and not last and not row.get("defer")):
        pts=min(100,pts+(8 if v["missing"] else 4))
        why+="，再买一名本家触发制造，实际赠品待核对"
    high = pts>=70
    if high and not row.get("defer"):
        profile.update(filler=False,rewardOnly=False,seek=True,routePriority=True,role=role)
        if profile.get("triple"):
            profile["triple"]["rewardOnly"] = False
        if n in CORE and not merged and row["breaks"] and len(q.bench)<9:
            # 仅留在备战，排阵器全局重排，不按评分试换拆掉实际阵容。
            row.update(use="整备区",replace=None,breaks=[])
            profile["usable"]=False
    elif pts<45:
        profile.update(routePriority=False,seek=False)
    row["buyScore"] = pts
    profile.update(intent=pts,why=why)
    row["victoria"] = dict(base=base,score=pts,reason=why)
    row["reasons"].insert(0,why)


def equipment(q,n,cost):
    """下一件的边际收益。只有尚有可穿装的人，才给普通填空装备叠层分。"""
    v=q.victoria
    r=q.s["round"]
    owned=v["gear"][n]
    target=None
    left=q.s.get("coins",0)-(q.s.get("upgradeReserve") or 0)-cost
    reserve=3+int(not q.s.get("free"))
    if n==TOY and not owned and 0<cost<2 and r<15 and left>=reserve and not q.danger:
        # 回款在实际消耗后的下轮才兑现，本轮只给折现差额，另比剩余资金能否继续找牌。
        from stronghold.market.offer_value import GOLD, PASS
        return dict(name=n,buyScore=PASS+GOLD*2*.85,focusDelta=0,target=None,weight=1.,
                    reason="消耗后下轮回款2金，本轮保留找牌预算，不计持装",victoria=True,
                    investment=True,lockGear=False)
    if not wearable(n):
        return
    if n==KNIFE and owned<2:
        score, target, why = (99 if not owned else 94), M, "卡尔顿普通法伤触发骨刺刀"
    elif n==TONIC and not owned and (q.held[J] or q.held[M] or q.s["level"]>=4):
        score, why = 89, "第一件补剂，六维共享临时层数"
    elif n=="佣兵名牌" and len(q.active)>=4 and owned<2:
        score,why=78+min(12,len(q.active)), "按实际激活的盟约数量加攻和生命"
    elif n=="瓶装烈性反应" and v["gear"]["灼燃维式重锤"] and not owned:
        score,why=81,"已有灼燃锤，须核实首领能进入元素爆发"
    elif n=="精准狙击镜" and not owned and (q.held[M] or q.held[J]):
        score,why=76,"按首领中心距离核实狙击镜"
    elif n=="迅捷作战粮" and not owned and len(v["members"])>=5 and q.active.get("绝技",0)<5:
        score, target, why=73,STAINLESS,"辅助慢启动的装备共享者"
    elif n=="不退者之盾" and r>=13 and not owned and q.held[M]:
        score,target,why=73,M,"首领战防控备选"
    elif (n==HAMMER and not owned and v["missing"] and not v["bag"] and not v["equipped"]
          and STAINLESS in v["members"] and M in v["members"] and J not in v["members"]
          and cost<=1 and (not cost or left>=reserve) and r<14):
        score,target,why=78,STAINLESS,"白铁和莫菲丝已到，先备第一件廉价常驻装，杰西卡到场前不计层"
    elif n in FILL and not owned and v["missing"] and J in v["members"]:
        # 同名普通装可能合成，不能预支多一人持装的收益。
        active = {VI,GUARD}.intersection(q.active)
        step = 4 if q.held[J]>q.plain[J] else 2
        crosses = VI in active and (q.layers.get(VI,0) + step*v["equipped"])%25+step>=25
        # 只估额外一名穿装者。塞雷娅必须在排阵确认朝向后才算双份。
        gain = step*len(active)
        score = min(92,(73 if cost<=1 else 54)+min(12,gain*3)+6*int(crosses))
        score -= 15*int(not active) + 13*int(r>=14)
        if n=="卫戍推荐信" and r<14 and active:
            score+=8
        if not active and len(v["members"])>=3 and r<14:
            score+=13  # 有调入点亮的机会，不把整备区盟约写成实际激活
        why = f"尚有{v['missing']}个空手位置，若杰西卡上场且多穿一人，按当前点亮盟约共多{gain}层"
    else:
        return
    return dict(name=n,buyScore=score,focusDelta=0,target=target,weight=1.,reason=why,
                victoria=True,lockGear=(n in {KNIFE,TONIC} and score>=88))


def protected(q):
    if not q.victoria:
        return {}
    v=q.victoria
    keep={n:"洛洛维核心" for n in (J,M,STAINLESS) if q.held[n]}
    if q.held[J] and q.held[S]:
        keep[S]="复制持装叠层，兼顾坚守"
    if len(v["members"])<=6 and (q.held[M] or q.held[J]):
        for n in v["members"]:
            keep.setdefault(n,"保留六维候选")
    return keep


def gear_plan(s,team):
    """仅提出分配顺序。按实际槽位复核，未确认的穿装绝不写回阵容或计入层数。"""
    if not enabled(s):
        return []
    available={u["uid"]:worn(u.get("equipment")) for u in team}
    current={u["uid"]:u for u in team}
    r=s["round"]
    bag=s.get("inventory") or []
    result=[]
    # 白铁的空槽先留给高价值的待加工装备，避免廉价重锤先占位置。
    def order(pair):
        names=equipment_names([pair[1]]) if isinstance(pair[1],(dict,str)) else []
        if KNIFE in names:
            return 0
        if any(n in SPECIAL or n==SPEED for n in names):
            return 1
        return 2
    for slot,raw in sorted(enumerate(bag,1),key=order):
        if not raw or not isinstance(raw,(str,dict)):
            continue
        items=equipment_names([raw])
        if not items or not wearable(n:=items[0]):
            continue
        gold=advanced(raw)
        def priority(i):
            u=current[i]
            name=u["name"]
            core=VI in member_bonds(u)
            if n==KNIFE and name==M:
                return 120 if gold or r==15 else 78
            if name==STAINLESS and r<15 and n==HAMMER and not gold and not available[i]:
                return 64
            if name==STAINLESS and r<15 and not gold and n in {TONIC,SPEED,KNIFE,"精准狙击镜","佣兵名牌"}:
                return 100 if r<=13 or n!=KNIFE else 95
            if n==KNIFE:
                return 0
            if name==M and n!="终极维式重锤" and r<15:
                return 0
            if n=="迅捷作战粮" and name in (STAINLESS,J,"凯瑟琳"):
                return 94
            if n==TONIC and core and name!=M:
                pos=u["pos"]
                near=sum(1 for v in team if VI in member_bonds(v) and
                         max(abs(pos[0]-v["pos"][0]),abs(pos[1]-v["pos"][1]))<=1)
                return 50+6*near+10*(name==W and u.get("elite"))
            if n=="终极维式重锤" and name==M:
                return 97
            if n in SPECIAL or n.endswith(HAMMER) and n!=HAMMER:
                return (40+20*core+10*(name in (W,J,"慕斯"))+8*(not available[i])) if name!=M else 53
            return 30+5*core if not available[i] else 0
        choices=[(priority(i),i) for i,items in available.items() if len(items)<2
                 and "变形同构体" not in items and (n not in items or n==KNIFE and gold)]
        if choices and (best:=max(choices))[0]>0:
            i=best[1]
            available[i].append(n)
            result.append(dict(bagIndex=slot,gear=n,uid=i,name=current[i]["name"],pos=current[i]["pos"],
                               forge=current[i]["name"]==STAINLESS and not gold and r<15))
    return result
