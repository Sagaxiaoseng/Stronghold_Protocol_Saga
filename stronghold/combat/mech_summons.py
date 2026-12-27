"""假想敌·械，本方半场开战快照。落点按机制，承伤和拦截按保守的站位估算。"""
from collections import deque
from stronghold.strategy.ratings import role as rating_role

# 首领子图相对常规图的可通行地板变化。只用于召唤，不能用来扩展部署区。
OPEN_FLOOR = {"m10": (7, 3), "m11": (7, 3), "m12": (7, 2)}
GATES = {(0, 1), (1, 0), (8, 1), (8, 4)}


def cross(p):
    x, y = p
    return (x, y+1), (x+1, y), (x, y-1), (x-1, y)


class SummonMap:
    def __init__(self, board):
        tiles = set(board.walkable)
        extra = OPEN_FLOOR.get(board.key)
        if board.grid.get(extra) == "#":
            tiles.add(extra)
        # 传送格虽能通行，能否实际刷出小怪未实测，单列为可能落点。
        tiles.update(GATES | {(8, 2), (8, 3)})
        self.ground = tiles
        self.normal, self.flood = {}, {}
        for p in board.grid:
            adjacent = tuple(q for q in cross(p) if q in tiles)
            self.flood[p] = adjacent
            x, y = p
            self.normal[p] = (p,) if p in tiles else adjacent or tuple(
                (x+dx, y+dy) for dx in (-1, 1) for dy in (-1, 1) if (x+dx, y+dy) in tiles)

        # left_acfncb 通向本方传送入口。只看下一步，保留等长分支。
        distance = {(1, 0): 0}
        queue = deque(distance)
        while queue:
            p = queue.popleft()
            for q in cross(p):
                if q in tiles and q not in distance and q not in GATES:
                    distance[q] = distance[p]+1
                    queue.append(q)
        self.toward = {p: tuple(q for q in cross(p) if distance.get(q) == d-1)
                       for p, d in distance.items()}


