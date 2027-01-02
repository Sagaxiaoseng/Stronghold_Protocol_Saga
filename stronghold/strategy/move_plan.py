"""固定目标阵型的最短调位。动作按移动、互换、调入、撤回和转向计。"""
from functools import lru_cache


def mechanic_slot(state):
    """只保留末轮实测新增占位，不据此创建可买卖、可装备的干员。"""
    if "mechanicReserve" not in state:
        return {}
    from stronghold.core.board import RULES
    rec = state["mechanicReserve"]
    owners = [u for u in state["roster"] if u["name"] == "机械师"]
    if (state["round"] != 15 or not isinstance(rec, dict)
            or type(rec.get("owner")) is not int or type(rec.get("slot")) is not int
            or len(owners) != 1 or not owners[0].get("pos") or owners[0]["uid"] != rec["owner"]
            or not 1 <= rec["slot"] <= RULES["maxDeck"]
            or any(u.get("slot") == rec["slot"] for u in state["roster"])):
        raise ValueError("机械师额外占位与在场实体或整备区不符")
    return {("机械师", rec["owner"]): rec["slot"]}


def space_ok(roster, steps, *, reserved=0, final=False):
    """顺序核对整备槽。原地转向由撤回再部署完成，也要求一个临时空位。"""
    from stronghold.core.board import RULES
    free = RULES["maxDeck"] - sum(not u.get("pos") for u in roster) - reserved
    for step in steps:
        op = step["op"]
        if op in ("bench", "turn") and free <= 0:
            return False
        free += int(op == "deploy") - int(op == "bench")
        if final and step.get("name") == "机械师" and op in ("deploy", "replace"):
            # 新出现的机械单位会占整备槽。没有空位或之后还要借格转向时不能承诺自动完成。
            free -= 1
            if free < 0:
                return False
    return True


def reserve_last(board, roster, steps):
    """末轮等人数换机械师时，让将离场的干员先走到目标格，再原位互换。

    保留旧槽上的被换者，避免把立即补在机械师原槽的召唤物误判为拖动失败。
    不借用新格、不改动目标站位，也不增加步数。
    """
    if len(steps) < 2:
        return steps
    out, new = steps[-2:]
    if (out["op"] != "bench" or new["op"] != "deploy" or new["name"] != "机械师"
            or out["name"] == new["name"]):
        return steps
    old = next(u for u in roster if u["uid"] == out["uid"])
    dst = tuple(new["dest"])
    if old.get("fixed") or old.get("keep") or not board.legal(old, dst):
        return steps
    path = steps[:-2]
    if tuple(out["src"]) != dst:
        path.append(dict(out, op="move", dest=dst))
    path.append(dict(new, op="replace", other=out["uid"], otherName=out["name"]))
    return path


class NoDirectRoute(ValueError):
    """目标合法，但本方案没有找到能安全执行的调位顺序。"""


