"""重构体是独立占位物，不占上场干员数，也不能计入可出售干员。"""
from stronghold.core.board import Board, DIRECTIONS, reach


def observed(state, board=None):
    """只接受显式核实的 owner 和 slot 或 pos。未知的多余角标仍应停止操作。"""
    records = state.get("reconstructions", [])
    if not isinstance(records, list):
        raise ValueError("重构体记录应为列表")
    if not records:
        return {}
    owners = {u["uid"]:u for u in state["roster"] if u["name"]=="Mon3tr" and u.get("pos")}
    taken = {tuple(u["pos"]) if u.get("pos") else u.get("slot") for u in state["roster"]}
    result = {}
    for item in records:
        uid = item.get("owner") if isinstance(item,dict) else None
        if type(uid) not in (int,str) or uid not in owners or uid in result:
            raise ValueError("重构体缺少唯一在场 Mon3tr 编号")
        where = item.get("slot")
        if item.get("pos") is not None:
            p = item["pos"]
            if (where is not None or not isinstance(p,(list,tuple)) or len(p)!=2
                    or any(type(x) is not int for x in p)):
                raise ValueError("重构体位置须为唯一的整备槽或场上坐标")
            board = board or Board(state["map"], state.get("closed",()), state.get("opened",()))
            where = tuple(p)
            u = owners[uid]
            if (board.grid.get(where) not in (".","!","m","g","s","=")
                    or u.get("facing") not in DIRECTIONS or where not in reach(u,tuple(u["pos"]))):
                raise ValueError("重构体不在 Mon3tr 当前朝向的可部署范围内")
        elif type(where) is not int or not 1<=where<=10:
            raise ValueError("重构体整备槽需在 b1～b10")
        if where in taken:
            raise ValueError("重构体位置与已有占位重叠")
        result[uid] = where
        taken.add(where)
    return result


def bench_count(q):
    """重构体和已核验的额外占位不能用来临时撤回或买牌。"""
    from stronghold.strategy.move_plan import mechanic_slot
    return len(q.bench)+sum(isinstance(p,int) for p in observed(q.s).values())+len(mechanic_slot(q.s))


def options(board, area, avoid, lanes):
    """只推荐可通行的部署格。兼顾波次占比和接敌距离，避免因两路汇合而偏选蓝门口。"""
    ground = [p for p in area if p not in avoid and board.grid.get(p) in (".","!","m","g","s")]
    def priority(p):
        pressure=max((weight/(1+board.paths[g].index(p)) for g,weight in lanes.items()
                      if p in board.lanes[g]),default=0)
        return -pressure, board.grid[p]=="!", p
    return sorted(ground,key=priority)


def warnings(rows):
    result = []
    for row in rows:
        if row["status"]=="placed":
            continue
        if row["status"]=="withdraw":
            result.append("撤下 Mon3tr 后重新核对重构体占位")
        elif row["pos"]:
            result.append(f"核对 Mon3tr 重构体并部署至{tuple(row['pos'])}，确认落格后再准备")
        else:
            result.append("Mon3tr 当前朝向没有可用重构体空格，复核换位")
    return result