class MechSummons:
    """只评分本方开场目标和有限的转火风险。不会将每个潜在目标同时当成受击者。"""
    def __init__(self, board, units, rows, attackers, medics, gear, boss):
        self.tiles = SummonMap(board)
        self.rows = rows
        self.names = {i: u["name"] for i, u in units.items()}
        self.attackers = attackers
        self.medics = medics
        self.hidden = "LaunchArmor" in boss["skills"]
        self.air = {i for i in attackers if rating_role(self.names[i], bool(units[i].get("elite")))[5]}
        self.armor = {p: {(p[0]-1,p[1]),p,(p[0]+1,p[1])} for p in boss.get("armorCells",())}
        self.grass = {p for p, t in board.grid.items() if t == "g"}
        self.taunt = {i: u.get("taunt", int("蜂鸣器" in gear[i])-int("雪祀之衣" in gear[i]))
                      for i, u in units.items()}
        self.invisible = {i for i,u in units.items() if u.get("untargetable")}
        self.camouflage = {i for i in units if "伪装服" in gear[i]}

    def evaluate(self, m, area, healed, at, explain=False):
        # 左侧本地坐标 y 向上，部署先按列从左向右，再从上向下。相同嘲讽后部署优先。
        order = sorted((i for i in m if i not in self.invisible and m[i][0] not in self.grass),
                       key=lambda i: (self.taunt[i], m[i][0][0], -m[i][0][1]), reverse=True)
        if not order:
            return 0, (dict(normal=None, flood=None, fallback=None), [],
                       ["械没有已确认的开场可选目标，接敌破隐后需重新核对"]) if explain else None
        first = order[0]
        flood = max(order, key=lambda i: self.rows[i]["block"])
        blind, flags = [], []

        def risk(i, cells, many):
            row = self.rows[i]
            cost = 0
            if not many:
                cost += min(80, row["directGap"] / 5)
                if i not in healed:
                    cost += 19
                if i in self.medics:
                    cost += 18
            elif len(cells) >= 2:
                cost += min(21, row.get("twoFirstGap", row["firstGap"]) / 30)
            # 被点名者及出生格的阻挡者都不能当成独立的兜底火力。
            costs, details, missed = [], [], []
            for cell in cells:
                occupant = at.get(cell)
                supports = [j for j in self.attackers if j != i and j != occupant and cell in area[j]]
                penalty = (44, 12, 0)[min(2, len(supports))]
                if many:
                    penalty += 13
                contact = occupant if occupant is not None and self.rows[occupant]["block"] else None
                if contact is not None:
                    v = self.rows[contact]
                    if v["firstGap"]:
                        penalty += 104 + 25*(contact in self.medics)
                    elif contact == i and v["firstComboGap"]:
                        penalty += min(42, v["firstComboGap"]/17)
                    if contact not in healed:
                        penalty += 13
                # 怪走向出口时可能先撞到诱饵身后的薄弱干员。与脚下直接首击分开计。
                behind = []
                if contact is None:
                    for nxt in self.tiles.toward.get(cell, ()):
                        j = at.get(nxt)
                        if j is not None and self.rows[j]["block"] and self.rows[j]["firstGap"]:
                            behind.append(j)
                    if behind:
                        penalty += 36 if len(supports)<2 else 19
                costs.append(penalty)
                if explain:
                    if not supports:
                        missed.append(cell)
                    details.append(dict(pos=cell, support=sorted(supports), blocker=contact,
                                        lethal=contact is not None and bool(self.rows[contact]["firstGap"]),
                                        nextRisk=behind))
            # 普攻只有一只，最近格等距时比较最坏落点。洪流每格独立。
            cost += sum(costs) if many else max(costs, default=0)
            if not explain:
                return cost, None
            if missed and (many or i == first):
                blind.append([i, sorted(missed)])
            p = m[i][0]
            report = dict(uid=i, name=self.names[i], pos=p, cells=details)
            if many:
                report["skipped"] = [q for q in cross(p) if q not in cells]
            return cost, report

        ordinary, direct = risk(first, self.tiles.normal[m[first][0]], False)
        swarm, burst = risk(flood, self.tiles.flood[m[flood][0]], True)
        cost = ordinary + swarm
        backup = None
        if len(order) > 1:
            j = order[1]
            secondary, backup = risk(j, self.tiles.normal[m[j][0]], False)
            # 转火只是压力测试，不能把后续目标写成确定的弹射目标。
            cost += secondary * (.48 if first in self.camouflage else .17)
        if self.hidden:
            # 核心版普攻最多两次弹射，距离与选敌未知。对聚堆的脆皮只加软惩罚。
            x, y = m[first][0]
            close = sum(self.rows[j]["firstGap"] > 0 for j in order[1:]
                        if max(abs(m[j][0][0]-x), abs(m[j][0][1]-y)) <= 1)
            cost += 14 * min(2, close)
        armor = []
        for p, box in self.armor.items():
            # 冲击之械为飞行单位。只检查初始窗口，后续位移不视为固定落点。
            fire = [i for i in self.air if area[i]&box]
            cost += (36, 11, 0)[min(2,len(fire))]
            if explain:
                armor.append(dict(pos=p, support=sorted(fire)))
                if not fire:
                    flags.append(f"冲击之械{p}出场位置缺少对空覆盖，注意首领减伤")
        if not explain:
            return cost, None
        for label, report in (("普攻", direct), ("洪流", burst)):
            for cell in report["cells"]:
                if cell["lethal"]:
                    flags.append(f"{label}召唤格{cell['pos']}与{self.names[cell['blocker']]}重叠，量变之械首击可能致死")
        if blind:
            flags.append("量变之械落点缺少其他干员火力，核对朝向")
        if first == flood and self.rows[first]["firstComboGap"]:
            flags.append(f"{self.names[first]}同时吸引普攻和洪流，普攻接小怪首击可能致死")
        if self.hidden:
            flags.append("核心普攻最多弹射两次，每次造成伤害可再召一只，复核主力与治疗间距")
        potential = sorted({c["pos"] for r in (direct, burst) for c in r["cells"]} & GATES)
        return cost, (dict(normal=direct, flood=burst, fallback=backup, armor=armor, uncertainGates=potential,
                           maxBounces=2 if self.hidden else 0), blind, flags)
