"""卫戍协议 V3_1_1 的普通 D 牌模型。仅从随附 JSON 读数，不连接游戏。"""
from __future__ import annotations
import argparse
from collections import Counter
from dataclasses import dataclass
from math import comb, log1p, ceil, isfinite
import json
import random
import re
import sys
import unicodedata

from stronghold.core.planner import DB, MODES, COOP, SOLO

RULES = DB["shopRules"]
STATIC = DB["staticRules"]
TIERS = tuple(RULES["tierOrder"])
CORE = {b["name"] for b in DB["bonds"] if b["type"] == "核心"}
BONDS = {b["name"] for b in DB["bonds"]}
PRESET = {a["unit"]["name"]: a for a in DB["operators"] if a["source"] not in RULES["hiddenSources"]}
CUSTOM = {a["unit"]["name"]: a for a in DB["customCandidates"] + [p for p in DB["prototypes"] if p.get("systemCustom")]}
GEAR = {g["name"]:g for g in DB["equipment"] if g.get("directShop")}
PAY = STATIC["refreshPrice"]


def promotion_tier(level):
    """晋升奖励最多六阶。五本和六本都从六阶奖励中选择。"""
    rule = RULES["refresh"]["eliteReward"]
    if type(level) is not int or not 1 <= level <= rule["maxTier"]:
        raise ValueError("晋升前未确认调度中心等级")
    return min(rule["maxTier"], level + rule["extraTier"])


def key(s):
    return unicodedata.normalize("NFKC",str(s)).strip().casefold().replace(" ","").replace("“","").replace("”","")

ALIASES = {}
for _n, _v in {**PRESET, **CUSTOM}.items():
    for _id in (_n, _v.get('chessId'), _v['unit']['id']):
        if _id:
            ALIASES[key(_id)] = _n

def resolve(s):
    if key(s) not in ALIASES:
        raise ValueError(f"普通商店找不到「{s}」。请检查全名，策略专属牌不参与。")
    return ALIASES[key(s)]

def parts(value):
    if isinstance(value, str):
        return [n.strip() for n in re.split(r"[,，、;；|\n]+",value) if n.strip()]
    return list(value or [])

def whole(value,what,low=0,high=None):
    try:
        n=int(value)
        if isinstance(value,bool) or (not isinstance(value,str) and n!=value):
            raise ValueError()
    except (ValueError,TypeError,OverflowError):
        raise ValueError(f"{what}必须是整数。") from None
    if n<low or (high is not None and n>high):
        raise ValueError(f"{what}须在 {low}–{high} 之间。" if high is not None else f"{what}不能小于 {low}。")
    return n

def amounts(value, gear=False):
    """数量按原卡张数。加“精锐”后缀时按该干员的合成数折算。"""
    result=Counter()
    def put(name,num,elite=False):
        if gear:
            if name not in GEAR:
                raise ValueError(f"普通装备栏没有「{name}」。")
            canonical=name
        else:
            canonical=resolve(name)
        copies=PRESET.get(canonical,{}).get("upgradeCopies",3) if elite else 1
        result[canonical]+=whole(num,canonical+"占用")*copies
    if isinstance(value,dict):
        for n,c in value.items():
            put(n,c)
    else:
        for part in parts(value):
            m=re.fullmatch(r"(.+?)(?:\s*[×*=:：xX]\s*(\d+))?",part)
            if not m:
                raise ValueError("请按 干员名*张数 填写。")
            n=m[1].strip()
            elite=not gear and n.endswith("精锐")
            put(n[:-2] if elite else n,m[2] or 1,elite)
    return result

def custom_slots(five="",six=""):
    group={}
    for tier,names in ((5,five),(6,six)):
        for token in parts(names):
            name=resolve(token)
            if name in group:
                raise ValueError(f"自编名单中「{name}」重复。")
            group[name]=tier
    return group

def gear_capacity(name):
    v=GEAR[name]
    return RULES["equipmentOverrides"].get(name,RULES["equipmentCopies"][v["tier"]-1])

@dataclass(frozen=True)
class Card:
    name:str
    tier:int
    price:int
    capacity:int
    own:int
    others:int
    banned:bool
    custom:bool

    @property
    def remaining(self):
        return 0 if self.banned else self.capacity-self.own-self.others

def at_least_one(n,k,s):
    """一次刷新从 n 张中的 k 张目标里抽到至少一张的概率。"""
    if not (0<=k<=n) or s<0:
        raise ValueError("错误的卡池参数。")
    if k==0 or s==0:
        return 0.0
    s=min(n,s)
    return 1.0-comb(n-k,s)/comb(n,s)

