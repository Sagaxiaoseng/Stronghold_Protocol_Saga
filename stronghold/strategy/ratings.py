"""干员基础分、当前局面分和买下一张的边际价值。只依赖本地规则。"""
from stronghold.paths import CALIBRATION as CALIBRATION_DIR
import argparse
from collections import Counter
import csv
from functools import lru_cache
import json
from pathlib import Path

from stronghold.core.board import RULES, OPS, TILES, DIRECTIONS, Board, shop
from stronghold.strategy.operator_traits import DATA, BONDS, CORE, REFERENCE, affiliations, estimate, extra_bond
from stronghold.strategy.team_routes import partnerships, with_plan, route_bonus
from stronghold.strategy.stack_plan import AGILITY, early_agility, second_archer, legal as legal_slot
from stronghold.strategy import courtyard, victoria
from stronghold.strategy.roster_value import intentions, adjust_trial, lineup_profile
from stronghold.combat.combat_rules import frenzy
from stronghold.strategy import yu
from stronghold.strategy.lineup_value import output_factor, layered_power, orb_reward, warfarin_value, hire_outlook, agility_sources
from stronghold.market.market_guards import five_window, INVESTORS
from stronghold.market.lee_income import lee_value
from stronghold.market.investor_value import score_investor
from stronghold.market.yan_trade import yan_line
from stronghold.strategy.operator_traits import member_bonds, HIRES, CAP_SOURCES
from stronghold.strategy.opening_roster import SKIP

CALIBRATION = CALIBRATION_DIR/"对战战力.json"
MATCHUPS = json.loads(CALIBRATION.read_bytes()) if CALIBRATION.exists() else {}
from stronghold.strategy.bond_goals import BondGoals, TUNING, tier_weight

BASE_WEIGHTS = (45,30,25)
DECK = {b for b,v in BONDS.items() if v["condition"]=="BOARD_AND_DECK"}
THRESHOLDS = {b:tuple(int(e.split("人")[0]) for e in x["effects"]
                       if e.split("人")[0].isdigit() and "人｜" in e)
              or (x["activeCount"],) for b,x in BONDS.items()}
THRESHOLDS["绝技"] = (2,5)
ARTS = {"术战者","本源术师","削弱者","凝滞师","护佑者"}
AREA = {"投掷手","炮手","扩散术师","链术师","强攻手","散射手","收割者","撼地者","阵法术师","伏击客","轰击术师"}
# 只给确认过的携带技能设粗略爆发系数。其余技能按窗口占比估算。
BURST = {"赤霄·天喟":2.6,"火山":2.3,"饱和复仇":2.0,"泼墨淋漓":1.45,
         "晨曦信标":1.1,"日冕重烈":1.6,"时光震荡":1.2,"探前路":1.0}
REF_TEAM = [{"name":n} for n in ("云迹","夕","霍尔海雅","仇白")]
NEUTRAL = dict(air=0,armor=0,resist=0,crowd=0,boss=False,fast=0,light=0,lowRes=0)
EQUIPMENT = {"承曦格雷伊","车尔尼","凯瑟琳","卡涅利安","耶拉","奥尔佳","诗怀雅"}
ADJACENT = {"华法琳","空弦","青枳","佩佩","阿米娅（医疗）","渡桥","旅骨","帕拉斯","塞雷娅","铃兰"}
DIMENSIONS = ("combat","stack","bond")


def clamp(x):
    return round(max(0,min(100,x)),1)


def weighted(values, weights):
    return clamp(sum(v*w for v,w in zip(values,weights))/100)


def enemy_mix(options, profile, r):
    """用候选波次的条件分布。每个分支先按数量计算占比，再按波次概率合并。"""
    mix = Counter()
    for probability,_,wave,actions in options:
        total = sum(a[1] for a in actions) or 1
        mix["crowd"] += probability*min(1,max(0,total-8)/20)
        for key,count,*_ in actions:
            e = profile(key,wave)
            portion = probability*count/total
            mix["air"] += portion*bool(e["fly"])
            mix["light"] += portion*max(0,1-e["def"]/400)
            mix["armor"] += portion*min(1,max(0,e["def"]-350)/500)
            mix["resist"] += portion*min(1,max(0,e["res"]-20)/40)
            mix["lowRes"] += portion*max(0,1-e["res"]/30)
            mix["fast"] += portion*min(1,max(0,e["speed"]-1)/1.2)
    return {**{k:round(mix[k],3) for k in NEUTRAL},"boss":r>=14}


@lru_cache(maxsize=None)
def role(n,elite):
    unit = DATA[n]["unit"]
    p = unit["elite" if elite else "normal"]
    job,branch = unit["profession"],unit["branch"]
    heal = job=="医疗" and branch!="咒愈师"
    ground = unit["position"]=="近战"
    block = p["blockCnt"] if ground else 0
    # 炮手（陨星、W 等）和攻城手的普攻能对空。投掷手个别技能的对空另算。
    air = ((not ground and not heal and branch not in ("吟游者","投掷手"))
           or branch in ("领主","哨戒铁卫","战术家","巡空者"))
    arts = job=="术师" or branch in ARTS or (job=="辅助" and not ground) or branch=="咒愈师"
    radius = len(RULES["ranges"][unit["rangeIds"][int(elite)]])
    sk = unit.get("skill") or {}
    period = p["baseAttackTime"]*100/max(1,p["attackSpeed"])
    return p,job,branch,heal,block,air,arts,radius,sk,period


# 这些锚点来自实战反馈。面板之外的技能强度无法靠攻速和阻挡数还原。
POWER_ANCHORS = {"镜匠":100}
# 三金悬赏是少叠层时的对照。第 5 回合起停止低本抢牌加分和单卡对照展示。
EARLY_END = 4
EARLY = {"镜匠","拉普兰德"}
OPENING = ("镜匠","拉普兰德","卡达","陨星")


def opening_score(score,priority):
    """只调前两回合的首张购买档位，档内保留局面分的顺序。"""
    if priority:
        return clamp(88+.12*score)
    return clamp(80+.375*(score-80)) if score>80 else score

LATE = {"圣聆初雪","Mon3tr","艾雅法拉","赤刃明霄陈"}


@lru_cache(maxsize=None)
def panel_score(n,elite=False):
    """优先采用三金悬赏测试结果。离线重建前可用裸面板兜底。"""
    p,job,branch,heal,block,air,arts,radius,sk,period = role(n,elite)
    if n in POWER_ANCHORS:
        return clamp(POWER_ANCHORS[n]+(7 if elite else 0))
    if n in MATCHUPS:
        return MATCHUPS[n][int(elite)]["power"]
    rate = p["atk"]/period
    if heal:
        return clamp(25+.18*rate+.005*p["maxHp"]+10*(branch in ("群愈师","链愈师")))
    rate *= {"剑豪":2,"投掷手":1.5,"回环射手":.72}.get(branch,1)
    if branch in ("吟游者","执旗手","工匠"):
        rate *= .65
    attack = 15+min(62,rate*.103)+min(8,radius*.55)+6*(branch in AREA)
    if block:
        tank = p["maxHp"]*.012+p["def"]*.045+block*6
        attack = max(.8*attack+.2*tank, .8*tank+.2*attack if block>=2 else 0)
    return clamp(attack)


