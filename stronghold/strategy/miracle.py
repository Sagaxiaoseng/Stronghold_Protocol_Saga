"""云迹、投资人、艾雅法拉路线。只根据当前信息给出下一步，每次操作后重算。"""
from stronghold.paths import CALIBRATION, MIRACLE
from collections import Counter
from functools import lru_cache
import json
from math import ceil

from stronghold.core.board import OPS, RULES, shop, planner
from stronghold.market.market_guards import vision_guard, sixth_cost
from stronghold.strategy.finishers import ALIASES, FIRE_LINES
from stronghold.strategy.operator_traits import capped, CAP_SOURCES
from stronghold.strategy.miracle_opening import ALLOWED, FUND, opening, command_info, command_action, fund_opening

BASE = json.loads((CALIBRATION/"奇迹基线.json").read_bytes())
ROWS = {row[0]: row for row in BASE["rounds"]}
MR = shop.RULES["miracle"]
CAP = ceil((1 - MR["base"]) / MR["perLayer"] - 1e-9)
MILESTONES = (MR["guaranteedAt"], 200, CAP)
M, I, V, H = "奇迹", "投资人", "远见", "助力"
CLOUD, LOGOS, EYJA = "云迹", "逻各斯", "艾雅法拉"
MEMBERS = {b: frozenset(n for n, v in OPS.items() if b in v.get("bonds", ()))
           for b in (M, I, V, H)}
THRESHOLD = {b["name"]: b["activeCount"] for b in planner.DB["bonds"]}
# 低阶先追叠层组件，高阶阶段补投资人。分数只表达优先顺序。
EARLY = ("星源", "复奏", "星极", "吉星", "耶拉", "安洁莉娜", "怒潮凛冬", "遥")
SUPPORT = ("夏栎", "安哲拉", "野鬃", "罗比菈塔", "淬羽赫默", "白铁", "迷迭香")
FUNDS = ("老鲤", "山", "锡人", "凛御银灰", "可露希尔")
LINKS = ("空弦","青枳","华法琳","渡桥","旅骨","佩佩","帕拉斯","阿米娅（医疗）")
DOUBLE_FROM = 5


def cast_windows(r, double_from=DOUBLE_FROM):
    """卡怪或慢出怪时的开技能机会。第三次仍需检查叠层上限。"""
    if r == 15 or r < double_from:
        return 1
    return 2 if r <= 10 else 3


