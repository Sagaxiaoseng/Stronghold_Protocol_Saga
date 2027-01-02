"""装备的可用对象、条件收益和单步购买效用。数值为决策分，不对应伤害或胜率。"""
from stronghold.core.board import reach, shop
from stronghold.strategy.finishers import CHEN, QIU, qiu_fallback, BLAZE, SWIFT_TARGET
from stronghold.strategy.operator_traits import BONDS, CORE, DATA, affiliations, casts, equipment_names, extra_bond
from stronghold.strategy.ratings import clamp, role
from stronghold.strategy.pepe import ration_offer, RATION
from stronghold.strategy.lineup_value import (FINISHER_BOND, transfer, transfer_fit, transfer_layers,
                                               layer_credit, finisher_reason)
from stronghold.market.recruit_gear import RECRUIT, recommend, describe

GOLD = 3
PASS = 35


def value(score, cost):
    """放弃本店为 0，买入时扣除占用资源的门槛和实付钱。"""
    return round(score - PASS - GOLD * cost, 2)


def trade_value(cycle):
    """买卖只有边际叠层收益。停下复核的优先级不能作为永久战力计入上本比较。"""
    inc=sum(cycle["gain"].values())+sum(cycle["acquire"].values())
    conditional=sum(cycle.get("ifRecruited",{}).values())
    return round(2.2*inc+conditional+GOLD*(.75*cycle["nextRefund"]-cycle.get("spend",cycle["net"])),2)


def kit(u):
    return equipment_names(u.get("equipment"))


FRONT = {"坚守盾牌","歌利亚头盔","蜂鸣器","M3茧甲","天马之盔","不退者力场","乌萨斯呼吸器","不退者之盾"}
ATTACK = {"维式重锤","源石溶剂","灵巧涡轮手套","精准狙击镜","阿戈尔重刃","伊比利亚骨刺刀",
          "卡西米尔竞技旗","动能单手弩","汲取者之喙","天马之枪","动能加速器","汲取者之心","叙拉古正装"}
CAST = {"迅捷作战粮","炎国短刀","可靠怀表","萨尔贡浓茶","莱塔尼亚小鼓"}
CONSUME = RECRUIT | {"随身身份牌","博士投影"}


ORB = "变形同构体"
PAID_WEIGHT = .05
TRANSFER_BONDS = frozenset(CORE) | {"精准","奥术","灵巧","迅捷"}
MATERIAL = {v["mimicBond"]:n for n,v in shop.GEAR.items() if v.get("mimicBond")}


def transfer_purchase(name,q):
    """只买已确认目标缺少的组件。手填目标允许先备一件，自动推断要求立即成套。"""
    if name!=ORB and not shop.GEAR[name].get("mimicBond"):
        return None
    targets=q.s.get("transferTargets")
    if targets is not None and (not isinstance(targets,dict) or
            any(n not in DATA or not isinstance(b,str) or b not in MATERIAL for n,b in targets.items())):
        raise ValueError('transferTargets 须为干员到可转职盟约的映射，如 {"锏":"炎"}')
    bag=set(equipment_names(q.s.get("inventory")))
    if name in bag:
        return None
    route=(q.routes or {})
    fourth=next((x["fourth"]["name"] for x in route.get("picks",[])
                 if x.get("fourth") and route.get("applied")),None)
    options=[]
    for u in q.roster:
        n=u["name"]
        eq=kit(u)
        if name in eq or extra_bond(u):
            continue
        free=(DATA[n].get("gearSlots") or [2,2])[int(bool(u.get("elite")))]-len(eq)
        if free<1:
            continue
        if targets is not None:
            wanted=[targets[n]] if n in targets else []
        elif u in q.field:
            wanted=[fourth] if n=="锏" and fourth else sorted(set(q.focus.need)&MATERIAL.keys())
            if n in FINISHER_BOND and FINISHER_BOND[n] not in wanted:
                wanted.append(FINISHER_BOND[n])
        else:
            continue
        for b in wanted:
            if targets is None and b not in TRANSFER_BONDS:
                continue
            material=MATERIAL[b]
            if name not in (ORB,material) or b in affiliations(n):
                continue
            fit_bonus=transfer_fit(q,n,b,orb_owned=ORB in bag or ORB in eq)
            if fit_bonus is None:
                continue
            if targets is None and n==CHEN and b=="谢拉格" and not fit_bonus:
                continue
            other=material if name==ORB else ORB
            if free < (1 if other in eq else 2):
                continue
            ready=other in eq or other in bag
            unlock=q.before[b]+1 in q.thresholds[b]
            # 三谢已亮，转职者也能立刻吃到 25% 常驻增伤，不能因零层或不升档漏掉。
            finisher=fit_bonus and (b=="谢拉格" or q.before[b]+1==q.thresholds[b][0]
                                    or q.layers.get(b,0)>=50)
            if targets is None and not (ready and (finisher or (unlock and b in q.focus.need)
                                                   or (n=="锏" and b==fourth))):
                continue
            if not ready and q.s["round"]>=15:
                continue
            reason=f"{n}转{b}，"+("可成套点亮或升档" if ready and unlock else
                                      "本轮可成套" if ready else "还缺"+other)
            if fit_bonus:
                reason+=finisher_reason(q,b)
            parts=transfer_layers(q,q.field,u,b) if ready else {}
            if parts:
                reason+=f"，预计额外叠{sum(parts.values())}层{b}"
            base=34 if ready and unlock else 28 if ready else 10
            if finisher and n==CHEN:
                # 给联机速杀和主输出留出评分空间，不为凑第六人另外加分。
                base=24 if q.before[b]+1==q.thresholds[b][0] else 22
            options.append(dict(target=n,uid=u.get("uid"),material=material,bond=b,
                                ready=ready,unlock=unlock and ready,reason=reason,
                                layerSources=parts,layerDelta=sum(parts.values()),
                                finisherBonus=fit_bonus,bonus=min(34,base+layer_credit(parts)+fit_bonus)))
    return max(options,key=lambda v:(v["bonus"],v["finisherBonus"],v["layerDelta"]),default=None)


