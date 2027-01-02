"""四合院的持牌目标、空弦转职路径和潜在叠层。只有落位核实后才算实际收益。"""
from stronghold.core.board import RULES, shop
from stronghold.strategy.operator_traits import (
    DATA, LINK, affiliations, amiya_extra, casts, equipment_names, extra_bond,
    material_bond, member_bonds, warfarin_gain,
)

ARCHER, WARF, AMIYA = "空弦", "华法琳", "阿米娅（医疗）"
SILVER, VIVI, M3 = "凛御银灰", "薇薇安娜", "Mon3tr"
DOG, MUSE, ORB = "承曦格雷伊", "缪尔赛思", "变形同构体"
HELPERS = (AMIYA, SILVER, VIVI, M3)
AGILE_GOAL = 300
MATERIAL = {"灵巧": "灵巧涡轮手套", "谢拉格": "谢拉格不融冰",
            "维多利亚": "维式重锤", "奥术": "奥术法阵"}


def enabled(s):
    return s.get("route") == "四合院" or s.get("courtyard") is True


def _archer(q):
    return max((u for u in q.roster if u["name"] == ARCHER and not u.get("unavailable")),
               key=lambda u: (bool(u.get("elite")), bool(u.get("pos")), bool(extra_bond(u))), default=None)


def transfer_goal(q, archer, *, field=None):
    """先转灵巧。到线后结合场上可点亮人数、已有材料、增幅来源和 BP 选择下一家。"""
    if not archer or q.s.get("transferTargets") is not None or q.s["round"] >= 14:
        return
    if field is not None:
        # 试排与结算时重新核对身份和有效席位。不能把已换下的第二名谢拉格算进去。
        from stronghold.strategy.ratings import counts, activated
        archer = next((u for u in field if u["name"] == ARCHER and
                       u.get("uid") == archer.get("uid")), None)
        if archer is None:
            return
        raw = counts(field)
        active = activated(raw)
    else:
        field, raw, active = q.field, q.before, q.active
    equipped = equipment_names(archer.get("equipment"))
    bag = equipment_names(q.s.get("inventory"))
    have = bag + equipped
    current = extra_bond(archer)
    banned = set(shop.parts(q.s.get("bans")))
    # 灰标不一定全禁。已实际激活的盟约优先以实机为准。
    options = []
    for bond in MATERIAL:
        if bond in banned and bond not in active:
            continue
        if bond == "灵巧" and q.layers.get("灵巧", 0) >= AGILE_GOAL:
            continue
        need = q.thresholds[bond][0]
        duplicate = any(u["name"] == ARCHER and extra_bond(u) == bond for u in field)
        count = raw[bond] + int(not duplicate)
        if count < need:
            continue
        candidates = [k for k in have if material_bond(k) == bond]
        name = candidates[0] if candidates else MATERIAL[bond]
        # 已转的同构体留在空弦身上，只替换原来的材料。仅有 extraBond 记录时先验装备。
        ready = ORB in have and bool(candidates)
        score = (100 if bond == "灵巧" else
                 12 * ready + 4 * bool(candidates) + 6 * (bond == current)
                 + 4 * (bond == "谢拉格" and q.held[SILVER] > 0)
                 + 4 * (bond == "奥术" and q.held[VIVI] > 0)
                 + min(count, 5) + min(4, q.layers.get(bond, 0) / 50))
        options.append((score, bond, name, ready))
    if not options:
        return
    _, bond, material, ready = max(options, key=lambda t: t[0])
    if bond == current:
        action = "保留"
    elif current and ORB not in equipped:
        action = "核对原转职装备"
    elif not ready:
        action = "找材料" if ORB in have else "找转职球"
    elif len(equipped + [n for n in (material, ORB) if n not in equipped]) > 2:
        action = "挤掉原材料" if current else "核对可替换装备"
    else:
        action = "可直接装备"
    return dict(target=ARCHER, uid=archer.get("uid"), bond=bond, current=current, material=material,
                orb=ORB in have, part=material in have, action=action, ready=ready and
                action in ("可直接装备", "挤掉原材料"), verify=ready and action.startswith("核对"),
                equipped=equipped)


