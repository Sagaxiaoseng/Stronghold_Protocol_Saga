"""R15 单独核验 Mon3tr 换下和重构体消失。换完必须从新局面重排。"""
from copy import deepcopy
import time

from stronghold.autonomous.game_state import require
from stronghold.core.board import Board, DIRECTIONS
from stronghold.strategy.courtyard import enabled
from stronghold.strategy.operator_traits import member_bonds
from stronghold.strategy.reconstruction import observed


def propose(s, layout):
    # 只允许有明确落位的三聚合换人。其余涉及召唤物的调整仍交回核实。
    if (not enabled(s) or s["round"] != 15 or s["coins"] or s["free"]
            or s.get("remainingSeconds", 99) < 35 or s.get("birdcages") or s.get("uncertain")
            or len(s.get("reconstructions", ())) != 1 or not layout.get("movingBoss")
            or not layout.get("finishers") or not all(u["hit"] for u in layout["finishers"])):
        return
    summons = observed(s)
    uid, token = next(iter(summons.items()))
    by_id = {u["uid"]: u for u in s["roster"]}
    owner = by_id[uid]
    goal = {i: direction for i, _, _, _, direction in layout["units"]}
    if (not isinstance(token, tuple) or uid in goal or owner.get("fixed") or owner.get("keep")
            or sum(u["name"] == "Mon3tr" for u in s["roster"]) != 1):
        return
    care = [by_id[i] for i in goal if "聚合" in member_bonds(by_id[i])]
    incoming = [u for u in care if not u.get("pos")]
    if len({u["name"] for u in care}) != 3 or not incoming:
        return
    board = Board(s["map"], s.get("closed", ()), s.get("opened", ()))
    legal = [u for u in incoming if u.get("slot") and not (
        u.get("fixed") or u.get("keep") or u.get("benchOnly") or u.get("unavailable")
        or "独行" in member_bonds(u) or not board.legal(u, tuple(owner["pos"]))
        or sum(v["name"] == u["name"] for v in s["roster"]) != 1)]
    if not legal:
        return
    # 两个聚合搭档还在整备区时，只换入目标格离原位最近的一名。回执后仍重排整队。
    ox,oy=owner["pos"]
    distance={i:abs(ox-x)+abs(oy-y) for i,_,x,y,_ in layout["units"]}
    u=min(legal,key=lambda v:(distance[v["uid"]], v["uid"]))
    return dict(op="recall", owner=uid, src=list(owner["pos"]), token=list(token),
                uid=u["uid"], name=u["name"], slot=u["slot"], facing=goal[u["uid"]],
                why="先在原格换入聚合搭档，双帧核实 Mon3tr 回到整备区及重构体消失后重新排阵")


def preview(s, a):
    after = deepcopy(s)
    units = {u["uid"]: u for u in after["roster"]}
    m, u = units[a["owner"]], units[a["uid"]]
    require(s["round"] == 15 and observed(s) == {m["uid"]: tuple(a["token"])}
            and list(m["pos"]) == a["src"] and not (m.get("keep") or m.get("fixed"))
            and u["name"] == a["name"] and u["slot"] == a["slot"] and not u.get("pos")
            and a["facing"] in DIRECTIONS, "召回来源或新队员已变化")
    m.update(pos=None, slot=a["slot"], deploy=False, facing=None)
    u.update(pos=a["src"], slot=None, facing=a["facing"])
    after["reconstructions"] = []
    return after


def confirm(s, a, receipt):
    proof = receipt.get("recallProof") or {}
    require(proof.get("owner") == a["owner"] and proof.get("uid") == a["uid"]
            and proof.get("slot") == a["slot"] and proof.get("at") == a["src"]
            and proof.get("facing") == a["facing"] and proof.get("gone") == a["token"]
            and proof.get("occupancyChecks") == 2, "换位或重构体消失未核实")
    return preview(s, a)


def execute(pilot, game, decision):
    from stronghold.live.auto_place import check_view, occupied, validate
    from stronghold.live.deploy_recovery import DeploymentGuard
    from stronghold.live.placement import Verified
    s, a = game.data, decision.action
    proposal = propose(s, decision.payload["formation"])
    require(proposal and all(a.get(k) == v for k, v in proposal.items()), "重排前的召回目标有变化")
    after = preview(s, a)
    before_loc = validate(s, pilot.map_profile)
    before_loc[("Mon3tr", a["owner"])] = tuple(a["token"])
    after_loc = validate(after, pilot.map_profile)
    board = Board(s["map"], s.get("closed", ()), s.get("opened", ()))
    mover = Verified(pilot, board, (s["actualDifficulty"], s["round"], s["life"]))
    deadline = time.monotonic() + s.get("remainingSeconds", 180)
    check_view(pilot, s, True)
    mover.click(check_view(pilot, s, True), (1073, 674), .75)
    check_view(pilot, s, False)
    mover.guard = DeploymentGuard(s, deadline)
    occupied(mover, before_loc)
    mover.guard.gate(pilot, 15)
    # other 非空时不可按空格流程补拖。实名、朝向、交换两端都由 Verified.move 检查。
    result = mover.move(a["slot"], tuple(a["src"]), a["name"], a["facing"], other="Mon3tr")
    require(result.get("verified") and result["swapped"] == "Mon3tr"
            and result["facing"] == a["facing"] and tuple(result["at"]) == tuple(a["src"]),
            "换位落点或朝向未核实，不重拖")
    for _ in range(2):
        occupied(mover, after_loc)
    mover.guard.gate(pilot, 3)
    mover.guard = None
    mover.click(check_view(pilot, after, False), (1073, 674), .75)
    for _ in range(2):
        check_view(pilot, after, True)
    return dict(verified=True, recallProof=dict(owner=a["owner"], uid=a["uid"], slot=a["slot"],
                at=a["src"], facing=result["facing"], gone=a["token"], occupancyChecks=2))