def orb_review(q):
    """缪尔赛思附送转职球。缺材料时只提示机会，不将转职当作已兑现。"""
    if ORB in equipment_names(q.s.get("inventory")):
        return None
    demand=transfer_purchase(ORB,q)
    if demand:
        return demand["reason"]
    if q.s.get("transferTargets") is not None:
        return None
    option=transfer(q,q.field)
    if option.get("unlock") and not option.get("optional"):
        return option["reason"]
    if q.s["round"]<15 and q.active.get("投资人",0)>=BONDS["投资人"]["activeCount"]:
        return "投资人已亮，缪尔赛思可给多颗转职球，核对材料与空位"
    if q.s["round"]<15 and q.before["聚合"]==1 and any(
            u["name"]=="Mon3tr" and not kit(u) and not extra_bond(u) for u in q.field):
        return "可先留球，找到聚合急救箱后给 Mon3tr 转聚合"
    return None


def mimic_target(q,pairs,cost):
    """花钱补第三张只看已核实的普通对子。不能指定复制对象时不假定命中。"""
    from stronghold.core.board import RULES
    if (len(pairs)!=1 or len(equipment_names(q.s.get("inventory")))>=RULES["maxInventory"]
            or "拟态物质" in equipment_names(q.s.get("inventory"))):
        return
    n=pairs[0]
    if (q.plain[n]!=2 or (DATA[n].get("upgradeCopies") or 3)!=3
            or n in getattr(q,"noRecruit",set()) or q.s["level"]<shop.GEAR["拟态物质"]["tier"]
            or q.s["coins"]-cost<(q.s.get("upgradeReserve") or 0)):
        return
    row=q.next_copy(n)
    profile=row["lineup"]
    if (row.get("excluded") or row.get("defer") or row.get("checkFit") or not row["elite"]
            or profile["rewardOnly"] or profile["filler"] or not (
                profile["routePriority"] or profile["role"] in ("输出核心","叠层核心")
                or row.get("stackFit") or (row["buyScore"]>=80 and any(u["name"]==n for u in q.field)))):
        return
    return n


