"""四合院首领阶段的现货。装备只报有确定对象的边际价值。"""
from stronghold.core.board import RULES, shop
from stronghold.strategy.courtyard import enabled
from stronghold.strategy.operator_traits import equipment_names, member_bonds


PROJECT = "博士投影"
SCOPE = "精准狙击镜"
SHIELD = "护盾无人机"
RATION = "迅捷作战粮"
ITEMS = {PROJECT, SCOPE, SHIELD, RATION}


def established(s):
    """已经能组织关底阵容时，边际战力必须能兑现才买。"""
    if not enabled(s) or s["round"] < 14:
        return False
    live = [u for u in s["roster"] if not (u.get("benchOnly") or u.get("unavailable"))]
    return (len(live) >= s.get("maxBoard", RULES["maxBoard"])
            and any(u["name"] == "维什戴尔" for u in live)
            and len({u["name"] for u in live if "精准" in member_bonds(u)}) >= 3
            and len({u["name"] for u in live if "灵巧" in member_bonds(u)}) >= 2)


def late_use(s, card):
    """给满编四合院过滤单纯依赖叠层、未来连碰或无效替换的候选。"""
    name = card["name"]
    if card.get("kind") != "unit" or not established(s):
        return
    if (name == s.get("target")
            or card.get("merge") or card.get("cycle") or card.get("firstCarry")):
        return
    copies = [u for u in s["roster"] if u["name"] == name]
    if copies and (sum(bool(u.get("elite")) for u in copies)>=2
                   or any(u.get("elite") for u in copies) and not card.get("stackFit")):
        return "已有精锐，关底不从第一张白卡重追"
    if s["round"] == 15 and copies:
        return "末轮不为未来三连买对子"
    # 能立即完成关键转职时单列复核。不能把已分配给终端的仅有狙击镜预支给其他干员。
    if name == "缪尔赛思":
        return
    if name in (s.get("targets") or ()):
        return
    if card.get("lineup", {}).get("role") in ("过渡","羁绊补位","叠层","叠层辅助","叠层核心"):
        if card["dynamic"] < 75 and not card.get("lineup",{}).get("routePriority"):
            return "关底暂不为过渡牌或未来叠层花费"


def _carrier(s, name):
    if not enabled(s) or name not in ITEMS or s["round"] < 12:
        return
    roster = [u for u in s["roster"] if not (u.get("unavailable") or u.get("benchOnly"))]
    def count(b):
        return len({u["name"] for u in roster if b in member_bonds(u)})
    if name == PROJECT:
        if (s["round"] >= 15 or any(PROJECT in equipment_names(u.get("equipment")) for u in roster)
                or count("精准") < 3 and count("灵巧") < 2):
            return
        targets = ("维什戴尔", "圣聆初雪", "艾雅法拉")
        score, why = 94, "下一回合才升金，不计本轮战力"
    elif s["round"] < 14:
        return
    elif name == SCOPE:
        if count("精准") < 3:
            return
        targets = ("维什戴尔",)
        score, why = 93, "首领需在射程内且中心距离大于三格，按预计接敌点复查"
    elif name == SHIELD:
        if count("聚合") < 3:
            return
        targets = ("华法琳", "遥")
        score, why = 78, "三聚合治疗位提供护盾机会，不按必定触发计算"
    else:
        targets = ("铃兰",)
        score, why = 76, "首领战提早开出脆弱，需核实技能覆盖"
    for target in targets:
        peers = [u for u in roster if u["name"] == target]
        if not peers or any(name in equipment_names(u.get("equipment")) for u in peers):
            continue
        if name == PROJECT:
            if len(peers) != 1 or peers[0].get("elite"):
                continue
            if target != "维什戴尔" and count("奥术") < 2:
                continue
        elif not (name == RATION and s["round"] == 15 and established(s) and count("聚合") >= 3):
            peers = [u for u in peers if u.get("pos")]
        best = [u for u in peers if u.get("elite")] or peers
        if len(best) != 1:
            continue
        u = best[0]
        if u.get("uid") is None or len(equipment_names(u.get("equipment"))) >= 2:
            continue
        if name == SCOPE and not u.get("elite"):
            continue
        return dict(name=name, target=target, targetUid=u["uid"], targetPos=u.get("pos"),
                    buyScore=score, weight=1., focusDelta=0, bossGear=True, endItem=True,
                    reason=f"{name}给{target}，{why}")


