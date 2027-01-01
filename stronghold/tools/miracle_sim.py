"""按三种开局策略的指令和实战节奏重抽商店，只模拟经济及部分叠层。"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
import json
from math import ceil
from stronghold.strategy.operator_traits import cap_gain
from pathlib import Path
from random import Random
from stronghold.strategy.miracle_opening import FUND, PROMOTE, COPY, require_opening

from stronghold.strategy.miracle import (BASE, ROWS, CAP, MILESTONES, M, V, H, I, CLOUD, LOGOS, EYJA,
                     MEMBERS, THRESHOLD, OPS, RULES, shop, fee, priority, rate,
                     DOUBLE_FROM, LINKS, cast_windows, chase_targets, save_for_roll)

from stronghold.paths import MIRACLE as DEFAULT
SEED = 20261224
# 回合开始已知的休整可用金。每次试验不继承实战购牌、奖励或实际层数。
def swap(**kw):
    return [kw.get(b, b) for b in BASE["bans"]]


_BASE_CASES = {
    "本局BP": dict(bans=BASE["bans"]),
    "开放助力": dict(bans=swap(助力="坚守")),
    "本局全程无助力加层": dict(bans=BASE["bans"], disableAssist=True),
    "开放助力关被动": dict(bans=swap(助力="坚守"), disableAssist=True),
    "开放助力和奇迹": dict(bans=swap(助力="坚守", 奇迹="精准")),
    "云迹被占12张": dict(bans=BASE["bans"], others={CLOUD: 12}),
    "云迹禁用": dict(bans=swap(不屈="灵巧")),
    "本局BP少触发": dict(bans=BASE["bans"], intensity=.8),
    "本局BP多触发": dict(bans=BASE["bans"], intensity=1.2),
}
SCENARIOS = {title: dict(cfg, protocol=FUND) for title,cfg in _BASE_CASES.items()}
for _opening in (PROMOTE, COPY):
    for _case in ("本局BP","开放助力"):
        SCENARIOS[_opening+"·"+_case] = dict(_BASE_CASES[_case], protocol=_opening)
SCENARIOS["小贾斯汀·复用实战指令"] = dict(SCENARIOS["本局BP"], replayFund=True)
SCENARIOS["旧版对照"] = dict(SCENARIOS["本局BP"], oldPolicy=True, doubleFrom=9)
SCENARIOS["只改R5二次开技能"] = dict(SCENARIOS["本局BP"], oldPolicy=True)
SCENARIOS["R6起二次开技能"] = dict(SCENARIOS["本局BP"], doubleFrom=6)
SCENARIOS["不为高阶留钱"] = dict(SCENARIOS["本局BP"], noReserve=True)
EARLY_SUPPORT = (("星源",4), ("佩佩",11), ("Mon3tr",11), ("华法琳",11), ("空弦",11))


def default_scenarios():
    return {name if name.startswith(cfg["protocol"]+"·") else cfg["protocol"]+"·"+name: cfg
            for name,cfg in SCENARIOS.items()}
# 同阶未购牌在刷新后归还，己方所有原卡包括已合成的副本继续占池。
class Pools:
    def __init__(self, cfg):
        self.protocol = require_opening(cfg)
        shop.whole(cfg.get("doubleFrom",DOUBLE_FROM),"首次二次开技能回合",1,14)
        if cfg.get("replayFund") and self.protocol != FUND:
            raise ValueError("只有小贾斯汀可复用私募基金记录")
        opts = {k: cfg[k] for k in ("others", "banned", "custom") if k in cfg}
        self.shop = shop.Shop(cfg.get("mode", "联机终极"), 6,
                              banned_bonds=cfg.get("bans", []), **opts)
        self.left = {n: c.remaining for n,c in self.shop.cards.items() if c.remaining}
        self.by = {l: [n for n,k in self.left.items()
                      if self.shop.cards[n].tier == l for _ in range(k)] for l in range(1,7)}
        self.upto = {l: sum((self.by[t] for t in range(1,l+1)), []) for l in range(1,7)}
        self.gear = {l: [n for n,k in self.shop.gear.items()
                         if shop.GEAR[n]["tier"] <= l for _ in range(k)] for l in range(1,7)}

    def draw(self, rng, own, level, guarantee=False, reward=False, held=()):
        # 从原库存等概率取物理副本。用拒绝采样扣去持有、展示与本店已抽出的牌。
        same = self.by[level]
        cards = []
        slots = 3 if reward else self.shop.rows[level-1]["charChessCount"]
        def pick(src):
            if not src:
                return None
            for _ in range(12):
                n = rng.choice(src)
                k = self.left[n]
                used = own.get(n,0) + cards.count(n) + held.count(n)
                if not used or rng.randrange(k) >= used:
                    return n
            # 极端小池或单阶耗尽时的精确回退。
            weights = Counter(src)
            available = [n for n,k in weights.items()
                         for _ in range(k-own.get(n,0)-cards.count(n)-held.count(n))]
            return rng.choice(available) if available else None
        if guarantee and not reward:
            n = pick(same)
            if n:
                cards.append(n)
        while len(cards) < slots:
            n = pick(same if reward else self.upto[level])
            if n is None:
                break
            cards.append(n)
        return cards


def units(name, copies):
    return divmod(copies, OPS[name].get("upgradeCopies") or 3)


def field(own, r, m, i, extra_cloud=0):
    """有限上阵位。返回每名在场干员的倍率列表，1 普通、2 精锐。"""
    # 模拟叠层上限时假设关键干员能够相邻。保留投资人和奇迹的整备区计数。
    invest = i < 100 and r <= 14
    score = {CLOUD: 130, "渡桥": 83, "帕拉斯": 108, "镜匠": 71,
             "空弦": 79, "佩佩": 109, "Mon3tr": 110, "安洁莉娜": 86,
             "可露希尔": 106 if invest else 34, "遥": 103, "华法琳": 67,
             "凛御银灰": 101, "星源": 94, "夏栎": 93, "安哲拉": 85,
             "野鬃": 85, "罗比菈塔": 86, "淬羽赫默": 87,
             "薇薇安娜": 45, "艾雅法拉": 46, "锏": 42, "魔王": 49}
    if r == 15 or m >= CAP:
        score.update({EYJA: 160, "锏": 148, "魔王": 147, LOGOS: 142, "薇薇安娜": 145})
    choices = []
    for n,c in own.items():
        if n not in score or not c:
            continue
        elite, simple = units(n, c + (extra_cloud if n == CLOUD else 0))
        for j in range(elite+simple):
            decrease = (14 if n in (CLOUD, "渡桥", "佩佩", "可露希尔", "Mon3tr") else 75)*j
            choices.append((score[n]-decrease, n, 2 if j < elite else 1))
    team = defaultdict(list)
    for _,n,a in sorted(choices, reverse=True)[:RULES["maxBoard"]]:
        team[n].append(a)
    return team


def support_field(own, r, m, i, extra_cloud, hires):
    """以同一上场名单计算休整结束、作战和下轮入店。给相邻辅助留四向格。"""
    if r == 15 or m >= CAP:
        return field(own,r,m,i,extra_cloud)
    scores = {CLOUD:132,"佩佩":112,"帕拉斯":115,"遥":110,"Mon3tr":103,
              "可露希尔":111 if i<100 and hires else 5,"阿米娅（医疗）":84,
              "安洁莉娜":85,"空弦":79,"青枳":78,"华法琳":74,"渡桥":71,"旅骨":58,
              "淬羽赫默":79,"镜匠":55,"凛御银灰":92,
              "星源":49,"夏栎":45,"复奏":42,"怒潮凛冬":41}
    candidates = []
    helpers = sum(c>0 and n in MEMBERS[H] for n,c in own.items())
    for n,c in own.items():
        if not c or (n not in scores and n not in MEMBERS[H] and n not in MEMBERS[M]):
            continue
        elite,regular = units(n,c+(extra_cloud if n==CLOUD else 0))
        for j in range(elite+regular):
            power = 2 if j<elite else 1
            score = scores.get(n,43)
            if n == "镜匠" and power == 2:
                continue  # 精锐在整备区照常触发
            if n in MEMBERS[H] and j==0 and helpers>=2:
                score = max(score, 81 if helpers>=3 else 72)
            if n == "可露希尔" and i>=100:
                continue
            if n in LINKS or n in (CLOUD,"安洁莉娜","可露希尔","Mon3tr","遥"):
                score += 11*(power-1)-j*5
            elif j:
                score -= 40
            candidates.append((score,n,power))
    ranks = sorted(candidates,reverse=True)
    team = defaultdict(list)
    anchors = sum(n in MEMBERS[M] and n not in LINKS for _,n,_ in ranks)
    # 没有云迹时仍可让空弦、佩佩等对准其他在场奇迹干员。
    anchor = next((item for item in ranks if item[1] in MEMBERS[M] and item[1] not in LINKS),None)
    if anchor is not None:
        ranks.remove(anchor)
        ranks.insert(0,anchor)
    linked = used = 0
    for _,n,power in ranks:
        if used == RULES["maxBoard"]:
            break
        if n in LINKS:
            if linked >= 4*anchors or (n in ("华法琳","阿米娅（医疗）") and not own.get(CLOUD)):
                continue
            linked += 1
        team[n].append(power)
        used += 1
    # 按实际在场目标核对身前、身后位置，避免给整备区的干员加层。
    count = sum(len(v) for n,v in team.items() if n in MEMBERS[M] and n not in LINKS)
    for _,n,power in reversed(ranks):
        if linked <= 4*count:
            break
        if n in LINKS and power in team.get(n,()):
            team[n].remove(power)
            if not team[n]:
                del team[n]
            linked -= 1
    return team


def event_layers(team, own, members, layers, r, hires, rerolls, rng, cfg, gains=None):
    """已激活才叠层；主动开奖、进休整、休整结束、战斗四个时点分开。"""
    def amount(n):
        return sum(team.get(n, ()))
    def all_power(n):
        e, normal = units(n, own.get(n,0))
        return e*2+normal
    def active(b):
        return members[b] >= THRESHOLD[b]
    def earn(n,value):
        layers[M] += value
        if gains is not None and value:
            gains[n] += value
    adaptive = not cfg.get("oldPolicy")
    assist = sum(n in MEMBERS[H] for n in team)
    boost = (4 if assist >= 3 else 2 if assist == 2 else 0) if not cfg.get("disableAssist") else 0
    bench_mirror = units("镜匠", own.get("镜匠",0))[0]
    common = boost + bench_mirror + team.get("镜匠", ()).count(1)
    # 最高层加成只比较本模型跟踪的盟约，平手优先奇迹。
    candidates = [b for b in (M, I, V) if active(b)]
    if team.get(EYJA) and (team.get(LOGOS) or team.get("薇薇安娜")):
        candidates.append("奥术")
    if assist >= 2:
        candidates.append(H)
    if amount(CLOUD) and (amount("佩佩") or amount("帕拉斯") or amount("凛御银灰") or
                          (adaptive and amount("华法琳"))):
        candidates.append("灵巧")
    if candidates:
        leader = max(candidates, key=lambda b: layers[b])
        if leader==M:
            earn("夏栎",all_power("夏栎"))
            earn("星源",2*all_power("星源"))
        else:
            layers[leader] += all_power("夏栎")+2*all_power("星源")
    for b in candidates:
        if b == M:
            earn("助力",boost)
            earn("镜匠",common-boost)
        else:
            layers[b] += common
    layers[H] += 0 if assist < 2 else 2*amount("罗比菈塔")*min(4,len(team))
    if active(I):
        layers[I] += 2*min(8, hires)*amount("可露希尔")
    if active(V):
        layers[V] += 2*amount("渡桥")
    if not active(M):
        return assist
    earn("安洁莉娜", min(rerolls,4)*amount("安洁莉娜"))
    if adaptive and amount("淬羽赫默"):
        bench = sum(max(0,sum(units(n,c))-len(team.get(n,()))) for n,c in own.items()
                    if n in MEMBERS[M] and c and n != CLOUD)
        earn("淬羽赫默",bench*amount("淬羽赫默"))
    if amount(CLOUD) or (adaptive and any(n in MEMBERS[M] and n not in LINKS for n in team)):
        # 左右上下四格分配给面向云迹的干员。每个辅助只作用一次。
        links = [(9*v,"帕拉斯") for v in team.get("帕拉斯",())] + [(2*v,"渡桥") for v in team.get("渡桥",())]
        if adaptive:
            links += [(v,"旅骨") for v in team.get("旅骨",())]
        for j,(amount_link,n) in enumerate(sorted(links,reverse=True)):
            if j >= 4*len(team.get(CLOUD,())) and not adaptive:
                break
            earn(n,amount_link)
            if j < 4*len(team.get(CLOUD,())):
                layers["灵巧"] += amount_link
        opportunities = cast_windows(r,cfg.get("doubleFrom",DOUBLE_FROM))
        # 无坐标的经济模拟假设云迹在 Mon3tr 八格内。不同银灰分别对准一人。
        m_pct = 30*max(team.get("Mon3tr",()),default=0)
        silver=sorted(team.get("凛御银灰",()),reverse=True)
        limit = 1+m_pct/100
        percents=[]
        casts_list = []
        intensity = cfg.get("intensity", 1.0)
        for i,v in enumerate(team.get(CLOUD,())):
            pct=m_pct+(75*silver[i] if i<len(silver) else 0)
            percents.append(pct)
            casts = sum(rng.random() < min(1, intensity*.94) for _ in range(opportunities))
            casts_list.append(casts)
            base = cap_gain(6*v,3*v*casts,pct)
            earn(CLOUD,base)
            layers["灵巧"] += base
        if adaptive and casts_list:
            # 只给身前一格的云迹计算。每名辅助只作用一次，不按全队开技次数相乘。
            for n in ("华法琳","阿米娅（医疗）"):
                for index,v in enumerate(team.get(n,())[:len(casts_list)]):
                    casts = casts_list[index]
                    pct=percents[index]
                    extra = cap_gain(7*v,casts*v,pct) if n=="华法琳" else min(casts,ceil(2*(1+pct/100)))*v
                    earn(n,extra)
                    layers["灵巧"] += extra
        # 佩佩背后为云迹，眩晕/睡眠触发次数由当轮接敌强度近似。
        for v in team.get("佩佩", ()):
            potential = (3 if r==15 else 9)*limit
            if adaptive:
                # 触发次数由交战估算，Mon3tr 只改变上限，不额外制造眩晕。
                potential = 3 if r==15 else 14 if r>=11 else 9
            events = round(potential*intensity*rng.uniform(.6,1.2))
            add = cap_gain(9*v,v*events,m_pct)
            earn("佩佩",add)
            if casts_list:
                layers["灵巧"] += add
        layers["灵巧"] += 9*amount("帕拉斯")
    if amount("遥"):
        earn("遥",min(12, round(r*rng.uniform(.35,1)))*amount("遥"))
    return assist

class Run:
    def __init__(self, pools, cfg, seed):
        self.pools, self.cfg = pools, cfg
        self.adaptive = not cfg.get("oldPolicy")
        self.gains = Counter()
        self.entry15 = None
        self.rng, self.triggers = Random(seed), Random(seed+9_987_013)
        self.fund_rng = Random(seed+20_037_151)
        self.next_fund, self.grants = 1, {}
        self.command_at, self.extra_cloud = None, 0
        self.up_at = self.lv = 1
        self.budgets = []
        self.own, self.layers = Counter(), Counter()
        self.members = {b: 0 for b in MEMBERS}
        self.claimed = self.free = self.tags = self.hires = 0
        self.cash = self.r = 0
        self.team = {}
        self.early_support = set()
        self.guarantee = False
        self.first = self.elite = self.seen = None
        self.hits, self.rows = {}, []
        self.offers = []
        if pools.left.get("镜匠"):
            self.own["镜匠"] = 1

    def prepare_budget(self, r, row):
        # 首轮 4 金购镜匠。只有付得起才先升Ⅱ级，剩余资金带入 R2。
        # R3 起固定开店资金，但绝不继承别的开局策略的指令收入。
        start = BASE["opening"]
        if r == 1:
            self.cash = start["initialIncome"] - self.own["镜匠"] * OPS["镜匠"]["price"]
        elif r == 2:
            self.cash += start["secondIncome"]
        else:
            self.cash = row[8]
        first_store_level = self.lv
        if self.pools.protocol == FUND and r <= start["switchAfter"] and r == self.next_fund:
            if self.cfg.get("replayFund"):
                gain = row[9]
                if not 1 <= gain <= 6:
                    raise ValueError("实战私募基金冷却或资金记录不一致")
            else:
                gain = self.fund_rng.randint(1,6)
            self.next_fund = r + gain
            self.grants[r] = gain
            self.cash += gain
        before = self.cash
        while self.lv < row[3]:
            price = max(0, self.pools.shop.rows[self.lv-1]["initialUpgradePrice"] - (r-self.up_at))
            if price > self.cash:
                break
            self.cash -= price
            self.up_at, self.lv = r, self.lv+1
        self.budgets.append((self.lv,before-self.cash,self.cash))
        return first_store_level

    def represented(self,n):
        # 晋升与复制产生的战力单独计数，只从卡池中扣掉买到或奖励获得的原卡。
        return self.own[n] + (self.extra_cloud if n == CLOUD else 0)

    def check(self, phase):
        for t in MILESTONES:
            if self.layers[M] >= t:
                self.hits.setdefault(t, (self.r,phase))
        if self.layers[I] >= 100:
            self.hits.setdefault("investor", (self.r,phase))
        self.guarantee |= self.layers[M] >= MILESTONES[0]

    def rebate(self):
        return rate(self.layers[M]) if self.members[M] >= 2 else 0.

    def vision(self):
        if self.members[V] >= 2:
            step = self.layers[V]//10
            self.cash += 2*(step-self.claimed)
            self.claimed = step

    def remove(self, n):
        self.own[n] -= 1
        if self.own[n] == 0:
            for b in self.members:
                self.members[b] -= int(n in MEMBERS[b])
        self.cash += 1

    def score(self, n):
        own = {CLOUD:self.represented(n)} if n == CLOUD and self.extra_cloud else self.own
        return priority(n, self.r, own, self.members, self.layers[M],
                        self.layers[I], self.layers[V], self.cash, adaptive=self.adaptive)

    def chase(self):
        if not self.adaptive or self.cfg.get("noReserve") or self.layers[M]<100:
            return ()
        return tuple(n for n in chase_targets(self.r,self.lv,self.layers[M],self.layers[I],self.members,self.own)
                     if self.own[n]<self.pools.left.get(n,0))

    def _cheap_pair(self, n, plain):
        return plain == 2 and fee(n, self.pools.shop.cards[n].price, self.layers[V]) <= 2

    def gain(self, n, depth=0, *, unused_reward=False):
        if not self.own[n]:
            for b in self.members:
                self.members[b] += int(n in MEMBERS[b])
        self.own[n] += 1
        self.hires += 1
        promoted = False
        if n == CLOUD:
            self.first = self.first or self.r
            if self.r < 14 and not self.command_at:
                if self.pools.protocol == PROMOTE and self.own[n] == 1:
                    self.extra_cloud, self.command_at, promoted = 2, self.r, True
                elif self.pools.protocol == COPY and self.own[n] == 3:
                    self.extra_cloud, self.command_at = 3, self.r
                    self.hires += 1
            if self.represented(n) >= 3:
                self.elite = self.elite or self.r
        mult = (3 if self.layers[I] >= 100 else 2) if self.members[I] >= 3 else 1
        if n == LOGOS:
            self.layers[V] += 5*mult
            self.layers["奥术"] += 10*mult
        if n == "黍":
            self.layers[V] += 4*mult
        if n == "锡人":
            self.layers[I] += 4*mult
        self.vision()
        if n == "伊桑":
            self.remove(n)
            # 仅估算投资人人数最多的情形。其他情况不假定能白拿投资人。
            if self.members[I] == max(self.members.values()) and depth < 6:
                candidates = [a for a in self.pools.upto[self.lv] if a in MEMBERS[I]
                              and self.own[a]+self.offers.count(a) < self.pools.left[a]]
                if candidates:
                    self.gain(self.rng.choice(sorted(set(candidates))), depth+1)
            return
        plain = units(n, self.represented(n))[1]
        # 先处理无用奖励，再判断是否溢出，避免为了卖奖励又多清一格。
        if unused_reward and plain and not self._cheap_pair(n, plain):
            self.remove(n)
            return
        if not promoted and not plain and depth < 6:
            reward = self.pools.draw(self.rng, self.own, min(6,self.lv+1),
                                     reward=True, held=self.offers)
            if reward:
                chosen = max(reward, key=self.score)
                self.gain(chosen, depth+1, unused_reward=self.score(chosen) <= 0)
        # 精锐不拆卖。过量卡优先卖掉可被替代的一张普通卡。
        if sum(self.own.values()) + self.extra_cloud > RULES["maxDeck"] + RULES["maxBoard"]:
            limit = RULES["maxBoard"] + RULES["maxDeck"]
            if sum(sum(units(k,self.represented(k))) for k,c in self.own.items() if c) > limit:
                options = [k for k,c in self.own.items() if c and units(k,self.represented(k))[1]]
                if options:
                    def keep(k):
                        if k in (CLOUD,"可露希尔",EYJA):
                            return 7
                        if self.own[k]>1:
                            regular = units(k, self.represented(k))[1]
                            if regular == 1:  # 已有精锐，额外一张普通牌
                                return 1
                            return 4 if self._cheap_pair(k, regular) else 3
                        if any(k in MEMBERS[b] and self.members[b]<=THRESHOLD[b] for b in (M,I,V)):
                            return 6
                        return 5 if k in self.team else 2
                    self.remove(min(options,key=keep))

    def store(self, level):
        # 自然店与手动刷新都抽一店，自动店不消耗已有免费额度。
        self.offers = self.pools.draw(self.rng, self.own, level, self.guarantee)
        if CLOUD in self.offers:
            self.seen = self.seen or self.r
        if not self.free and self.rng.random() < self.rebate():
            self.free = 1
        equipment = self.rng.choice(self.pools.gear[level])
        if equipment == "随身身份牌" and self.cash >= 4 and self.r <= 10:
            self.cash -= 1
            self.tags += 1
        while self.offers:
            pick, best, cost = None, 0, 0
            picks = self.chase()
            reserved = fee(picks[0],self.pools.shop.cards[picks[0]].price,self.layers[V]) if picks else 0
            for n in self.offers:
                price = fee(n, self.pools.shop.cards[n].price, self.layers[V])
                if price <= self.cash:
                    value = self.score(n)
                    if value and picks and save_for_roll(n,value,self.cash,price,self.free,self.layers[M],picks,reserved):
                        continue
                    if value > best:
                        pick, best, cost = n, value, price
            if not pick:
                break
            self.cash -= cost
            self.offers.remove(pick)
            self.gain(pick)
        if self.own[CLOUD] and self.tags:
            self.layers[M] += 3*self.tags
            self.gains["随身身份牌"] += 3*self.tags
            self.layers["灵巧"] += 3*self.tags
            self.tags = 0
        self.check("备战")

    def play(self):
        for r,row in ROWS.items():
            self.r = r
            first_store_level = self.prepare_budget(r, row)
            self.hires = rolls = 0
            if self.team.get(CLOUD) or (self.adaptive and any(n in MEMBERS[M] and n not in LINKS for n in self.team)):
                bonus = 3*sum(self.team.get("空弦", ()))
                back = 3*sum(self.team.get("青枳", ())) if self.adaptive else 0
                if self.members[M] >= 2:
                    self.layers[M] += bonus + back
                    self.gains["空弦"] += bonus
                    self.gains["青枳"] += back
                    if self.team.get(CLOUD):
                        self.layers["灵巧"] += bonus + back
                if self.members[V] >= 2:
                    self.layers[V] += bonus
                    self.vision()
            self.check("入店")
            opened = self.layers[M]
            if r == 15:
                self.entry15 = (opened,self.layers[I],self.members[M]>=2,self.free,self.cash)
                if sum(self.gains.values()) != opened:
                    raise AssertionError("进店前奇迹来源与总层数不符")
            if r > 1:
                self.store(first_store_level)
                # 真实操作时间、无法预知的买牌和战斗压力限制刷牌。本轮末不保留店面。
                cap = 20 if r < 14 else (64 if r == 14 else 67)
                while rolls < cap:
                    pay = 0 if self.free else shop.PAY
                    minimum = 2 if self.layers[V] >= 150 or self.lv == 1 else 3
                    if self.cash < minimum+pay:
                        break
                    self.cash -= pay
                    self.free = max(0, self.free-1)
                    self.store(self.lv)
                    rolls += 1
            self.team = (support_field(self.own,r,self.layers[M],self.layers[I],self.extra_cloud,self.hires)
                         if self.adaptive else field(self.own,r,self.layers[M],self.layers[I],self.extra_cloud))
            for name, deadline in EARLY_SUPPORT:
                if r == deadline and self.own[name]:
                    self.early_support.add(name)
            help_count = event_layers(self.team, self.own, self.members, self.layers, r,
                                      self.hires, rolls, self.triggers, self.cfg, self.gains if r<15 else None)
            self.vision()
            self.check("战斗末")
            self.rows.append((self.layers[M], self.layers[I], opened, rolls, help_count,
                              self.own[CLOUD], self.own["渡桥"], self.own["可露希尔"]))
        return self


def quantile(values, q):
    return sorted(values)[ceil(q*len(values))-1] if values else None


def group_stats(runs):
    n = len(runs)
    if not n:
        return {"n": 0}
    stats = []
    for r in range(1,16):
        rows = [a.rows[r-1] for a in runs]
        m,i,o,d,h,c,b,k = zip(*rows)
        avg = lambda v: round(sum(v)/n, 3)
        ratio = lambda v: round(sum(v)/n, 5)
        reached = lambda t: round(sum(v >= t for v in m)/n, 5)
        stats.append(dict(round=r, mean=avg(m), p25=quantile(m,.25), p50=quantile(m,.5),
                          p75=quantile(m,.75), investor=avg(i), opening=avg(o), rolls=avg(d),
                          assist2=ratio(x>=2 for x in h), assist3=ratio(x>=3 for x in h),
                          cloud=avg(c), bridge=avg(b), closure=avg(k),
                          investor100=ratio(x>=100 for x in i),
                          both=ratio(x>=CAP and y>=100 for x,y in zip(m,i)),
                          **{f"p{t}": reached(t) for t in MILESTONES}))
    first = {}
    for t in (*MILESTONES,"investor"):
        hit = Counter(a.hits[t][0] for a in runs if t in a.hits)
        cnt = sum(hit.values())
        start = Counter(next((r for r,v in enumerate(a.rows,1) if v[2]>=t),0)
                        for a in runs) if isinstance(t,int) else Counter()
        first[str(t)] = dict(reached=cnt, missed=n-cnt,
            conditionalMean=round(sum(k*v for k,v in hit.items())/cnt,2) if cnt else None,
            median=next((r for r in range(1,16) if sum(hit[k] for k in range(1,r+1))>=n/2),None),
            byRound=[hit[r] for r in range(1,16)],
            openingByRound=[start[r] for r in range(1,16)] if start else None)
    return dict(n=n, rounds=stats, first=first)


def study(task):
    title, cfg, trials, seed = task
    pools = Pools(cfg)
    groups = defaultdict(list)
    all_runs = []
    for j in range(trials):
        a = Run(pools,cfg,seed+j).play()
        a.team = a.own = a.rng = a.triggers = a.fund_rng = a.pools = None
        all_runs.append(a)
        when = a.first or 99
        seen = a.seen or 99
        groups["R4末商店已发云迹" if seen<=4 else "R4末未发云迹"].append(a)
        groups["R2–3拿云迹" if when<=3 else "R4–6拿云迹" if when<=6 else
               "R7起拿云迹" if when<99 else "未拿云迹"].append(a)
        groups["R9末已精锐云迹" if a.elite and a.elite<=9 else "R9末未精锐云迹"].append(a)
        groups["R7末已拿渡桥" if a.rows[6][6] else "R7末未拿渡桥"].append(a)
        groups["R11末已有可露希尔" if a.rows[10][7] else "R11末没有可露希尔"].append(a)
        groups["R8末助力至少2人" if a.rows[7][4] >= 2 else "R8末助力不足2人"].append(a)
        for name, deadline in EARLY_SUPPORT:
            if name in pools.left:
                mark = "持有" if name in a.early_support else "未持有"
                groups[f"R{deadline}末{mark}{name}"].append(a)
    quotes = {n: round(pools.shop.quote(n, level=2)["chance"],6)
              for n in (CLOUD,"复奏","星源","渡桥")}
    data = group_stats(all_runs)
    misses = [a for a in all_runs if a.entry15[0]<CAP]
    channels = Counter()
    for a in all_runs:
        channels.update(a.gains)
    data["entry15"] = dict(
        mean=round(sum(a.entry15[0] for a in all_runs)/trials,3),
        reached=trials-len(misses), missed=len(misses),
        startable=sum(m>=CAP and active and bool(free or cash) for m,i,active,free,cash in (a.entry15 for a in all_runs)),
        both=sum(a.entry15[0]>=CAP and a.entry15[1]>=100 for a in all_runs),
        deficitMedian=quantile([CAP-a.entry15[0] for a in misses],.5),
        within20=sum(a.entry15[0]>=CAP-20 for a in misses),
        lateCloud=sum(not a.elite or a.elite>9 for a in misses),
        noPepe=sum("佩佩" not in a.early_support for a in misses),
        sourceMeans={k:round(v/trials,4) for k,v in channels.most_common() if v},
        lateRolls=round(sum(sum(row[3] for row in a.rows[10:14]) for a in all_runs)/trials,3))
    used = [a.command_at for a in all_runs if a.command_at is not None]
    data.update(config=cfg, freshL2=quotes, groups={key:group_stats(rows) for key,rows in groups.items()},
                protocol=pools.protocol,
                meanFund=round(sum(sum(a.grants.values()) for a in all_runs)/trials,4),
                activations=sum(len(a.grants) for a in all_runs) if pools.protocol==FUND else len(used),
                medianUse=quantile(used,.5),
                meanBudget=[round(sum(a.budgets[i][2] for a in all_runs)/trials,3) for i in range(15)])
    return title,data

def experiment(trials, seed, scenarios, workers=1):
    if trials < 1 or workers < 1:
        raise ValueError("试验次数和进程数须为正")
    tasks = [(title,dict(cfg,protocol=require_opening(cfg)),trials,seed) for title,cfg in scenarios.items()]
    if workers == 1:
        results = dict(map(study, tasks))
    else:
        with ProcessPoolExecutor(max_workers=min(workers, len(tasks))) as executor:
            results = dict(executor.map(study, tasks))
    return dict(trialsPerScenario=trials, seed=seed, observed=BASE, results=results)


def export(data, dest):
    dest.mkdir(exist_ok=True, parents=True)
    def table(name, columns, rows):
        with (dest/name).open('w', encoding='utf-8-sig', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(columns)
            writer.writerows(rows)
    # 实机循环只读基线和匹配开局策略的小型汇总。
    packed = json.dumps(data, ensure_ascii=False, separators=(',',':'))
    (dest/"模拟结果.json").write_text(packed+'\n', encoding='utf8')
    # 实机只需要完全匹配的默认机制场景的少量统计量。
    reference = [dict(name=name, config=s["config"], n=s["n"],
                      rows=[[a[k] for k in ("mean","investor","p25","p75","p100","p200","p328")]
                            for a in s["rounds"]])
                 for name,s in data["results"].items()
                 if not s["config"].get("disableAssist") and not s["config"].get("replayFund")
                 and not s["config"].get("oldPolicy") and not s["config"].get("noReserve")
                 and s["config"].get("doubleFrom",DOUBLE_FROM)==DOUBLE_FROM
                 and s["config"].get("intensity",1) == 1]
    (dest/"同BP期望.json").write_text(json.dumps(reference, ensure_ascii=False, separators=(',',':'))+'\n', encoding='utf8')
    template = (Path(__file__).parent/"templates"/"奇迹图表.tpl").read_text(encoding="utf8")
    def chart_group(group):
        keys = ("mean","investor","p25","p75","p100","p200","p328","both")
        first = {k:dict(median=v["median"], reached=v["reached"])
                 for k,v in group["first"].items() if k != "investor"}
        first["328"]["openingByRound"] = group["first"]["328"]["openingByRound"]
        return dict(n=group["n"], first=first, rounds=[{k:row[k] for k in keys} for row in group["rounds"]])
    charts = {k:dict(**chart_group(s), config=s["config"],
                     groups={g:chart_group(group) for g,group in s["groups"].items()})
              for k,s in data["results"].items()}
    payload = json.dumps(dict(observed=data["observed"], results=charts), ensure_ascii=False, separators=(',',':'))
    (dest/"奇迹叠层对照.html").write_text(
        template.replace("__MIRACLE_DATA__", payload.replace("<", "\\u003c")), encoding="utf8")
    groups = [(name,group,s) for name,result in data["results"].items()
              for group,s in [("全部",result),*result["groups"].items()]]
    table("逐回合期望.csv",["场景","来牌分组","样本数","回合","奇迹均值","奇迹P25","奇迹中位","奇迹P75",
          "投资人均值","入店奇迹均值","平均手动刷新","助力至少2人占比","助力至少3人占比","持有云迹原卡均值",
          "持有渡桥原卡均值","持有可露希尔原卡均值","投资人达100比例","奇迹328且投资人100比例",
          "奇迹达100比例","奇迹达200比例","奇迹达328比例"],
          ([name,g,s["n"],*row.values()] for name,g,s in groups for row in s["rounds"]))
    table("首次达标.csv",["场景","来牌分组","样本数","指标","时点","未达标局数","全样本中位回合","已达成局平均回合",
                         *(f"首次在R{r}的局数" for r in ROWS)],
          ([name,g,s["n"],"投资人100" if k=="investor" else "奇迹"+k,t,
            s["n"]-sum(hist),next((i for i in ROWS if sum(hist[:i])*2>=s["n"]),None),
            round(sum(i*c for i,c in enumerate(hist,1))/sum(hist),2) if sum(hist) else None,*hist]
           for name,g,s in groups for k,stats in s["first"].items()
           for t,hist in [("本轮内",stats["byRound"]),("进商店时",stats["openingByRound"])] if hist is not None))
    table("实战与目标.csv",[*BASE["columns"],"说明"],
          ([*['–'.join(map(str,cell)) if isinstance(cell,list) else cell for cell in r],
            "策略、指令收入、升级支出和等级由 R2 反推" if r[0]==1 else ""] for r in BASE["rounds"]))
    table("开局策略.csv", ["场景","开局策略","样本数","场均指令次数","场均指令金","一次性指令使用中位轮",
          *(f"R{r}扣升级后平均预算" for r in ROWS)],
          ([name,s["protocol"],s["n"],s["activations"]/s["n"],s["meanFund"],s["medianUse"],*s["meanBudget"]]
           for name,s in data["results"].items()))
    channels = sorted({k for s in data["results"].values() for k in s["entry15"]["sourceMeans"]})
    table("R15入店拆分.csv",["场景","样本数","入店奇迹均值","已满328局数","已满328且可以启动刷新",
                           "奇迹328且投资人100局数","未满局数","未满组差值中位数","其中差1到20层",
                           "其中R9未精锐云迹","其中R11未持有佩佩","R11至14主动刷新均值",*channels],
          ([name,s["n"],a["mean"],a["reached"],a["startable"],a["both"],a["missed"],a["deficitMedian"],
            a["within20"],a["lateCloud"],a["noPepe"],a["lateRolls"],*(a["sourceMeans"].get(k,0) for k in channels)]
            for name,s in data["results"].items() for a in [s["entry15"]]))
    (dest/'奇迹叠层分析.md').write_text(report(data),encoding='utf8')


def report(data):
    results = data["results"]
    pct = lambda x: "<0.01%" if 0 < x < .0001 else f"{100*x:.2f}%"
    def label(stat):
        return '未过半' if stat["median"] is None else f'R{stat["median"]}'
    def line(name, s):
        v = s["rounds"]
        parts = [name, str(s["n"]),*(f'{v[r-1]["mean"]:.1f}' for r in (11,13,14)),
                 *(pct(v[r-1][k]) for r,k in [(11,"p100"),(13,"p200"),(14,"p328"),
                                             (14,"investor100"), (14,"both")]),
                 pct(sum(s["first"]["328"]["openingByRound"])/s["n"])]
        return '| '+' | '.join(parts)+' |'
    heading = ['| 场景或来牌时间 | 局数 | R11 奇迹 | R13 奇迹 | R14 奇迹 | R11 ≥100 | R13 ≥200 | R14 ≥328 | R14 投资人 ≥100 | R14 两项兼达 | R15 入店 ≥328 |',
               '|:---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    lines = ['# 奇迹路线 · 叠层与首次达标', '',
             f'每个场景 {data["trialsPerScenario"]:,} 次，随机种子 {data["seed"]}。所有概率都以能活到该轮、可按这局的资金与升级节奏运营为条件。未过线的试验也进入分母。', '',
             '**实战**　奇迹在 R11 进入休整时由 97 到 100，R13 休整结束由 195 到 208，R14 作战中由 323 越过 328。R15 才能带着满返刷率进店。投资人 R11–R13 作战末分别为 11、43、107。', '',
             '## 第 15 回合开店前', '',
             '在上一轮结束后结算空弦和青枳，再读取奇迹。这里尚未购买 R15 首店的牌，也没有算 R15 战斗。两项兼达同时要求投资人至少 100 层。未满组的缺口只在不足 328 层的样本中统计。', '',
             '| 场景 | 入店均值 | ≥328 | 两项兼达 | R11–14 平均手动刷新 | 未满局数 | 未满组差值中位 |',
             '|:---|---:|---:|---:|---:|---:|---:|']
    for name,s in results.items():
        a = s["entry15"]
        lines.append(f'| {name} | {a["mean"]:.1f} | {pct(a["reached"]/s["n"])} | {pct(a["both"]/s["n"])} | {a["lateRolls"]:.1f} | {a["missed"]} | {a["deficitMedian"] or "—"} |')
    lines.extend(['','对比「旧版对照」与「只改R5二次开技能」只改变技能机会。对比「不为高阶留钱」与「小贾斯汀·本局BP」只改变返刷后是否给关键牌保留资金。完整方案还调整了多张云迹、华法琳、青枳、佩佩、助力等干员的购买与上场顺序。', '',
             '每一局都核对过奇迹来源总和，详见 [R15 每种来源及未达标分组](R15入店拆分.csv)。未达标的不同原因可能重合。', '',
             '## 三种开局策略', '',
             '这局开局推断为小贾斯汀。R2 的生命为 23，私募基金剩余冷却 4。R1 收入 5 金由冷却反推，随后记录到 R6、9、10、13、14 分别获得 3、1、3、1、5 金。R10 的 17 金是开店额，买云迹后由 14 回到 17 的 3 金另计。R14 使用后改选御守之力。', '',
             '规则参照 [PRTS 策略报告](https://prts.wiki/w/卫戍协议·规程/PRTS盟约记录/策略报告)。小贾斯汀按冷却结束立刻领取，1–6 金假定等概率。复用实战指令组只复用入账时序，仍重抽商店。缪尔赛思默认晋升第一张普通云迹，夕默认复制首名精锐云迹，限 R13 前或当轮使用一次。后两组不领私募基金。', '',
             '两种一次性指令的目标是本次比较采用的假设。指令晋升暂不额外发放三选一，复制体及晋升不额外消耗原卡，复制装备的额外叠层未估算。两种指令均不增加奇迹的不同成员数。初始生命差异未用来估算存活率。', '',
             '| 场景 | 策略 | 场均指令次数 | 指令金均值 | 一次性指令使用中位 | R14 奇迹均值 | R15 入店 ≥328 |',
             '|:---|:---|---:|---:|---:|---:|---:|'])
    for name,s in results.items():
        when = f"R{s['medianUse']}" if s["medianUse"] else "—"
        entry = sum(s["first"]["328"]["openingByRound"])/s["n"]
        lines.append(f'| {name} | {s["protocol"]} | {s["activations"]/s["n"]:.3f} | {s["meanFund"]:.2f} | {when} | {s["rounds"][13]["mean"]:.1f} | {pct(entry)} |')
    lines.extend(['', '## 不同 BP 和触发条件', '',
             '层数列取作战末平均值。达标率为截至该轮的累计概率。两项兼达要求奇迹 ≥328 且投资人 ≥100，未进一步要求胜利或抽齐输出干员。', '',*heading])
    for name,s in results.items():
        lines.append(line(name,s))
    lines.extend(['','## 何时能开始用返刷', '',
                  '中位数用全部样本计算，没有一半的样本达标时标为未过半。已达成均值仅统计 15 回合内达到该线的样本，不能代表整组。进入商店时已达标，才可以在该次休整从一开始就享受相应返刷率。', '',
                  '| 场景 | 门槛 | 首达中位 | 已达成均值 | 截至 R15 达标 | 首次进店已达到的中位 |',
                  '|:---|---:|---:|---:|---:|---:|'])
    for name,s in results.items():
        for key in MILESTONES:
            b = s['first'][str(key)]
            hist = b["openingByRound"]
            first = next((f'R{r}' for r in ROWS if sum(hist[:r])*2>=s["n"]),'未过半')
            mean = b['conditionalMean'] if b['conditionalMean'] is not None else '—'
            lines.append(f'| {name} | {key} | {label(b)} | {mean} | {pct(b["reached"]/s["n"])} | {first} |')
    for name in list(results)[:2]:
        s = results[name]
        lines.extend(['',f'## {name} · 发牌与实际持有','',
                      '分组用该场景内的自然抽取结果。发到与买入分开统计，买入组也含免费招募。不同分组之间有交叉，每种条件只和它的对照组比较。来得早还可能伴随其他好牌，因此组间差值不能全部归因于一张牌。','',*heading])
        for group,g in sorted(s['groups'].items()):
            lines.append(line(group,g))
    lines.extend(['','## 每轮参考线','',
        '基于这一场联机通关记录给出目标。层数取作战末，等级取准备结束。目标带是运营建议，P25–P75 才是模拟分布的中间一半。第一轮等级按下一轮的商店反推。', '',
        '| 回合 | 奇迹实战 | 奇迹目标 | 投资人实战 | 投资人目标 | 等级实战 | 等级目标 | 首个场景奇迹均值 | P25–P75 | 投资人均值 |',
        '|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|'])
    def band(bounds):
        return str(bounds[0]) if bounds[0]==bounds[1] else '–'.join(str(x) for x in bounds)
    for r,m,i,l,mb,ib,lb,*_ in BASE["rounds"]:
        a = next(iter(results.values()))["rounds"][r-1]
        lines.append(f'| {r} | {m} | {band(mb)} | {i} | {band(ib)} | {l} | {band(lb)} | {a["mean"]:.1f} | {a["p25"]}–{a["p75"]} | {a["investor"]:.1f} |')
    lines.extend(['','## 卡池与解释边界','',
                   '本局灰标包括 '+ '、'.join(BASE["bans"])+'。灰标只影响进入卡池的干员，能否点亮取决于在场或整备区的不同成员。所谓助力开放使用坚守替换灰标助力，另一个场景再用精准替换灰标奇迹。云迹禁用通过灵巧替换不屈实现。关被动场景保留相同卡池和个人特质，只去掉助力每轮的全体加层。','',
                   '| 场景 | Ⅱ级单店云迹 | Ⅱ级单店星源 | Ⅱ级单店渡桥 | R8 助力至少两人 |',
                   '|:---|---:|---:|---:|---:|'])
    for name,s in results.items():
        q = s["freshL2"]
        lines.append(f'| {name} | {pct(q[CLOUD])} | {pct(q["星源"])} | {pct(q["渡桥"])} | {pct(s["rounds"][7]["assist2"])} |')
    lines.extend(['','单店概率在本方尚未拿牌、无保底时按剩余原卡计算。队友占用按场景固定。未假设已知完整自编阵容。商店内不放回，未买返池，精锐仍占原副本，晋级三选一另抽。助力按上场的不同成员计数，两人每轮加 2 层，三人及以上加 4 层。','',
        '假设首轮 4 金买镜匠，第 2 轮基础收入 5 金并带入首轮结余。按实战目标等级及实际持有资金逐级扣费，升级价随停留回合递减。R3 起以记录的开店资金作为共同起点并另算本轮指令，不滚存模拟余额。免费刷新次数可以保留。默认按 8 个部署位择优，R2–13 每轮最多 20 刷，最后两轮上限为本局可辨的 64 和 67。详见 [开局策略和逐轮预算](开局策略.csv)。','',
        '默认云迹 R1–4 每轮有一次机会，R5–10 拖住敌人或出怪较慢时两次，R11–14 三次，R15 一次。每次按 94% 成功率独立试算。第三次开技能能否继续叠层取决于上限。华法琳只按身前一名云迹的实际技能次数加层，青枳、空弦按上一轮上阵情况在下轮入店前结算。', '',
        '默认佩佩的可触发事件数以 R11–14 每轮 14 次、其他常规轮 9 次、R15 为 3 次估计，并乘 0.6–1.2 的随机系数。Mon3tr 只抬上限。旧版对照和只改技能组保留先前的佩佩估计。少触发与多触发将技能成功率、佩佩触发强度分别乘以 0.8 或 1.2，仍受上限约束。', '',
        '每轮至多上场八人，同一阵容从休整结束用到下次进入休整。预留四向相邻空间，但没有逐格搜索地形、追踪真实可控敌人、逐帧结算或穷举所有装备和辅助特质。R3 后的逐轮资金及付费能力也受样本限制。', '',
        '详见 [交互对照](奇迹叠层对照.html)、[逐轮期望](逐回合期望.csv)、[首次达标局数](首次达标.csv)、[实战与目标](实战与目标.csv)、[原始统计](模拟结果.json) 和 [运行说明](../../文档/分层推演.md)。',''])
    return '\n'.join(lines)


def main():
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("--trials",type=int,default=10000)
    cmd.add_argument("--seed",type=int,default=SEED)
    cmd.add_argument("--jobs",type=int,default=1)
    cmd.add_argument("--out",type=Path,default=DEFAULT)
    cmd.add_argument("--scenarios",type=Path,help="自定义场景名到参数的 JSON 对象")
    args = cmd.parse_args()
    scenarios = json.loads(args.scenarios.read_bytes()) if args.scenarios else default_scenarios()
    if not scenarios:
        cmd.error("场景不能为空")
    try:
        data = experiment(args.trials,args.seed,scenarios,args.jobs)
    except ValueError as exc:
        cmd.error(str(exc))
    export(data,args.out)
    for name,s in data["results"].items():
        print(name, " ".join(f'R{r}≥{t} {s["rounds"][r-1]["p"+str(t)]:.1%}'
                            for r,t in zip((11,13,14), MILESTONES)))


if __name__ == "__main__":
    main()
