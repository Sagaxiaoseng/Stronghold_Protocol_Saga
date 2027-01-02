"""在不让两种独行同时上场的前提下，试排一次换人。仅供评分，不发撤退或出售指令。"""
from stronghold.core.board import RULES, blocker, coverage, panel
from stronghold.strategy import victoria
from stronghold.strategy.operator_traits import affiliations, member_bonds
from stronghold.strategy.reconstruction import bench_count
from stronghold.strategy.stack_plan import legal


def _purpose(q, name):
    if q.victoria:
        v = q.victoria
        return (name == victoria.W and name not in v["members"] and len(v["members"]) < 6
                and (victoria.J in v["members"] or victoria.M in v["members"] or len(v["members"]) == 5))
    # 其他路线只为明确的目标换人，不能把普通补位当成第二名独行。
    goals = q.s.get("targets") or ()
    named = name == q.s.get("target") or (name == goals if isinstance(goals, str) else name in goals)
    return named or (name in q.route_seek and bool(q.primary_goals.intersection(affiliations(name))))


def _pinned(u):
    return any(u.get(k) for k in ("fixed", "keep", "primary", "elite", "equipment", "extraBond"))


def _front(u):
    return blocker(u) and panel(u)["blockCnt"] >= 2


def _drops(q, field):
    """满员时只借普通过渡位，绝不借用唯一治疗、最后一名对空或本家核心。"""
    from stronghold.strategy.ratings import role
    protected = victoria.protected(q)
    for u in sorted(field, key=lambda a: q.hold[id(a)]["plainScore"]):
        if (_pinned(u) or u is q.stack_core or u["name"] in protected
                or u.get("uid") is None or not victoria.usable(u)):
            continue
        heal, _, air = role(u["name"], False)[3:6]
        if (heal and q.healers <= 1) or (air and q.aerial <= 1 and q.env["air"] > .1):
            continue
        yield u


def _places(q, source, name):
    """试排原位换人或整备前排接防。满场时另找可以回整备区的过渡位。"""
    field = [u for u in q.field if u is not source]
    prior = tuple(source["pos"]) if source.get("pos") else None
    required = min(2, q.frontline)
    recruit = dict(name=name, elite=False, uid=None)
    relief = []
    if prior and _front(source) and not _front(recruit):
        relief = [u for u in q.bench if victoria.usable(u) and not u.get("fixed")
                  and u.get("uid") is not None and "独行" not in member_bonds(u)
                  and _front(u) and legal(q, u["name"], prior)]
        relief.sort(key=lambda u: (u["name"] != victoria.J if q.victoria else False,
                                  -panel(u)["blockCnt"]))
    # 有空位时优先补防；满场先试无额外换人的方案。
    guards = [*relief, None] if len(field)+1 < q.limit else [None, *relief]
    for guard in guards:
        incoming = dict(guard, pos=list(prior)) if guard else None
        drops = _drops(q, field) if len(field)+bool(guard) >= q.limit else [None]
        for drop in drops:
            team = [u for u in field if u is not drop] + ([incoming] if incoming else [])
            if len(team) >= q.limit or sum(_front(u) for u in [*team, recruit]) < required:
                continue
            locked = {tuple(u["pos"]) for u in team}
            cells = [p for p in q.board.grid if p not in locked and legal(q, name, p)]
            cells.sort(key=lambda p: (p != prior, p in q.board.walkable))
            for cell in cells:
                on_board = [*team, dict(recruit, pos=list(cell))]
                if q.env["air"] < .95:
                    report = coverage(q.board, on_board, q.s.get("laneLoads") or
                                      {k: 1 for k in q.board.paths})
                    if report and report["unguarded"]:
                        continue
                yield team, cell, guard, incoming, drop
                break  # 完整的坐标和朝向交由收尾排阵搜索


def replacement(q, name):
    """只在副本中撤下旧独行。保留其 uid 和所有权，不能挪用假定卖价。"""
    if (not _purpose(q, name) or not q.board or len(q.solo) != 1 or not q.roster
            or q.s.get("benchFull") or bench_count(q) >= RULES["maxDeck"]
            or any(not u.get("pos") for u in q.field)):
        return
    incumbents = [u for u in q.roster if "独行" in member_bonds(u)]
    if len(incumbents) != 1:
        return
    old = incumbents[0]
    if (_pinned(old) or not victoria.usable(old) or old.get("uid") is None
            or sum(u.get("uid") == old["uid"] for u in q.roster) != 1):
        return
    for team, cell, guard, incoming, drop in _places(q, old, name):
        rest = [dict(u, pos=None, deploy=False) if u is old or u is drop else incoming if u is guard else u
                for u in q.roster]
        active, _, lost, _ = q.projected(name, False, False, rest)
        if lost or active.get("独行") != 1 or active.get("炎", 0) >= 6:
            continue
        row = q.trial(name, False, False, old if old.get("pos") else drop, rest, team,
                      spot=cell, swap=(incoming, drop) if guard else None)
        if (row.get("checkFit") or row["breaks"] or
                {"失去唯一治疗", "失去唯一对空", "减少前排"}.intersection(row["reasons"])):
            continue
        if guard:
            row["swapPlan"]["candidate"] = list(cell)
        row["soloSwap"] = dict(out=old["name"], outUid=old["uid"], field=bool(old.get("pos")),
                               incoming=name, candidate=list(cell), guard=guard and guard["name"],
                               guardUid=guard and guard["uid"], guardPos=list(old["pos"]) if guard else None)
        if drop:
            row["soloSwap"].update(extraOut=drop["name"], extraOutUid=drop["uid"])
        text = f"独行换人，{old['name']}留整备区"
        if guard:
            text += f"，{guard['name']}可接原阻挡位"
        row["reasons"].insert(0, text)
        return row