def shortest(board,roster,target,limit=8):
    """两人可互换，整备区无固定槽位，换位保留朝向，部署时选择方向。"""
    units={u["uid"]:u for u in roster}
    wanted={tuple(u["pos"]):u["uid"] for u in target}
    goal={u["uid"]:tuple(u["pos"]) for u in target}
    start={tuple(u["pos"]):u["uid"] for u in roster if u.get("pos")}
    if (len(units)!=len(roster) or len(wanted)!=len(target) or len(goal)!=len(target)
            or len(start)!=sum(bool(u.get("pos")) for u in roster)
            or len(goal)>limit or any(i not in units or not board.legal(units[i],p) for i,p in goal.items())):
        raise ValueError("目标位置或编号不合法")
    def frozen(state):
        return tuple(sorted(state.items()))

    from stronghold.strategy.operator_traits import member_bonds
    solo={i:u["name"] for i,u in units.items() if "独行" in member_bonds(u)}
    def conflict(uid,other,on_field):
        # 允许同一拖动直接交换独行，禁止先上新人再撤旧人的中间状态。
        return uid in solo and any(i!=other and solo[i]!=solo[uid] for i in solo if i in on_field)

    facing={u["uid"]:u.get("facing") or "右" for u in target}
    turns={i for i in goal if units[i].get("pos") and units[i].get("facing")!=facing[i]}

    @lru_cache(None)
    def solve(key):
        now=dict(key)
        if now==wanted:
            return len(turns),()
        loc={i:p for p,i in key}
        choices=[]
        for dest,uid in wanted.items():
            other=now.get(dest)
            if other==uid:
                continue
            src=loc.get(uid)
            if src is None and conflict(uid,other,loc):
                continue
            if src is None and other is None and len(now)>=limit:
                continue
            if other is not None and src is not None and not board.legal(units[other],src):
                continue
            # 每一步至少归位一人。可以同时归位两人时优先完成互换。
            nxt=now.copy()
            if src is not None:
                del nxt[src]
                if other is not None:
                    nxt[src]=other
            nxt[dest]=uid
            op=("swap" if src else "replace") if other is not None else ("move" if src else "deploy")
            choices.append((int(other is not None and goal.get(other)==src),nxt,(op,uid,src,dest,other)))
        for src,uid in key:
            # 少上一人时，待撤干员可能站在目标格，但无法换到来者的高台。允许先撤再挪。
            if uid not in goal and (src not in wanted or len(now)>len(goal)):
                nxt=now.copy()
                del nxt[src]
                choices.append((0,nxt,("bench",uid,src,None,None)))
        best=None
        for _,nxt,step in sorted(choices,key=lambda x:-x[0]):
            tail=solve(frozen(nxt))
            if tail is not None:
                # 换下后再调入的在场成员可在部署时一起选朝向，无需单独转向。
                cost=tail[0]+1-int(step[2] is None and step[1] in turns)
                if best is None or cost<best[0]:
                    best=cost,(step,*tail[1])
        return best

    route=solve(frozen(start))
    if route is None:
        # 高台上的远程要去近战格，原格却不能让被换下的近战落脚。
        # 先用一名待上场者原位替下待下场者，再求解。只在原路径无解时
        # 搜索这一步，不假定有整备空位，不借用空地、固定成员或召唤物。
        for src,other in start.items():
            if other in goal or units[other].get("fixed") or units[other].get("keep"):
                continue
            for uid in goal:
                if units[uid].get("pos") or units[uid]["name"]==units[other]["name"]:
                    continue
                if conflict(uid,other,start.values()) or goal[uid]==src or not board.legal(units[uid],src):
                    continue
                nxt=start.copy()
                nxt[src]=uid
                tail=solve(frozen(nxt))
                if tail is not None and (route is None or tail[0]+1<route[0]):
                    route=tail[0]+1,(("replace",uid,None,src,other),*tail[1])
    if route is None:
        raise NoDirectRoute("当前格限制下不能直接调位，需核对临时空位")
    steps=[]
    deployed=set()
    for op,uid,src,dest,other in route[1]:
        step=dict(op=op,uid=uid,name=units[uid]["name"],src=src,dest=dest)
        if other is not None:
            step.update(other=other,otherName=units[other]["name"])
        if src is None:
            deployed.add(uid)
            step["facing"]=facing[uid]
        steps.append(step)
    for uid,dest in goal.items():
        if uid not in deployed and uid in turns:
            steps.append(dict(op="turn",uid=uid,name=units[uid]["name"],dest=dest,facing=facing[uid]))
    if len(steps)!=route[0]:
        raise ValueError("调位步数校验失败")
    return avoid_full_bench(board,roster,steps)


def avoid_full_bench(board,roster,steps,*,reserved=0):
    """满整备区且要等人数换人时，用原位换人再平移，避免先把人拖进不存在的空槽。"""
    from stronghold.core.board import RULES
    size=sum(not u.get("pos") for u in roster)+reserved
    if not any(step["op"]=="bench" for step in steps):
        return steps
    units={u["uid"]:u for u in roster}
    out=[]
    i=0
    while i<len(steps):
        a=steps[i]
        b=steps[i+1] if i+1<len(steps) else None
        if (a["op"]=="bench" and size==RULES["maxDeck"] and b and b["op"]=="deploy"
                and a["name"]!=b["name"] and board.legal(units[b["uid"]],tuple(a["src"]))):
            out.append(dict(b,op="replace",dest=a["src"],other=a["uid"],otherName=a["name"]))
            if tuple(a["src"])!=tuple(b["dest"]):
                out.append(dict(op="move",uid=b["uid"],name=b["name"],src=a["src"],dest=b["dest"]))
            i+=2
            continue
        size+=int(a["op"]=="bench")-int(a["op"]=="deploy")
        out.append(a)
        i+=1
    return out
