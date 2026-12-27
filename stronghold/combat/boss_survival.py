"""首领承伤筛查。按常态面板算一击，不把每秒治疗或概率护盾提前算进当前血量。"""
from math import floor
from stronghold.core.board import panel, role, planner, is_healer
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
    if "acfnc" in enemy:
        adds=p.stats("enemy_9028_acfncb",s["round"],wave)
        drop=p.stats("enemy_9027_acfnca",s["round"],wave)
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
                   impactGap=gap(physical(boss["drop"]),hp),
                   combinedGap=gap(direct+physical(a*b),hp))
        if row["block"]>=2:
            boosted,armor,_=defense(u,active,2)
            row.update(twoGap=gap(2*physical(a*b),hp),
                       twoFullBuffGap=gap(2*physical(a*b,armor),boosted))
    if "Discharge" in boss["skills"]:
        skill=boss["skills"]
        row.update(ringGap=gap(direct*skill["Discharge"]["atk_scale"],hp),
                   enhancedGap=gap(direct*skill["ShieldGen"]["damage_scale"],hp))
    return row


class Survival:
    """对固定阵容只计算一次面板，位置循环只比较落点、交叉火力和医疗。"""
    def __init__(self,boss,board,units,active):
        self.boss=boss
        self.coop=active.get("协防干员",0)>=2
        self.rows={i:budget(u,active,boss) for i,u in units.items()}
        self.med={i for i,u in units.items() if is_healer(u)}
        self.attack=set(units)-self.med-{i for i,u in units.items() if u["name"]=="魔王"}
        self.banned={i for i,u in units.items() if "虹彩活血饮料" in kit(u)}
        self.names={i:u["name"] for i,u in units.items()}
        self.ground={p for p,t in board.grid.items() if t in "._!mgs"}
        self.near={p:{q for q in self.ground if max(abs(q[0]-p[0]),abs(q[1]-p[1]))<=1}
                   for p in board.grid}
        self.high=max(v["block"] for v in self.rows.values())
        self.targets={i for i,v in self.rows.items() if v["block"]==self.high} if "add" in boss else set()

    def score(self,m,area,explain=False):
        score=0
        flags=[]
        weak=[]
        exposed=[]
        no_heal=[]
        splash=self.boss["skills"].get("Discharge",{}).get("range_radius",0)
        if self.coop:
            score+=22
        if self.targets:
            for i in self.targets:
                v=self.rows[i]
                score-=min(42,v.get("twoFullBuffGap",v["safeGap"])/24)/len(self.targets)
                if explain and v.get("twoFullBuffGap",0):
                    flags.append(f"洪流候选{self.names[i]}满增益接两只仍缺{v['twoFullBuffGap']}生命")
        for i,v in self.rows.items():
            p=m[i][0]
            care=[j for j in self.med if i!=j and p in area[j] and i not in self.banned]
            if not care and (i not in self.med or len(self.med)>1):
                score-=12 if i in self.med or i in self.targets else 4
                no_heal.append(i)
            cost=v["directGap"]
            if self.targets:
                # 最高阻挡者周围每个可能落点都要有其他人能打。普通命中也会召唤。
                zone=self.near[p]
                cross=set().union(*(area[j] for j in self.attack if i!=j))
                missed=zone-cross
                score-=(38 if i in self.targets else 10)*len(missed)/max(1,len(zone))
                if missed and explain:
                    exposed.append([i,sorted(missed)])
                if v["safeGap"]:
                    weak.append(i)
                    if p in self.ground:
                        score-=10 if p in cross else 38
                    if i in self.targets:
                        score-=35
                cost=max(cost,v["impactGap"],v["safeGap"] if p in self.ground else 0)
            if splash:
                cost=max(cost,v["ringGap"])
                if v["block"]>=2:
                    score-=min(22,v["enhancedGap"]/28)
                if care and all(sum((p[k]-m[j][0][k])**2 for k in (0,1))<=splash**2 for j in care):
                    score-=10
            score-=min(21,cost/24)
        if not explain:
            return score
        if weak:
            flags.append("量变之械首击可能致死，保护"+"、".join(self.names[i] for i in weak))
        if any(i in self.targets for i,_ in exposed):
            flags.append("洪流召唤区存在交叉火力盲点")
        if splash:
            flags.append("鳍有神经损伤，复核强化首击、离子环波与元素治疗")
        if no_heal:
            flags.append("首领战无其他治疗覆盖或禁疗 "+"、".join(self.names[i] for i in no_heal))
        return dict(boss=self.boss["name"],coDefense=self.coop,rows=self.rows,
                    summonTargets=sorted(self.targets),weak=weak,blind=exposed,
                    noHealing=no_heal,flags=flags,score=round(score,1))
