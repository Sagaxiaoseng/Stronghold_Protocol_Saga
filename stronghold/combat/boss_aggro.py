"""按每种首领的索敌条件检查当前站位，分值只用于比较阵型。"""
from stronghold.combat.boss_position import OUTPUTS
from stronghold.core.board import planner
from stronghold.strategy.operator_traits import equipment_names


def deployment_order(poses):
    """玩家实测每行从左到右、从上到下部署。坐标 y=1 在最下方。"""
    return sorted(poses, key=lambda i: (-poses[i][0][1], poses[i][0][0]))


def covered_pairs(poses, targets, healers, pinned, legal, boxes):
    """同时试移两名诱导位和一名医疗，避免逐个挪动先丢掉治疗或改变仇恨。"""
    if len(targets)!=2:
        return
    a,b=targets
    for h in sorted(healers-set(targets)):
        taken={p for i,(p,_) in poses.items() if i not in (a,b,h)}
        places={i:([poses[i][0]] if i in pinned else [p for p in legal[i] if p not in taken])
                for i in (a,b,h)}
        for p in places[h]:
            for face in ([poses[h][1]] if h in pinned else ("右","左","上","下")):
                area=boxes[h,(p,face)]
                # 优先在靠下的同一行分列承接，完整评分重新核对两名实际目标。
                lower=sorted({cell for cell in area if cell!=p and cell not in taken
                              and cell[1]<=min(2,p[1])})
                for x in lower:
                    if x not in places[a]:
                        continue
                    for y in lower:
                        if x[0]==y[0] or y not in places[b]:
                            continue
                        yield {**poses,h:(p,face),a:(x,poses[a][1]),b:(y,poses[b][1])}


def crossing(start, end, point):
    """按格心到冲锋线段的距离筛查。半格为风险估算，不作精确碰撞判定。"""
    dx, dy = end[0]-start[0], end[1]-start[1]
    x, y = point[0]-start[0], point[1]-start[1]
    length = dx*dx + dy*dy
    if not length:
        return False
    t = max(0, min(1, (x*dx+y*dy)/length))
    return (x-t*dx)**2 + (y-t*dy)**2 <= .25


class Aggro:
    def __init__(self, boss, board, units, rows, med):
        self.code = planner.BOSS_BY_KEY.get(boss.get("key"))
        self.med = med
        self.grass = {p for p,t in board.grid.items() if t=="g"}
        self.invisible = {i for i,u in units.items() if u.get("untargetable")}
        gear = {i:equipment_names(u.get("equipment")) for i,u in units.items()}
        self.taunt = {i:u.get("taunt", int("蜂鸣器" in gear[i])-int("雪祀之衣" in gear[i]))
                      for i,u in units.items()}
        self.names = {i:u["name"] for i,u in units.items()}
        self.mains = {i for i,u in units.items() if u.get("primary") or u["name"] in OUTPUTS}
        self.rows = rows
        # 不把装备、实测面板未生效的防御增幅提前算入索敌。
        self.defense = {i:float(u.get("currentDef",rows[i]["defense"])) for i,u in units.items()}
        self.start = boss.get("chargeStart")

    def assess(self, poses, healed, explain):
        order = deployment_order(poses)
        # 同嘲讽时后部署者优先。伪装服受伤才生效，不能直接假设开场隐匿。
        visible = [i for i in order if i not in self.invisible and poses[i][0] not in self.grass]
        if not visible:
            return 0, {"deployment":order, "targets":[]} if explain else None
        priority = sorted(visible, key=self.taunt.get)
        # 诱导技能也不能让主输出为此离开治疗范围。
        cost = 12*len(self.mains-healed)
        if self.code == "boss_7":
            # 自然涌动单点控制，半血后多选一人。冰凌按目标整列单独筛查。
            cost += 14*len(self.mains-healed)
            targets = priority[::-1][:2]
            columns = [poses[i][0][0] for i in targets]
            for i in targets:
                cost += 46*(i in self.mains) + 32*(i in self.med)
                cost += 16*(i not in healed) + 6*(self.rows[i]["hp"]<1600)
            if self.med and self.med.issubset(targets):
                cost += 22
            if len(columns) == 2 and columns[0] == columns[1]:
                cost += 18
            exposed = [i for i in order if i not in targets and poses[i][0][0] in columns]
            cost += sum(6 + 8*(i in self.mains or i in self.med) for i in exposed)
            if not explain:
                return cost, None
            detail = dict(rule="部署顺序", normal=targets[:1], half=targets, columns=columns,
                          columnRisk=exposed)
        else:
            # 铳冲向全场防御最高者，部署顺序只在同防时作为估算。实际移动后需要重读。
            target = max(reversed(priority), key=self.defense.get)
            targets = [target]
            point = poses[target][0]
            exposed = [i for i in order if i != target and self.start
                       and crossing(self.start, point, poses[i][0])]
            cost += 14*(target not in healed) + 8*(point[1] not in (1,4))
            cost += sum(10 + 12*(i in self.mains or i in self.med) for i in exposed)
            if not explain:
                return cost, None
            detail = dict(rule="最高防御", target=target, defense=self.defense[target],
                          tied=[i for i in visible if self.defense[i]==self.defense[target]],
                          chargeStart=self.start, chargeRisk=exposed)
        detail.update(deployment=order, targets=[self.names[i] for i in targets], penalty=cost)
        return cost, detail
