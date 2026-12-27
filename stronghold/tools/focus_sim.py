"""同一批普通店配对比较目标权重。只测试干员排序，独立重算上阵后的目标层与战力。"""
import argparse
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import random

from stronghold.strategy.bond_goals import TUNING, aid
from stronghold.strategy.miracle import market, fee
from stronghold.market.offer_value import value
from stronghold.strategy.operator_traits import estimate
from stronghold.strategy.ratings import activated, battle, counts, Ratings

# 目标、等级、现有层、本轮已雇、阵容。测试集不用训练阵容。
TRAIN = [
    ("炎",4,8,2,"截云 仇白 蛇屠箱 华法琳 承曦格雷伊"),
    ("炎",5,35,5,"截云 黍 老鲤 车尔尼 罗比菈塔 夏栎"),
    ("炎",6,74,7,"截云 风絮 黍 夕 华法琳 蛇屠箱 折光 承曦格雷伊"),
    ("莱塔尼亚",5,18,2,"地灵 车尔尼 角峰 华法琳 罗比菈塔"),
    ("维多利亚",6,50,4,"慕斯 凯瑟琳 白铁 风絮 砾 蛇屠箱"),
    ("卡西米尔",5,13,5,"砾 野鬃 瑕光 截云 华法琳 罗比菈塔 夏栎 折光"),
    ("萨尔贡",5,72,3,"艾丝黛尔 泡泡 莎草 卡达 砾 夏栎"),
    ("奥术",5,15,4,"卡达 华法琳 罗比菈塔 蛇屠箱 截云"),
]
TEST = [
    ("炎",5,19,4,"截云 老鲤 车尔尼 罗比菈塔 华法琳 夏栎 承曦格雷伊 折光"),
    ("炎",6,81,6,"截云 黍 夕 老鲤 夏栎 华法琳"),
    ("莱塔尼亚",6,41,4,"折光 黑键 车尔尼 华法琳 风絮 截云"),
    ("伊比利亚",5,12,3,"安哲拉 蓝毒 砾 仇白 罗比菈塔"),
    ("叙拉古",6,43,5,"拉普兰德 斥罪 伺夜 砾 卡达 华法琳"),
    ("阿戈尔",5,34,3,"幽灵鲨 斯卡蒂 水月 角峰 风絮"),
    ("奇迹",5,35,2,"云迹 车尔尼 蛇屠箱 华法琳 截云"),
    ("炎",5,97,1,"截云 仇白 黍 夏栎 野鬃 车尔尼"),
]
CHECK = [
    ("炎",4,22,3,"截云 仇白 华法琳 罗比菈塔 车尔尼 折光"),
    ("炎",6,69,5,"仇白 风絮 夕 老鲤 华法琳 车尔尼 塞雷娅 砾"),
    ("谢拉格",5,32,2,"角峰 哈洛德 初雪 慕斯 卡达 夏栎"),
    ("投资人",5,52,4,"锡人 山 地灵 夜莺 蛇屠箱 野鬃"),
]
GRID = [(0,0,0),(8,4,3),(12,6,5),(16,8,0),(16,8,7),(20,10,7),
        (20,6,11),(24,12,9),(28,14,12),(32,16,15),(40,20,18),
        (20,12,7),(22,11,8),(22,12,7),(24,12,5),(28,14,5),(28,10,3),
        (32,16,5),(36,18,5),(40,20,5),(32,16,3),(36,18,3),(40,20,3),
        (16,12,1),(16,16,1),(16,20,1),(18,18,1),(14,22,1),(16,18,2),
        (20,15,1),(16,12,2),(16,18,1),(18,16,2),(12,24,1),(12,22,2),(12,18,3),(15,22,1)]
LIMIT = 1.0  # 配对后只累计战力下降的部分，除以全部商店数


