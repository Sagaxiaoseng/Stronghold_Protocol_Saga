"""首领承伤筛查。按常态面板算一击，不把每秒治疗或概率护盾提前算进当前血量。"""
from math import floor
from stronghold.core.board import panel, role, planner, is_healer
from stronghold.core.terrain import can_receive, regeneration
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
    p=planner.Planner(s.get("mode","个人20"),types=s.get("types",[]),boss=s.get("boss",""),
                      hidden=s.get("hidden",""),players=s.get("players"))
    stats=p.stats(enemy,s["round"],wave)
    skills={v["prefabKey"]:v.get("params",{}) for v in stats.get("skills",[])}
    result=dict(name=stats["name"],atk=stats["atkExact"],magic="MAGIC" in stats["damage"],
                key=enemy,skills=skills)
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
        self.names={i:u["name"] for i,u in units.items()}
        self.high=max(v["block"] for v in self.rows.values())
        self.targets={i for i,v in self.rows.items() if v["block"]==self.high} if "add" in boss else set()
        self.mech=MechSummons(board,units,self.rows,self.attack,self.med,
                              {i:kit(u) for i,u in units.items()},boss) if self.targets else None

    def score(self,m,area,explain=False,at=None):
        score=0
        flags=[]
        weak=[]
        exposed=[]
        no_heal=[]
        healed=set()
        recovery=[]
        summons=None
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
                # 回复只影响两次受击之间的续航，不填补致死一击的血量缺口。
                if i in self.banned and v["block"]:
                    score+=min(52,rate*.36)
                elif i in self.targets:
                    score+=min(15,rate*.1)
                if explain:
                    recovery.append(dict(uid=i,sources=sorted(sources),hpPerSecond=round(rate,2)))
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
        if no_heal:
            flags.append("无外部治疗或聚合回复覆盖 "+"、".join(self.names[i] for i in no_heal))
        return dict(boss=self.boss["name"],coDefense=self.coop,rows=self.rows,
                    summonTargets=sorted(self.targets),weak=weak,blind=exposed,
                    summons=summons,regeneration=recovery,noHealing=no_heal,flags=flags,score=round(score,1),
                    aggro=targets)
