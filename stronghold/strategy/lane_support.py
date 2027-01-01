"""气流折返路与末段防空。只用开战前的波次候选和普攻几何，不读取历史战果。"""
from itertools import combinations
from stronghold.core.board import DIRECTIONS, role


def bends(board, loads):
    """取合流后向上再折返的拐点和最后一次向左转的拐点。不能用墙格充数。"""
    if board.key != "m05" or not loads:
        return ()
    paths = [p for gate in loads for p in board.variants[gate]]
    reverse = []
    for cells in zip(*(reversed(p[1:-1]) for p in paths)):
        if len(set(cells)) != 1 or cells[0] not in board.walkable:
            break
        reverse.append(cells[0])
    path = reverse[::-1]
    turns = [(p, a) for a, p, b in zip(path, path[1:], path[2:])
             if a[0] == p[0] and b[0] < p[0]]
    return tuple(turns) if len(turns) == 2 else ()


def aim_changes(start, movers, quality):
    """只转朝向的低操作量候选。先试一步，再试第二步，不调整固定干员。"""
    poses = start
    best = quality(start)
    used = set()
    for _ in range(2):
        turn = None
        for i in sorted(movers - used):
            p, old = poses[i]
            for d in DIRECTIONS:
                if old == d:
                    continue
                alt = {**poses, i: (p,d)}
                score = quality(alt)
                if score > best + 1e-6:
                    best, turn = score, (alt, i)
        if turn is None:
            break
        poses, i = turn
        used.add(i)
        yield poses


def short_moves(start, legal, pinned, units, quality):
    """保留八人、原朝向和整备区。比较平移与互换，不需要撤回或辨认两个同名副本。"""
    poses = start
    score = quality(start)
    movable = sorted(start.keys() - pinned)
    for _ in range(3):
        at = {p: i for i, (p, _) in poses.items()}
        best = None
        for i in movable:
            src, d = poses[i]
            for dest in legal[i]:
                j = at.get(dest)
                if j is not None and (j <= i or j in pinned or src not in legal[j]
                                      or units[i]["name"] == units[j]["name"]):
                    continue
                trial = {**poses, i: (dest, d)}
                if j is not None:
                    trial[j] = src, poses[j][1]
                gain = quality(trial)
                if gain > score + 1e-6:
                    best, score = trial, gain
        if best is None:
            break
        poses = best
        yield poses


def cover_air_exit(start, air, pinned, legal, boxes, quality, can_turn):
    """只移动对空干员，优先保留前排。在蓝门前两格分别核对主射手和替补射手。"""
    poses = start
    for _ in range(2):
        shooters = {i for i in air if (1, 1) in boxes[i, poses[i]] and poses[i][0] != (1, 1)}
        if len(shooters) >= 2:
            return
        occupied = {p for p, _ in poses.values()}
        best = None
        best_score = float("-inf")
        for i in sorted(air - pinned - shooters):
            src, facing = poses[i]
            for pos in legal[i]:
                if pos == (1, 1) or (pos in occupied and pos != src):
                    continue
                for d in DIRECTIONS if can_turn else (facing,):
                    if (1, 1) not in boxes[i, (pos, d)]:
                        continue
                    trial = {**poses, i: (pos, d)}
                    score = quality(trial) - 4 * (pos != src) - 8 * (d != facing)
                    if score > best_score:
                        best_score, best = score, trial
        if not best:
            return
        poses = best
        yield poses