def closing_offer(s, name, cost):
    if name not in ITEMS or cost == 0 or s["level"] < shop.GEAR[name]["tier"]:
        return
    bag = equipment_names(s.get("inventory"))
    if name in bag or len(bag) >= RULES["maxInventory"]:
        return
    quote = _carrier(s, name)
    if quote and name == PROJECT:
        left = s["coins"] - (s.get("upgradeReserve") or 0) - (cost or shop.GEAR[name]["basePrice"])
        if left < (4 if s["round"] < 14 else 0):
            return
    return quote


def transfer_step(s, formation):
    """逐件装到同一名已落位的空弦。重复物品、满装、需要顶替时保留人工核验。"""
    from stronghold.strategy.courtyard import ARCHER, ORB, MATERIAL
    from stronghold.strategy.operator_traits import extra_bond
    goal=(formation.get("courtyard") or {}).get("transfer") or {}
    if (not goal and enabled(s) and s.get("round")==15 and s.get("active",{}).get("奥术")==2
            and ORB in (s.get("inventory") or ())):
        # 末轮不估未来叠层。仅在已有法阵、已确认球、唯一目标能补出三奥术时完成转职。
        owners=[u for u in s["roster"] if u.get("pos") and u["name"]==ARCHER and not u.get("unavailable")
                and u.get("uid") is not None and equipment_names(u.get("equipment"))==[MATERIAL["奥术"]]]
        if len(owners)==1 and not any(u["name"]==ARCHER and extra_bond(u)=="奥术" for u in s["roster"]):
            goal=dict(uid=owners[0]["uid"],bond="奥术",material=MATERIAL["奥术"],ready=True,action="可直接装备")
    if (not enabled(s) or not goal.get("ready") or goal.get("action")!="可直接装备"
            or goal.get("bond") not in MATERIAL or s.get("transferTargets") is not None):
        return
    units=[u for u in s["roster"] if u.get("uid")==goal.get("uid") and u["name"]==ARCHER
           and u.get("pos") and not u.get("unavailable")]
    if len(units)!=1 or extra_bond(units[0]):
        return
    from stronghold.strategy.operator_traits import material_bond
    if not goal.get("material") or material_bond(goal["material"])!=goal["bond"]:
        return
    bag=s.get("inventory")
    if not isinstance(bag,list) or len(bag)>RULES["maxInventory"] or not all(isinstance(x,str) for x in bag):
        return
    kit=(goal["material"],ORB)
    worn=equipment_names(units[0].get("equipment"))
    if len(worn)>=2 or any(n not in kit for n in worn) or any((bag+worn).count(n)!=1 for n in kit):
        return
    # 从最后入包的一件开始，避免先取右侧物品导致另一件的格号受压缩规则影响。
    name=next(n for n in reversed(bag) if n in kit and n not in worn)
    return dict(op="equip",uid=units[0]["uid"],name=ARCHER,item=name,index=5-bag.index(name),
                why=f"空弦转{goal['bond']}，逐件核对装备后再判断下一件")


def equipment_step(s, formation):
    """只处理唯一、已知的背包槽。不会顶掉原装备，也不会给未落位的输出虚算增伤。"""
    bag = s.get("inventory")
    if not enabled(s) or not isinstance(bag, list) or not all(isinstance(x, str) for x in bag):
        return
    if step:=transfer_step(s,formation):
        return step
    # PC 装备从右向左入包，优先处理最后入包的一件。实际拖动前仍须点开核名。
    for i in reversed(range(len(bag))):
        index, name = 5-i, bag[i]
        if name not in ITEMS or bag.count(name) != 1:
            continue
        offer = _carrier(s, name)
        if not offer:
            continue
        uid = offer["targetUid"]
        if name != PROJECT and not offer["targetPos"]:
            continue
        if name == SCOPE:
            if not any(x["uid"] == uid and x["hit"] for x in formation.get("finishers", ())):
                continue
            if uid not in formation.get("scopePossible", ()):
                continue
        if name == RATION and not any(x["uid"] == uid and x.get("skill3Hit") for x in formation.get("suzuran", ())):
            continue
        return dict(op="equip", uid=uid, name=offer["target"], item=name, index=index,
                    why=offer["reason"])