def expenses(p,budget,free,price,rebate=0.0):
    """对命中前的未命中路径求和。初始赠送次数使用完后，按返还率触发连刷。"""
    budget=whole(budget,"资金")
    free=whole(free,"免费次数")
    price=whole(price,"购买价")
    if not 0<=p<=1 or not 0<=rebate<=1:
        raise ValueError("概率需要在 0 到 1 之间。")
    result=dict(expectedRolls=None,expectedPaid=None,expectedWithBuy=None,budgetHit=0.0,
                budgetBuy=0.0,paidWithinBudget=0.0,medianRolls=None,rolls90=None)
    if p<=0:
        result["paidWithinBudget"]=float((0 if free else min(1,budget//PAY))*PAY if rebate==1 else (budget//PAY)*PAY)
        return result
    q=1-p
    # 每次可参与返还的失败刷新后，可能继续免费刷新，直到命中或未返还。
    no_bonus=(1-rebate)/(1-q*rebate)
    initial_miss=q**free * (no_bonus if free else 1.0)
    block_miss=q*no_bonus
    def chance(wallet):
        return 0.0 if wallet<0 else 1-initial_miss*block_miss**(wallet//PAY)
    paid=PAY*initial_miss/(1-block_miss)
    def quantile(t):
        return 1 if p==1 else ceil(log1p(-t)/log1p(-p)-1e-12)
    result.update(expectedRolls=1/p,expectedPaid=paid,expectedWithBuy=paid+price,
                  budgetHit=chance(budget),budgetBuy=chance(budget-price),
                  paidWithinBudget=paid*(1-block_miss**(budget//PAY)),
                  medianRolls=quantile(.5),rolls90=quantile(.9))
    return result

class Shop:
    """一个静态局面。每次持有量、等级、禁用或自编发生变化后重建。"""
    def __init__(self,mode="联机终极",level=6,*,own=None,others=None,banned=None,
                 banned_bonds=None,custom=None,gear_held=None,miracle=None,guarantee=False):
        if mode not in MODES:
            raise ValueError("请使用联机终极或个人20。")
        self.mode=MODES[mode]
        self.level=whole(level,"调度等级",1,6)
        self.rows=STATIC["shop"][self.mode]
        self.own=amounts(own)
        self.others=amounts(others)
        self.gear_held=amounts(gear_held,True)
        self.banned={resolve(v)for v in parts(banned)}
        self.bonds=set(parts(banned_bonds))
        invalid=self.bonds-BONDS
        if invalid:
            raise ValueError("未知盟约 "+'、'.join(sorted(invalid)))
        impossible=self.bonds.intersection(RULES["banRule"]["alwaysActive"])
        if impossible:
            raise ValueError("这些盟约始终启用 "+'、'.join(sorted(impossible)))
        if self.mode==SOLO and self.others:
            raise ValueError("个人模式不使用队友持牌量。")
        self.custom={}
        for raw,t in (custom or {}).items():
            name=resolve(raw)
            if name not in CUSTOM or name in self.custom:
                raise ValueError(f"「{name}」已在预设池内或重复自编。")
            self.custom[name]=whole(t,"自编等阶",5,6)
        for t,num in Counter(self.custom.values()).items():
            if num>STATIC["maxDiy"][str(t)]:
                raise ValueError(f"每局 {t} 阶最多带入 {STATIC['maxDiy'][str(t)]} 名自编干员。")
        absent=(set(self.own)|self.banned)-PRESET.keys()-self.custom.keys()
        if absent:
            raise ValueError("请先在自编名单指定等阶 "+'、'.join(sorted(absent)))
        if set(self.others)&CUSTOM.keys():
            raise ValueError("队友的自编干员使用独立牌库，无需计入。")
        self.cards={}
        for n,v in {**PRESET, **{n:CUSTOM[n]for n in self.custom}}.items():
            personal=n in self.custom
            tier=self.custom[n] if personal else v['tier']
            price=RULES['customPool']['price'][str(tier)] if personal else v['price']
            multiplier=RULES['customPool']['multiplier'] if personal else RULES['sharedMultiplier'][self.mode]
            cap=RULES['operatorCopies'][tier-1]*multiplier
            bonds=set(v.get('bonds',[]))
            relevant=(bonds & CORE) or bonds
            banned=n in self.banned or (not personal and bool(relevant) and relevant<=self.bonds)
            if self.own[n]+self.others[n]>cap:
                raise ValueError(f"「{n}」已填 {self.own[n]+self.others[n]} 张，超过上限 {cap}。")
            self.cards[n]=Card(n,tier,price,cap,self.own[n],self.others[n],banned,personal)
        self.gear={}
        for n,v in GEAR.items():
            left=gear_capacity(n)-self.gear_held[n]
            if left<0:
                raise ValueError(f"「{n}」超过装备池库存。直接赠送且不占库的装备无需计入。")
            if left and v["tier"]<=self.level:
                self.gear[n]=left
        mr=RULES["miracle"]
        self.layers=None if miracle is None else whole(miracle,"奇迹层数")
        self.rebate=0.0 if self.layers is None else min(1.,mr["base"]+mr["perLayer"]*self.layers)
        self.guarantee=bool(guarantee or (self.layers is not None and self.layers>=mr["guaranteedAt"]))
        if '奇迹' in self.bonds and (self.layers is not None or self.guarantee):
            raise ValueError("奇迹已禁用，请关闭奇迹效果。")
        self.counts=tuple(sum(c.remaining for c in self.cards.values() if c.tier==i)for i in TIERS)

    def target(self,name):
        n=resolve(name)
        if n not in self.cards:
            raise ValueError(f"请先把「{n}」加入本局自编名单。")
        return self.cards[n]

    def quote(self,name,budget=10,free=0,level=None):
        l=self.level if level is None else whole(level,"调度等级",1,6)
        card=self.target(name)
        by_tier=[n if t<=l else 0 for t,n in zip(TIERS,self.counts)]
        n=sum(by_tier)
        k=card.remaining if card.tier<=l else 0
        s=min(n,self.rows[l-1]["charChessCount"])
        same=by_tier[l-1]
        guaranteed=bool(self.guarantee and s and same)
        if guaranteed:
            k_same=k if card.tier==l else 0
            locked=k_same/same
            rest=at_least_one(n-1,min(k,n-1),s-1)
            p=locked+(1-locked)*rest
            # 保底格先抽，本阶总量减少一。其余栏位在余池中等概率抽取。
            scale=(s-1)/(n-1) if n>1 else 0
            shares=[(int(i==l)+(c-int(i==l))*scale)/s for i,c in zip(TIERS,by_tier)]
            mean=locked+(k-locked)*scale
        else:
            p=at_least_one(n,k,s)
            shares=[c/n if n else 0 for c in by_tier]
            mean=s*k/n if n else 0
        reason=("本局禁用" if card.banned else "超过商店等级" if card.tier>l else
                "目标已空" if not k else "空池" if not n else "")
        return dict(level=l,slots=s,pool=n,inventory=by_tier,tierShare=shares,
                    target=card.name,tier=card.tier,price=card.price,remaining=card.remaining,
                    eligible=k,capacity=card.capacity,slotChance=mean/s if s else 0,
                    chance=p,reason=reason,guaranteed=guaranteed,freeRate=self.rebate,
                    **expenses(p,budget,free,card.price,self.rebate))

    def table(self,name,budget=10,free=0):
        return [self.quote(name,budget,free,l) for l in TIERS]

    def draw(self,rng=None):
        """生成一次完整普通刷新。保底的干员显示在最右边。"""
        rng=rng or random
        weights={n:c.remaining for n,c in self.cards.items()if c.tier<=self.level and c.remaining}
        def sample(stock,num):
            if not stock or num==0:
                return []
            return rng.sample(list(stock),counts=list(stock.values()),k=min(num,sum(stock.values())))
        last=[]
        if self.guarantee:
            last=sample({n:w for n,w in weights.items() if self.cards[n].tier==self.level},1)
            if last:
                weights[last[0]]-=1
        rule=self.rows[self.level-1]
        cards=sample(weights,rule["charChessCount"]-len(last))+last
        return dict(cards=cards,equipment=sample(self.gear,rule["itemCount"]))

    def simulate(self,name,budget=10,free=0,*,limit=1,reserve=False,rng=None):
        """最多刷 limit 次，命中即停。只进行刷新，买入另行确认。"""
        rng=rng or random
        report=self.quote(name,budget,free)
        wallet=whole(budget,"资金")
        left=whole(free,"免费次数")
        limit=whole(limit,"试抽次数",1,100000)
        keep=report['price'] if reserve else 0
        if limit>1 and not report["chance"]:
            raise ValueError(report['reason']+"，无法刷到目标。")
        results=[]
        hit=False
        cost=0
        for _ in range(limit):
            charge=0 if left else PAY
            if wallet-charge<keep:
                break
            wallet-=charge
            cost+=charge
            left=max(0,left-1)
            if not left and self.rebate and rng.random()<self.rebate:
                left+=1
            row=self.draw(rng)
            results.append(dict(**row,cost=charge,after=wallet,freeAfter=left))
            hit=report["target"] in row["cards"]
            if hit:
                break
        return dict(target=report["target"],rolls=len(results),hit=hit,
                    affordable=hit and wallet>=report["price"],spent=cost,
                    wallet=wallet,free=left,results=results)

def pct(p):
    return f"{100*p:.2f}%"

def fee(x):
    return "—" if x is None else f"{x:.2f}"

def main():
    if hasattr(sys.stdout,'reconfigure') and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--mode",default="联机终极",help="联机终极 或 个人20")
    a.add_argument("--level",type=int,default=6,help="调度中心等级")
    a.add_argument("--target",default="塔露拉",help="要刷到的干员")
    a.add_argument("--budget",type=int,default=10,help="现有资金")
    a.add_argument("--free",type=int,default=0,help="剩余免费次数")
    a.add_argument("--own",default="",help="我方持有，例如 塔露拉*2,星极精锐")
    a.add_argument("--others",default="",help="联机队友合计持有")
    a.add_argument("--banned",default="",help="额外禁用的干员名单")
    a.add_argument("--bonds",default="",help="禁用盟约名单")
    a.add_argument("--five",default="",help="本局五阶自编")
    a.add_argument("--six",default="",help="本局六阶自编")
    a.add_argument("--gear",default="",help="占用装备池的件数")
    a.add_argument("--miracle",type=int,help="已激活奇迹的当前层数，省略则不启用")
    a.add_argument("--guarantee",action="store_true",help="已解锁奇迹同阶保底")
    a.add_argument("--rolls",type=int,default=0,help="额外进行最多 N 次试抽，命中即停")
    a.add_argument("--seed",type=int,help="复现实验的随机种子")
    a.add_argument("--reserve",action="store_true",help="试抽时预留目标购买价")
    a.add_argument("--json",action="store_true",help="输出全等级机器可读结果")
    args=a.parse_args()
    try:
        shop=Shop(args.mode,args.level,own=args.own,others=args.others,banned=args.banned,
                  banned_bonds=args.bonds,custom=custom_slots(args.five,args.six),gear_held=args.gear,
                  miracle=args.miracle,guarantee=args.guarantee)
        table=shop.table(args.target,args.budget,args.free)
        active=table[shop.level-1]
        run=shop.simulate(args.target,args.budget,args.free,limit=args.rolls,reserve=args.reserve,
                          rng=random.Random(args.seed)) if args.rolls else None
    except ValueError as exc:
        a.error(str(exc))
    if args.json:
        print(json.dumps(dict(model=RULES["model"]["algorithm"],mode=shop.mode,budget=args.budget,
                              free=args.free,active=active,table=table,simulation=run),ensure_ascii=False,
                         allow_nan=False,separators=(",",":")))
        return
    print("剩余库存加权估算   "+DB["modes"][shop.mode]["name"]+"   "+active["target"]+f"   资金 {args.budget}   免费 {args.free}")
    print("等级    一阶    二阶    三阶    四阶    五阶    六阶      单次命中    期望刷新费")
    for row in table:
        values=" ".join(f"{pct(t):>7}"for t in row['tierShare'])
        print(f"{'*' if row['level']==shop.level else ' '}{row['level']}    {values}     {pct(row['chance']):>7}    {fee(row['expectedPaid']):>8}")
    print(f"目标可抽 {active['eligible']} / 总池 {active['pool']}   单栏 {pct(active['slotChance'])}   {active['reason']}")
    print(f"平均刷新 {fee(active['expectedRolls'])} 次   纯刷新费 {fee(active['expectedPaid'])}   含购买 {fee(active['expectedWithBuy'])}")
    print(f"预算内刷到 {pct(active['budgetHit'])}   留购买费后买到 {pct(active['budgetBuy'])}")
    if run:
        for i,row in enumerate(run['results'][:30],1):
            print(f"  {i}   "+" / ".join(row["cards"])+"   ·   "+" / ".join(row['equipment']))
        print(f"试抽 {run['rolls']} 次，花费 {run['spent']}，余款 {run['wallet']}，"+("命中" if run["hit"] else "未命中"))

if __name__ == "__main__":
    main()
