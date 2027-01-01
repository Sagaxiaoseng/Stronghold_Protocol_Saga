"""仅在已知当轮出怪时，给预排阵容做有次数上限的战前复核。"""
from copy import deepcopy
from itertools import combinations

from stronghold.core.board import DIRECTIONS, blocker, is_healer
from stronghold.core.routes import contacts
from stronghold.core.terrain import field_report
from stronghold.combat.boss_survival import blocking
from stronghold.replay.agile.battle import fight
from stronghold.strategy.ratings import activated, counts


def _key(team):
    return tuple((tuple(u["pos"]), u["facing"]) if u["pos"] else None for u in team)


def _options(team, board, result, protected):
    """保持占用格集合不变，避免把阵容移到炮区、围墙或流血格上另开一条路。"""
    field = [i for i, u in enumerate(team) if u["pos"]]
    bench = [i for i, u in enumerate(team) if not u["pos"]]
    stats = result["individual"]

    def contribution(i):
        u = team[i]
        info = stats[str(u["uid"])]
        return is_healer(u), info["damage"] + info["heal"]

    field.sort(key=contribution)
    replacements = []
    for i in field:
        u = team[i]
        if u["uid"] in protected or u.get("keep") or u.get("fixed") or u.get("primary"):
            continue
        for j in bench:
            v = team[j]
            if v.get("benchOnly") or v.get("unavailable") or not board.legal(v, tuple(u["pos"])):
                continue
            alt = list(team)
            alt[i] = dict(u, pos=None)
            if "slot" in v:
                alt[i]["slot"] = v["slot"]
            alt[j] = dict(v, pos=u["pos"], facing=u["facing"])
            alt[j].pop("slot", None)
            replacements.append(alt)

    swaps = []
    for i, j in combinations(field, 2):
        u, v = team[i], team[j]
        if not (u.get("fixed") or v.get("fixed")) and board.legal(u, tuple(v["pos"])) and board.legal(v, tuple(u["pos"])):
            alt = list(team)
            alt[i], alt[j] = dict(u, pos=v["pos"]), dict(v, pos=u["pos"])
            swaps.append(alt)

    turns = []
    for i in field:
        u = team[i]
        for facing in DIRECTIONS:
            if not u.get("fixed") and facing != u["facing"]:
                alt = list(team)
                alt[i] = dict(u, facing=facing)
                turns.append(alt)

    # 每批至少留一些机会给原班换位、转向，候选不足时把预算让给其他操作。
    while replacements or swaps or turns:
        for queue, n in ((replacements, 4), (swaps, 1), (turns, 1)):
            yield from queue[:n]
            del queue[:n]


def _guarded(team, board):
    # 汇合口有阻挡，不能据此认为分叉的两路都有前排。带框工事不计入阻挡。
    guards = {tuple(u["pos"]) for u in team if u["pos"] and blocker(u)} & board.walkable
    paths = board.lanes
    common = paths["上"] & paths["下"]
    return {(lane, section) for lane, path in paths.items()
            for section, tiles in (("全路", path), ("汇合前", path - common))
            if guards & tiles}


def _defense(team, board):
    # 路上有前排不代表最先接敌的是前排。试算前按与最终排阵相同的方式排除这种换法。
    field = {u["uid"]:u for u in team if u["pos"]}
    first = contacts(board.paths, {tuple(u["pos"]):i for i,u in field.items()},
                     {i for i,u in field.items() if blocking(u)>0},
                     {i for i,u in field.items() if blocker(u)})
    return _guarded(team,board) | {(g,"首个接敌") for g,v in first.items() if v[2]}


def refine_lineup(s, board, planner, limit, *, max_trials=48):
    """比较非首领回合的换人、换位和转向。只读预览，不调用结算、抽卡或战绩回放。

    s 为含全量 roster、groups 的战前 context，可用 protectedUids 指定不能下场的干员。
    limit 是本波次的战斗秒数，max_trials 是含基线的总试算次数。返回完整 roster。
    """
    original = deepcopy(s["roster"])
    report = dict(roster=original, before=None, after=None, changed=False, trials=0)
    if s["round"] >= 14 or not s.get("groups") or max_trials < 1:
        return dict(report, reason="首领回合、缺少预览或未分配试算次数")

    field = [u for u in original if u.get("pos")]
    if (not field or len(field) > s.get("maxBoard", 8)
            or len({tuple(u["pos"]) for u in field}) != len(field)
            or len({str(u["uid"]) for u in original}) != len(original)
            or any(not board.legal(u, tuple(u["pos"])) or u["facing"] not in DIRECTIONS
                   for u in field)):
        raise ValueError("预排阵容的编号、位置、朝向或上场人数不合法")

    protected = set(s.get("protectedUids", ()))
    guarded = _defense(original, board)
    banned = set(s.get("bans", ())[:5])
    seen = set()

    def unsafe(team):
        return field_report(s,board,team,activated(counts(team)))["unsafe"]

    max_exposure=unsafe(original)

    def evaluate(team):
        seen.add(_key(team))
        active = {b: n for b, n in activated(counts(team)).items() if b not in banned}
        state = dict(s, roster=team, active=active)
        result = fight(state, board, planner, s["groups"], limit)
        summary = {k: result[k] for k in ("loss", "leaks", "killed", "timeout")}
        # 致命漏怪会提前结束模拟，多套阵容可能同为零击杀。中间搜索用存活时间
        # 和剩余敌方生命区分这些方案。最终至少要保住更多耐久或多击倒一名才换阵。
        tie=(0,0)
        if result["loss"]>=s["life"]:
            tie=(-result["seconds"],sum(u["hpLeft"] for u in result["enemies"]))
        score = (result["loss"], -result["killed"], *tie)
        return score, summary, result

    best = original
    score, before, detail = evaluate(best)
    after = before
    for step in range(3):
        if not after["loss"] or len(seen) >= max_trials:
            break
        start = best
        stop = len(seen) + (max_trials - len(seen) + 2 - step) // (3 - step)
        for candidate in _options(start, board, detail, protected):
            if (_key(candidate) in seen or not guarded <= _defense(candidate, board)
                    or unsafe(candidate)>max_exposure):
                continue
            new_score, summary, outcome = evaluate(candidate)
            if new_score < score:
                best, score, after, detail = candidate, new_score, summary, outcome
            if (not after["loss"] or len(seen) >= max_trials
                    or (best is not start and len(seen) >= stop)):
                break
        if best is start:
            break
    changed = score[:2] < (before["loss"],-before["killed"])
    if not changed:
        best,after=original,before
    return dict(roster=best, before=before, after=after, trials=len(seen), changed=changed,
                reason="战前试算降低损失或减少未击倒数" if changed else "未发现更优方案，保留预排")
