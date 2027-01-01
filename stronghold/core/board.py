"""个人20地图的局部坐标和通用站位。右为正 x，上为正 y。"""
from collections import deque
from functools import lru_cache
from stronghold.paths import ROOT
from stronghold.core import planner
from stronghold.core import shop

OPS = shop.PRESET | shop.CUSTOM
RULES = planner.DB["staticRules"]
# 每行从左到右，依次为 y=4,3,2,1。X 代表初始可见的占位物，保守避开。
# # 禁用，_ 只能通行，= 带框工事（可部署，地面不可通行），^ 高台，! 活性源石，m 泥沼，g 隐匿模块，s 加速。
from stronghold.core.routes import TABLE, TILES, contacts
GATES = {"上": (8, 4), "下": (8, 1)}
BLUE = (0, 1)
# 记录中使用的同长路径，其他地图用地面最短路近似。
M04 = {
    "上": [(8,4),(7,4),(7,3),(6,3),(5,3),(4,3),(3,3),(2,3),(2,2),(2,1),(1,1),(0,1)],
    "下": [(8,1),(7,1),(6,1),(6,2),(5,2),(4,2),(3,2),(2,2),(2,1),(1,1),(0,1)],
}


class Board:
    def __init__(self, key, closed=(), opened=()):
        self.key = key
        self.grid = {(x, 4-i): t for i, line in enumerate(TILES[key].split())
                     for x, t in enumerate(line, 1)}
        for pt in opened:
            pt=tuple(pt)
            if self.grid.get(pt)!="X" or pt in map(tuple,closed):
                raise ValueError("只能开放已核实移除的 X 占位物，不能同时封闭")
            # m03 两个可用平台在关卡底图是不可部署的 floor，实战平台可站远程。
            self.grid[pt]="^" if key=="m03" and pt in ((1,2),(2,2)) else TABLE["maps"][key]["under"][f"{pt[0]}{pt[1]}"]
        for pt in closed:
            if tuple(pt) not in self.grid:
                raise ValueError("占位坐标越界")
            self.grid[tuple(pt)] = "X"
        # 敌人寻路和地面召唤共享通行格。干员能否站上去由 legal 单独判断。
        self.walkable = frozenset(p for p, t in self.grid.items() if t in "._!mgs")
        self.walls = frozenset(p for p,t in self.grid.items() if t=="=")
        self.paths = M04 if key == "m04" and not closed and not opened else {
            g: self.route(red) for g, red in GATES.items()}
        self.lanes = {g: frozenset(path[1:-1]) for g, path in self.paths.items()}

        self.variants={g: self.alternatives(path) for g,path in self.paths.items()}

    def alternatives(self, route):
        """只枚举等长地面最短路，不将多条候选的敌量相加。"""
        dist={BLUE:0}
        queue=deque([BLUE])
        while queue:
            x,y=queue.popleft()
            for p in ((x+1,y),(x,y+1),(x,y-1),(x-1,y)):
                if p not in dist and p in self.walkable:
                    dist[p]=dist[x,y]+1
                    queue.append(p)
        paths=[tuple(route)]
        def visit(path):
            x,y=path[-1]
            if (x,y)==BLUE:
                if path!=paths[0]:
                    paths.append(path)
                return
            for p in ((x-1,y),(x,y-1),(x,y+1),(x+1,y)):
                if dist.get(p)==len(route)-len(path)-1:
                    visit((*path,p))
        visit((route[0],))
        return tuple(paths)

    def route(self, red):
        queue, seen = deque([[red]]), {red}
        while queue:
            path = queue.popleft()
            x, y = path[-1]
            for pt in ((x-1,y),(x,y-1),(x,y+1),(x+1,y)):
                if pt == BLUE:
                    return path + [pt]
                if pt not in seen and pt in self.walkable:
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


DIRECTIONS = {"右":(1,0), "上":(0,1), "左":(-1,0), "下":(0,-1)}


@lru_cache(maxsize=8192)
def _box(rid, xy, facing):
    if facing not in DIRECTIONS:
        raise ValueError("请用右、上、左、下表示干员朝向")
    dx,dy = DIRECTIONS[facing]
    return frozenset((xy[0]+p["col"]*dx-p["row"]*dy, xy[1]+p["col"]*dy+p["row"]*dx)
                     for p in RULES["ranges"][rid])


def reach(u, xy):
    return _box(role(u)["rangeIds"][int(bool(u.get("elite")))], xy, u.get("facing") or "右")


def contact_only(u):
    """只靠脚下接敌的前排。守护者还可隔墙治疗、复制叠层，不作硬性拦截。"""
    return (blocker(u) and role(u)["branch"]!="守护者"
            and reach(u,(0,0)) <= {(0,0)})