class RouteSupport:
    def __init__(self, board, corners, damage, med, air, fronts, blocks, units,
                 flights, urgent, known_ground, scarce, flying_training=False):
        self.corners = corners
        self.med = med
        self.air = air
        self.sturdy = {i for i in fronts if blocks[i] >= 2}
        self.blocks = blocks
        self.ranged = {i for i in damage if role(units[i])["position"] == "远程"}
        self.damage = damage
        self.high = {p for p, t in board.grid.items() if t == "^"}
        self.urgent, self.scarce = urgent, scarce
        self.known_ground = known_ground
        # 同一末段有多个入口时取概率加权。只出现候选飞行波时不压倒地面阻挡。
        self.air_weight = sum(w for cells, w in flights if (1, 1) in cells)
        if self.corners and not urgent and not flying_training:
            self.air_weight *= .55
        self.heavy_air = flying_training or not self.corners

    def evaluate(self, m, area, at, explain=False, engaged=()):
        score = 0.
        report = {} if explain else None
        if self.corners:
            (top, entry), (tail, approach) = self.corners
            # 一格近战靠自己阻挡只能保住一个目标，不能算作友方远程支援。
            upper = [i for i in self.damage if top in area[i] and m[i][0] != top]
            rescue = [i for i in self.damage if tail in area[i] and m[i][0] != tail]
            cross = [i for i in rescue if approach in area[i]]
            defenders = [p for p in (tail, (tail[0]-1,tail[1]), (tail[0]-2,tail[1]))
                         if at.get(p) in self.sturdy and at[p] not in engaged]
            # 选敌人先经过的拦截位，同时检查它的迎敌格与治疗，不用任一尾格命中替代。
            hold = defenders[0] if defenders else None
            incoming = (approach if hold == tail else (hold[0]+1, hold[1])) if hold else None
            supporting = ([i for i in self.damage if i != at[hold] and incoming in area[i]]
                          if hold else [])
            healed = bool(hold and any(hold in area[i] for i in self.med))
            # 未侦察时常规地面路线仍需火力，但不能按确认的重盾波处理。
            score += ((9 if upper else -15) + 4 * any(entry in area[i] for i in upper)) * (
                1 if self.known_ground else .8)
            # 首接敌点与蓝门前分开验。先拦的干员倒下，才轮到末段接手。
            exposed = [i for i in engaged if self.med and i in self.sturdy
                       and not any(m[i][0] in area[j] for j in self.med if j != i)]
            if exposed:
                score -= 12
            if self.known_ground:
                score += (13 if cross else 4 if rescue else -13) * (1.5 if self.urgent else .6)
                if self.urgent:
                    score += 6 * bool(self.ranged.intersection(cross))
            if hold:
                score += 9 if hold == tail else 2 if hold[0] > 1 else -10
                score += 9 * (self.blocks[at[hold]] - 2)
                score += (9 if supporting else -14) + (9 if healed else -8 if self.med else 0)
                if self.urgent:
                    score += 8 * bool(self.ranged.intersection(supporting))
            elif self.sturdy and self.scarce:
                score -= 55
            if explain:
                report["ground"] = dict(bend=top, bendFire=sorted(upper), tail=tail,
                    approach=approach, crossFire=sorted(cross), rear=hold,
                    incoming=incoming, rearFire=sorted(supporting), healed=healed,
                    observed=self.known_ground, unhealedFront=sorted(exposed))
        if self.air_weight:
            # (2,1) 可以打到的目标不一定能覆盖 (1,1)。保留末格射线和第二个独立来源。
            shots = [i for i in self.air if (1,1) in area[i] and m[i][0] != (1,1)]
            long_window = [i for i in shots if (2,1) in area[i]]
            high = [i for i in shots if m[i][0] in self.high]
            spread = any(max(abs(m[i][0][a]-m[j][0][a]) for a in (0,1)) >= 2
                         for i,j in combinations(shots,2))
            score += self.air_weight * ((13 if shots else -22) + 6 * bool(long_window)
                    + 9 * (len(shots) >= 2) + 6 * spread + 6 * bool(high))
            if self.heavy_air:
                score += self.air_weight * (12 * (len(shots) >= 2) + 8 * bool(high) + 6 * spread)
            if explain:
                report["air"] = dict(end=sorted(shots), both=sorted(long_window),
                                     high=sorted(high), spread=spread)
        return (score, report) if explain else score
