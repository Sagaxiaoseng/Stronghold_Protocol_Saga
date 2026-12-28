"""个人20，优等生的灵巧阿戈尔备选路线。只读快照，不改接管策略。"""
import argparse
from collections import Counter
import json
from pathlib import Path

from stronghold.strategy import pith_formation, pith_search
from stronghold.strategy.operator_traits import (
    BONDS, CAP_SOURCES, CAST, DATA, END, LINK, capped, faces, member_bonds,
    own_casts, warfarin_gain,
)
from stronghold.strategy.ratings import activated, counts

PITH, CLEM = pith_formation.PITH, pith_formation.CLEM
AGI, MIR, SEA = "灵巧", "奇迹", "阿戈尔"
THRESHOLDS = {AGI: 40, MIR: 100}
# 帮助 v2 的道中时限。开局部署补时不预支给技能。
LIMIT = (0, 45, 45, 55, 55, 55, 70, 85, 85, 95, 95, 115, 115, 115, 120, 120)


def forecast(s, seconds, *, survivors=None):
    """只算这套打法的灵巧和奇迹。休整末先结算，随后排除开场倒地者。
    星源与夏栎按当前层数单列。未指定施放次数时按连续开技估算，攻回需要有目标。
    """
    roster, layers, r = s["roster"], s.get("layers", {}), s["round"]
    field = [u for u in roster if u.get("pos") or u.get("deploy")]
    active = activated(counts(roster))
    alive = [u for u in field if survivors is None or u["uid"] in survivors]
    caps = [u for u in alive if u["name"] in CAP_SOURCES]
    seconds = max(0, min(seconds, LIMIT[r]))
    phases = {p: Counter() for p in ("restEnd", "combat", "nextRest")}
    detail = []
    def add(phase, source, points, bonds):
        gain = {b: points for b in THRESHOLDS if b in active and b in bonds and points}
        if gain:
            phases[phase].update(gain)
            detail.append(dict(phase=phase, source=source, gain=gain))

    def ahead(u, group):
        return next((v for v in group if faces(u, v.get("pos"))), None)

    def uses(u):
        # 每个干员可单独传实测次数，尤其适合陨星攻回或技能被控的情况。
        if "casts" in u:
            return max(0, int(u["casts"]))
        return own_casts(u, seconds, active, layers)

    if "助力" in active:
        add("restEnd", "助力", 4 if active["助力"] >= 3 else 2, active)
    for u in field:
        name, k = u["name"], 2 if u.get("elite") else 1
        if name in ("卡达", "隐德来希"):
            add("restEnd", name, END[name]*k, [AGI])
        elif name in ("帕拉斯", "空弦") and (name == "帕拉斯" or r < 15):
            phase = "restEnd" if name == "帕拉斯" else "nextRest"
            add(phase, name, LINK[name]*k, member_bonds(u))
            target = ahead(u, field)
            if target:
                add(phase, name+"→"+target["name"], LINK[name]*k, member_bonds(target))
    # 不把并列最高、结算次序或后续回合可能换榜的额外层数当作稳定收入。
    top = {b: layers.get(b, 0) for b in active if BONDS[b]["canStack"]}
    leaders = sorted(b for b in top if top[b] == max(top.values()))
    bonus = sum({"星源": 2, "夏栎": 1}.get(u["name"], 0)*(2 if u.get("elite") else 1)
                for u in roster)
    if s.get("combatStacks", r < 14):
        seen = set()
        for u in alive:
            name, k = u["name"], 2 if u.get("elite") else 1
            if name in ("云迹", "陨星"):
                increment, limit = CAST[name]
                gain = capped(u, increment*k*limit, increment*k*uses(u), caps)
                add("combat", name, gain, member_bonds(u))
            elif name == "华法琳":
                v = ahead(u, alive)
                if v and (k, id(v)) not in seen:
                    seen.add((k, id(v)))
                    add("combat", "华法琳→"+v["name"], warfarin_gain(v, k, uses(v), caps),
                        member_bonds(v))
    total = sum(phases.values(), Counter())
    after = {b: layers.get(b, 0)+total[b] for b in THRESHOLDS}
    # 同样的波长和阵容最多外推到 R13 打完；只报下次休整能用的层数。
    ready = {}
    for b, goal in THRESHOLDS.items():
        gap = goal-layers.get(b, 0)
        ready[b] = r if gap <= 0 else None
        if gap > 0 and total[b] and gap <= (14-r)*total[b]:
            ready[b] = r + (gap+total[b]-1)//total[b]
    return dict(seconds=seconds, active=active, phases=phases, detail=detail,
                topBonus=dict(leaders=leaders, conditional=bonus),
                gain={b: total[b] for b in THRESHOLDS}, after=after, readyByRest=ready)


def timing(elite=False, *, shared=None, ration=None):
    """无控、自动回复每秒1技力。shared 不含本人，ration 传普粮或金粮的每人技力值。"""
    if ration not in (None, 3, 6) or (ration and (shared is None or not 0 <= shared <= 7)):
        raise ValueError("作战粮须注明每人3或6技力，以及同盟约的其他在场人数0至7")
    skill = DATA[CLEM]["unit"]["skill"]
    i = int(elite)
    bonus = ration*(1+shared) if ration else 0
    return dict(skill=skill["index"], ammo=skill["ammo"][i],
                firstSeconds=max(0, skill["cd"][i]-skill["initSp"][i]-bonus))