def cloud_timing(s, controlled):
    skill = OPS[CLOUD]["unit"]["skill"]
    seconds = s.get("waveSeconds")
    if seconds is not None and (not isinstance(seconds,(int,float)) or seconds < 0):
        raise ValueError("预计本线交战时长应为非负秒数")
    double_from = shop.whole(s.get("doubleFrom",DOUBLE_FROM),"首次二次开技能回合",1,14)
    res = []
    for u in s["roster"]:
        if u["name"] != CLOUD or not u.get("pos"):
            continue
        k = int(bool(u.get("elite")))
        cd = skill["cd"][k]
        start = cd - skill["initSp"][k]
        period = cd + skill["duration"][k]
        if seconds is not None:
            planned = min(3, max(0, 1 + int((seconds - start)//period)))
        else:
            planned = cast_windows(s["round"],double_from)
            if not controlled:
                planned = min(1,planned)
        sources=[a for a in s["roster"] if a["name"] in CAP_SOURCES and a.get("pos")]
        res.append(dict(uid=u.get("uid"),secondAt=start+period,casts=planned,
                        baseLayers=capped(u,6*(1+k),planned*3*(1+k),sources) if M in s["active"] else 0))
    return res


def targets(r):
    m, i, lv = ROWS[r][4:7]
    return {M: list(m), I: list(i), "level": list(lv)}


def rate(layers):
    return 0 if layers is None else min(1., MR["base"] + MR["perLayer"] * layers)


def fee(name, price, vision):
    return max(0, price - int(vision >= 80) - int(vision >= 150)) if name in MEMBERS[V] else price


def count_held(roster):
    own = Counter()
    for u in roster:
        n = u["name"]
        own[n] += u.get("copies", (OPS[n].get("upgradeCopies") or 3) if u.get("elite") else 1)
    return own


def counts(own):
    return {b: sum(own.get(n, 0) > 0 for n in members) for b, members in MEMBERS.items()}


def offer_name(item):
    return item if isinstance(item, str) else item.get("name")


def requested(s):
    choice = s.get("strategy", "自动")
    if choice in ("奇迹", "miracle"):
        return True
    if choice in ("通用", "default"):
        return False
    if choice != "自动":
        raise ValueError("strategy 需为 自动、奇迹 或 通用")
    # 已指定炎队时，备战区或本店的一张云迹不能接管防守和上本建议。
    route=s.get("route")
    if ALIASES.get(route,route) in FIRE_LINES:
        return False
    return (M in s["active"] or any(u["name"] == CLOUD for u in s["roster"])
            or any(offer_name(a) == CLOUD for a in s.get("store") or [] if a))


def enabled(s):
    return requested(s) and opening(s) is not None


def unavailable(s):
    value = s.get("openingProtocol") or s.get("protocol")
    cause = f"开局策略为{value}" if value else "尚未确认开局策略"
    return f"{cause}，奇迹路线只用于{ALLOWED}，本轮沿用通用推演"


def market(s, own=None):
    # 灰标用于按阵营/附加过滤卡池，不能覆盖实机已激活的奇迹。
    pool = shop.Shop(s.get("mode", "个人20"), s["level"],
                     own=dict(own if own is not None else count_held(s["roster"])),
                     others=s.get("others"), banned_bonds=s.get("bans"),
                     banned=s.get("banned"), custom=s.get("custom"),gear_held=s.get("gearHeld"))
    layers = s["layers"].get(M) if M in s["active"] else None
    if layers is not None:
        pool.layers = shop.whole(layers, "奇迹层数")
        pool.rebate = rate(layers)
    pool.guarantee = bool(s.get("guarantee") or s["layers"].get(M, 0) >= MR["guaranteedAt"])
    return pool


def quote(s, pool, name, reserve=0):
    budget = s["coins"] - reserve
    f = s.get("free", 0)
    row = pool.quote(name, budget, f)
    price = fee(row["target"], row["price"], s["layers"].get(V, 0))
    can = row["chance"] > 0 and budget >= price
    prob = shop.expenses(row["chance"], budget, f, price, pool.rebate)
    return dict(name=row["target"], price=price, upgrade=reserve,
                paidCap=(budget-price)//shop.PAY if can else 0, buy=round(prob["budgetBuy"], 5),
                single=round(row["chance"], 6), expectedFee=prob["expectedPaid"],
                freeRate=pool.rebate, poolLeft=row["remaining"],
                reason=row["reason"] or ("" if can else "买入预留不足"))


def base_priority(n, r, own, members, m, i, v, cash):
    """共用的招募先后顺序。own 记录原始张数，members 对同名去重。"""
    k = own.get(n, 0)
    if r >= 14 and i >= 100 and members[I] >= 3:
        # 三倍获得生效后，先打开回款并跨过两档远见折扣，再大量补输出牌。
        if n in MEMBERS[V] and not k and members[V] == 1 and own.get(LOGOS) and v >= 10:
            return 175
        if n == LOGOS and (v < 150 or cash < 9):
            return 170
    if m < CAP and r < 15:
        if n == CLOUD and k < (6 if r >= 14 else 4):
            return (140, 115, 130, 110, 70, 105)[k]
        if n in MEMBERS[M] and not k and members[M] < 2:
            return 132 if n == "星源" else 122
        if n == "星源" and k < 3:
            return 109 if not k else 82
        if n == "渡桥" and k < 3:
            return 100 if k == 0 else 77
        if n == "帕拉斯" and k < 2:
            return 105
        if n == "Mon3tr" and k < 3:
            return 109 if not k else 86
        if n == "佩佩" and k < 3:
            return 108 if not k else 88
        if n == "空弦" and not k and r < 13:
            return 86
        if n == "遥" and not k:
            return 95
        if n == "安洁莉娜" and not k:
            return 85
        if n == "镜匠" and k < 3 and r < 9:
            return 88 if not k else 58
        if n in SUPPORT and not k and members[H] < 3:
            if n == "夏栎" or members[H]:
                return 84 if n == "夏栎" or members[H] == 1 else 62
    if i < 100 and r >= 6:
        if n == "可露希尔" and k < 4:
            return 127 if not k else 111
        if n in MEMBERS[I] and not k and members[I] < 3:
            return 99 if r >= 9 else 60
        if n == "锡人" and members[I] >= 3 and k < 6:
            return 103
        if n == "伊桑" and members[I] >= 3 and own.get("可露希尔", 0) and r >= 11:
            return 65
    if r >= 11:
        if n == LOGOS:
            return 136 if members[I] >= 3 and i >= 100 and (cash < 9 or v < 150) else 104
        if n in MEMBERS[V] and n != LOGOS and not k and members[V] < 2:
            if own.get(LOGOS) or v >= 10:
                return 138 if cash < 6 and v >= 10 else 93
        if n == EYJA and k < 3:
            return 128 if r >= 14 else 75
        if n == "锏":
            return 121 if i >= 100 else 87
        if n in ("魔王", "薇薇安娜") and k < 3:
            return 112 if not k else 88
        if n == "黍" and v < 150:
            return 90
    return 0


def priority(n, r, own, members, m, i, v, cash, *, adaptive=True):
    points = base_priority(n, r, own, members, m, i, v, cash)
    if adaptive and r < 15 and m < CAP:
        k = own.get(n,0)
        if n == CLOUD and 4 <= k < 6:
            points = 119 if k == 4 else 96
        if n in ("佩佩","Mon3tr") and k < 3:
            points = max(points, (137 if n == "佩佩" else 122) - 6*k)
        if n in ("帕拉斯","遥") and k < 2:
            points = 155 if n == "帕拉斯" else 135
        if n in ("空弦","青枳","华法琳","旅骨","阿米娅（医疗）") and k < 3 and own.get(CLOUD):
            points = max(points, (104 if n == "空弦" else 89) - 10*k)
        if n == "淬羽赫默" and not k and members[H] and members[M] >= 2:
            points = 84
        if n == "可露希尔" and i < 100 and k < 4 and r >= 10:
            points = max(points, 132 - k*3)
    if not points:
        return 0
    (m_lo, m_hi), (i_lo, _) = ROWS[r][4:6]
    # 在两项都落后时仍优先保证两名不同奇迹，以及三名不同投资人。
    if r < 15 and members[M] < 2 and n in MEMBERS[M] and not own.get(n):
        return points + 45
    if r >= 10 and i < 100 and n in MEMBERS[I]:
        if members[I] < 3 and not own.get(n):
            points += 32
        if i < i_lo:
            points += 27 if n in ("可露希尔", "锡人") else 12
    if r < 15 and (n in (CLOUD,"星源","渡桥","佩佩","Mon3tr","帕拉斯","空弦","遥")
                   or adaptive and n in LINKS):
        if m < m_lo:
            points += 17
        elif m >= m_hi and own.get(n):
            points -= 20
    return points


def chase_targets(r, level, m, i, members, own):
    """越接近满返刷，越值得把最后的购牌资金留给仍有用的高阶牌。"""
    if r >= 15 or level < 5 or m < 100 or members[M] < 2:
        return ()
    picks = []
    if m < CAP:
        if level == 6:
            picks.extend(n for n in ("帕拉斯","遥") if not own.get(n))
        picks.extend(n for n in ("佩佩","Mon3tr") if own.get(n,0)<2)
    if i < 100 and own.get("可露希尔",0)<3:
        picks.append("可露希尔")
    if level == 6 and i >= 100 and members[I] >= 3:
        picks.insert(0,LOGOS)
    return tuple(picks)


def save_for_roll(n, score, gold, price, free, m, picks, reserve_price):
    if not picks or n in picks or score >= 120:
        return False
    cost = 0 if free else shop.PAY
    if gold < reserve_price + cost:
        return False
    # 200 层起给下一店留购牌费。更低时只为已拿到的免费刷新留钱。
    return (free or m >= 200) and gold-price < reserve_price + cost


def preference(r, own, members, m, i, v, cash):
    """从高到低列出值得追的对象。不能假设卡池还有目标。"""
    names = (CLOUD, *EARLY, *LINKS, "镜匠", *SUPPORT, *FUNDS, "伊桑", "寒檀",
             "Mon3tr", "佩佩", "帕拉斯", LOGOS, "锏", EYJA, "魔王", "薇薇安娜", "黍",
             *sorted(MEMBERS[M] | MEMBERS[V]))
    scores = {n: priority(n, r, own, members, m, i, v, cash) for n in names}
    return sorted((n for n in scores if scores[n]), key=scores.get, reverse=True)


def placement(own, m, r):
    if r >= 14 or m >= CAP:
        return "精锐艾雅法拉放在云迹相邻格，核对灵巧、奥术和莱塔尼亚是否点亮，再补锏与魔王"
    if not own[CLOUD]:
        return "先找云迹和另一名奇迹干员，缺阻挡时先补前排"
    return "渡桥、空弦、华法琳或帕拉斯朝向云迹，佩佩和青枳背对云迹，Mon3tr 放在周围八格"


def formation_checks(s):
    """有围绕云迹的现成格位就给出朝向，未贴近时不擅自挪开守路前排。"""
    field = [u for u in s["roster"] if u.get("pos")]
    clouds = sorted((u for u in field if u["name"] == CLOUD),
                    key=lambda u: not u.get("elite"))
    checks = []
    if not clouds:
        if any(u["name"] == CLOUD for u in s["roster"]):
            checks.append("云迹在整备区，需上场开技能才能靠自身叠层")
        return checks
    for u in field:
        name = u["name"]
        if name not in LINKS and name not in ("Mon3tr",EYJA):
            continue
        x,y = u["pos"]
        for cloud in clouds:
            dx,dy = cloud["pos"][0]-x,cloud["pos"][1]-y
            if name in (EYJA,"Mon3tr"):
                if max(abs(dx),abs(dy)) <= 1 and (
                        name != EYJA or s["layers"].get("灵巧",0)>=40 or dx*dy==0):
                    break
            elif abs(dx)+abs(dy) == 1:
                pos = (-dx,-dy) if name in ("佩佩","青枳") else (dx,dy)
                side = {(1,0):"右",(-1,0):"左",(0,1):"上",(0,-1):"下"}[pos]
                checks.append(f"{name}({x},{y}) 朝{side}，配合云迹({x+dx},{y+dy})")
                break
        else:
            checks.append(f"{name}({x},{y}) 与云迹相距较远，检查相邻加成")
    return checks


def next_purchase(name, active, inv, vision, price):
    times = (3 if inv >= 100 else 2) if active else 1
    if name == LOGOS:
        add = 5 * times
        refund = 2 * ((vision + add)//10 - vision//10)
        return dict(奥术=10*times, 远见=add, 跨档返款=refund, 激活远见时净收入=refund-price)
    if name == "锏":
        return {n: 8*times for n in ("莱塔尼亚", "卡西米尔", "谢拉格")}
    if name == "锡人":
        return {I: 4*times}
    return {}


def pacing(r, m):
    """当前休整到相应实战节点所在轮末，平均每轮至少还需多少层。"""
    checkpoints = {v["threshold"]: v["round"] for v in BASE["checkpoints"] if v["bond"] == M}
    result = []
    for t in MILESTONES:
        gap = max(0, t - m)
        remaining = checkpoints[t] - r + 1
        result.append(dict(at=t, by=checkpoints[t], gap=gap,
                           perRound=ceil(gap/remaining) if remaining > 0 else None,
                           overdue=bool(gap and remaining <= 0)))
    return result


@lru_cache(maxsize=1)
def references():
    # 估算表是可选输出。只加载小表，实机进程不会运行整批随机模拟。
    path = MIRACLE / "同BP期望.json"
    return json.loads(path.read_bytes()) if path.exists() else []


def comparable(s):
    """同一 BP、模式和占池下的整组参照，不把本局当前层数代入历史分布。"""
    if "bans" not in s or s.get("doubleFrom",DOUBLE_FROM)!=DOUBLE_FROM:
        return None
    for entry in references():
        cfg = entry["config"]
        if (opening(s) is None or opening(s) != opening(cfg)
                or s.get("mode", "个人20") != cfg.get("mode", "联机终极")
                or any(set(s.get(k) or []) != set(cfg.get(k) or []) for k in ("bans","banned"))
                or any((s.get(k) or {}) != (cfg.get(k) or {}) for k in ("others","custom"))):
            continue
        m, i, lo, hi, p100, p200, p328 = entry["rows"][s["round"]-1]
        return dict(scenario=entry["name"], n=entry["n"], mean={M:m, I:i},
                    middle50=[lo,hi], p100=p100, p200=p200, p328=p328)
    return None


def closure_income(s, need):
    """休整结束时才结算。已招募人数须来自本轮记录，不能由库存倒推。"""
    power = sum(2 if u.get("elite") else 1 for u in s["roster"]
                if u.get("pos") and u["name"] == "可露希尔")
    if not power or I not in s["active"]:
        return None
    hires = s.get("hires")
    scale = 2*power
    earned = None if hires is None else scale * min(8, shop.whole(hires, "本轮获得干员数"))
    return dict(perHire=scale, cap=scale*8, pending=earned,
                neededHires=ceil(need/scale) if need <= scale*8 else None)


def decide_miracle(s, combat):
    op_info = command_info(s)
    r, lv = s["round"], s["level"]
    m, i, v = (s["layers"].get(k, 0) for k in (M, I, V))
    physical = count_held(s["roster"])
    own = physical.copy()
    # 指令晋升/复制不等同于从公共池抽三张原卡。阵型与追牌按实际精锐状态计算。
    own[CLOUD] = sum(3 if u.get("elite") else 1 for u in s["roster"] if u["name"]==CLOUD)
    members = counts(own)
    for b in (M, I, V):
        if b in s["active"]:
            members[b] = max(members[b], THRESHOLD[b])
    pool = market(s, physical)
    gold, free = s.get("coins", 0), s.get("free", 0)
    goals = targets(r)
    nums = {M: m, I: i, "level": lv}
    phase = ("终局输出" if r == 15 else "经济循环" if m >= 300 and i >= 100 and M in s["active"] and I in s["active"]
             else "追投资人和奇迹" if r >= 9 else "叠奇迹" if M in s["active"] else "找云迹和搭档")
    result = dict(opening=op_info, phase=phase, targets=goals, current=nums, formation=formation_checks(s),
                  gap={k: max(0, lo-nums[k]) for k, (lo, _) in goals.items()},
                  nextMilestone=next((x for x in MILESTONES if x > m), None),
                  freeRate=round(pool.rebate, 5), guarantee=pool.guarantee,
                  investorMultiplier=(3 if i >= 100 else 2) if I in s["active"] else 1,
                  placement=placement(own, m, r), warnings=[])
    result["milestones"] = pacing(r, m)
    result["reference"] = comparable(s)
    safe = combat["verdict"] == "宽裕" and s["life"] > 3
    result["cloud"] = cloud_timing(s, safe or s.get("slowWave") is True)
    picks = tuple(n for n in chase_targets(r,lv,m,i,members,own) if pool.cards[n].remaining)
    if M not in s["active"]:
        picks = ()
    result["chase"] = list(picks)
    result["closure"] = closure_income(s, result["gap"][I])
    missing = result["warnings"]
    if op_info["state"] == "unknown":
        missing.append("未确认指令是否可用，暂不安排使用，也不计入额外收益")
    if (M in s["active"] and M not in s["layers"]) or (I in s["active"] and I not in s["layers"]):
        missing.append("缺少已激活盟约的实测层数，请核对后再连刷")
    if H in s["active"]:
        result["assist"] = 4 if s["active"][H] >= 3 else 2
    else:
        result["assist"] = 0
    for n in (CLOUD, LOGOS, EYJA, "锏"):
        if not own[n] and not pool.cards[n].remaining:
            missing.append(n + ("禁用" if pool.cards[n].banned else "已空池"))
    if r >= 10 and i < 100 and own["可露希尔"] and not any(
            u["name"] == "可露希尔" and u.get("pos") for u in s["roster"]):
        missing.append("休整结束前让可露希尔上场，利用本轮已获得的干员叠投资人")
    if r >= 11 and V not in s["active"] and v:
        missing.append("远见未激活，保留空弦或黍重新点亮后再计回款")
    if 300 <= m < CAP and M in s["active"]:
        missing.append(f"还差 {CAP-m} 层满返刷，付费前留好买牌资金")
    if r >= 13 and M in s["active"] and m >= CAP and I not in s["active"]:
        missing.append("满返刷已到，需保留三个不同投资人才能放大招募收益")

    def choose(op, text, **data):
        result["next"] = dict(op=op, text=text, **data)
        return result

    if s.get("remainingSeconds") == 0:
        return choose("wait", "准备期已结束")
    guard=vision_guard(s,(s.get("sellPlan") or {}).get("sell",()))
    if guard["message"]:
        result["vision"]=guard
        missing.append(guard["message"])
    if guard["reject"]:
        return choose("check",guard["message"])
    if combat.get("economy",{}).get("recoverVision"):
        return choose(**combat["economy"]["next"])
    # 不让历史奇迹等级表覆盖按当前商店做的开局决定，含核价与收尾保护。
    if opening(s)==FUND and r<=4 and lv<=3 and "coins" in s:
        eco=combat.get("economy")
        if eco is None:
            from stronghold.market.economy import evaluate
            eco=evaluate(s,combat)
        if lv==1 or eco.get("fundPlan") or s.get("eliteChoices") or s.get("gearChoices"):
            result["next"]=eco["next"]
            return result
    opening_step=fund_opening(s)
    if opening_step and s.get("remainingSeconds",99)>2 and not s.get("setupPending"):
        return choose(**opening_step)
    if not own[CLOUD] and not pool.cards[CLOUD].remaining and m < 100:
        return choose("pivot", "云迹不可抽，停止追云迹，检查星源、遥等替代牌或换路线")
    if r >= 13 and not own[EYJA] and not pool.cards[EYJA].remaining:
        return choose("pivot", "艾雅法拉不可抽，改用已有奥术输出，保留逻各斯")
    if r == 14 and combat.get("life", 0) <= 1 and pool.mode == planner.SOLO:
        return choose("defend", combat["action"])
    command = command_action(s, op_info)
    if command and s.get("remainingSeconds", 99) > (8 if r >= 14 else 2) and "coins" in s:
        return choose("command", **command)
    if r < 14 and (combat["verdict"] == "高危" or s["life"] <= 3):
        eco=combat.get("economy",{})
        if eco.get("next",{}).get("op")=="defend" and any(o.get("rating",{}).get("defer") for o in eco.get("offers",())):
            return choose(**eco["next"])
        return choose("defend", "先补阻挡或治疗，保留云迹与奇迹搭档，换位后重算")
    if "coins" not in s:
        return choose("check", "缺资金读数，先核对商店与可用资金")
    if r >= 14 and s.get("remainingSeconds", 99) <= 8:
        if not any(u.get("pos") and u["name"] == EYJA for u in s["roster"]) and own[EYJA]:
            return choose("deploy", "先部署艾雅法拉到灵巧覆盖区", name=EYJA)
        if s.get("setupPending"):
            return choose("deploy", "关键站位或装备未完成，先落实输出阵型")
    if s.get("store") is None:
        return choose("check", "商店未识别，先核对可见牌")
    args = (r, own, members, m, i, v, gold)
    # 已有高层数但人数掉线时，先找不同成员重新激活。重复原有干员不能补人数。
    recover = {}
    for bond, threshold, score in ((I,100,180), (M,100,190)):
        if s["layers"].get(bond,0) >= threshold and bond not in s["active"]:
            for n in sorted(MEMBERS[bond]):
                if n in pool.cards and not own[n] and pool.cards[n].remaining and pool.cards[n].tier <= lv:
                    recover[n] = (score, -fee(n, pool.cards[n].price, v))
    names = list(dict.fromkeys([*sorted(recover, key=recover.get, reverse=True), *preference(*args)]))
    pending = (result["closure"] or {}).get("pending") or 0
    funded = i < 100 <= i + pending
    if funded:
        missing.append("可露希尔待结算收益足够到达投资人 100，保留上阵和三人组合，本次招募仍按两次算")
        names = [n for n in names if n not in ("可露希尔", "锡人")]
        picks = tuple(n for n in picks if n != "可露希尔")
        result["chase"] = list(picks)
    chase_price = fee(picks[0],pool.cards[picks[0]].price,v) if picks else 0
    skipped = []
    visible = []
    for idx, item in enumerate(s.get("store") or [], 1):
        n = offer_name(item)
        if not n or n not in pool.cards:
            continue
        if funded and n in ("可露希尔", "锡人"):
            continue
        c = pool.cards[n]
        if not c.remaining or c.tier > lv:
            continue
        info = item if isinstance(item, dict) else {}
        price = info.get("price", info.get("cost"))
        if price is None:
            price = fee(n, c.price, v)
        score = recover[n][0] if n in recover else priority(n, *args)
        if score and n not in recover and not s.get("setupPending") and s.get("remainingSeconds",99)>8 and save_for_roll(n,score,gold,price,free,m,picks,chase_price):
            skipped.append(n)
            continue
        if score:
            visible.append((score, -price, info.get("slot", idx), n))
    # 专门路线保留关键牌与预留费门槛，局面分只调整可见候选的先后次序。
    ranks = {a["name"]:a["rating"]["buyScore"] for a in combat.get("economy",{}).get("offers",[])
             if "rating" in a}
    visible.sort(key=lambda a:(a[0]+.12*ranks.get(a[3],0),a[1:]),reverse=True)
    if skipped:
        missing.append(f"跳过{'、'.join(skipped)}，给{picks[0]}留 {chase_price} 金")
    result["wanted"] = [n for n in names if n in pool.cards and pool.cards[n].remaining and pool.cards[n].tier <= lv][:5]
    if any(isinstance(a, dict) and a.get("kind") == "operator" and not a.get("name")
           for a in s.get("store") or []):
        return choose("check", "有未识别的干员，先确认商店再刷新")
    if s.get("benchFull") or len(s["roster"]) >= RULES["maxDeck"] + s.get("maxBoard", RULES["maxBoard"]):
        return choose("makeSpace", "先部署或腾位，保留奇迹、投资人和远见所需的不同干员")
    # 盯住实战升级节奏。没读到费用时只建议核对，绝不推断当前折扣。
    cost = s.get("upgradeCost")
    desired = ROWS[r][3]
    due = lv < desired and lv < 6
    risk = r < 14 and combat["mass"]["高危"] >= .20
    safety = 3 if risk else 0
    reserve = max(shop.whole(s.get("upgradeReserve", 0), "预留费用"), safety)
    if risk:
        missing.append("高危分支较多，保留补强费用")
    if due and cost is not None and cost < 0:
        raise ValueError("升级费用不能为负")
    if lv==4 and cost is not None and cost>0:
        eco=combat.get("economy")
        if eco is None:
            from stronghold.market.economy import evaluate
            eco=evaluate(s,combat)
        timing=eco.get("fiveTiming")
        if timing and (timing["preferFour"] or eco["next"]["op"]=="defend"):
            missing.append(timing["reason"])
            return choose(**eco["next"])
    if due and lv==5 and cost!=0:
        # 奇迹路线按节奏上本，未到保底时也要留出找牌和买牌的资金。
        extra=sixth_cost(s,cost)
        if extra>1 and (cost is None or gold-cost-safety < 4+extra*shop.PAY):
            due=False
            missing.append("奇迹未亮或不足100层，付费上六后找牌预算不足，优先留五本碰牌")
    afford = next((a for a in visible if -a[1]+reserve <= gold), None)
    # 定向检索沿用商店同一份估值。保留恢复盟约、关键输出和已确认高分现货的顺序。
    candidate=combat.get("economy",{}).get("next",{})
    lookup=candidate.get("recruit") or {}
    if (candidate.get("op")=="check" and lookup.get("investor") and lookup["score"]>=60
            and lookup["total"]+lookup["floor"]<=gold-reserve and not risk
            and (not afford or afford[0]<100) and not (due and cost==0)):
        return choose(**candidate)
    if due and cost is not None and (cost == 0 or gold >= cost+safety and (
            not afford or (gold + afford[1] >= cost+safety) or afford[0] < 100)):
        return choose("upgrade", f"花 {cost} 金升到 {lv+1} 级，保留当前店面后重新判断", cost=cost, level=lv+1)
    if afford:
        _, neg, slot, name = afford
        gain = next_purchase(name, I in s["active"], i, v, -neg)
        why = ""
        if name == LOGOS:
            why = f"，普通卡加 {gain['奥术']} 奥术、{gain['远见']} 远见"
            if V not in s["active"]:
                why += "，需点亮远见才能回款"
            else:
                why += f"，跨档回款 {gain['跨档返款']} 金"
        elif name == "锏":
            why = f"，三个核心盟约各加 {gain['莱塔尼亚']} 层"
        elif name == "可露希尔":
            why = "，部署后按本轮获得人数叠投资人"
        elif name == "华法琳":
            why = "，朝向云迹，按云迹实际开技能次数额外叠层"
        elif name in ("青枳","空弦"):
            why = "，让云迹在" + ("身后" if name=="青枳" else "身前") + "一格，下轮进入休整时结算"
        elif name == "佩佩":
            why = "，让云迹在身后一格，优先覆盖能打出眩晕的接敌区"
        elif name in (CLOUD, "星源", "复奏"):
            why = "，优先组成并保留两名不同奇迹干员"
        if name in recover:
            why = "，补不同成员以重新激活" + (M if name in MEMBERS[M] else I)
        return choose("buy", f"买第 {slot} 格{name}，花 {-neg} 金{why}", slot=slot, name=name, cost=-neg, gain=gain)
    if visible and r < 15 and (visible[0][0] >= 100 or not free):
        return choose("freeze", f"可动用资金不足，冻结保留{visible[0][3]}", name=visible[0][3])
    if due:
        if cost is None:
            return choose("checkUpgrade", f"计划升至 {desired} 级，先核对当前升级价", level=desired)
        return choose("save", f"留钱升到 {lv+1} 级，现价 {cost} 金，保留补强费 {safety} 金")
    if M in s["active"] and M not in s["layers"]:
        return choose("check", "请补录奇迹层数，再估算返刷")
    if s.get("remainingSeconds", 99) <= 2:
        return choose("hold", "时间不足，保留当前阵容")
    if not result["wanted"]:
        return choose("hold", "可抽的优先目标已齐，检查朝向和上场名单")
    name = picks[0] if picks and not recover else result["wanted"][0]
    if not recover and v >= 150 and r >= 11 and gold < 4 and LOGOS in result["wanted"]:
        name = LOGOS
    if r >= 11 and v >= 150 and V not in s["active"] and own[LOGOS] and gold < 3:
        if pool.cards["空弦"].remaining:
            name = "空弦"
    reserve = min(gold, reserve)
    q = result["quote"] = quote(s, pool, name, reserve)
    # 满返刷也要有启动次数。每次只发一个决定，翻页后读新商店。
    cost = 0 if free else shop.PAY
    if gold < q["price"] + cost + reserve:
        return choose("hold", f"保留{name}购买费 {q['price']} 金，检查整备区回款或战力")
    return choose("refresh", ("免费刷新" if not cost else f"花 {cost} 金刷新") +
                  f"找{name}，留 {q['price']} 金买牌", name=name, cost=cost)