def battle(n,elite,seconds,env,active,layers,shortage,*,bonds=None,agile=False):
    p,job,branch,heal,block,air,arts,radius,sk,period = role(n,elite)
    tags = []
    bonds = bonds or affiliations(n)
    weakness = n in ("水灯心","山","杰克","伺夜")
    damage = p["atk"]/period
    score = panel_score(n,elite)
    if n==yu.YU:
        score+=yu.vigor(elite,seconds,env)
        tags.append("三挡，阻挡时庇护、法伤和灼燃，二技能聚怪并加两挡")
    power = BURST.get(sk.get("name"),.58)
    if branch in AREA:
        score += 12*env["crowd"]
    multiplier=output_factor(n,elite,active,layers,seconds,bonds,agile)
    if "协防干员" in bonds and "协防干员" in active:
        score += 10 if elite else 6
    if n=="艾雅法拉":
        score += min(26,sum(layers.get(b,0) for b in ("莱塔尼亚","奥术") if b in active)*(.20 if elite else .10))
    if n=="逻各斯":
        score += min(26,(layers.get("奥术",0)+layers.get("远见",0))*(.14 if elite else .07))
    if not heal:
        if env.get("light",0) and not block and not arts and n in MATCHUPS:
            stats=MATCHUPS[n][int(elite)]
            score+=env["light"]*(clamp(stats["lightDps"]/5)-score)*.80
        if not weakness:
            score += env["armor"]*(11 if arts else -16)
            if arts:
                score += 10*env["lowRes"]
            score += env["resist"]*(-13 if arts else 5)
        if env["armor"]>.45:
            tags.append("高防适配" if arts or weakness else "物理受高防压制")
        score += env["air"]*(16 if air else (-14 if block>=2 else -34))
        if branch=="速射手" and air:
            score+=env["air"]*25
            if env["air"]>.25:
                tags.append("优先攻击空中单位")
        if env["air"]>.25:
            tags.append("对空" if air else "对空受限")
        if env["crowd"]>.4 and branch in AREA:
            tags.append("密集波次群攻")
        if env["boss"]:
            score += (9 if power>=1.5 else 0) + min(8,(damage-400)/65)
        if block>=2 and env["air"]<.75 and shortage["front"]:
            score += 18+5*env["fast"]
            tags.append("补前排")
        if shortage["air"] and air and env["air"]>.1:
            score += 12
            tags.append("补对空")
    elif shortage["heal"]:
        score += 19
        tags.append("缺治疗")
    if env.get("late",False):
        score=layered_power(score,multiplier)
    elif multiplier>1:
        score+=20*(multiplier-1)
    return clamp(score),tags


def affinity(n):
    return clamp(sum((36 if b in DECK else 30 if b in CORE else 23)
                     for b in affiliations(n)))


def layer_score(v,active,layers):
    def value(b):
        if b=="奇迹" and layers.get(b,0)>=328:
            return .12
        return 1 if b in active else .20
    total = sum(a*value(b) for b,a in v["acquire"].items())*.65
    total += sum(a*value(b) for b,a in v["gain"].items())
    total += .5*v["support"]
    return clamp(110*total/(total+7))


@lru_cache(maxsize=None)
def base(n,elite=False):
    fight = panel_score(n,elite)
    v = estimate(n,elite,BONDS,REFERENCE,REF_TEAM,reference=True)
    stack = clamp(layer_score(v,BONDS,{})+AGILITY.get(n,0))
    scores = (fight,stack,affinity(n))
    return dict(zip(DIMENSIONS,scores),score=weighted(scores,BASE_WEIGHTS),phase=v["phase"])


def counts(roster):
    """对同名干员去重。绝技只统计在场精锐，调和只增加核心盟约人数。"""
    names, field, elites = set(),set(),0
    for u in roster:
        names.add(u["name"])
        if u.get("pos") or u.get("deploy"):
            field.add(u["name"])
            elites += int(bool(u.get("elite")))
    raw = Counter(b for n in names for b in affiliations(n) if n in field or b in DECK)
    raw.update(b for n,b in {(u["name"],extra_bond(u)) for u in roster
                            if (u.get("equipment") or u.get("extraBond"))
                            and (u.get("pos") or u.get("deploy") or extra_bond(u) in DECK)}
               if b and b not in affiliations(n))
    raw["绝技"] = elites
    if raw["调和"]:
        raw.update(CORE)
    return raw


def activated(raw):
    return {b:k for b,k in raw.items() if b in BONDS and k>=THRESHOLDS[b][0]
            and (b!="独行" or k==1)}


def stage(b,k):
    # 仅用于取舍档位。实际人数、战斗面板、已激活效果仍由 counts/activated 给出。
    if b=="炎":
        return int(k>=THRESHOLDS[b][0])
    if b=="独行":
        return int(k==1)
    return sum(k>=v for v in THRESHOLDS[b])


def reserve_members(q,bond,top):
    """按实际可换入的不同名字算下一档，整备人选不提前计入战斗。"""
    harmony=int(bond in CORE and q.raw["调和"]>0)
    if q.active.get(bond,0)>=top or q.limit<top-harmony:
        return ()
    # 每个盟约名字至少留一人，优先保留固定的那张。其他人可提供换位格。
    held=set()
    swaps=[]
    taken={tuple(u["pos"]) for u in q.field if u.get("pos")}
    for u in sorted(q.field,key=lambda u:not (u.get("keep") or u.get("fixed"))):
        if bond in member_bonds(u) and u["name"] not in held:
            held.add(u["name"])
        elif harmony and "调和" in member_bonds(u):
            continue
        elif not (u.get("keep") or u.get("fixed")):
            swaps.append(tuple(u["pos"]) if u.get("pos") else None)
    need=top-len(held)-harmony
    free=q.limit-len(q.field)
    bench={u["name"]:u for u in q.bench if u["name"] not in held and bond in member_bonds(u)
           and not u.get("benchOnly") and not u.get("unavailable")}
    if need<=0 or min(len(bench),free+len(swaps))<need:
        return ()
    if not q.board:
        return tuple(sorted(bench)[:need])
    slots=[(p,False) for p in swaps]
    if free>0:
        slots.extend((p,True) for p in q.board.grid if p not in taken)
    def fit(names,remaining,room,count):
        for idx,n in enumerate(names):
            for i,(p,empty) in enumerate(remaining):
                if (empty and room<=0) or (p and not legal_slot(q,n,p)):
                    continue
                if count==1:
                    return (n,)
                rest=fit(names[idx+1:],remaining[:i]+remaining[i+1:],room-int(empty),count-1)
                if rest:
                    return (n,*rest)
        return ()
    return fit(sorted(bench),slots,free,need)


