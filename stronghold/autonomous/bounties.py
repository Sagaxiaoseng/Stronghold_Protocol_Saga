"""悬赏按效果匹配。只接受能够从文字唯一还原的数量、场数、赏金和敌人。"""
import re
import unicodedata

from stronghold.autonomous.decision import Decision, review
from stronghold.autonomous.observations import panel
from stronghold.combat import bounty
from stronghold.core.board import planner

COLUMNS = (198, 475, 752)
SLIME = "enemyeffect_5_1"   # 零赏金源石虫，数据文件中没有单独标定该项
DURATION = {"下场": 1, "接下来两场": 2, "接下来三场": 3}
# 实机「悬赏·折射Ⅰ」写作深池方阵战士，敌人表 enemy_1169_duphlx 写作深池方阵步兵。
# 只对已核实的两场击杀悬赏放行，仍须核对数量、奖励和持续时间。
OPTION_ALIASES = {"enemyeffect_15_4": "深池方阵战士"}


def _plain(text):
    return re.sub(r'[“”"\s，,。:·]', "", unicodedata.normalize("NFKC", text))


def parse(text):
    """禁止按相似度猜敌名，相同敌人的单场和两场悬赏也是不同的动作。"""
    # 旧录像里鼠标遮住固定动词时会读成“装得”。敌人、数量和金额仍须逐字相符。
    match = re.fullmatch(r"为自身(下场|接下来[两三]场)(?:作战|战斗)添加([1-9])(?:只|个)(.+?)"
                         r"(?:将其击倒者[获装]得(\d+)资金|但不获得资金)", _plain(text))
    if not match:
        return
    length, count, enemy, gold = match.groups()
    signature = [int(count), int(gold or 0), DURATION[length]]
    keys = [k for k, a in bounty.ACTIONS.items()
            if a[1:4] == signature and (k in bounty.RULES or k == SLIME)
            and enemy in (_plain(planner.ENEMY[a[0]]["name"]), OPTION_ALIASES.get(k))]
    if len(keys) == 1:
        return keys[0]


def read_option(reader, frame, x, offset=0):
    first = 356 + offset
    top, score = reader.line(panel(frame, x+6, first, x+222, first+18, 4))
    tail, other = reader.line(panel(frame, x+6, first+18, x+222, first+36, 4))
    if min(score, other) >= .93:
        return parse(top + tail)


def read_options(reader, frame):
    title, score = reader.line(panel(frame, 143, 24, 283, 63, 2))
    if title != "悬赏决策" or score < .90:
        return []
    return [read_option(reader, frame, x) for x in COLUMNS]


def selected(reader, frame, slot, target):
    """检查原列、展开后的卡片内容和唯一的确认选择按钮。"""
    if slot not in (1, 2, 3):
        return False
    buttons = []
    for i, x in enumerate(COLUMNS, 1):
        line = panel(frame, x+87, 447, x+177, 476, 3)
        if line.mean() > 140:
            word, score = reader.line(line)
            if word == "确认选择" and score >= .95:
                buttons.append(i)
    return buttons == [slot] and read_option(reader, frame, COLUMNS[slot-1], -17) == target


def with_extra(state, key, start):
    """写入已有 planner 支持的 extras，按实际持续场数生效。无需提前计入收益。"""
    extras = {str(i): planner.tokens(v) for i, v in state.get("extras", {}).items()}
    for r in range(start, min(16, start + bounty.ACTIONS[key][3])):
        dest = extras.setdefault(str(r), [])
        if key not in dest:
            dest.append(key)
    return dict(state, extras=extras)


def select(state, options):
    from stronghold.combat.estimate import plan
    from stronghold.combat.early_bounty import covered_offers
    from stronghold.strategy.miracle_opening import FUND, opening

    r = state["round"]
    if (not isinstance(options, (list, tuple)) or len(options) != 3 or len(set(options)) != 3
            or not all(k in bounty.RULES or k == SLIME for k in options) or not 2 <= r <= 13):
        return review("overlay", "悬赏选项未唯一识别，保留原画面", options=options)
    base = plan(state, combat_only=True)[0]
    known = [k for k in options if k != SLIME]
    covered = covered_offers(dict(state, bounties=known), base) if r == 3 and opening(state) == FUND else set()
    rows = bounty.rank(planner.from_state(state), known, r, verdict=base["verdict"], covered=covered,
                       life=state["life"], capabilities=state.get("capabilities"))["choices"]
    if SLIME in options:
        rows.append(dict(id=SLIME, name="源石虫", risk=0, goldCap=0, reasons=["无赏金保底选项"],
                         advice="可选", duration=1, tier="低"))
    for c in rows:
        post = plan(with_extra(state, c["id"], r), combat_only=True)[0]
        c.update(slot=options.index(c["id"])+1, projected=post["verdict"],
                 dangerDelta=round(post["mass"]["高危"]-base["mass"]["高危"], 4))
        # 只把场上能实际覆盖的三金视作早期增益。后续轮的奖励上限按一半折算。
        credit = (c["goldCap"]/c["duration"] + c["goldCap"])*.5
        c["net"] = round(credit * 3 - c["risk"] - max(0, c["dangerDelta"]) * 100
                         + (6 if c["id"] in covered else 0), 2)
        if (post["verdict"] == "高危" or c["tier"] == "极高" or c["advice"] == "避选"
                or c["dangerDelta"] > .10 or (r <= 4 and c.get("enemy") == bounty.CATAPULT)):
            c["skip"] = "高风险或缺少克制"
    rows.sort(key=lambda c: ("skip" in c, -c["net"], c["slot"]))
    best = rows[0]
    if "skip" in best:
        result = review("bounty", f"所有悬赏风险偏高，优先核对{best['name']}的克制与站位")
    else:
        result = Decision(dict(op="bounty", slot=best["slot"], name=best["name"], effect=best["id"],
                               targetRound=r, net=best["net"], why="按悬赏风险、持续收益和本阵容承压比较"),
                          payload=dict(options=list(options)))
    result.candidates = rows
    return result