def recipe(q, *, bringing=None, field=None):
    """空弦的当前目标。可提前购入一个组件，但不预支变形同构体或在场收益。"""
    actor = _archer(q)
    goal = (transfer_goal(q, actor, field=field) if field is not None
            else (getattr(q, "court", None) or {}).get("transfer"))
    if not goal or goal["action"] in ("保留", "核对原转职装备"):
        return
    item = goal["material"]
    if bringing not in (None, ORB, item):
        return
    if bringing and (goal["orb"] if bringing == ORB else goal["part"]):
        return
    if not actor:
        return
    ready = ((goal["orb"] or bringing == ORB) and (goal["part"] or bringing == item))
    eq = goal["equipped"]
    full = bool(set(eq)-{item, ORB})
    old = next((x for x in eq if goal["current"] and
                material_bond(x) == goal["current"]), None)
    action = ("挤掉" + old if old else "核对可替换装备" if full else "可直接装备")
    if not ready:
        action = "还缺" + (item if goal["orb"] or bringing == ORB else ORB)
    bond = goal["bond"]
    reason = f"空弦转{bond}，{action}"
    usable = ready and (not full or bool(old))
    return dict(target=ARCHER, uid=actor.get("uid"), material=item, bond=bond,
                ready=usable, replace=old, verify=full, action=action, reason=reason,
                bonus=34 if usable else 11, finisherBonus=0, layerDelta=0, layerSources={},
                unlock=usable and q.before[bond] + 1 in q.thresholds[bond])


def attack_uses(unit, seconds, active, layers, *, in_aura=False):
    """攻回上界。灵巧来自自身或邻格，光环不重复计。实际无射程时由站位评估归零。"""
    agile = active.get("灵巧", 0) >= 2 and (in_aura or "灵巧" in member_bonds(unit))
    return casts(unit["name"], bool(unit.get("elite")), seconds,
                 10 + layers.get("灵巧", 0) if agile else 0, five_elites=active.get("绝技", 0) >= 5)


def stack_window(archer, ranks, helpers, uses, *, vivi_bond=None):
    """单个受益盟约的理想站位上界。辅助用 {名字: 普通1或精锐2} 表示。"""
    target = dict(archer, pos=(3, 2))
    # 叠层上限沿用实战机制。银灰在其正面，薇薇安娜需共享盟约，M3 仅覆盖八邻格。
    sources = [dict(name=n, elite=grade == 2, pos=pos, facing="右")
               for n, pos in ((SILVER, (2, 2)), (VIVI, (1, 1)), (M3, (4, 3)))
               if (grade := helpers.get(n))]
    if vivi_bond:
        for source in sources:
            if source["name"] == VIVI:
                source["extraBond"] = vivi_bond
    # 四个方向先保两档华法琳和医兔。银灰也能充当空弦面前的一人。
    warf = {k: warfarin_gain(target, k, uses, sources) for k in sorted(set(ranks))}
    bunny = amiya_extra(target, helpers[AMIYA], uses, warf, sources) if AMIYA in helpers else 0
    rest = LINK[ARCHER] * (2 if archer.get("elite") else 1)
    return dict(uses=uses, normal=warf.get(1, 0), gold=warf.get(2, 0), amiya=bunny, rest=rest,
                total=rest + sum(warf.values()) + bunny)