def weights(r,danger,safe):
    if r>=14:
        return (72,8,20)
    if danger:
        return (65,12,23)
    return (34,39,27) if safe else (47,28,25)

class Ratings:
    """同一张备战快照共用一次，计算再买一张的价值，不改动阵容。"""
    thresholds,core=THRESHOLDS,CORE
    def __init__(self,s,combat,*,tuning=TUNING):
        s = with_plan(s)
        self.s = s
        self.routes = s.get("_routes")
        self.env = {**NEUTRAL,"boss":s["round"]>=14,**combat.get("enemyMix",{}),"late":s["round"]>EARLY_END}
        self.danger = combat["verdict"]=="高危" or s["life"]<=3
        self.weights = weights(s["round"],self.danger,combat["verdict"]=="宽裕")
        self.layers = s.get("layers",{})
        self.roster = s["roster"]
        self.field = [u for u in self.roster if u.get("pos") or u.get("deploy")]
        self.bench = [u for u in self.roster if u not in self.field]
        self.raw = counts(self.roster)
        self.active = s.get("active",activated(self.raw))
        self.before = self.raw.copy()
        self.before.update({b:max(0,k-self.raw[b]) for b,k in self.active.items()})
        self.focus = BondGoals(s,self.before,self.active,THRESHOLDS,self.danger,combat["verdict"],tuning)
        self.primary_goals,self.secondary_goals,self.route_seek=intentions(self)
        self.plain = Counter(u["name"] for u in self.roster if not u.get("elite"))
        self.held = Counter(u["name"] for u in self.roster)
        self.five=None
        if not self.danger and s["level"]==5 and 9<=s["round"]<15:
            from stronghold.strategy.miracle import market
            pairs=[n for n,k in self.plain.items() if k==(DATA[n].get("upgradeCopies") or 3)-1]
            self.five=five_window(s,market(dict(s,active=self.active,layers=self.layers)),pairs)
        self.solo = {n for n in self.held if "独行" in affiliations(n)}
        self.limit = s.get("maxBoard",RULES["maxBoard"])
        self.victoria=victoria.snapshot(self) if victoria.enabled(s) else None
        self.board = Board(s["map"],s.get("closed",[]),s.get("opened",[])) if s.get("map") in TILES else None
        self.reserves={}
        candidates={b for u in self.bench for b in member_bonds(u)
                    if b in THRESHOLDS and b not in DECK and b not in ("独行","绝技","调和")}
        for b in sorted(candidates):
            next_at=next((v for v in THRESHOLDS[b] if v>self.before[b]),None)
            if next_at and not (b=="炎" and next_at>=6):
                ready=reserve_members(self,b,next_at)
                if ready:
                    self.reserves[b]=ready
        self.precisionReserves=self.reserves.get("精准",())
        self.cache = {}
        occupied = Counter(u["pos"][1] for u in self.field if u.get("pos"))
        frontline = 0
        healers = aerial = 0
        for u in self.field:
            _,_,_,heal,block,air,*_ = role(u["name"],u.get("elite",False))
            healers += heal
            frontline += block>=2
            aerial += air
        self.unguarded = combat.get("coverage",{}).get("unguarded") or ()
        # 空中血量占绝大多数时，两人留在蓝门仍需一人覆盖前段。和排阵的纯空波要求一致。
        air_needed = 3 if self.env["air"] >= .75 else 2
        self.shortage = dict(front=bool(self.unguarded) or
                            frontline<2 and s["round"]<14 or "前排承压" in combat.get("flags",()),
                            heal=not healers,air=aerial<air_needed)
        count = max(1,len(self.field))
        # 未知的技能窗口和击杀数只作场景估算，用户给出的局面数据优先。
        r = s["round"]
        seconds = s.get("waveSeconds")
        if seconds is None:
            seconds = 100 if r>=14 else 65 if r>=5 and (s.get("slowWave") or combat["verdict"]=="宽裕") else 42
        self.ctx = dict(level=s["level"],round=r,layers=self.layers,investor=self.layers.get("投资人",0),
                        warfarins=[a for a in self.field if a["name"]=="华法琳"],
                        capSources=[a for a in self.field if a["name"] in CAP_SOURCES],
                        waveSeconds=seconds,allies=count,bench=self.bench,benchSize=len(self.bench),
                        hires=(s.get("hires") or 0)+1,rolls=0,spent=0,
                        rowCount=min(7,max(occupied.values(),default=0)+1),ursus=self.raw["乌萨斯"],
                        equipped=sum(bool(u.get("equipment")) for u in self.field),
                        saleTotal=len(self.field),
                        victoriaTiers=len({DATA[u["name"]].get("tier") for u in self.field
                                           if "维多利亚" in affiliations(u["name"])}),
                        kills=1+round(2*self.env["crowd"]),nearKills=2+round(6*self.env["crowd"]))
        # 伺夜要本人补刀。佩佩的购牌阶段只给保守机会值，落位时再检查窗口。
        self.ctx["siracusaKills"]=0 if self.env["boss"] else 1
        for k,v in (s.get("events") or {}).items():
            if k in ("siracusaKills","rolls","spent","nearKills","kills","freezes","falls","bursts","nearDeploys",
                     "fears","deploys","rowCount","equipped","stuns","survivors","temporary","hornUses"):
                self.ctx[k] = shop.whole(v,k)
        if "kills" in (s.get("events") or {}) and "siracusaKills" not in s["events"]:
            self.ctx["siracusaKills"]=min(self.ctx["siracusaKills"],self.ctx["kills"])
        self.ctx["deploysByUid"]=(s.get("events") or {}).get("deploysByUid",{})
        flags=combat.get("flags",())
        self.front_pressure="前排承压" in flags
        self.heal_pressure=self.front_pressure or any("缺治疗" in f for f in flags)
        # 折射波也会拖长接敌。只在整队确实无奶且没有现成替补时计入缺口。
        self.exposed_wave = (courtyard.enabled(s) and 5 <= r <= 13
                             and combat["verdict"] != "宽裕" and not healers
                             and (self.danger or any("折射" in f for f in flags))
                             and not any(role(u["name"],bool(u.get("elite")))[3] for u in self.bench
                                         if not (u.get("benchOnly") or u.get("unavailable"))))
        self.healers = healers
        self.frontline = frontline
        self.aerial = aerial
        if self.focus.on:
            self.ctx["focusNeed"] = self.focus.need
            self.ctx["focusWeight"] = self.focus.weights
        self.hold = {id(u):self.current(u) for u in self.roster}
        self.court = courtyard.snapshot(self) if courtyard.enabled(s) else None
        self.stack_core = None
        if not self.danger and r<14 and self.held["华法琳"]:
            # 优先保住在场、能开出更多有效层的那一张。重复同档仍可替换。
            best=max((u for u in self.roster if u["name"]=="华法琳"),
                     key=lambda u:(u in self.field,sum(self.hold[id(u)]["layers"]["gain"].values()),
                                   bool(u.get("elite"))))
            self.stack_core=best
            self.hold[id(best)]["stackCore"]=True

    def scenarios(self,n,merge):
        matching = [u for u in self.roster if u["name"]==n and not u.get("elite")]
        others = [u for u in self.roster if not merge or u not in matching]
        field = [u for u in self.field if not merge or u not in matching]
        occupied={tuple(a["pos"]) for a in field if a.get("pos")}
        space=len(field)<self.limit and (not self.board or any(
            p not in occupied and legal_slot(self,n,p) for p in self.board.grid))
        if space and self.before["炎"]>=5 and self.projected(n,merge,False,others)[0].get("炎",0)>=6:
            space=False
        if space:
            yield False,None,others,field
        else:
            for old in field:
                if old["name"]==n or old.get("keep") or old.get("fixed"):
                    continue
                if self.board and old.get("pos") and n in OPS and not legal_slot(self,n,tuple(old["pos"])):
                    continue
                # 换下的干员留在整备区，奇迹、投资人、远见仍计人数。
                reserve = dict(old,pos=None,deploy=False)
                rest=[reserve if u is old else u for u in others]
                if self.before["炎"]>=5 and self.projected(n,merge,False,rest)[0].get("炎",0)>=6:
                    continue
                yield False,old,rest,[u for u in field if u is not old]
        if not merge or not any(u in self.field for u in matching) or not space:
            yield True,None,others,field

    def projected(self,n,elite,bench,others):
        raw = counts([*others,dict(name=n,elite=elite,deploy=not bench)])
        after = self.before.copy()
        for b in set(self.raw)|set(raw):
            after[b] += raw[b]-self.raw[b]
        # 保留界面已识别到的转职和激活人数，不把已有层数当成人数。
        active = dict(self.active)
        gain,lost = [],[]
        near = 0
        for b in sorted(after):
            if after[b]==self.before[b]:
                continue
            was,now = stage(b,self.before[b]),stage(b,after[b])
            if now:
                active[b] = after[b]
            else:
                active.pop(b,None)
            if now>was:
                gain.append(b)
            elif now<was:
                lost.append(b)
            elif not now and after[b]+1==THRESHOLDS[b][0]:
                near += 1
        return active,gain,lost,near

    def neighbors(self,n,field,pos=None,facing=None,*,elite=False):
        if n not in ADJACENT:
            return field
        if pos and facing:
            dx,dy = DIRECTIONS[facing]
            sign = -1 if n in ("青枳","佩佩") else 1
            x,y = pos
            reach=2 if n=="铃兰" and elite else 1
            cells=[(x+i*sign*dx,y+i*sign*dy) for i in range(1,reach+1)]
            return [u for cell in cells for u in field if tuple(u.get("pos") or ())==cell]
        filled = {tuple(u["pos"]) for u in field if u.get("pos")}
        def legal(x,y):
            if pos:
                return tuple(pos)==(x,y)
            return not self.board or ((x,y) not in filled and self.board.legal({"name":n},(x,y)))
        return [u for u in field if u.get("pos") and
                any(legal(u["pos"][0]+dx,u["pos"][1]+dy) for dx,dy in DIRECTIONS.values())]

    def warfarin_partners(self,field,partners,elite,source=None,*,active=None,ctx=None):
        """先锁明确的朝向，再依顺序给未定朝向的同档华法琳分配不同目标。"""
        if not partners:
            return partners
        srcs=[a for a in field if a["name"]=="华法琳" and bool(a.get("elite"))==bool(elite)]
        used=set()
        for a in sorted(srcs,key=lambda u:not bool(u.get("pos") and u.get("facing"))):
            if a is source:
                break
            if a.get("pos") and a.get("facing"):
                dx,dy=DIRECTIONS[a["facing"]]
                used.add((a["pos"][0]+dx,a["pos"][1]+dy))
                continue
            adjacent=self.neighbors("华法琳",[u for u in field if u is not a],a.get("pos"))
            options=[u for u in adjacent if tuple(u["pos"]) not in used]
            if options:
                v=estimate("华法琳",elite,self.active if active is None else active,ctx or self.ctx,options)
                for u in options:
                    if u["name"]==v["link"]:
                        used.add(tuple(u["pos"]))
                        break
        return [a for a in partners if tuple(a.get("pos") or ()) not in used]

    def in_aura(self,pos,active,field):
        return any(agility_sources(pos,active,self.layers,field))

    def trial(self,n,merge,bench,old,others,field,*,swap=None,spot=None):
        active,gain,lost,near = self.projected(n,merge,bench,others)
        projected_gain=gain
        # 主线叠层核心本身能把换两人减为换一人，仍应比较含储备搭档的完整放法。
        covered=[b for b in gain if b in self.reserves and not (swap and n in self.route_seek)]
        gain=[b for b in gain if b not in covered]
        ctx = self.ctx
        if n=="罗比菈塔" and "rowCount" not in (self.s.get("events") or {}):
            rows = Counter(u["pos"][1] for u in field if u.get("pos"))
            ctx = dict(ctx,rowCount=1+(rows[old["pos"][1]] if old and old.get("pos")
                                       else min(6,max(rows.values(),default=0))))
        spot=spot or (old.get("pos") if old else None)
        if n in CAP_SOURCES or ctx["capSources"] or swap:
            ctx=dict(ctx,sourcePos=spot,capSources=[a for a in field if a["name"] in CAP_SOURCES])
            if n in CAP_SOURCES and not spot and not bench:
                ctx["capPlaces"]=[p for p in self.board.grid if self.board.legal({"name":n},p)] if self.board else [
                    (x,y) for x in range(1,8) for y in range(1,5)]
        partners = self.neighbors(n,field,spot)
        if n=="阿米娅（医疗）":
            ctx=dict(ctx,warfarins=[a for a in field if a["name"]=="华法琳"])
        if n=='华法琳':
            partners=self.warfarin_partners(field,partners,merge,active=active,ctx=ctx)
        agile=self.in_aura(spot,active,field)
        if n=="佩佩" and "stuns" not in ctx and self.env["air"]<.75 and not self.env["boss"]:
            ctx=dict(ctx,stuns=2 if self.env["crowd"]>=.3 else 1)
        fire=None
        if n==yu.YU and not bench:
            fire=yu.forecast(self,merge,active,field,spot,ctx)
            ctx=dict(ctx,bursts=fire["localBursts"])
        elif n==yu.BLAZE and not bench and self.held[yu.YU]:
            fire=yu.blaze_link(self,merge,active,field,spot,ctx)
            if fire and "bursts" not in ctx:
                ctx=dict(ctx,bursts=fire["burns"] if fire["covered"] else 0)
        v = estimate(n,merge,active,ctx,partners,bench=bench)
        tags = []
        joint=False
        if n=="阿米娅（医疗）" and v["link"] and ctx["warfarins"]:
            solo=estimate(n,merge,active,dict(ctx,warfarins=[]),partners,bench=bench)
            joint=sum(v["gain"].values())>sum(solo["gain"].values())
            if joint:
                tags.append("与华法琳同向辅助"+v["link"]+"，按实际触发次数额外叠层")
        if bench:
            fight = 0
        else:
            fight,tags = battle(n,merge,ctx["waveSeconds"],self.env,active,self.layers,self.shortage,agile=agile)
        for b in covered:
            tags.append("可调入"+"、".join(self.reserves[b])+"补"+b+"，不重复计升档收益")
        outlook=hire_outlook(self.s,n,merge,v["gain"],active,self.danger) if not bench else None
        stack = layer_score(v,active,self.layers)
        bonds = affiliations(n)
        fit = sum(9 for b in bonds if b in self.active and b in active and (not bench or b in DECK))
        synergy = affinity(n)*(.25 if not bench else 0)+fit+14*near
        def tier(b,previous):
            return tier_weight(b,previous,self.s["round"],self.danger)
        for b in gain:
            synergy += (43 if b in self.active else 57)*tier(b,self.before[b])
            if b=="奇迹" and self.held["云迹"] and self.s["round"]<14:
                synergy += 22
        if lost:
            synergy -= 32*sum(tier(b,active.get(b,0)) for b in lost)
        bond = clamp(synergy)
        same = self.plain[n]>0 and not merge
        penalty = 0
        if old:
            if old is self.stack_core:
                penalty+=35
                tags.append("撤下叠层核心华法琳")
            penalty += .23*self.hold[id(old)]["plainScore"]
            source = role(old["name"],old.get("elite",False))
            dest = role(n,merge)
            relief=swap and swap[0].get("pos")==old.get("pos") and role(
                swap[0]["name"],bool(swap[0].get("elite")))[4]>=2
            if source[4]>=2 and dest[4]<2 and not relief and (self.frontline<=2 or self.shortage["front"]):
                penalty += 22
                tags.append("减少前排")
            if source[3] and not dest[3] and self.healers==1:
                penalty += 32
                tags.append("失去唯一治疗")
            if source[5] and not dest[5] and self.aerial<=1 and self.env["air"]>.1:
                penalty += 32
                tags.append("失去唯一对空")
        # 只为同名对子的后续合成保留价值，不能假定整备区里有第二份输出。
        if same and not bench:
            penalty += 9
        penalty += 12*sum(tier(b,active.get(b,0))*max(1,stage(b,self.before[b])-stage(b,active.get(b,0))) for b in lost)
        premium = 0
        if joint and not self.danger and self.s["round"]<14:
            premium+=min(20,6+sum(v["gain"].values()))
        opener=early_agility(self,n,active,v,bench)
        if opener:
            premium+=opener
            tags.append(("早叠灵巧" if "灵巧" in active else "先留灵巧首张，待点亮")+f"+{opener:g}")
        # 点亮迅捷后，已上场 W 休整末的确定叠层与新卡自身的收益分开算。
        # 这部分不依赖红桃 K 施放次数，也不预支随机返技。
        swift=w_gain=0
        if ("迅捷" in gain and not bench and not lost and n!="W" and not self.held[n]
                and not {"减少前排","失去唯一治疗","失去唯一对空"}.intersection(tags)
                and not any(u["name"]!="W" and "迅捷" in member_bonds(u)
                            and not u.get("benchOnly") for u in self.bench)):
            w_gain=sum(estimate("W",bool(u.get("elite")),active,ctx,[])["gain"].get("迅捷",0)
                       for u in field if u["name"]=="W")
            if w_gain:
                cross=0<40-self.layers.get("迅捷",0)<=w_gain
                swift=min(22,8+w_gain/2+4*cross)
                if self.danger:
                    swift=round(swift/2)
                premium+=swift
                tags.append(f"与W开迅捷，W休整末+{w_gain:g}层"+("，可跨40层" if cross else ""))
        if n=="空弦" and "远见" in active and not bench and not self.danger and self.s["round"]<14:
            refund=(self.layers.get("远见",0)%10+3*(1+int(merge)))//10*2
            premium+=5+3*refund
            tags.append(f"下次休整自身叠远见，单计自身可返{refund}金")
        pairing=second_archer(self,field,active,spot,merge,bench) if n=="空弦" else None
        if pairing:
            premium+=pairing["bonus"]
            tags.append(f"双空弦对向，下次休整各叠自己与身前一格+{pairing['bonus']:g}分")
        if n=="华法琳" and not self.held[n] and not self.danger and self.s["round"]<14:
            premium+=6 if bench else 12
            tags.append("叠层核心，优先对准频繁开技的干员")
        if merge:
            premium += 17 if self.s["level"]<5 else 23
            tags.append("可合成精锐")
        elif same:
            premium += round(.25*base(n,True)["score"]) if self.s["round"]<15 else 0
            tags.append("留对子")
        if n in EQUIPMENT:
            # 附赠品未必符合转职计划，不按一件可直接使用的装备预支收益。
            tags.append("附带装备，按实际转职需求另评")
        orb=None
        if n=="缪尔赛思":
            orb=orb_reward(self,field)
            premium += orb["bonus"]
            tags.append(f"转职球×{orb['orbs']}，评分+{orb['bonus']}，{orb['reason']}")
        if self.five and not lost and not self.held[n] and self.s["round"]<14:
            if n in self.five["support"] and not bench:
                extra=v.get("capExtra",{})
                benefit=sum(extra.values())
                if benefit:
                    pts=min(18,6+benefit)
                    premium+=pts
                    tags.append(f"提高可兑现叠层上限+{pts}分")
        if outlook and outlook["bonus"]:
            premium+=outlook["bonus"]
            tags.append(f"后续雇佣预期+{outlook['bonus']}")
        if n=="老鲤":
            flow=lee_value(self.s)
            premium+=flow["bonus"]
            if flow["income"]:
                tags.append(f"老鲤剩余收入{flow['income']}金，折现加{flow['bonus']}分")
        if gain:
            tags.append("点亮或升档"+"、".join(gain))
        if lost:
            tags.append("失去或降档"+"、".join(lost))
        if v["link"]:
            tags.append(v["phase"]+"配合"+v["link"])
        intrinsic = weighted((fight,stack,bond),self.weights)
        last = self.s["round"]>=14
        link,partners_held = partnerships(n,field,self.bench,reserve=bench,duplicate=same,
                                         danger=self.danger,last=last)
        aim=warfarin_value(self,n,merge,field,active,spot,bench,same)
        if aim and aim["bonus"]:
            link=round(min(20,link+aim["bonus"]),1)
            partners_held=partners_held+["华法琳"]
        if link:
            tags.append(f"与{'、'.join(partners_held)}联动{link:+g}")
        direction,route = route_bonus(self.routes,n,self.held[n],bench,self.danger,last)
        if direction:
            tags.append(f"{route}候选{direction:+g}")
        total = clamp(intrinsic+link+direction)
        # 缺少成型羁绊时仍要能拿一张独立作战的强牌，副本和无法上场的不重复奖励。
        bridge = (n in EARLY and self.s["round"]<=EARLY_END) or n in LATE
        strong = bool(bridge and not self.held[n] and not bench and not lost and fight>=65 and
                      not {"减少前排","失去唯一治疗","失去唯一对空"}.intersection(tags))
        if strong:
            premium += round(max(0,.82*fight-intrinsic),1)
            tags.append("独立强战力")
        displaced = [self.hold[id(old)]] if old else []
        moves=None
        if swap:
            bring,drop=swap
            if drop:
                displaced.append(self.hold[id(drop)])
                penalty+=.23*self.hold[id(drop)]["plainScore"]
            incoming=bring["name"]
            incoming_power=battle(incoming,bring.get("elite",False),ctx["waveSeconds"],self.env,
                                  active,self.layers,self.shortage,bonds=member_bonds(bring))[0]
            # 整备区干员上场的战力补偿，扣除多一次换位和失去的岗位。
            premium+=.23*incoming_power
            # 再评估其他人掉档带来的损失，尤其是三精准同时撤掉两个远程位。
            for u in field:
                if u is bring or id(u) not in self.hold:
                    continue
                changed_power=battle(u["name"],u.get("elite",False),ctx["waveSeconds"],self.env,active,
                                    self.layers,self.shortage,bonds=member_bonds(u),
                                    agile=self.in_aura(u.get("pos"),active,field))[0]
                penalty+=.23*max(0,self.hold[id(u)]["combat"]-changed_power)
            penalty+=3
            moves=dict(incoming=incoming,uid=bring.get("uid"),out=drop["name"] if drop else None,
                       outUid=drop.get("uid") if drop else None,pos=bring["pos"],candidate=old.get("pos") if old else None)
            tags.append("联动上场"+incoming+("换下"+drop["name"] if drop else ""))
        if merge:
            displaced.extend(self.hold[id(u)] for u in self.field if u["name"]==n and not u.get("elite"))
        change, notes = self.focus.adjust(n,merge,v,active,ctx,partners,bench,gain,lost,
                                          duplicate=same,replaced=displaced)
        if change:
            tags.append(f"目标{change:+g}（{'、'.join(notes)}）")
        if bench and any(b in DECK for b in gain):
            # 无需替换在场干员就能达成的盟约，额外保留空位价值。
            premium += 6
        row=dict(name=n,base=base(n)["score"],combat=fight,stack=stack,bond=bond,jointSupport=joint,
                    swapPlan=moves,hireOutlook=outlook,transfer=orb,supportPlan=aim,
                    agilityDelta=opener,swiftDelta=swift,swiftRest=w_gain,pairPlan=pairing,
                    outputFactor=round(output_factor(n,merge,active,self.layers,ctx["waveSeconds"],bonds,agile),4) if not bench else 0,
                    strong=strong,linkDelta=link,partners=partners_held,routeDelta=direction,
                    plainScore=total,plainBuyScore=clamp(total+premium-penalty),focusDelta=change,
                    score=clamp(total+change),buyScore=clamp(total+change+premium-penalty),bonus=premium,
                    penalty=round(penalty,1),elite=merge,unlocks=projected_gain,newTiers=gain,breaks=lost,
                    use="整备区" if bench else "替换上场" if old else "可上场",
                    replace=old["name"] if old else None,layers=v,reasons=tags)
        if fire:
            row["yu"]=fire
            if fire["talentDamage"] and not self.held[n]:
                # 选择替换对象时也计入烛煌的边际收益，不能先把搭档换掉。
                bonus=yu.link_points(fire)
                row["buyScore"]=clamp(row["buyScore"]+bonus)
                row["bonus"]+=bonus
                tags.append(f"余与烛煌联动，预计全场灼燃{fire['burns']}次，补{fire['ammo']}发")
        adjust_trial(self,n,merge,bench,field,spot,active,row)
        return row

    def joint_trials(self,n):
        """比较新雇一张叠层牌并同时调入一名整备区成员。只枚举能补档的可行方案。"""
        if not self.board or not self.bench or (self.s.get("remainingSeconds") is not None and self.s["remainingSeconds"]<6):
            return
        for bench,old,others,field in self.scenarios(n,False):
            if bench:
                continue
            alone=self.projected(n,False,False,others)[0]
            need=set(affiliations(n))-alone.keys()
            if not need:
                continue
            for src in self.bench:
                if not need.intersection(member_bonds(src)) or src.get("keep") or src.get("benchOnly") or src.get("unavailable"):
                    continue
                if any(u["name"]==src["name"] for u in field):
                    continue
                targets=[None] if len(field)+1<self.limit else field
                for out in targets:
                    if out and (out is self.stack_core or out.get("keep") or out.get("fixed") or not out.get("pos") or out["name"]==n):
                        continue
                    remaining=[u for u in field if u is not out]
                    occupied={tuple(u["pos"]) for u in remaining if u.get("pos")}
                    free=[p for p in self.board.grid if p not in occupied]
                    pos=tuple(out["pos"]) if out else next((p for p in free if legal_slot(self,src["name"],p)),None)
                    if not pos or not legal_slot(self,src["name"],pos):
                        continue
                    spot=tuple(old["pos"]) if old and old.get("pos") else next(
                        (p for p in free if p!=pos and legal_slot(self,n,p)),None)
                    if not spot or spot==pos:
                        continue
                    incoming=dict(src,pos=list(pos))
                    newfield=remaining+[incoming]
                    lineup=newfield+[dict(name=n)]
                    def size(team,j):
                        return sum(role(u["name"],u.get("elite",False))[j]>=(2 if j==4 else 1) for u in team)
                    if any(size(lineup,j)<min(size(self.field,j),k) for j,k in ((4,2),(3,1),(5,1))):
                        continue
                    newothers=[incoming if u is src else dict(u,pos=None,deploy=False) if u is out else u
                               for u in others]
                    active=self.projected(n,False,False,newothers)[0]
                    if active.get("炎",0)>=6 or not need.intersection(active):
                        continue
                    item=self.trial(n,False,False,old,newothers,newfield,swap=(incoming,out),spot=spot)
                    item["swapPlan"]["candidate"]=list(spot)
                    yield item

    def defer_purchase(self,n,row):
        """只改变招募决策，保留实测战力、实际叠层和已经上场的羁绊。"""
        targets=self.s.get("targets") or ()
        if isinstance(targets,str):
            targets=(targets,)
        if row["elite"] or n==self.s.get("target") or n in targets:
            return
        if n==yu.YU and self.held[n]:
            return yu.repeat_defer(self,row)
        # 切实补到其他目标的档位时，不能按纯挂件处理。
        goals=set(self.focus.need)
        # 助力只给已经激活、可叠层的盟约加层。独行等人数图标不能算受益目标。
        if ("助力" in row["unlocks"] and "助力" not in goals and row["combat"]<45
                and not self.front_pressure and not row["linkDelta"] and not row["layers"]["link"]
                and not set(affiliations(n)).intersection(goals)):
            live=(set(self.active)|set(row["unlocks"]))-set(row["breaks"])-{"助力"}
            if not any(BONDS[b]["canStack"] for b in live):
                return "助力没有其他已激活的叠层目标，暂不为开助力买牌"
        another=(set(row["unlocks"])-{"精准"})&goals
        if not self.held["空弦"] and n!="空弦" and not another:
            # 对其他低本卡检查这笔钱是否只换来精准。能给另一个目标叠层或有实际配合时另算。
            only_precision=(set(row["unlocks"])=={"精准"} and (DATA[n].get("tier") or 6)<=3
                            and row["combat"]<45 and row["stack"]<40
                            and not row["linkDelta"] and not row["layers"]["link"]
                            and not (set(affiliations(n)) & (goals-{"精准"})))
            if n in ("折光","截云") or only_precision:
                return "未持有空弦，先找核心，暂不为精准买过渡牌"
        if n in ("拜松","哈洛德") and not another:
            # 拜松的获得层在入手时结算，不需要替换前排，也不能按持有回合重复计分。
            if n=="拜松" and (self.frontline<2 or self.front_pressure or yan_line(self)):
                return
            if n=="哈洛德" and not self.healers and (self.heal_pressure or self.exposed_wave):
                return
            return "已有足够阻挡，先用现有前排换位" if n=="拜松" else "未发现具体治疗缺口，保留买核心的费用"

    def next_copy(self,n):
        if n not in DATA:
            raise ValueError(f"不能评分，未知干员 {n}")
        if n not in self.cache:
            merge = self.plain[n]==(DATA[n].get("upgradeCopies") or 3)-1
            variants = [self.trial(n,merge,*a) for a in self.scenarios(n,merge)]
            if n in HIRES and not merge and not self.held[n] and not self.danger:
                variants.extend(self.joint_trials(n))
            reserve = next((v for v in variants if v["use"]=="整备区"),None)
            if self.stack_core is not None and reserve:
                variants=[v for v in variants if "撤下叠层核心华法琳" not in v["reasons"]]
            if self.plain[n] and not merge and reserve:
                # 不为留对子拆现有档位或撤掉关键岗位。
                protected = {"减少前排","失去唯一治疗","失去唯一对空"}
                variants = [v for v in variants if (not v["breaks"] or
                            (v.get("stackFit") or {}).get("doubleIberia")) and not protected.intersection(v["reasons"])]
            best = max(variants,key=lambda v:(v["buyScore"],not v["breaks"],not v["replace"]))
            if n in SKIP:
                best.update(excluded="不再选用能天使",buyScore=0,plainBuyScore=0,use="跳过")
                best["reasons"].insert(0,best["excluded"])
            elif self.solo and "独行" in affiliations(n):
                from stronghold.strategy.solo_swap import replacement
                # 新旧独行可以同时持有，部署与追牌只取一种。让位的散牌不再反复买回。
                changing=n not in self.solo
                retired=(len(self.solo)>1 and self.victoria and victoria.W in self.solo
                         and n!=victoria.W and not any(u["name"]==n and u.get("keep") for u in self.field))
                if changing or retired:
                    swap=replacement(self,n) if changing else None
                    if swap:
                        best=swap
                    else:
                        best.update(excluded="已有独行干员",buyScore=0,plainBuyScore=0,use="跳过")
                        best["reasons"].append("已有独行干员，缺少可行且有收益的替换方案")
            if self.s["round"]<=2 and self.s["life"]>3 and not best.get("excluded"):
                first=bool(n in OPENING and not self.held[n] and best["use"]!="整备区"
                           and not best["breaks"] and not best["replace"])
                best["openingPick"]=first
                previous=best["buyScore"]
                for key in ("buyScore","plainBuyScore"):
                    best[key]=opening_score(best[key],first)
                best["openingDelta"]=round(best["buyScore"]-previous,1)
                if first:
                    best["reasons"].insert(0,"前两回合优先拿首张")
            if self.s["round"]<=EARLY_END and n in MATCHUPS:
                result = MATCHUPS[n][int(merge)]
                best["benchmark"] = dict(dps=result["dps"],kills=result["kills"],hps=result["hps"])
            if n=="镜匠":
                unit=DATA[n]["unit"]
                panel=unit["elite" if merge else "normal"]
                flat=unit["eliteModule"]["flat"]["atk"] if merge else 0
                best["frenzy"]=frenzy(panel["atk"]+flat,panel["attackSpeed"]/100/panel["baseAttackTime"],
                                       merge,self.env["boss"],self.ctx["waveSeconds"])
            if reserve and best!=reserve:
                best["bench"] = dict(unlocks=reserve["unlocks"],layers=reserve["layers"],buyScore=reserve["buyScore"])
            reason=self.defer_purchase(n,best)
            if reason and not best.get("excluded"):
                best["defer"]=reason
                best["reasons"].insert(0,reason)
                best["buyScore"]=min(20,best["buyScore"])
                best["plainBuyScore"]=min(20,best["plainBuyScore"])
            if n in EQUIPMENT:
                best["gearOnHire"]=True
            best["lineup"]=lineup_profile(self,n,best)
            if "炎" in best["unlocks"]:
                from stronghold.strategy.lineup_value import activate_wind
                activate_wind(self,n,best)
            if n in INVESTORS:
                score_investor(self,n,best)
            if self.victoria:
                victoria.adjust(self,n,best)
            if self.court:
                courtyard.adjust(self, n, best)
            self.cache[n] = best
        return self.cache[n]

    def current(self,u):
        """单独列持有价值，不重放已结算的获取效果。"""
        n,elite = u["name"],bool(u.get("elite"))
        field = u in self.field
        ctx = dict(self.ctx,hires=self.s.get("hires",0) or 0,extraBond=extra_bond(u))
        ctx.update(sourcePos=u.get("pos"),sourceFacing=u.get("facing"),sourceUid=u.get("uid"))
        if u.get("pos"):
            ctx["rowCount"] = sum(bool(a.get("pos")) and a["pos"][1]==u["pos"][1] for a in self.field)
        teammates = [a for a in self.field if a is not u]
        teammates = self.neighbors(n,teammates,u.get("pos"),u.get("facing"),elite=u.get("elite"))
        if n=='华法琳':
            teammates=self.warfarin_partners(self.field,teammates,elite,u)
        fire=None
        if n==yu.YU and field:
            fire=yu.forecast(self,elite,self.active,[a for a in self.field if a is not u],u.get("pos"),ctx)
            ctx=dict(ctx,bursts=fire["localBursts"])
        elif n==yu.BLAZE and field and self.held[yu.YU]:
            fire=yu.blaze_link(self,elite,self.active,self.field,u.get("pos"),ctx,u.get("facing"))
            if fire and "bursts" not in ctx:
                ctx=dict(ctx,bursts=fire["burns"] if fire["covered"] else 0)
        v = estimate(n,elite,self.active,ctx,teammates,bench=not field)
        v["acquire"] = {}
        stack = layer_score(v,self.active,self.layers)
        pos=u.get("pos")
        agile=self.in_aura(pos,self.active,self.field)
        fight = battle(n,elite,ctx["waveSeconds"],self.env,self.active,self.layers,self.shortage,
                       bonds=member_bonds(u),agile=agile)[0] if field else 0
        less = counts([a for a in self.roster if a is not u])
        lost = [b for b in self.active if stage(b,self.before[b])>stage(b,self.before[b]-self.raw[b]+less[b])]
        loss=sum(tier_weight(b,self.before[b]-self.raw[b]+less[b],self.s["round"],self.danger) for b in lost)
        bond = clamp(55*loss+sum(10 for b in affiliations(n) if b in self.active and (field or b in DECK)))
        link,partners = partnerships(n,[a for a in self.field if a is not u],
                                     [a for a in self.bench if a is not u],reserve=not field,
                                     danger=self.danger,last=self.s["round"]>=14)
        if yu.link_points(fire):
            link+=yu.link_points(fire)
            partners=[*partners,yu.BLAZE if n==yu.YU else yu.YU]
        total = clamp(weighted((fight,stack,bond),self.weights)+link)
        change, tags = self.focus.adjust(n,elite,v,self.active,ctx,teammates,not field,[],lost,holding=True)
        return dict(name=n,uid=u.get("uid"),elite=elite,combat=fight,stack=stack,bond=bond,field=field,
                    linkDelta=link,partners=partners,
                    plainScore=total,focusDelta=change,score=clamp(total+change),reasons=tags,atRisk=lost,layers=v)