def boss_equipment(name, ratings, cost):
    """核心已经上场才考虑单件成型的输出装。只在最后两轮放开这个例外。"""
    if ratings.s["round"]<14 or cost==0:
        return
    candidates=[]
    for u in ratings.field:
        n=u["name"]
        held=equipment_names(u.get("equipment"))
        if n not in ("蓝毒",CHEN,"圣聆初雪","艾雅法拉","维什戴尔",BLAZE,QIU) or len(held)>=2 or name in held:
            continue
        if n==QIU and not (qiu_fallback(ratings) and "炎" in ratings.active):
            continue
        if n==BLAZE and (ratings.layers.get("迅捷",0)<SWIFT_TARGET or "迅捷" not in ratings.active):
            continue
        if n=="蓝毒" and (not u.get("elite") or ratings.s.get("layers",{}).get("伊比利亚",0)<80):
            continue
        if n!=CHEN and n!="蓝毒" and not u.get("elite"):
            continue
        points={"阿戈尔重刃":86,"天马之枪":94,"汲取者之心":93,"伊比利亚骨刺刀":85,
                "动能加速器":84}.get(name)
        if n=="蓝毒" and name=="炎国短刀":
            points=94
        if points:
            candidates.append((points,n,u.get("uid"),u.get("pos")))
    if candidates:
        points,target,uid,pos=max(candidates,key=lambda v:v[0])
        return dict(name=name,buyScore=points,focusDelta=0,target=target,targetUid=uid,
                    targetPos=pos,weight=1.,bossGear=True,reason=f"首领战，{target}有空装备栏，核对持有者和射程")


def gear_score(name, ratings, pairs, cost=None):
    """付费候选按目标转职、定向招募或佩佩的初动需求筛选。"""
    if getattr(ratings,"court",None):
        from stronghold.market.closing_shop import closing_offer
        item=closing_offer(ratings.s,name,cost)
        if item:
            return item
    if getattr(ratings,"victoria",None):
        from stronghold.strategy.victoria import equipment
        result=equipment(ratings,name,shop.GEAR.get(name,{}).get("basePrice",2) if cost is None else cost)
        if result:
            return result
    if name in RECRUIT:
        price=shop.GEAR[name]["basePrice"] if cost is None else cost
        offer=recommend(ratings,name,price)
        if offer:
            result=dict(name=name,buyScore=offer["score"],focusDelta=0,target=offer["carrier"],
                        recruit=offer,weight=1.,reason=describe(name,offer))
            if not offer["affordable"]:
                result.update(defer="资金不足以支付装备和后续买牌费",buyScore=0)
            return result
    if getattr(ratings,"court",None):
        from stronghold.strategy.courtyard import recipe
        goal=ratings.court["transfer"]
        choice=recipe(ratings,bringing=name)
        if choice and (choice["ready"] or name==ORB or ratings.court["online"]):
            # 先开两远见。已有转职球时直接找缺件；只有材料时为寻球留钱。
            score=93 if choice["ready"] else 83 if name==ORB else 68
            return dict(name=name,buyScore=score,focusDelta=choice["bonus"],weight=1.,
                        reason=choice["reason"],target=choice["target"],transfer=choice,
                        courtGear=True,lockGear=choice["ready"])
        if goal and (name in (ORB,goal["material"])) and not choice:
            return dict(name=name,buyScore=0,focusDelta=0,weight=0.,target=None,
                        reason="空弦已有组件，先核对背包和转职",defer="不重复购买已有组件")
        if goal and goal["action"]!="保留" and cost!=0 and shop.GEAR[name].get("mimicBond"):
            return dict(name=name,buyScore=0,focusDelta=0,weight=0.,target=None,
                        reason="给空弦预留变形同构体",defer="当前优先转"+goal["bond"])
    option=transfer_purchase(name,ratings)
    if option:
        return dict(name=name,buyScore=59+option["bonus"],focusDelta=option["bonus"],
                    reason=option["reason"],target=option["target"],transfer=option,weight=1.)
    if name==RATION:
        tempo=ration_offer(ratings)
        if tempo:
            return tempo
    boss_offer=boss_equipment(name,ratings,cost)
    if boss_offer:
        return boss_offer
    raw=standalone(name,ratings,pairs,cost)
    if cost==0:
        return raw
    if name=="拟态物质":
        target=mimic_target(ratings,pairs,shop.GEAR[name]["basePrice"] if cost is None else cost)
        if target:
            return dict(name=name,buyScore=91,focusDelta=0,weight=1.,target=target,mimic=True,
                        reason=f"唯一已确认的核心对子{target}，补第三张并核对合成奖励")
        # 多对时不能承诺补到指定干员。只有所有可能结果都能碰、且有核心对时，
        # 才报保守的复核价值。指定禁买、普通卡不足、奖励不明均不自动下单。
        if (getattr(ratings,"court",None) and 5<=ratings.s["level"]<=6
                and ratings.s["round"]<14 and ratings.s["coins"]-(ratings.s.get("upgradeReserve") or 0)>=4
                and "空弦" in pairs and name not in equipment_names(ratings.s.get("inventory"))
                and all(n not in getattr(ratings,"noRecruit",()) and ratings.plain[n]==2
                        and (DATA[n].get("upgradeCopies") or 3)==3 for n in pairs)):
            choices=[ratings.next_copy(n) for n in pairs]
            if all(r["elite"] and not (r.get("excluded") or r.get("defer") or r.get("breaks")
                       or r["lineup"].get("rewardOnly")) for r in choices):
                return dict(name=name,buyScore=76,focusDelta=0,weight=1.,target=None,
                            mimicReview=True,options=list(pairs),
                            reason="拟态可补"+"/".join(pairs)+"，先核实消耗与奖励，不指定结果")
    # 纯生存装不占付费预算，免费奖励仍按实战价值排序。
    if name in FRONT:
        why="付费防具不占刷新或终端预算"
        return dict(name=name,buyScore=0,weight=0.,unweighted=raw["buyScore"],
                    reason=why,defer=why,focusDelta=0,target=None)
    # 收益字段保留供复盘，但不为低价、尾费、战力告急或旧名单单独开口子。
    reason="无匹配的转职需求，跳过付费装备"
    return dict(name=name,buyScore=clamp(raw["buyScore"]*PAID_WEIGHT),weight=PAID_WEIGHT,
                unweighted=raw["buyScore"],reason=reason,defer=reason,focusDelta=0,target=None)


