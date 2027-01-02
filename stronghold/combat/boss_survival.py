"""首领承伤筛查。按常态面板算一击，不把每秒治疗或概率护盾提前算进当前血量。"""
from math import floor
from stronghold.core.board import panel, role, planner, is_healer
from stronghold.core.terrain import can_receive, regeneration, ORE_DPS
from stronghold.combat.mech_summons import MechSummons
from stronghold.combat.boss_aggro import Aggro
from stronghold.strategy.operator_traits import equipment_names, member_bonds


def load_boss(s, options):
    if s["round"]<14:
        return None
    seen={(enemy,wave) for _,_,wave,actions in options
          for enemy,n,*_ in actions if n and enemy in planner.BOSS_BY_KEY}
    if len(seen)!=1:
        return None
    enemy,wave=next(iter(seen))
    p=planner.from_state(s)
    stats=p.stats(enemy,s["round"],wave)
    skills={v["prefabKey"]:v.get("params",{}) for v in stats.get("skills",[])}
    result=dict(name=stats["name"],atk=stats["atkExact"],magic="MAGIC" in stats["damage"],
                key=enemy,skills=skills)
    if planner.BOSS_BY_KEY[enemy]=="boss_17":
        # 矩兽过载后增加阻挡需求，低阻挡位不能当作全程接敌点。
        result["blockRequired"]=stats["block"]+stats.get("talent",{}).get("Overload.block_volume",0)
    elif planner.BOSS_BY_KEY[enemy]=="boss_16":
        # 鳍在未被阻挡时有减伤。它是移动目标，不能套用巨型首领的固定判定框。
        result.update(blockRequired=max(1,stats["block"]),needsContact=True)
    if "AcidRain" in skills:
        result["poison"]=stats.get("talent",{}).get("Poison.attack@damage",0)
        result["maxHit"]=stats.get("talent",{}).get("Passive.attack@max_target",4)
    if planner.BOSS_BY_KEY[enemy] in ("boss_2","boss_9"):
        spawn={(x,y) for _,_,_,actions in options for key,n,_,_,_,y,x,_ in actions
               if key==enemy and n and None not in (x,y)}
        # 铳会移动。实测中心优先，否则仅筛查从出生点开始的首轮冲锋风险。
        result["chargeStart"]=s.get("bossStop") or s.get("bossCenter") or (
            next(iter(spawn)) if len(spawn)==1 else None)
    if "acfnc" in enemy:
        adds=p.stats("enemy_9028_acfncb",s["round"],wave)
        drop=p.stats("enemy_9027_acfnca",s["round"],wave)
        spawn={(x,y) for _,_,_,actions in options for key,n,_,_,_,y,x,_ in actions
               if key==enemy and n and None not in (x,y)}
        if len(spawn)==1:
            x,y=next(iter(spawn))
            # 相对首领出生格。普通版半血召唤，核心版还会在出场或半血时同排召唤。
            result["armorCells"]=[(x-2,y+1)]
            if "LaunchArmor" in skills:
                result["armorCells"].append((x-2,y))
        result.update(add=adds["atkExact"],double=adds["talent"]["FirstAtkDouble.damage_scale"],
                      count=skills["SommonSquad"]["cnt"],drop=drop["atkExact"]*next(
                          a["params"]["atk_scale"] for a in drop["skills"] if a["prefabKey"]=="FalldownImpl"))
    return result


def kit(u):
    return set(equipment_names(u.get("equipment")))


def blocking(u):
    gear=kit(u)
    return max(0,panel(u)["blockCnt"]+2*bool(gear&{"不退者力场","不退者卫护系统"})
               +int("乌萨斯呼吸器" in gear)-int("雪祀之衣" in gear))


def defense(u,active,held=0):
    base=panel(u)
    flat=((role(u).get("eliteModule") or {}).get("flat",{}) if u.get("elite") else {})
    hp,df,res=[base[k]+flat.get(k,0) for k in ("maxHp","def","magicResistance")]
    gear=kit(u)
    # 未核实的动态增益不预支。场上实际生命/防御覆盖静态估算。
    inc=sum(b for n,b in (("雪祀之衣",.15),("不屈弹射器",-.3),("歌利亚头盔",.25),
                          ("蜂鸣器",.4),("天马之盔",.6),("天马之耀",.6),
                          ("佣兵名牌",.06*min(8,len(active)))) if n in gear)
    if "独行" in member_bonds(u) and active.get("独行")==1:
        inc+=.6
    force=.2*held if gear&{"不退者力场","不退者卫护系统"} else 0
    return (float(u.get("currentHp",hp*(1+inc+force))),
            float(u.get("currentDef",df*(1+.2*("坚守盾牌" in gear)+force))),res)