def source(n):
    if n in shop.PRESET:
        return "预设"
    if n in shop.CUSTOM:
        return "自编" if DATA[n].get("estimated") else "系统自编"
    return "策略专属" if DATA[n].get("source") else "预备补位"


def export(path,s=None):
    """无局面输出全目录基础分。有局面时另列可购买性和当前持牌。"""
    pool = report = None
    if s is not None:
        from stronghold.combat.estimate import plan
        from stronghold.strategy.miracle import market
        pool = market(s)
        report,_ = plan(dict(s,rateNames=list(pool.cards)))
        by_name = {v["name"]:v for v in report["economy"]["ratings"]}
    headings = ["干员","来源","等阶","职业","分支","盟约","携带技能","战力","叠层","羁绊","基础分",
                "精锐战力","精锐叠层","精锐羁绊","精锐基础分","叠层触发"]
    if pool:
        headings.extend(["普通店状态","已持有原卡","余量","局面战力","局面叠层","局面羁绊","局面综合",
                         "联动加分","路线加分","目标修正","修正前购买分","购买分","预计用途","假设换下","点亮或升档","失去或降档","原因",
                         "局面输出倍率参考","当前触发层","后续雇佣情景","同时调入","第二换下","华法琳目标位置","转职方案"])
    with Path(path).open("w",encoding="utf-8-sig",newline="") as f:
        out = csv.writer(f)
        out.writerow(headings)
        for n in sorted(DATA,key=lambda n:(-base(n)["score"],n)):
            item = DATA[n]
            unit = item["unit"]
            line = [n,source(n),item.get("tier",""),unit["profession"],unit["branch"],
                    "、".join(affiliations(n)),(unit.get("skill") or {}).get("name","未录入")]
            for elite in (False,True):
                line.extend(base(n,elite)[k] for k in (*DIMENSIONS,"score"))
            line.append(base(n)["phase"])
            if pool:
                c = pool.cards.get(n)
                if c:
                    line[2] = c.tier
                status = ("不在本局普通池" if not c else "禁用" if c.banned else "已空" if not c.remaining
                          else "需上本" if c.tier>pool.level else "可抽")
                line.extend([status,c.own if c else "",c.remaining if c else ""])
                if c and c.remaining:
                    v = by_name[n]
                    line.extend([v[k] for k in (*DIMENSIONS,"score","linkDelta","routeDelta","focusDelta","plainBuyScore","buyScore","use","replace")])
                    line.extend("、".join(v[k]) for k in ("unlocks","breaks","reasons"))
                    swap=v.get("swapPlan") or {}
                    outlook=v.get("hireOutlook") or {}
                    def amounts(items):
                        return "、".join(f"{k}+{m}" for k,m in items.items())
                    line.extend([v["outputFactor"],amounts(v["layers"]["gain"]),
                                 amounts(outlook.get("possible",{})),swap.get("incoming"),swap.get("out"),
                                 (v.get("supportPlan") or {}).get("aim"),(v.get("transfer") or {}).get("reason")])
                else:
                    line.extend([""]*(len(headings)-len(line)))
            out.writerow(line)


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--state",type=Path,help="可选，备战状态 JSON")
    cli.add_argument("--csv",required=True,type=Path,help="导出的评分表")
    args = cli.parse_args()
    export(args.csv,json.loads(args.state.read_bytes()) if args.state else None)
    print(f"已导出 {len(DATA)} 个条目的评分到 {args.csv}")