def projections(q, archer, ranks):
    """比较同一开技窗口内每张五本辅助的净增，不把拟转职提前生效。"""
    if not archer or not ranks:
        return {}
    using = {n: max(2 if u.get("elite") else 1 for u in q.roster if u["name"] == n)
             for n in HELPERS if q.held[n]}
    # 假定有一位华法琳已贴在空弦旁，灵巧未点亮时不加速。
    uses = attack_uses(archer, q.ctx["waveSeconds"], q.active, q.layers, in_aura=True)
    # 也允许薇薇安娜本人已经转职，只采用确认穿戴且与空弦共享的盟约。
    shared = next((b for u in q.roster if u["name"] == VIVI and (b := extra_bond(u))
                   and b in member_bonds(archer)), None)
    base = stack_window(archer, ranks, using, uses, vivi_bond=shared)
    more = {}
    for n in HELPERS:
        if n in using and (q.plain[n] != 2 or using[n] == 2):
            more[n] = 0
        else:
            new = {**using, n: 2 if q.plain[n] == 2 else 1}
            more[n] = stack_window(archer, ranks, new, uses, vivi_bond=shared)["total"] - base["total"]
    return dict(window=base, extra=more)


def snapshot(q):
    archer = _archer(q)
    ranks = sorted({2 if u.get("elite") else 1 for u in q.roster if u["name"] == WARF})
    vision = q.active.get("远见", 0) >= 2
    level, r = q.s["level"], q.s["round"]
    online = bool(archer and ranks and vision)
    layers = q.layers.get("远见", 0)
    transfer = transfer_goal(q, archer)
    if r >= 14:
        stage = "首领"
    elif r <= 3:
        stage = "两金悬赏"
    elif level < 4:
        stage = "升四本"
    elif not online:
        stage = "华法琳、空弦和两远见"
    elif level == 4:
        stage = "碰五补辅助"
    else:
        stage = "三投资人、碰六找缪尔赛思"
    rewards = []
    if 4 <= r < 14 and ((level == 4 and ranks) or (level == 5 and online)):
        from stronghold.strategy.miracle import market
        pool = market(dict(q.s, active=q.active, layers=q.layers))
        wants = [n for n in HELPERS if not q.held[n]] if level == 4 else [MUSE]
        rewards = [n for n in wants if n in pool.cards and pool.cards[n].remaining > 0 and not pool.cards[n].banned]
    return dict(stage=stage, online=online, vision=vision, visionLayers=layers, warfarin=ranks,
                rewards=rewards,
                archer=bool(archer), transfer=transfer, agility=q.layers.get("灵巧", 0),
                **(projections(q, archer, ranks) if r < 14 else {}))