def gap(damage,hp):
    return max(0,floor(damage-hp)+1)


def budget(u,active,boss):
    hp,df,res=defense(u,active)
    shield=.8 if active.get("协防干员",0)>=2 else 1.
    def physical(raw,d=df):
        return max(.05*raw,raw-d)*shield
    direct=(boss["atk"]*max(.05,1-res/100)*shield if boss["magic"] else physical(boss["atk"]))
    row=dict(hp=round(hp),defense=round(df),block=blocking(u),directGap=gap(direct,hp))
    if "add" in boss:
        a,b=boss["add"],boss["double"]
        row.update(firstGap=gap(physical(a)*b,hp),safeGap=gap(physical(a*b),hp),
                   firstComboGap=gap(direct+physical(a)*b,hp),
                   impactGap=gap(physical(boss["drop"]),hp),
                   combinedGap=gap(direct+physical(a*b),hp))
        if row["block"]>=2:
            boosted,armor,_=defense(u,active,2)
            row.update(twoGap=gap(2*physical(a*b),hp),twoFirstGap=gap(2*physical(a,armor)*b,boosted),
                       twoFullBuffGap=gap(2*physical(a*b,armor),boosted))
    if "Discharge" in boss["skills"]:
        skill=boss["skills"]
        row.update(ringGap=gap(direct*skill["Discharge"]["atk_scale"],hp),
                   enhancedGap=gap(direct*skill["ShieldGen"]["damage_scale"],hp))
    return row