def comparison(budgets=(12, 24, 36)):
    """同一 BP 和核心持牌。额外持有星源、云迹时，改变已叠奇迹层数。"""
    rows = []
    for miracle in (None, 0, 40, 80, 100):
        s = pith_search.example()
        if miracle is not None:
            s["roster"].extend([dict(name="云迹"), dict(name="星源")])
            s["layers"][MIR] = miracle
        result = pith_search.search(s, budgets=budgets)
        rows.append(dict(miracle=miracle, single=result["chance"], rebate=result["rebate"],
                         budgets=result["rows"]))
    return rows


def review(s, budgets=None):
    """分支建议以场上数据为准。无坐标时只做经济与叠层估算。"""
    if not 1 <= s["round"] <= 15:
        raise ValueError("回合须为1至15")
    roster = s["roster"]
    field = [u for u in roster if u.get("pos") or u.get("deploy")]
    if not any(u["name"] == PITH for u in roster):
        return dict(advice=["当前没有优等生策略卡，不能靠刷新拿到 Pith。"])
    board = None
    if s.get("map") and field and all(u.get("pos") and u.get("facing") and "uid" in u for u in field):
        board = pith_formation.audit(s)
    live = board["survivors"] if board else None
    targets = [forecast(s, t, survivors=live) for t in (s.get("waveSeconds", 42), 65)]
    active = targets[0]["active"]
    advice = []
    if not any(u["name"] == PITH for u in field):
        advice.append("Pith 在整备区，先确认调和与对空。")
    if board is None:
        advice.append("未校验站位，叠层暂按在场干员存活估算。")
    elif board["flags"]:
        advice.extend(board["flags"])
    if SEA not in active:
        advice.append("借现成核心盟约守线，等两名不同阿戈尔和 Pith 上场再配吞噬。")
    if AGI not in active:
        advice.append("先上两个不同名灵巧，调和不能补灵巧人数。")
    elif s.get("layers", {}).get(AGI, 0) < 40:
        advice.append("灵巧未到40，先让光环与主输出共边。")
    has_clem = any(u["name"] == CLEM for u in roster)
    if has_clem:
        advice.append("已有克莱门莎，先核对开技前守线、灵巧覆盖、聚合和食材，再考虑追金。")
    elif s["round"] >= 14:
        advice.append("先保现有输出和生存，停止为奇迹牺牲战力。")
    elif s["level"] <= 4:
        early, slow = (v["readyByRest"][MIR] or 99 for v in targets)
        if s.get("guarantee") or s.get("layers", {}).get(MIR, 0) >= 100:
            advice.append("已开同阶保底，守稳后优先把刷新预算挪到六本。")
        elif MIR in active and early <= 12:
            advice.append("按短波也有望在R12前后开保底，保留云迹和奇迹搭档。守得住就同步攒升本费。")
        elif MIR in active and slow <= 12:
            advice.append("需长波或额外叠层才能在R12前后开保底。保留现有云迹，别为第二次开技冒漏怪风险。")
        else:
            advice.append("不为追金云迹停本。前排、回复和对空稳定后，留出升本和购卡资金。")
    report = dict(advice=advice, formation=board, waves=targets,
                  clem=[timing(), timing(True)])
    if s["level"] in (5, 6):
        if budgets is None:
            budgets = (s["coins"],) if "coins" in s else (12, 24)
        market = pith_search.search(dict(s, active=active), budgets=budgets)
        report["market"] = market
        if not market["benchAvailable"]:
            advice.append("先腾整备位，满仓时不能直接套用命中率。")
        if not market["remaining"]:
            advice.append("余池没有克莱门莎，停止追牌。")
        elif not has_clem and s["round"] < 14:
            if s["level"] == 5:
                advice.append("比较现有对子碰六与扣升级费后直刷的概率。五本普通店不能直出克莱门莎。")
            else:
                advice.append("保留4金，优先检查首盟约为阿戈尔的招募载体。")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--state", type=Path, help="本地 JSON 快照")
    group.add_argument("--example", choices=["mid", "cloud", "bridge", "late", "search"], default="mid")
    parser.add_argument("--budget", type=int, nargs="+")
    parser.add_argument("--full", action="store_true", help="包含详细的站位和招募取样数据")
    args = parser.parse_args()
    if args.state:
        raw = json.loads(args.state.read_text(encoding="utf-8-sig"))
        report = review(raw.get("state", raw), args.budget)
    elif args.example == "search":
        report = dict(comparison=comparison(args.budget or (12, 24, 36)))
        if args.full:
            report["baseline"] = pith_search.search(pith_search.example(), budgets=args.budget or (12, 24, 36))
    else:
        report = review(pith_formation.example(args.example), args.budget)
    if not args.full:
        if report.get("formation"):
            b = report["formation"]
            report["formation"] = {k: b[k] for k in ("ok", "chains", "revived", "gainedAegir")}
        if "market" in report:
            m = report["market"]
            report["market"] = {k: m[k] for k in ("remaining", "chance", "perTriple", "pairs", "rows")}
        for row in report.get("comparison", []):
            row["budgets"] = {d["budget"]: round(d["alreadySix"]["direct"], 5) for d in row["budgets"]}
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