def standalone(name, ratings, pairs, cost):
    s, focus = ratings.s, ratings.focus
    r = s["round"]
    scale = focus.scale
    wants = focus.need if focus.on else {}
    if name=="变形同构体":
        opt=transfer(ratings,ratings.field)
        if opt.get("target"):
            bonus=round(opt["bonus"]*scale,1)
            return dict(name=name,buyScore=clamp(51+bonus),focusDelta=bonus,
                        reason=opt["reason"],target=opt["target"],transfer=opt)
        return dict(name=name,buyScore=30,focusDelta=0,reason=opt["reason"],target=None)
    def result(score, why, target=None, bonus=0):
        return dict(name=name, buyScore=clamp(score+bonus), focusDelta=round(bonus,1),
                    reason=why, target=target)
    if name == "拟态物质":
        if pairs:
            target=next((n for n in pairs if not ratings.next_copy(n)["lineup"]["rewardOnly"]),pairs[0])
            return result(97, "补齐初始对子并领取合成奖励", target)
        return result(30, "无初始对子，只能随机补同阶")
    if name == "见钱眼开玩偶":
        if cost is not None and cost>=2:
            return result(30, "下轮回款不足以赚取差额")
        return result(60 if r<14 else 0, "下轮回款2金" if r<14 else "不预支下一轮收入")
    if name in ("定期存折","精打细算玩偶"):
        income = max(0,14-r) + int(name=="定期存折")
        return result(min(72,32+4*income), f"按打到R14估计合计可得{income}金")
    if name == "盟约之币":
        return result(38, "立即回款1金")
    if name == "驮兽储蓄罐":
        return result(41, "随机得1至6金，资金紧时不依赖回款")
    if name == "人事部文档":
        full = len(ratings.field)>=8 and ratings.limit==8
        return result(79 if full and ratings.bench else 32 if ratings.limit==8 else 0,
                      "八人满场可上第九人" if full else "核对现有部署上限和空位")
    if name in ("紧急调度券","一次性促销券","投机骰子","信标"):
        return result(17 if name=="信标" else 30,"随机结果需另行核对，保留关键干员")
    candidates = []
    for u in ratings.roster:
        n, elite = u["name"], bool(u.get("elite"))
        equips = kit(u)
        if name not in CONSUME and len(equips)>=(DATA[n].get("gearSlots") or [2,2])[int(elite)]:
            continue
        hold = ratings.hold[id(u)]
        if not hold["field"] and name not in CONSUME:
            continue
        bonds = affiliations(n)
        _,_,_,heal,block,_,_,radius,_,_ = role(n,elite)
        speed = casts(n,elite,ratings.ctx["waveSeconds"])
        score, bonus, why = 27, 0, "条件未核实，先看替代品"
        if name in ("随身身份牌","卫戍推荐信","多功能补剂"):
            card = name=="随身身份牌"
            valid = [b for b in bonds if (card or b in ratings.active) and
                     BONDS[b]["canStack"]]
            gain = 3 if card else 0 if name=="多功能补剂" else min(4, 15-r+1)
            if not valid:
                continue
            score = 34+min(10,len(valid)*4)
            bonus = min(22, sum(min(gain,wants[b])*5 for b in valid if b in wants))*scale
            why = "、".join(valid) + ("各+3层" if card else "每轮各+1层" if gain else "只算临时层")
        elif name in RECRUIT:
            if not bonds:
                continue
            score, why = 38, "按第一盟约"+bonds[0]+"找牌，仍需核对可选池"
            bonus = (22 if name=="寻呼模块" else 14)*scale if bonds[0] in wants else 0
        elif name=="博士投影":
            if elite or r>=14:
                continue
            score, why = 40+.25*hold["score"], "下一轮升精锐"
        elif name=="虹彩活血饮料":
            score = 45 if not ratings.healers and block else 20
            why = "无治疗时给前排自回，装备后无法接受治疗"
        elif name in ("雪祀之衣","伪装服"):
            score = 42 if not block and ratings.danger else 24
            why = "保护后排，避免前排减阻挡或隐匿"
        elif name=="不屈弹射器":
            score = 42 if "不屈" in ratings.active and not ratings.danger else 17
            why = "缩短再部署并减生命，核对能否承受"
        elif name in ("奥术法阵","突袭手雷","谢拉格不融冰") and not heal:
            if name=="突袭手雷":
                score, why = (45 if ratings.env["fast"]>.3 else 34), "开场控制快怪"
            elif name=="谢拉格不融冰":
                score, why = (46 if "谢拉格" in ratings.active else 34), "配合寒冷与冻结，触发有随机性"
            else:
                score, why = 33, "核对敌人能否被沉默及法抗需求"
        elif name in FRONT:
            if block<1:
                continue
            score = (61 if ratings.shortage["front"] or ratings.danger else 41) + (6 if name=="不退者力场" else 0)
            why = "补前排生存或阻挡"
        elif name in ATTACK and not heal:
            score = 31+.19*hold["combat"] + (9 if name in ("天马之枪","动能加速器","汲取者之心") else 0)
            why = "强化当前输出"
            if name=="精准狙击镜":
                # 狙击镜独立按中心距离判断。身上有球时会转职，须走上面的配方筛选。
                if ORB in equips:
                    continue
                center,pos=s.get("bossStop") or s.get("bossCenter"),u.get("pos")
                size=s.get("bossSize") or ([3,5] if s.get("largeBoss") else None)
                if center and pos and size:
                    from stronghold.combat.boss_position import hitbox, scope_range
                    if not (reach(u,tuple(pos)) & hitbox(center,size)) or not scope_range(pos,center):
                        continue
                    score+=12
                    why="能命中首领且中心距离超过3格，狙击镜单件增伤，不转精准"
                elif radius<12:
                    score, why = 22, "核对实际攻击距离"
            if name=="源石溶剂":
                score, why = 30 if ratings.healers else 15, "每秒掉60生命，需确认治疗覆盖再用"
        elif name in CAST and speed:
            score = 34+min(16,speed*3)
            if name=="莱塔尼亚小鼓" and ratings.env["crowd"]>.4:
                score += 8
            why = f"当前窗口约可开技{speed}次"
        elif name == "双模机械臂":
            score, why = 19, "需确认转弱点伤害有实际收益"
        elif name == "佣兵名牌":
            score, why = 31+4*min(8,len(ratings.active)), "受已激活盟约数量影响"
        elif (name == "护盾无人机" and heal) or (name == "聚合急救箱" and radius>=10):
            score, why = 48 if ratings.danger else 39, "补范围内生存"
        elif name in ("驱逐者瓦斯","驱逐者警棍","瓶装烈性反应"):
            trigger = ("bursts",) if name=="瓶装烈性反应" else ("stuns","freezes","fears")
            if any(ratings.ctx.get(k) for k in trigger):
                score, why = 48, "有对应异常状态触发"
        if score>30 and name in ATTACK|CAST:
            share = max((min(1,wants[b]/12) for b in bonds if b in wants and b in ratings.active),default=0)
            bonus = 6*scale*share
        candidates.append(result(score,why,n,bonus))
    return max(candidates,key=lambda x:x["buyScore"],default=result(0,"没有已确认的可用对象"))
