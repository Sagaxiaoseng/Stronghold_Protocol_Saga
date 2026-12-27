"""逐回合从种子重放到当前商店，查看当下的购买分、站位与接敌预测。"""
from stronghold.replay.agile import replay as g
from stronghold.replay.agile.positions import arrange_best
from stronghold.market.economy import evaluate
from stronghold.strategy.lineup_value import agility_sources
from copy import deepcopy
from collections import Counter
from stronghold.core.board import blocker,reach
steps=g.read("决策.json")
def seek(a="",pick=None,verbose=True):
    rows=g.replay(steps)
    assert g.life and (not rows or rows[-1].get("qualify",True))
    g.start(len(steps)+1,pick)
    for op in a.split():g.action(op)
    if verbose:show()
def decision():
    s=g.context()
    p,_=g.plan(s)
    s.update(store=[n for n in g.offers if n],route="自动",hires=g.hires,free=g.free_roll,upgradeCost=g.upgrade,inventory=g.inv,eliteChoices=g.bag)
    return evaluate(s,p),p
def show():
    print("R",g.r,g.kind,"HP",g.life,"钱",g.money,"本",g.level,"升",g.upgrade,"D",g.rolls,"免费",g.free_roll,"装备",g.inv,"晋升",g.bag)
    print(g.join(dict.fromkeys(v["gate"]+v["name"]+"×"+str(v["count"]) for v in g.groups)))
    print(" ".join((n+str(g.price(n)) if n else "-") for n in g.offers))
    print(" ".join(g.label(u)+":"+g.pt(u) for u in g.army),g.active(),dict(g.layers))
    a,p=decision()
    print(p["verdict"],a["next"]["text"],[x['name'] for x in a.get("routePlan",{}).get("picks",[])],
          [(x["name"],x.get("rating",x.get("gear",{})).get("buyScore")) for x in a["offers"]], [(x["name"],x["score"])for x in a.get("eliteChoices",[])])
def assess(board,reserves=()):
    d=arrange_best(board,reserves)
    print(d)
    return d
def commit(ops,board,note,pick=None,reserves=()):
    seek(ops,pick,False)
    d=assess(board,reserves)
    z=dict(act=ops,note=note,pick=pick,reserves=reserves,**d)
    row=g.finish(z)
    assert row["battle"]["loss"]==z["selectedLoss"]
    steps.append(z)
    g.save("决策.json",steps)
    print("已结算",row["round"],"HP",g.life,"新增",row["delta"],"有效",row["effective"],"赏",row["reward"],"耗时",row["battle"]["seconds"],"战况",[(k,v)for k,v in row["battle"].items()if k in ("leaks","timeout","bossLeft","killed","remaining")])
    if g.life and g.r<15 and row.get("qualify",True):
        g.start(g.r+1)
        show()