def _promotion_margin(q, name, row, price, funds):
    """给在用白卡留对的选择权。三选一按档位估价，不预设具体赠卡。"""
    r = q.s["round"]
    if (not 6 <= r <= 13 or q.s["level"] not in (4, 5) or q.s["life"] <= 3
            or q.unguarded or q.front_pressure or funds < price
            or row.get("checkFit") or row["breaks"] or name in (ARCHER, WARF)):
        return 0
    p = row["lineup"]
    t = p.get("triple") or {}
    if (not t or t["rewardOnly"] or p["filler"] or not (q.court["online"] or q.court["warfarin"])
            or not any(u["name"] == name and not u.get("elite") for u in q.field)):
        return 0
    # 双核未齐时保留三金和一次刷新。缺战力的局只鼓励已有首发的升金进度。
    left = funds - price
    if not q.court["online"] and left < 4:
        return 0
    if t["missing"] == 1:
        return min(8, max(0, t["score"] // 10 + int(price <= 2)))
    if (t["missing"] != 2 or r >= 13 or price > 3 or q.s.get("benchFull")
            or len(q.bench) >= RULES["maxDeck"] or left < min(2, price)):
        return 0
    # 三金常用牌通常只多 4~6 分。低费实战牌有余钱再碰，奖励折价更小。
    value = 2 + (t["rewardTier"] - 4) + 4 * (3 - price) + min(3, t["score"] // 15)
    value -= 2 * (len(q.bench) == RULES["maxDeck"] - 1) + 2 * (r >= 12)
    return max(0, min(12, value))


def early_shell(q):
    """已有接敌的镜匠和点亮的灵巧时，允许提前一轮升本。"""
    return (4 <= q.s["round"] <= 6 and q.s["level"] in (2, 3)
            and not (q.danger or q.unguarded) and (not q.front_pressure or q.frontline >= 3)
            and "灵巧" in q.active and len(q.field) >= 4
            and any(u["name"] == "镜匠" and not u.get("unavailable") for u in q.field))


def adjust(q, name, row):
    """只改明确选择四合院的中期边际分。实付、库存、自动合成回执由商店继续校验。"""
    c = q.court
    r, level = q.s["round"], q.s["level"]
    if (not c or not 4 <= r < 14 or row.get("excluded") or row.get("defer")
            or q.s.get("target") or q.s.get("targets")):
        return
    from stronghold.strategy.miracle import fee
    plain, held = q.plain[name], q.held[name]
    gold = held - plain
    price = fee(name, DATA[name].get("price") or 4, c["visionLayers"])
    funds = q.s["coins"] - (q.s.get("upgradeReserve") or 0)
    turns = 14-r
    bonds = affiliations(name)
    profile = row["lineup"]
    target = c["transfer"]
    parts = equipment_names(q.s.get("inventory"))
    ranks = c["warfarin"]
    score, why = 0, ""
    cap = 100
    role = None
    delta = _promotion_margin(q, name, row, price, funds)
    if delta:
        profile["triple"]["retentionBonus"] = delta
        for key in ("buyScore", "plainBuyScore"):
            row[key] = round(min(100, row[key] + delta), 1)
        row["reasons"].insert(0, f"常用白卡{'三连' if plain == 2 else '留对'} +{delta}，还差{3-plain}张共{price*(3-plain)}金")

    # 只有金卡时，下一张普通卡是从零开始。独立叠层、买入触发和备选终端另评。
    if (gold and not plain and name not in (ARCHER, WARF) and not row.get("stackFit")
            and not profile.get("routePriority") and not row.get("gearOnHire")
            and profile["role"] in ("羁绊补位", "过渡") and not row["unlocks"]
            and not row.get("newTiers") and not row.get("strong")
            and not ({"补对空", "缺治疗"} & set(row["reasons"]))):
        cap, why = 34, "仅有金卡，新增白卡不是对子，未形成独立上场收益"
    if early_shell(q) and not row["elite"] and not row["unlocks"] and not row["newTiers"]:
        from stronghold.strategy.ratings import role as job
        if job(name, False)[1] == "重装" and not profile["routePriority"] and not row.get("gearOnHire"):
            cap, why = 34, "已有镜匠和足够阻挡，保留升四资金"
    if (q.exposed_wave and "缺治疗" in row["reasons"] and not held and not row["breaks"]
            and profile.get("usable") and len(q.bench) < RULES["maxDeck"]):
        from stronghold.strategy.ratings import role as job
        if job(name, False)[3]:
            score, why = 78, "无治疗替补，优先核对折射或高压波的治疗覆盖"
            row["healTrial"] = True
    if (name == "铃兰" and not held and r >= 11 and c["online"]
            and len({u["name"] for u in q.roster if "聚合" in member_bonds(u)
                     and not (u.get("unavailable") or u.get("benchOnly"))}) == 2):
        score, why = 86, "铃兰能补第三个不同名聚合，首领战可兼顾减速和脆弱"

    if name == WARF:
        role = "叠层核心"
        if not held:
            score, why = 98, "首张华法琳，先对能开技的灵巧，再对空弦"
        elif gold and plain == 0:
            score, why = 96, "已有金华，补普通华可同时赋予空弦两档特质"
        elif not gold and plain == 1:
            score, why = 88, "留华法琳对子，第三张升金，同档不预支重复叠层"
        elif not gold and plain == 2:
            score, why = 99, "首金华法琳并领取高阶奖励"
        else:
            cap = 35  # 再合会失去唯一普通档，不能当作第二套独立增幅
    elif name == ARCHER:
        role = "叠层核心"
        if not held:
            score, why = 99, "空弦入场，每轮结算自身和面前一格"
        elif gold == 0:
            score, why = (100, "首金空弦，休整翻倍并碰高阶奖励") if plain == 2 else (90, "空弦对子留到首金")
        elif gold == 1 and (plain == 2 or r <= 12 or price == 1 or
                            (c["rewards"] and funds >= price*(3-plain)+2 and len(q.bench) < 8)):
            # 候补位可先攒对子，不提前算第二人的站位收益。
            score = (86, 92, 99)[min(2, plain)] - (5 if price >= 3 else 0)
            if len(q.bench) >= 9 and plain < 2:
                score -= 14
            why = f"已有金空弦，再花{(3-plain)*price}金可做第二金和{min(6,level+1)}阶奖励"
        elif plain != 2:
            cap = 48
    elif "远见" in bonds and not held and not c["vision"]:
        if c["archer"] or q.before["远见"] == 1:
            score, why = 91 if c["archer"] else 78, "补不同名第二远见，整备区也生效"
        elif level >= 2:
            score, why = 66, "先留一个远见搭档，等空弦"
    elif name in HELPERS and ranks and (not held or plain == 2):
        role = "叠层辅助"
        extra = c.get("extra", {}).get(name, 0)
        if name == AMIYA:
            score = min(99, 89 + extra) if c["archer"] else 85
            why = f"医疗阿米娅放大已成功的特质触发，预计每盟约多{extra}层"
        elif extra:
            score = min(96, 80 + extra * 1.5) if name != M3 else min(89, 74 + extra * 2)
            why = f"{name}补上限，预计每盟约多{extra}层"
        elif name == M3:
            score, why = 70, "重构体可补防线，当前开技数未突破上限"
        else:
            compatible = target and target["bond"] in bonds
            score = 76 if compatible and target["ready"] else 57
            why = "上限增益尚未兑现，需核对空弦转职、覆盖与开技次数"
    if name == MUSE and target and not target["orb"] and not target["current"]:
        score, why = 100, "空弦需转"+target["bond"]+"，按当前投资人人数结算转职球"
    if (target and target["action"] in ("找材料", "找转职球") and not target["part"]
            and (target["orb"] or level >= 4 and c["online"])
            and len(parts) < RULES["maxInventory"]):
        # 电狗随机给三种装备之一，不能当成必出。另两名干员获得时会给对应材料。
        giver = {"灵巧": DOG, "谢拉格": "耶拉", "维多利亚": "凯瑟琳"}.get(target["bond"])
        if name == giver:
            points = (87 if name == DOG else 91) if target["orb"] else 69
            if held and plain != 2:
                points -= 6
            if points > score:
                score = points
                why = ("承曦格雷伊有机会赠手套，未确认前不计成套" if name == DOG else
                       name+"可提供空弦所需的"+target["material"])
    inv=row.get("investor") or {}
    if inv.get("staging") and inv["affordable"] and not held and not q.danger:
        # 投资人计入整备区。只有拿齐第三名时才兑现额外转职球，之前按余池与后续资金折价。
        progress=max(0,inv["chance"]-inv["baseline"])
        last=inv["need"]==1
        if last or (inv["chance"]>=.10 and progress>=.04):
            points=94 if last else min(86,58+28*progress+12*inv["chance"]+
                                       4*(inv["need"]==2)+min(4,inv["expected"])-.5*inv["slotDebt"]
                                       -min(6,.5*max(0,inv["opportunity"])))
            if points>score:
                score=round(points,1)
                why=("补齐三投资人，再碰六找缪尔赛思" if last else
                     f"整备区留不同名投资人，计入{'升五后' if inv['nextLevel'] else '后续'}成型率{inv['chance']:.0%}")
                role="经济辅助"
    elif (q.before["投资人"] < 3 and "投资人" in bonds and not held and c["online"]
            and c["visionLayers"] >= 80 and turns >= 2 and not q.danger):
        inv = row.get("investor") or {}
        ready = q.before["投资人"] == 2
        if inv and funds >= price + (2 if ready else 5) and len(q.bench) < 9:
            # 新加入一人后至 R13 成型的概率，机会成本已含在投资人模型中。
            points = 92 if ready else min(85, 56 + 8*q.before["投资人"] +
                                           30*inv["chance"] + .22*inv["score"])
            points = round(points, 1)
            if points > score:
                score, why = points, "远见已回款，留出找牌钱后补不同名投资人"
    # 三连只消耗普通副本。不拿 6 金追两张无用牌，也不将一张便宜牌视为已成的对子。
    # 已有华法琳即可利用现成对子碰五。双核未齐时，留三金买核心和一次刷新。
    early_pair = level == 4 and ranks and plain == 2 and funds >= price + 4
    if (c["online"] or early_pair) and level in (4,5) and not q.danger and name != WARF:
        tier = level + 1
        seek = c["rewards"] and (level == 4 or (target and not target["orb"] and not target["current"]))
        triple = profile.get("triple") or {}
        cheap = "远见" in bonds and price <= 2 and c["visionLayers"] >= 150
        if seek and (plain == 2 or cheap and turns >= 2 and len(q.bench) < 8):
            bonus = 0
            if plain == 2 and price <= 3:
                bonus = (91 if tier == 6 else 86) - 3*(price-1)
            elif cheap and funds >= (3-plain)*price + 3:
                bonus = (84 if plain else 69) - (price-1)*8
            if bonus > score:
                score, why = bonus, f"距{tier}阶奖励还差{3-plain}张普通牌，合计{price*(3-plain)}金"
                if triple:
                    triple.update(courtReward=tier, score=score)
    if (name=="远牙" and c["online"] and q.before["精准"]>=2 and not plain
            and not q.danger and not row["strong"] and not row.get("stackFit")):
        cap=35
        why="已有精准和远见，保留碰五或投资人预算"
    if name == "霍尔海雅" and c["archer"] and not q.danger and not row["elite"]:
        cap = 83 if ranks else 78
        why = "补精准、奥术，保留空弦作为叠层中心"
    if (ranks and c["archer"] and name in (SILVER, VIVI) and not held
            and not q.danger and not row["strong"] and not c["extra"].get(name) and score < 80):
        cap = 79
    if score and not q.danger and r in (5,6) and level < 4 and name not in (WARF, ARCHER):
        cost = q.s.get("upgradeCost")
        if cost and funds >= cost and funds-price < cost and not plain == 2:
            score = min(score, 57)
    if q.danger and score and not row["strong"] and (held or name not in (WARF, ARCHER, AMIYA, "铃兰")):
        score = min(score, 74)
    if not score and cap == 100:
        return
    if score:
        row["reasons"].insert(0, why)
    if cap < 100 and why and not score:
        row["reasons"].insert(0, why)
    if cap < 100 and not why:
        why = "同档不重复，保留主叠层和买牌预算"
        row["reasons"].insert(0, why)
    for key in ("buyScore", "plainBuyScore"):
        row[key] = round(min(cap, max(row[key], score)), 1)
    if score >= 60:
        profile.update(intent=max(profile["intent"], score), why=why, filler=False,
                       routePriority=True)
        if role:
            profile["role"] = role
    elif cap < 100:
        profile["intent"] = min(profile["intent"], cap)
    row["courtyard"] = dict(reason=why, priority=score, cap=cap,
                            reserve=(score >= 84 and not row["elite"] and name in (WARF, ARCHER))
                            or (role=="经济辅助" and score>=60),
                            lock=(score >= 84 and (not held or plain == 2 or name in (WARF, ARCHER)))
                            or (name == "霍尔海雅" and not held and c["online"]
                                and profile["seek"] and row["buyScore"] >= 76))


def timing(q, pool, reserve=0):
    """R5/6 在战力和钱包允许时尽早获得四本自然店。每次只升一级。"""
    c = q.court
    s = q.s
    lv, r, cost = s["level"], s["round"], s.get("upgradeCost")
    early = early_shell(q)
    if (c and lv==4 and 11<=r<=13 and c["online"] and c["visionLayers"]>=100 and q.held[AMIYA]
            and len(c["warfarin"])==2 and not q.danger and s["life"]>6 and not q.unguarded
            and not s.get("target") and not s.get("targets") and not s.get("sellPlan")
            and not s.get("uncertain") and s.get("remainingSeconds",99)>=12
            and cost and s["coins"]-reserve>=cost and not (c.get("transfer") or {}).get("orb")
            and MUSE in pool.cards and not pool.cards[MUSE].banned and pool.cards[MUSE].remaining):
        # 先拿同店付得起的投资人，成交后重读余额；五本再开其余投资人与碰六。
        window=getattr(q,"investorPlan",None) or {}
        seek=window.get("seek",[]) if window.get("staging") and s["coins"]-reserve-cost>=3 else []
        return dict(level=5,cost=cost,left=s["coins"]-reserve-cost,value=21+3*bool(q.before["投资人"]),
                    seek=seek,reason="远见双华已成型，升五补不同名投资人，留对子碰缪尔赛思")
    if (not c or lv not in (2,3) or not (5 <= r <= 8 or early) or not cost or q.danger or
            s.get("target") or s.get("targets") or s.get("sellPlan") or s.get("uncertain")
            or s.get("remainingSeconds",99) < 10 or s["coins"] - reserve < cost
            or not q.field or q.unguarded or not q.frontline):
        return
    wanted = [n for n in (WARF, ARCHER) if not q.held[n] and n in pool.cards and pool.cards[n].remaining]
    if not wanted:
        return
    left = s["coins"] - reserve - cost
    if (r == 4 and left < 4) or (r == 5 and left < 3 and not s.get("free")):
        return
    bonus = (19 if lv == 2 else 24) + 4*(r >= 6) + 3*(left >= 4) + 4*early
    return dict(level=lv+1, cost=cost, left=left, value=bonus, seek=wanted,
                reason=f"四合院 R{r} 先升{lv+1}本，保留{left}金，重读店面找"+"、".join(wanted))


def prefer_stack(verified, current, *, reveal=False, healthy=False):
    """同档近邻预测才比较远见。候选波高危占比不是本轮死亡概率。"""
    low, value, base, _, steps, check = current
    best, best_value = current, value
    # 以不调位方案为风险上界。只有生命充足、未降低原阵安全性、没有断路时，
    # 才允许同为临界的叠层方案与单纯加面板的方案竞争。
    baseline=next((r for r in verified if not r[4]),None) if healthy else None
    def combined(layout):
        actors={a["uid"] for a in layout.get("archers",()) if a["canAttack"]}
        return max((len({w[0] for w in layout.get("warfarin",()) if w[1]==a["target"] and w[2]>0})
                    for a in layout.get("amiya",()) if a["target"] in actors and a.get("gain")),default=0)
    best_link=combined(base) if healthy else 0
    for row in verified:
        risk, score, trial, _, path, report = row
        more = trial["visionLayers"] - base["visionLayers"]
        relay=(healthy and combined(trial)>combined(base))
        covered=set(base["unhealed"])
        if relay and baseline:
            # 同阵型未能治疗的原格仍需复查；不允许新上场的裸前排靠叠层分抵消。
            covered.update(set(baseline[2]["unhealed"]) & {u["uid"] for u in baseline[3]})
        room=low+.05
        if (relay and baseline and baseline[-1]["verdict"]==check["verdict"]
                and report.get("margin") and report["margin"][0]>=baseline[-1]["margin"][0]
                and trial["active"].get("奥术",0)>=min(2,base["active"].get("奥术",0))):
            room=max(room,baseline[0])
        if ((more <= 0 and not relay) or risk > room or report["verdict"] != check["verdict"]
                or not trial["archers"] or not any(a["canAttack"] for a in trial["archers"])
                or trial["unblocked"] or trial["backlineFirst"] or trial["uncoveredStops"]
                or trial["routeRisks"] or trial["terrain"]["unsafe"]
                or not set(trial["unhealed"]) <= covered
                or any(not u["hit"] for u in trial["finishers"])):
            continue
        if reveal and (trial["active"].get("奥术", 0) < 3 or not all(trial.get("reveal", {}).values())):
            continue
        if any(not path["shooters"] for path in (trial.get("laneSupport") or {}).get("flightPaths",())):
            continue
        if any(base["active"].get(b, 0) >= 2 > trial["active"].get(b, 0) for b in ("灵巧", "远见")):
            continue
        if ((base.get("laneSupport") or {}).get("air") or {}).get("end") and not (
                (trial.get("laneSupport") or {}).get("air") or {}).get("end"):
            continue
        # 同档内只容忍小的战力损失，仍对风险和额外调整步数扣分。
        benefit = score + min(24, more * 1.5) - 120 * (risk - low) - 2 * max(0, len(path) - len(steps))
        if relay:
            benefit+=min(60,3*sum(sum(m["gain"].values()) for m in trial["amiya"]))+12*combined(trial)
        # 同档且预算内，先维持金白华和医兔共同放大的中心。限制可接受的综合分损失，
        # 避免纯叠层牺牲主力或撑不住的锤击窗口反而获得额外奖励。
        strength=combined(trial) if healthy else 0
        if strength>best_link and benefit>=value-.10*abs(value):
            best, best_value, best_link = row, benefit, strength
        elif strength==best_link and benefit>best_value:
            best, best_value = row, benefit
    return best


def audit(q, field, report):
    """按最终阵型列出每一张空弦的收入来源，区别于买牌时的上界。"""
    by_id = {u["uid"]: u for u in field}
    notes, centers = [], []
    for a in report["archers"]:
        uid = a["uid"]
        links = [row for row in report["warfarin"] if row[1] == uid]
        med = [row for row in report["amiya"] if row["target"] == uid]
        gain = sum(row[2] for row in links) + sum(max(row["gain"].values(), default=0) for row in med)
        gross = {b: a["nextRest"].get(b, 0) + (gain if b in a["own"] else 0)
                 for b in sorted(set(a["own"]) | set(a["other"]))}
        breakdown = {"空弦自身": a["each"], "医疗阿米娅": sum(max(m["gain"].values(), default=0) for m in med)}
        for source, _, value in links:
            breakdown["金华法琳" if by_id[source].get("elite") else "普通华法琳"] = value
        centers.append(dict(uid=uid, warfarin=[row[0] for row in links], amiya=[m["uid"] for m in med],
                            perOwnBond=breakdown,
                            target=a["target"], layers=gross, canAttack=a["canAttack"]))
    if q.court["archer"] and not centers:
        notes.append("空弦离场，复核阻挡与生存压力是否值得放弃休整叠层")
    elif centers and q.court["warfarin"] and not any(row["warfarin"] for row in centers):
        notes.append("华法琳没有给空弦提供有效开技收益，复核朝向、攻击窗口和守路")
    elif centers and not q.court["warfarin"] and not any("远见" in a["other"] for a in report["archers"]):
        notes.append("没有华法琳，检查是否能让空弦面向另一名远见")
    goal = transfer_goal(q, _archer(q), field=field)
    return dict(centers=centers, warnings=notes, transfer=goal)
