"""地形风险共用口径。分值比较备选布局，不代表引擎的实际扣血。"""
from stronghold.core.board import blocker, is_healer, panel, role
from stronghold.strategy.operator_traits import equipment_names, member_bonds

ORE_DPS = 70
# N19 血条与充能条的近似量级，只用于承伤筛查，不推算精确炮击时刻。
SHOT_ATK = 900
SHOT_INTERVAL = 18


def blast_zone(s, board):
    centers = s.get("artilleryCenters", [(4, 1)] if board.key == "m10" else [])
    return {(x, y) for cx, cy in centers
            for x in range(cx - 1, cx + 2) for y in range(cy - 1, cy + 2)
            if (x, y) in board.grid}


def can_receive(u):
    """能否被直接治疗。聚合是持续回复，不通过医疗干员的选敌。"""
    return ("虹彩活血饮料" not in equipment_names(u.get("equipment"))
            and role(u)["branch"] not in {"不屈者", "武者", "收割者"})


def regeneration(units, active, layers):
    """每个在场聚合来源的每秒生命回复。层数和攻击力按当前快照，不预支开技。"""
    if active.get("聚合", 0) < 2:
        return {}
    rate = .16 + .0012 * layers.get("聚合", 0)
    return {i: u.get("currentAtk", panel(u)["atk"]) * rate
            for i, u in units.items() if "聚合" in member_bonds(u)}


class Terrain:
    """每个候选阵容只建一次，内层换格只重算实际覆盖、共用治疗和溅射人数。"""

    def __init__(self, s, board, units, active):
        self.blast = blast_zone(s, board)
        self.ore = {p for p,t in board.grid.items() if t == "!"}
        self.grass = {p for p,t in board.grid.items() if t == "g"}
        self.hazards = self.blast | self.ore
        self.enabled = bool(self.hazards or self.grass)
        self.early = s["round"] <= 4
        self.late = s["round"] >= 9
        self.units = units
        self.shot = {}
        self.hp = {}
        if self.blast:
            from stronghold.combat.boss_survival import defense
            for i,u in units.items():
                hp,df,_=defense(u,active)
                self.shot[i]=round(max(SHOT_ATK*.05,SHOT_ATK-df))
                self.hp[i]=hp
        self.med = {i for i,u in units.items() if is_healer(u)}
        self.guards = {i for i,u in units.items() if blocker(u)}
        self.banned = {i for i,u in units.items() if not can_receive(u)}
        self.passive = regeneration(units, active, s.get("layers", {}))
        self.regen = set(self.passive)
        self.fragile = {i for i,u in units.items()
                        if u.get("currentHp", panel(u)["maxHp"]) < 1300}
        self.weak = {i for i,u in units.items()
                     if u.get("currentHp", panel(u)["maxHp"]) < .55 * panel(u)["maxHp"]}
        self.ranged = {i for i,u in units.items() if role(u)["position"] == "远程"}
        self.hps = {i:panel(units[i])["atk"]/panel(units[i])["baseAttackTime"]
                    for i in self.med}

    def evaluate(self, at, areas, explain=False):
        """负值表示有利。隐匿奖励不消除接敌、炮击和地板伤害。"""
        cost = 0
        risks = []
        shelter = []
        hit = self.blast.intersection(at)
        for p in self.grass.intersection(at):
            i = at[p]
            if i in self.ranged and i not in self.guards:
                cost -= 8 + 3*(i in self.med or i in self.fragile)
                if explain:
                    shelter.append(i)
        # 对同时被炸的友方，一名医疗不能按每人独享整份治疗来估算。
        for p in self.hazards.intersection(at):
            i = at[p]
            direct = regen = 0
            sustain = 0.
            if i not in self.banned:
                for h,rate in self.hps.items():
                    if p in areas[h]:
                        direct += 1
                        sustain += rate / (1+len((areas[h]&at.keys())-{p}))
            for h,rate in self.passive.items():
                if p in areas[h]:
                    regen += 1
                    sustain += rate
            covered = bool(direct or regen)
            shot = self.shot[i] if p in hit else 0
            burst = bool(shot and shot>=self.hp[i]*.80)
            required = shot/SHOT_INTERVAL + (ORE_DPS if p in self.ore else 0)
            stable = (self.late and i not in self.weak and not burst and
                      sustain>=1.5*required and (regen >= 2 or direct >= 2 or (direct and regen)))
            unsafe = False
            if p in hit:
                if self.early or not covered or sustain<required or i in self.weak or burst:
                    cost += (95 if covered else 129) + 16*(i in self.fragile) + 12*(i in self.med)
                    unsafe = True
                elif not stable:
                    cost += (14 if self.late else 30) + 6*(i in self.fragile)
                if not stable:
                    cost += (18 if self.early else 7) * (len(hit)-1)
            if p in self.ore:
                if sustain < ORE_DPS or i in self.weak:
                    cost += 128
                    unsafe = True
                elif self.early or i in self.guards or i in self.med:
                    cost += 38 if not stable else 7
                else:
                    # 能持续回血才利用活性源石输出，不为站上增伤格牺牲接敌顺序。
                    cost += -5 if stable else 8
            if explain:
                risks.append(dict(uid=i, name=self.units[i]["name"], pos=list(p),
                                  artillery=p in hit, bleed=p in self.ore, medics=direct,
                                  regeneration=regen, sustain=round(sustain,1),shotEstimate=shot,
                                  terrainDps=round(required,1),healingMargin=round(sustain-required,1),
                                  bleedPerSecond=ORE_DPS if p in self.ore else 0,
                                  stable=bool(stable), unsafe=unsafe))
        if not explain:
            return cost
        return dict(cost=cost, artilleryZone=sorted(self.blast), hidden=sorted(shelter),
                    exposed=sorted(risks,key=lambda r:r["pos"]),
                    unsafe=sum(r["unsafe"] for r in risks))


def warnings(report):
    messages = []
    for row in report["exposed"]:
        if not row["unsafe"]:
            continue
        zone = "炮击区" if row["artillery"] else "流血源石位"
        reason = "无有效治疗" if not (row["medics"] or row["regeneration"]) else "生存余量不足，优先移出"
        messages.append(f"{row['name']}{tuple(row['pos'])}在{zone}，{reason}")
    return messages


def field_report(s, board, units, active):
    from stronghold.core.board import reach
    field = {u["uid"]:u for u in units if u.get("pos")}
    at = {tuple(u["pos"]):i for i,u in field.items()}
    areas = {i:reach(u,tuple(u["pos"])) for i,u in field.items()}
    return Terrain(s,board,field,active).evaluate(at,areas,True)
