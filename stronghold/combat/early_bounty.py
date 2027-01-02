"""小贾开局的 R3 悬赏准备度。比较买牌前后余量，不预测胜率。"""
import csv
from functools import lru_cache

from stronghold.combat import bounty
from stronghold.combat.boss_survival import blocking
from stronghold.core import planner
from stronghold.core.board import OPS, RULES
from stronghold.paths import CALIBRATION
from stronghold.strategy.operator_traits import DATA


# 按单次击倒奖励筛选。持续两轮的战车仍算一项，不能预支第二场的钱。
THREE = frozenset(k for k in bounty.RULES
                  if bounty.ACTIONS[k][2] == 3 and bounty.ACTIONS[k][0] != bounty.CATAPULT)
TWO = frozenset(k for k in bounty.RULES if bounty.ACTIONS[k][2] == 2)
WINDOW = 45  # 与 tools/combat_lab.py 的单目标校准窗口一致
RESERVE = 1.20  # 给常规波次预留火力，不能将副目标伤害再加给悬赏敌人


@lru_cache(maxsize=1)
def _duels():
    """只加载 R3，逐敌有效 DPS 已包含防御、法抗和受阻升空时的对空限制。"""
    table = {}
    with (CALIBRATION / "三金悬赏对战.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            key = row["悬赏编号"]
            if row["回合"] == "3" and key in THREE:
                unit = row["干员"], bool(int(row["精锐"]))
                table.setdefault(unit, {})[key] = float(row["有效DPS"])
    return table


def target_pool(s):
    from stronghold.strategy.courtyard import enabled
    return TWO if enabled(s) else THREE


@lru_cache(maxsize=256)
def _two_hits(unit, mode, players):
    # 沿用既有逐敌模拟的射速、技能、狂躁伤害和护甲算法。只算实际参与比较的牌。
    from stronghold.tools.combat_lab import duel
    p = planner.Planner(mode, players=players)
    return {key: duel(*unit, p.stats(bounty.ACTIONS[key][0], 3), bounty.RULES[key][2])["dps"]
            for key in TWO}


def _choices(offers, pool=THREE):
    if not offers:
        return pool
    seen = set()
    for item in ([offers] if isinstance(offers, str) else offers):
        try:
            seen.add(bounty.resolve(item))
        except ValueError:
            continue
    return seen & pool


@lru_cache(maxsize=16)
def _targets(mode, players, pool=THREE):
    p = planner.Planner(mode, players=players)
    targets = {}
    for key in pool:
        eid, count, *_ = bounty.ACTIONS[key]
        e = p.stats(eid, 3)
        trait = bounty.RULES[key][2]
        block = 4 if "四阻挡" in trait else 3 if "三阻挡" in trait else max(1, e["block"])
        passes = e["fly"] or "升空" in trait or "不可阻挡" in trait
        targets[key] = e["hp"] * count * RESERVE, block, passes, max(.4, e["speed"])
    return targets


def _team(s, buy):
    """先保留在场者，空位才计整备。三连按一名精锐处理，未选的奖励不折算战力。"""
    roster = [u for u in s.get("roster", ()) if u.get("name") in DATA]
    roster.sort(key=lambda u: not (u.get("pos") or u.get("deploy")))
    if buy in DATA:
        parts = [i for i, u in enumerate(roster) if u["name"] == buy and not u.get("elite")]
        need = (DATA[buy].get("upgradeCopies") or 3) - 1
        if need and len(parts) >= need:
            roster[parts[0]] = dict(name=buy, elite=True)
            for i in reversed(parts[1:need]):
                del roster[i]
        else:
            roster.append(dict(name=buy))
    return roster[:s.get("maxBoard", RULES["maxBoard"])]


def preparation(s, combat, buy=None):
    """按各悬赏独立计算封顶削血指数。未知站位按可集中火力估算，未计控制和阵亡。"""
    pool = target_pool(s)
    choices = _choices(s.get("bounties"), pool)
    team = _team(s, buy)
    units = []
    guards = []
    for u in team:
        name, elite = u["name"], bool(u.get("elite"))
        unit = DATA[name]["unit"]
        melee = unit["position"] == "近战"
        if melee:
            # 预备干员只有原型面板，普通可购买干员同时考虑已装备的阻挡修正。
            guards.append(blocking(u) if name in OPS else unit["elite" if elite else "normal"]["blockCnt"])
        units.append(((name, elite), 2 if melee else 5))

    front = sum(b >= 2 for b in guards)
    max_block = max(guards, default=0)
    result = dict(score=0, covered=0, total=len(choices), front=front, ready=False,
                  field=len(team), maxBlock=max_block)
    if not choices or not units:
        return result

    mode, players = s.get("mode", "个人20"), s.get("players")
    targets = _targets(mode, players, pool)
    dps = [(_two_hits(unit, mode, players) if pool is TWO else _duels().get(unit, {}), reach)
           for unit, reach in units]
    progress = 0.
    for key in choices:
        hp, need, passes, speed = targets[key]
        # 挡不住时只有经过射程的时间，不能让两个挡二相加去挡「越长尘」。
        passing = passes or max_block < need
        damage = sum(hits.get(key, 0.) * (min(WINDOW, reach / speed) if passing else WINDOW)
                     for hits, reach in dps)
        progress += min(1., damage / hp)
        result["covered"] += int(damage >= hp)

    coverage = combat.get("coverage") or {}
    lanes = set(coverage.get("stops", ())) | set(coverage.get("unguarded", ()))
    enough = front >= max(1, len(lanes))
    score = 100 * progress / len(choices)
    if not enough:
        score *= .7
    if combat.get("verdict") == "高危":
        score *= .8
    result["score"] = round(score, 1)
    # 只估当前路线需要的悬赏档位，未识别的敌人不当作已覆盖。
    result["ready"] = bool(enough and combat.get("verdict") != "高危"
                           and result["covered"] and score >= 60)
    return result


def covered_offers(s, combat):
    """R3 实际选悬赏时只计已上场阵容。用单项校准复核，不直接承诺击杀。"""
    if (s["life"]<=5 or combat["verdict"]=="高危" or combat.get("coverage",{}).get("unguarded")
            or combat.get("mass",{}).get("高危",0)>=.2):
        return set()
    field=[u for u in s["roster"] if u.get("pos") or u.get("deploy")]
    return {k for k in _choices(s["bounties"], target_pool(s))
            if preparation(dict(s,roster=field,bounties=[k]),combat)["ready"]}
