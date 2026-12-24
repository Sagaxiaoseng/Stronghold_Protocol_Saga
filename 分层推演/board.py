"""个人20地图的局部坐标和通用站位。右为正 x，上为正 y。"""
from collections import deque
from functools import lru_cache
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "MaaFramework"))
import planner
import shop

OPS = shop.PRESET | shop.CUSTOM
RULES = planner.DB["staticRules"]
# 每行从左到右，依次为 y=4,3,2,1。X 代表初始可见的占位物，保守避开。
# # 禁用，_ 只能通行，= 工事，^ 高台，! 活性源石，m 泥沼，g 草地，s 加速。
TILES = {
    "m02": "......_ .==..._ .==.##_ ....##.",
    "m03": "##=..._ ##X.XX_ XX..==_ .......",
    "m04": "XX###X_ =..!.._ =..!.._ ..###..",
    "m05": "#^...=_ #^.=.=_ #^.#.=_ ...#...",
    "m06": "###^m._ ##^=m=_ #^==m=_ .......",
    "m09": "......_ .=.gg#_ .#.^g#_ ...#g..",
    "m10": "^....._ ^.=..._ ^.=.=._ ....=#.",
    "m11": "===..._ ....==_ .^#..._ ....=#_",
    "m12": "==..s#_ ...#s._ ...#=#_ .=..s..",
}
GATES = {"上": (8, 4), "下": (8, 1)}
BLUE = (0, 1)
# 记录中使用的同长路径，其他地图用地面最短路近似。
M04 = {
    "上": [(8,4),(7,4),(7,3),(6,3),(5,3),(4,3),(3,3),(2,3),(2,2),(2,1),(1,1),(0,1)],
    "下": [(8,1),(7,1),(6,1),(6,2),(5,2),(4,2),(3,2),(2,2),(2,1),(1,1),(0,1)],
}


class Board:
    def __init__(self, key, closed=()):
        self.key = key
        self.grid = {(x, 4-i): t for i, line in enumerate(TILES[key].split())
                     for x, t in enumerate(line, 1)}
        for pt in closed:
            if tuple(pt) not in self.grid:
                raise ValueError("占位坐标越界")
            self.grid[tuple(pt)] = "X"
        self.paths = M04 if key == "m04" and not closed else {
            g: self.route(red) for g, red in GATES.items()}
        self.lanes = {g: frozenset(path[1:-1]) for g, path in self.paths.items()}

    def route(self, red):
        queue, seen = deque([[red]]), {red}
        while queue:
            path = queue.popleft()
            x, y = path[-1]
            for pt in ((x-1,y),(x,y-1),(x,y+1),(x+1,y)):
                if pt == BLUE:
                    return path + [pt]
                if pt not in seen and self.grid.get(pt, "#") in "._!mgs":
                    queue.append(path + [pt])
                    seen.add(pt)
        raise ValueError(f"{self.key} 的红门 {red} 无可用地面路径，请核对障碍。")

    def legal(self, u, pt):
        t = self.grid.get(pt, "#")
        return t in ".=!mgs" or (t == "^" and role(u)["position"] == "远程")


def role(u):
    return OPS[u["name"]]["unit"]


def panel(u):
    return role(u)["elite" if u.get("elite") else "normal"]


def is_healer(u):
    return role(u)["profession"] == "医疗"


def blocker(u):
    return role(u)["position"] == "近战" and panel(u)["blockCnt"] > 0


@lru_cache(maxsize=8192)
def _box(rid, xy):
    return frozenset((xy[0]+p["col"], xy[1]+p["row"]) for p in RULES["ranges"][rid])


def reach(u, xy):
    return _box(role(u)["rangeIds"][int(bool(u.get("elite")))], xy)


def formation(board, units, loads):
    """只重排指定上场名单。优先守住有怪的路线，阵容和装备不变。"""
    if len(units) > RULES["maxBoard"] or len({u["uid"] for u in units}) != len(units):
        raise ValueError("上场人数超限或 uid 重复")
    tanks = sorted([u for u in units if blocker(u)],
                   key=lambda u: (panel(u)["blockCnt"], panel(u)["def"]), reverse=True)
    meds = [u for u in units if is_healer(u) and not blocker(u)]
    attackers = [u for u in units if not blocker(u) and not is_healer(u)]
    lanes = board.lanes
    total = sum(loads.get(g, 0) for g in lanes)
    weights = {g: loads.get(g, 0)/total if total else .5 for g in lanes}
    points, held, healing, guards = {}, set(), set(), set()

    def value(pos):
        x, y = pos
        box = reach(u, pos)
        stay = tuple(u.get("pos") or ()) == pos
        on = {g for g, lane in lanes.items() if pos in lane}
        if blocker(u):
            score = sum((12 if g not in held else 2)*weights[g] for g in on)
            # 补齐第二路，比把多个阻挡都堆在交汇点更重要。
            if len(tanks)==1 and len(on)==2 and all(w>0 for w in weights.values()):
                score += 8  # 双路单前排时优先守交汇处
            if len(tanks) >= sum(w > 0 for w in weights.values()):
                score += 7 if any(weights[g] > 0 and g not in held for g in on) else 0
                score -= 3 * max(0, len(on)-1)
            score += .8*min(x, 5) - .6*abs(x-5)
        elif is_healer(u):
            score = 9*len(box & guards) + .35*sum(board.legal(u,p) for p in box)
            score += 1.2*sum(board.grid.get(p) == "!" for p in box)
        else:
            score = sum(weights[g]*len(lane & box) for g,lane in lanes.items())
            score += 2*len(box & guards) + .6*(pos in healing)
            score += .5*(board.grid[pos] in "^=")
        if board.grid[pos] == "!":
            score += .7 if pos in healing and not blocker(u) else -30
        return score + 1.1*stay, -abs(y-2.5), -x

    for u in tanks + meds + attackers:
        options = [p for p in board.grid if board.legal(u,p) and p not in points.values()]
        if not options:
            raise ValueError("可部署位置不足")
        xy = points[u["uid"]] = max(options, key=value)
        if blocker(u):
            held.update(g for g, lane in lanes.items() if xy in lane)
            guards.add(xy)
        if is_healer(u):
            healing.update(reach(u,xy))
    return [dict(u, pos=list(points[u["uid"]])) for u in units]