class Survival:
    """对固定阵容只计算一次面板，位置循环只比较落点、交叉火力和医疗。"""
    def __init__(self,boss,board,units,active,layers=None):
        self.boss=boss
        self.coop=active.get("协防干员",0)>=2
        self.rows={i:budget(u,active,boss) for i,u in units.items()}
        self.med={i for i,u in units.items() if is_healer(u)}
        self.aggro=(Aggro(boss,board,units,self.rows,self.med)
                    if planner.BOSS_BY_KEY.get(boss.get("key")) in ("boss_7","boss_2","boss_9") else None)
        self.attack=set(units)-self.med-{i for i,u in units.items() if u["name"]=="魔王"}
        self.banned={i for i,u in units.items() if not can_receive(u)}
        self.passive=regeneration(units,active,layers or {})
        self.shelter=active.get("聚合",0)>=3
        self.care_layers=(layers or {}).get("聚合",0)
        self.spikes=planner.BOSS_BY_KEY.get(boss.get("key"))=="boss_8"
        if self.spikes:
            # 胄选择范围内最高攻击。未观察到技能期面板时，常态最高和可能开技的主输出
            # 分别作风险情景，不将部署顺序或常态最高当成必定命中的目标。
            attack={i:u.get("currentAtk") or panel(u)["atk"] for i,u in units.items()}
            self.top_attack={i for i,v in attack.items() if v==max(attack.values())}
        rain=boss["skills"].get("AcidRain")
        self.rain=rain["damage"]/rain["interval"] if rain and rain.get("interval") else 0.
        # 普通茧也会施放淤困捕食。它没有酸雨，解茧和酸雨的判定必须分开。
        self.net="Net" in boss["skills"]
        from stronghold.combat.boss_position import OUTPUTS
        self.core={i for i,u in units.items() if u["name"] in OUTPUTS or u.get("primary")}
        self.ore={p for p,t in board.grid.items() if t=="!"} if self.rain else set()
        self.poisoned=set(sorted(self.rows,key=lambda i:-self.rows[i]["hp"])[:boss.get("maxHit",4)]) if self.rain else set()
        self.names={i:u["name"] for i,u in units.items()}
        self.high=max(v["block"] for v in self.rows.values())
        self.targets={i for i,v in self.rows.items() if v["block"]==self.high} if "add" in boss else set()
        self.mech=MechSummons(board,units,self.rows,self.attack,self.med,
                              {i:kit(u) for i,u in units.items()},boss) if self.targets else None

    def web_repair(self, poses, boxes, legal, pinned, quality, can_turn):
        """被捆时无法自救。围绕孤立的输出或医疗，只试移动被救者或一名帮手。"""
        if not self.net:
            return
        occupied = {p for p, _ in poses.values()}
        isolated = {i for i in self.core | self.med
                    if not any(poses[i][0] in boxes[j, poses[j]] for j in self.attack - {i})}
        if not isolated:
            return
        best, best_score = None, float("-inf")
        for i in sorted((self.attack | isolated) - pinned):
            src, facing = poses[i]
            for p in legal[i]:
                if p in occupied and p != src:
                    continue
                for d in (("上", "下", "左", "右") if can_turn else (facing,)):
                    if (p, d) == poses[i]:
                        continue
                    if i not in isolated and not any(
                            poses[j][0] in boxes[i, (p, d)] for j in isolated):
                        continue
                    trial = {**poses, i: (p, d)}
                    missing = sum(not any(trial[k][0] in boxes[j, trial[j]]
                                          for j in self.attack - {k}) for k in self.core | self.med)
                    if missing >= len(isolated):
                        continue
                    value = quality(trial) - 4*(src != p) - 8*(facing != d)
                    if value > best_score:
                        best, best_score = trial, value
        return best

    def spike_risk(self,m,explain):
        """刺骨之弹落地时，按目标格与周围八格比较同时失去火力和治疗的风险。"""
        worst=0.
        detail=[]
        for i in sorted(self.top_attack|self.core):
            x,y=m[i][0]
            affected={j for j,((a,b),_) in m.items() if abs(a-x)<=1 and abs(b-y)<=1}
            loss=max(0,len(affected&self.core)-1)*17+max(0,len(affected&self.med)-1)*8
            if self.med and self.med<=affected:
                loss+=26
            if self.core and self.core<=affected and len(self.core)>1:
                loss+=22
            if affected&self.core and affected&self.med:
                loss+=5
            worst=max(worst,loss)
            if explain:
                detail.append(dict(uid=i,panelHighest=i in self.top_attack,affected=sorted(affected),
                                   healers=sorted(affected&self.med),cores=sorted(affected&self.core),
                                   allMedics=bool(self.med and self.med<=affected),penalty=loss))
        return worst,detail

    def score(self,m,area,explain=False,at=None,rest_care=0):
        score=0
        flags=[]
        weak=[]
        exposed=[]
        no_heal=[]
        healed=set()
        recovery=[]
        # 庇护不叠加。只对确有聚合覆盖的格计分，不预支战斗中叠层、抵消真伤或免控。
        shelter_pct=15+.08*(self.care_layers+rest_care) if self.shelter else 0.
        sheltered=[]
        spikes=[]
        if self.spikes:
            loss,spikes=self.spike_risk(m,explain)
            score-=loss
            if any(row["allMedics"] for row in spikes):
                flags.append("胄的刺骨之弹可能同时晕住全部医疗，检查最高攻击者周围八格")
        summons=None
        rain_risk=[]
        web=[]
        splash=self.boss["skills"].get("Discharge",{}).get("range_radius",0)
        if self.coop:
            score+=22
        for i,v in self.rows.items():
            p=m[i][0]
            care=[j for j in self.med if i!=j and p in area[j] and i not in self.banned]
            sources=[j for j in self.passive if p in area[j]]
            if care or sources:
                healed.add(i)
            if sources:
                rate=sum(self.passive[j] for j in sources)
                if self.shelter:
                    weight=2.2 if i in self.core else 1.5 if v["block"]>=2 or i in self.med else .7
                    # 只覆盖低威胁位置时不能按一次免死计价。刺骨之弹会打到输出周围，
                    # 其他首领优先看已知点名与直击缺口，避免为低层庇护丢掉终端的增伤。
                    threat=(self.spikes or i in self.targets or v["directGap"]>0
                            or v.get("ringGap",0)>0 or (self.mech and self.mech.hidden and v["impactGap"]>0))
                    score+=weight*min(5,shelter_pct/8)*(1 if threat else .4)
                    if explain:
                        sheltered.append(i)
                # 回复只影响两次受击之间的续航，不填补致死一击的血量缺口。
                if i in self.banned and v["block"]:
                    score+=min(52,rate*.36)
                elif i in self.targets:
                    score+=min(15,rate*.1)
                if explain:
                    recovery.append(dict(uid=i,sources=sorted(sources),hpPerSecond=round(rate,2)))
            if self.net or self.rain:
                # 目标被捆期间不能自救，医疗和魔王的覆盖也不算作解茧攻击。
                helpers=[j for j in self.attack if j!=i and p in area[j]]
                rescuers=len(helpers)
                if self.net:
                    key=i in self.med or i in self.core
                    if not self.rain:
                        score-=(29 if key else 9) if not rescuers else (5 if key and rescuers==1 else 0)
                    if key and i not in healed:
                        score-=15
                    if explain:
                        web.append(dict(uid=i,name=self.names[i],pos=p,core=key,rescuers=sorted(helpers),
                                        healed=i in healed))
            if self.rain:
                # 酸雨真实伤害和地板损血分别计。中毒只对开局高生命候选预警。
                # 医疗可能被捆，核算无主动治疗窗口；不把捆绑等同于沉默聚合。
                base=self.rain+(ORE_DPS if p in self.ore else 0)
                rate=sum(self.passive[j] for j in sources)
                deficit=max(0,base-rate)
                score-=min(43,deficit*.16)*(1.3 if i in self.med else 1.)
                # 被动回复已覆盖持续伤害时不再为同一缺口重复换人。
                pressure=min(1.,deficit/self.rain)
                if pressure and not care and not any(j!=i for j in sources):
                    score-=pressure*(16 if i in self.med else 7)
                # 回复抵得住酸雨也不能解除茧。救援只能算来自其他攻击手的实际覆盖。
                if i in self.med or i in self.attack:
                    urgent=i in self.med or i in self.poisoned or self.names[i]=="蓝毒"
                    score-=(16 if urgent else 5+5*pressure) if not rescuers else (3*pressure if rescuers==1 else 0)
                if p in self.ore and deficit and (i in self.med or self.names[i]=="蓝毒"):
                    score-=min(24,deficit*.6)
                if explain:
                    rain_risk.append(dict(uid=i,name=self.names[i],baseDps=round(base,1),ore=p in self.ore,
                        passiveHps=round(rate,1),gap=round(deficit,1),healers=sorted(care),
                        rescuers=rescuers,initialPoisonRisk=i in self.poisoned))
            if i not in healed and (i not in self.med or len(self.med)>1):
                score-=12 if i in self.med or i in self.targets else 4
                no_heal.append(i)
            cost=v["directGap"]
            if self.targets:
                if v["firstGap"]:
                    weak.append(i)
                if self.mech.hidden:
                    cost=max(cost,v["impactGap"])
            if splash:
                cost=max(cost,v["ringGap"])
                if v["block"]>=2:
                    score-=min(22,v["enhancedGap"]/28)
                if care and all(sum((p[k]-m[j][0][k])**2 for k in (0,1))<=splash**2 for j in care):
                    score-=10
            score-=min(21,cost/24)
        targets=None
        if self.aggro:
            penalty,targets=self.aggro.assess(m,healed,explain)
            score-=penalty
            if explain:
                if not targets["targets"]:
                    flags.append("首领没有已确认的开场可选目标，破隐后重新复核")
                elif "half" in targets:
                    flags.append("萨米按嘲讽及部署顺序预估，首个眩晕目标"+targets["targets"][0]+
                                 "，半血后可能控制"+"、".join(targets["targets"]))
                    if targets["columnRisk"]:
                        flags.append("冰凌同列波及 "+"、".join(self.names[i] for i in targets["columnRisk"]))
                else:
                    flags.append("铳冲锋按最高防御预估 "+targets["targets"][0]+"，移动或防御改变后复核")
                    if targets["chargeRisk"]:
                        flags.append("冲锋路径可能波及 "+"、".join(self.names[i] for i in targets["chargeRisk"]))
        if self.mech:
            penalty,detail=self.mech.evaluate(m,area,healed,at if at is not None else
                                               {pose[0]:i for i,pose in m.items()},explain)
            score-=penalty
            if explain:
                summons,exposed,alerts=detail
                flags.extend(alerts)
                flood=summons["flood"]
                if flood and len(flood["cells"])>=2:
                    missing=self.rows[flood["uid"]].get("twoFirstGap",0)
                    if missing:
                        flags.append(f"洪流目标{flood['name']}若同时接两只首击仍缺{missing}生命")
        if not explain:
            return score
        if weak:
            flags.append("量变之械首击可能致死，保护"+"、".join(self.names[i] for i in weak))
        if splash:
            flags.append("鳍有神经损伤，复核强化首击、离子环波与元素治疗")
        isolated=[v["name"] for v in web or rain_risk if not v["rescuers"] and v["uid"] in self.med]
        trapped=[v["name"] for v in web if not v["rescuers"] and v["uid"] in self.core]
        if trapped:
            flags.append("关键输出没有友军解茧覆盖，复核"+"、".join(trapped))
        if isolated:
            flags.append("医疗缺少其他攻击手解茧覆盖，复核"+"、".join(isolated))
        if self.rain and any(v["gap"] for v in rain_risk):
            flags.append(f"隐秘茧每秒酸雨真伤{self.rain:g}，预留解茧火力和不依赖主动治疗的回复")
            if any(v["ore"] and v["gap"] for v in rain_risk):
                flags.append("流血格叠加酸雨，失去主动治疗有持续缺口")
        if no_heal:
            flags.append("无外部治疗或聚合回复覆盖 "+"、".join(self.names[i] for i in no_heal))
        return dict(boss=self.boss["name"],coDefense=self.coop,rows=self.rows,
                    summonTargets=sorted(self.targets),weak=weak,blind=exposed,
                    summons=summons,regeneration=recovery,noHealing=no_heal,flags=flags,score=round(score,1),
                    aggro=targets,acidRain=rain_risk,web=web,spikes=spikes,
                    shelterPct=round(shelter_pct,2),sheltered=sorted(sheltered))