def wall_warnings(board, units):
    return [f"{u['name']}{pos}站在围墙上，无法阻挡，普攻只打脚下，请移到敌人路径上"
            for u in units if u.get("pos") and (pos:=tuple(u["pos"])) in board.walls
            and contact_only(u)]


def coverage(board, units, loads, stops=None):
    """敌人停在前排迎敌侧。手动标出的接敌点优先，方向建议仅基于普攻范围。"""
    hits=contacts(board.paths,{tuple(u["pos"]):i for i,u in enumerate(units)},
                  {i for i,u in enumerate(units) if panel(u)["blockCnt"]>0},
                  {i for i,u in enumerate(units) if blocker(u)})
    points, gaps, turns = {}, [], []
    for g, path in board.paths.items():
        if stops and g in stops:
            points[g] = tuple(stops[g])
        elif loads.get(g,0):
            if g not in hits or not hits[g][2]:
                gaps.append(g)
            if g in hits:
                points[g] = hits[g][1]
    if not points and not gaps:
        return None
    for u in units:
        if role(u)["position"] != "远程" or is_healer(u):
            continue
        pos = tuple(u["pos"])
        hits = {d:[g for g,p in points.items() if p in reach(dict(u,facing=d),pos)] for d in DIRECTIONS}
        facing = u.get("facing") or "右"
        old = set(hits[facing])
        better = [d for d in hits if set(hits[d]) > old]
        if better:
            best = max(better, key=lambda d:len(hits[d]))
            turns.append(dict(name=u["name"],uid=u["uid"],pos=pos, current=facing,
                              facing=best, added=[g for g in hits[best] if g not in old]))
    return dict(stops=points, unguarded=gaps, turns=turns)


def formation(board, units, loads, limit=RULES["maxBoard"], *, state=None):
    """只重排指定上场名单。优先守住有怪的路线，阵容和装备不变。"""
    if len(units) > limit or len({u["uid"] for u in units}) != len(units):
        raise ValueError("上场人数超限或 uid 重复")
    tanks = sorted([u for u in units if blocker(u)],
                   key=lambda u: (panel(u)["blockCnt"], panel(u)["def"]), reverse=True)
    meds = [u for u in units if is_healer(u) and not blocker(u)]
    attackers = [u for u in units if not blocker(u) and not is_healer(u)]
    lanes = board.lanes
    total = sum(loads.get(g, 0) for g in lanes)
    weights = {g: loads.get(g, 0)/total if total else .5 for g in lanes}
    from stronghold.core.terrain import blast_zone
    s = state or {}
    blast = blast_zone(s,board)
    avoid = {tuple(p) for p in s.get("avoidTiles",())}
    points, held, healing, guards = {}, set(), set(), set()

    def value(pos):
        x, y = pos
        box = reach(u, pos)
        stay = tuple(u.get("pos") or ()) == pos
        on = {g for g, lane in lanes.items() if pos in lane}
        if blocker(u):
            score = sum((12 if g not in held else 2)*weights[g] for g in on)
            if pos in board.walls and contact_only(u):
                score-=60
            # 补齐第二路，比把多个阻挡都堆在交汇点更重要。
            if len(tanks)==1 and len(on)==2 and all(w>0 for w in weights.values()):
                score += 8  # 双路单前排时优先守交汇处
            if len(tanks) >= sum(w > 0 for w in weights.values()):
                score += 7 if any(weights[g] > 0 and g not in held for g in on) else 0
                score -= 3 * max(0, len(on)-1)
            score += .8*min(x, 5) - .6*abs(x-5)
        elif is_healer(u):
            score = 9*len(box & guards) + .35*sum(board.legal(u,p) for p in box)
        else:
            score = sum(weights[g]*len(lane & box) for g,lane in lanes.items())
            score += 2*len(box & guards) + .6*(pos in healing)
            score += .5*(board.grid[pos] in "^=")
        if pos in blast or board.grid[pos] == "!":
            score -= 30 if s.get("round",1)<=4 or pos not in healing else 6
        if board.grid[pos]=="g" and role(u)["position"]=="远程":
            # 草丛就在下路路径上。只有前面已有阻挡，才当作后排的隐匿位。
            safe=all(any(p in guards for p in board.paths[g][:board.paths[g].index(pos)])
                     for g in on if weights[g]>0)
            score += 2 if safe else -9
        return score + 1.1*stay, -abs(y-2.5), -x

    for u in tanks + meds + attackers:
        options = [p for p in board.grid if board.legal(u,p) and p not in points.values()
                   and p not in avoid]
        if not options:
            raise ValueError("可部署位置不足")
        xy = points[u["uid"]] = max(options, key=value)
        if blocker(u) and xy in board.walkable:
            held.update(g for g, lane in lanes.items() if xy in lane)
            guards.add(xy)
        if is_healer(u):
            healing.update(reach(u,xy))
    return [dict(u, pos=list(points[u["uid"]])) for u in units]
