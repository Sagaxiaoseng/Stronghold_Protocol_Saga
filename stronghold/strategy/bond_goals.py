"""把指定盟约的边际贡献折成局面分。潜力只参与排名，不写入实际层数。"""
from stronghold.strategy.operator_traits import BONDS, CORE, affiliations, estimate

# 叠层、点亮或升档、其他核心叠层的系数。由 focus_sim.py 对照选取。
TUNING = (20, 15, 1)


def tier_weight(b, previous, r, danger):
    """只折算跨档价值，不修改实际人数、层数或效果。previous 为低档人数。"""
    if previous>=3:
        if b=="伊比利亚":
            return 1.5
        if b in ("炎","谢拉格"):
            return .12
    if not danger:
        if b=="精准" and previous==2:
            return 1.2 if r>=15 else .6 if r==14 else .15
        if b=="聚合" and r<14:
            return .3
    return 1.


def parse_goals(items):
    if items == ["自动"]:
        return "自动"
    goals = {}
    for item in items:
        name, sep, number = item.partition("=")
        if name not in BONDS or not BONDS[name]["canStack"]:
            raise ValueError(f"{name} 不是可叠层盟约")
        if sep and (not number.isdecimal() or int(number)<=0):
            raise ValueError(f"{name} 目标需为正整数")
        goals[name] = int(number) if sep else None
    return goals


def aid(active):
    count = active.get("助力", 0)
    return 4 if count >= 3 else 2 if count >= 2 else 0


class BondGoals:
    def __init__(self, s, before, active, thresholds, danger, verdict, tuning=TUNING):
        goals = s.get("bondGoals", {})
        if goals == "自动":
            # 只在已有单一明确主阵营时推断，避免把一张过渡牌当成转型命令。
            lit = [b for b in CORE if b in active]
            goals = {lit[0]: None} if len(lit) == 1 else {}
        if not isinstance(goals, dict):
            raise ValueError("bondGoals 请填盟约到目标层数的字典或“自动”")
        self.need, self.summary = {}, []
        self.weights = s.get("_goalWeights",{})
        self.before, self.active = before, active
        self.round,self.danger=s["round"],danger
        self.tuning = tuning
        self.scale = (0 if danger else .15 if s["round"] >= 14 else
                      1.0 if verdict == "宽裕" else .65)
        for b, goal in goals.items():
            if b not in BONDS or not BONDS[b]["canStack"]:
                raise ValueError(f"{b} 不是可叠层盟约")
            if goal is not None and (type(goal) is not int or goal <= 0):
                raise ValueError(f"{b} 目标须为正整数或 null")
            have = s["layers"].get(b, 0)
            gap = None if goal is None else max(0, goal - have)
            count = before[b]
            self.summary.append(dict(name=b, members=count, active=b in active,
                                     nextAt=next((x for x in thresholds[b] if x > count), None),
                                     current=have, goal=goal, need=gap))
            if gap is None or gap > 0:
                self.need[b] = gap if gap is not None else float("inf")
        self.cores = set(self.need).intersection(CORE)
        self.on = bool(self.need and self.scale and any(tuning))

    def adjust(self, n, elite, v, active, ctx, partners, bench, unlocks, drops,
               *, holding=False, duplicate=False, replaced=None):
        if not self.on:
            return 0., []
        power, threshold, diversion = self.tuning
        bonds = set(affiliations(n))
        own_core = bonds.intersection(CORE)
        # 仅试算本人直接所属但尚未点亮的盟约。华法琳等不虚构一个邻格。
        dormant = (own_core | bonds.intersection(self.need)) - active.keys()
        possible = v
        if dormant or (bench and bonds.intersection(self.need)):
            possible = estimate(n, elite, {**active, **dict.fromkeys(dormant, 1)}, ctx, partners)
        bonus, tags = 0., []
        productive = False
        for b, gap in self.need.items():
            live = b in active
            factor = min(1., gap / 12)
            member = b in bonds
            # 已在整备区的核心仍有转型价值。获得效果只计本次新购。
            acquired = v["acquire"].get(b, 0)
            immediate = v["gain"].get(b, 0)
            potential = max(0, possible["gain"].get(b, 0) - immediate) if member else 0
            if not holding:
                aid_delta = (aid(active) if live else 0) - (aid(self.active) if b in self.active else 0)
            else:
                aid_delta = (2 if live and "助力" in drops else 0)
            # 换人或升精锐时只奖励新增的产量，不能把原有产量再领一次。
            old = sum(x["layers"]["gain"].get(b, 0) for x in (replaced or ()))
            output = immediate + aid_delta - old + acquired * (1 if live else .5)
            future = potential * (.22 if bench else .42)
            increment = max(-12, min(gap, output + future))
            ramp = min(1., self.before[b] / 3)
            fit = (0.12 + .13 * ramp) if member and not duplicate else 0
            if bench:
                fit *= .4
            shift = power * (increment / (abs(increment) + 6) + factor * fit)
            if b in unlocks:
                shift += threshold * factor * tier_weight(b,self.before[b],self.round,self.danger)
            if b in drops:
                lower=self.before[b]-1 if holding else active.get(b,0)
                shift += (1 if holding else -1) * threshold * factor * tier_weight(b,lower,self.round,self.danger)
            if member or output > 0 or b in unlocks:
                productive = True
            if abs(shift) > .05:
                bonus += shift*self.weights.get(b,1)
                why = ("保档" if holding else "掉档") if b in drops else (
                    "升档" if b in unlocks and b in self.active else "点亮" if b in unlocks else
                    "储备" if bench or not live else "配合")
                tags.append(b + why)
        # 仅对其他核心的叠层能力折价。附加盟约、纯战力和能协助目标的跨阵营干员不受牵连。
        if self.cores and own_core and not productive and not own_core.intersection(self.cores):
            other = max((v["acquire"].get(b, 0) + possible["gain"].get(b, 0)
                         for b in own_core), default=0)
            if other:
                strength = max(min(1., self.need[b] / 12)*self.weights.get(b,1) for b in self.cores)
                bonus -= diversion * min(1., other / 8) * strength
                tags.append("非主线叠层")
        delta = round(max(-26, min(32, bonus)) * self.scale, 1)
        return delta, tags if delta else []