def situation(case, i):
    bond, lv, have, hires, names = case
    team = [dict(name=n,uid=k,pos=[1+k%4,1+k//4*2]) for k,n in enumerate(names.split())]
    s = dict(mode="个人20", round=lv*2,level=lv,map="m11",life=12,coins=9,
             roster=team,active=activated(counts(team)),layers={bond:have},hires=hires,
             bondGoals={bond:100},events={"bursts":i%4, "deploys":1+i%2})
    combat = dict(verdict="临界" if i%3==1 else "宽裕",
                  enemyMix=dict(air=.5 if i%4==3 else 0,armor=.65 if i%3==1 else .1,
                                crowd=(i%4+1)*.24,fast=.6 if i%3==0 else 0))
    return bond, s, combat


def outcomes(q, bond):
    """对换人、合成和留在整备区分别结算。只算新增层，不把已有存量当新收益。"""
    @lru_cache(None)
    def board(n, use, replace, merge, variant, swap=None):
        team = [u for u in q.roster if not (merge and u["name"]==n)]
        pos = None
        if replace:
            pos = next(u["pos"] for u in team if u["name"]==replace)
            team = [dict(u,pos=None) if u["name"]==replace else u for u in team]
        if swap:
            incoming,drop,xy=swap
            team=[dict(u,pos=list(xy)) if u.get("uid")==incoming
                  else dict(u,pos=None) if drop is not None and u.get("uid")==drop
                  else u for u in team]
        new = None
        if n:
            pos = None if use=="整备区" else pos or next(
                [x,y] for y in (1,3,4,2) for x in range(1,7)
                if not any(a["pos"]==[x,y] for a in team) and q.board.legal({"name":n},(x,y)))
            new = dict(name=n,elite=merge,pos=pos)
            team.append(new)
        active = activated(counts(team))
        field = [u for u in team if u["pos"]]
        ctx = dict(q.ctx,hires=q.s["hires"]+bool(n)+variant,
                   allies=len(field),bench=[u for u in team if not u["pos"]],
                   benchSize=len(team)-len(field),waveSeconds=(38,60,85)[variant],
                   nearKills=(3,6,9)[variant],kills=variant+1,focusNeed={bond:100-q.layers[bond]})
        layers = aid(active) if bond in active else 0
        power = 0
        for u in team:
            name, elite = u["name"],u.get("elite",False)
            partners = q.neighbors(name,[a for a in field if a is not u],u["pos"],u.get("facing"))
            if name=="华法琳" and u["pos"]:
                partners=q.warfarin_partners(field,partners,elite,u,active=active,ctx=ctx)
            v = estimate(name,elite,active,ctx,partners,bench=not u["pos"])
            if u is new:
                layers += v["acquire"].get(bond,0)
            layers += v["gain"].get(bond,0)
            if u["pos"]:
                power += battle(name,elite,ctx["waveSeconds"],q.env,active,q.layers,q.shortage)[0]
        return min(100-q.layers[bond],layers),power,int(bond in active)
    def measure(row,variant):
        plan=row.get("swapPlan")
        swap=(plan["uid"],plan["outUid"],tuple(plan["pos"])) if plan else None
        vals = board(row["name"],row["use"],row["replace"],row["elite"],variant,swap)
        base = board(None,None,None,False,variant)
        return tuple(v-w for v,w in zip(vals,base))
    return measure


def compare(cases, seed, samples, settings):
    scores = {k:Counter() for k in settings}
    rng = random.Random(seed)
    for i,case in enumerate(cases):
        b,s,env = situation(case,i)
        pool = market(s)
        shops = [(pool.draw(rng)["cards"],rng.randrange(3),rng.randint(3,8)) for _ in range(samples)]
        base = Ratings(s,env)
        measure = outcomes(base,b)
        # 抽卡仍按真实池子进行，第二名独行只占卡位，不进入比较或假想上场。
        names = sorted(n for n in {n for cards,_,_ in shops for n in cards}
                       if not base.next_copy(n).get("excluded"))
        costs = {n:fee(n,pool.cards[n].price,0) for n in names}
        base_picks, base_power = [], []
        for tuning in settings:
            q = Ratings(s,env,tuning=tuning)
            rows = {n:q.next_copy(n) for n in names}
            values = {n:value(x["buyScore"],costs[n]) for n,x in rows.items()}
            payoff = {(n,k):measure(rows[n],k) for n in names for k in range(3)}
            totals = scores[tuning]
            for j,(cards,k,cash) in enumerate(shops):
                best = max((n for n in cards if n in values and costs[n]<=cash and values[n]>0),
                           key=lambda n:(values[n],-costs[n]),default=None)
                if tuning==settings[0]:
                    base_picks.append(best)
                    base_power.append(payoff[best,k][1] if best else 0)
                totals["downside"] += max(0,base_power[j]-(payoff[best,k][1] if best else 0))
                if best:
                    layers,power,lit = payoff[best,k]
                    totals["layers"] += layers
                    totals["combat"] += power
                    totals["activation"] += lit
                    totals["spent"] += costs[best]
                totals["changed"] += (best!=base_picks[j])
    n = len(cases)*samples
    return [dict(weights=list(k),**{a:round(t[a]/n,5) for a in
                     ("layers","combat","downside","activation","spent","changed")}) for k,t in scores.items()]


def run(samples,seed):
    train = compare(TRAIN,seed,samples,GRID)
    test = compare(TEST,seed+1,samples,GRID)
    # 两批不同阵容都满足约束后按平均目标层增量选择，最后一批只做检查。
    ok = [(x,y) for x,y in zip(train,test) if max(x["downside"],y["downside"])<=LIMIT]
    best,_ = max(ok,key=lambda pair:sum(x["layers"] for x in pair))
    selected = tuple(best["weights"])
    pair = list(dict.fromkeys([GRID[0],selected]))
    check = compare(CHECK,seed+2,samples,pair)
    return dict(seed=seed,perCase=samples,trainShops=len(TRAIN)*samples,testShops=len(TEST)*samples,
                checkShops=len(CHECK)*samples,combatLimit=LIMIT,training=train,selected=selected,
                validation=test,check=check)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--samples",type=int,default=2500)
    cli.add_argument("--seed",type=int,default=41635)
    cli.add_argument("--out",type=Path)
    args=cli.parse_args()
    if args.samples<1:
        cli.error("样本数必须大于零")
    result=run(args.samples,args.seed)
    if args.out:
        args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(result)
    if result["selected"]!=TUNING:
        print("本轮建议参数与当前默认值不同，请检查留出样本")
