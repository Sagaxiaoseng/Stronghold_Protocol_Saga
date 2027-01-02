"""比较留钱等普通店、现在拿到不同名投资人、使用定向招募三种选择。"""
from math import fsum

from stronghold.market.investor_odds import completion, snapshot
from stronghold.market.lee_income import lee_value


def model(q,pool,window,*,yan,miracle):
    """只存小型、可序列化的快照。概率来自余池，未来的购买频率是估计值。"""
    from stronghold.market.economy import pool_hit
    s=q.s
    data=snapshot(pool,window["seek"])
    def hit(name):
        card=pool.cards.get(name)
        if (not card or card.banned or not card.remaining or card.tier>pool.level
                or name in getattr(q,"noRecruit",())):
            return 0.
        return pool_hit(pool,pool.level,[name])

    # 触发次数和等价收益分开。金仇白被铃兰触发一次仍只算一次，收益翻倍。
    links=window["nextGain"]/(window["times"]-1)
    rates=[]
    if yan:
        rates.append(("仇白",hit("仇白"),2.))
        if window["tokenSpace"]>=window["times"]:
            rates.append(("诗怀雅",hit("诗怀雅"),1.))
    if window.get("courtyard"):
        # 承曦格雷伊的额外装备不是现金。按一次随机掉落的机会估计，不预支指定材料。
        if window["tokenSpace"]>=window["times"]:
            rates.append(("承曦格雷伊",hit("承曦格雷伊"),1.))
    if miracle:
        rates.extend([("逻各斯",hit("逻各斯"),3.),("锏",hit("锏"),2.)])
    # 不假设未来每一对都能碰到缪尔赛思，也不把奖励提前记为已有球。
    pairs=[hit(n) for n in q.five["pairs"]] if q.five else []
    orb=q.five["ifMerged"] if q.five and s.get("transferTargets")!={} else 0.
    return dict(pool=data,yan=yan,miracle=miracle,lee=lee_value(s),rates=rates,
                pairs=pairs,orb=orb,linkGold=links/3,links=window["links"],
                free=s.get("free",0),rebate=pool.rebate if "奇迹" in q.active else 0.,
                rolls=getattr(q,"investorRolls",None))


def _forecast(w,held,cash):
    """每个休整期分别估算能否组齐，越晚点亮可兑现的次数越少。"""
    m=w["model"]
    data=m["pool"]
    cards=data["cards"]
    held=set(held)
    remain=set(w["seek"])-held
    need=max(0,w["need"]-len(held))
    # 新获得的不同名每名从库存扣一张，余下同名牌仍占抽取分母。
    stock=dict(data,total=data["total"]-len(held),
               top=data["top"]-sum(cards[n][2] for n in held))
    minimum=sum(sorted(cards[n][1] for n in remain)[:need])
    budget=max(0,cash-w["floor"])
    # 默认本轮最多再付费刷两次。后续每轮自然店一次、付费两次、另有四金可用于买牌。
    # 返刷只影响预计能看几家店，不加到可支付余额。各阶段累计预算是近似上界。
    paid=min(2,max(0,budget-minimum))
    factor=1/max(.25,1-m["rebate"])
    shops=int((m["free"]+paid)*factor)
    if m["rolls"] is not None:
        shops=min(shops,m["rolls"])
        paid=min(paid,max(0,shops-m["free"]))
    budget-=paid
    total=expected=gold=ball=0.
    seen=0
    # R14 只评估当下最后一名，不把未来盲刷算作开投资人的机会。
    for step in range(max(1,14-w["round"])):
        if step==1 and w.get("nextPool"):
            # 升本后的保底、分母和可选名单都发生变化。忽略本轮其余店，保守计算。
            data=w["nextPool"]
            remain=set(w["futureNames"])-held
            stock=dict(data,total=data["total"]-len(held),
                       top=data["top"]-sum(data["cards"][n][2] for n in held))
            seen=0
        if step:
            future=w.get("futureVision",0)
            shops=1+int((2+future//2)*factor)
            budget+=4+future-future//2
        seen+=shops
        p=completion(stock,remain,need,seen,budget) if w["round"]<14 else float(not need)
        # 本期末到下次休整的一次铃兰。R13 后阵型保持到 R15 时尚有两次。
        times=2 if w["round"]+step==13 else 1
        expected+=p*times*m["links"]
        gold+=p*times*m["linkGold"]
        # 本轮先买到投资人才能触发后续购买。刚刚补齐时仅计约半轮的机会。
        ready=(total+p)/2 if need else 1.
        for _,rate,unit in m["rates"]:
            count=ready*(1-(1-rate)**shops)
            expected+=count
            gold+=count*unit
        for rate in m["pairs"]:
            ball+=ready*m["orb"]*(1-rate)**(seen-shops)*(1-(1-rate)**shops)
        total=p
    expected+=ball
    gold+=3*ball
    return dict(chance=total,triggers=expected,benefit=gold*(w["times"]-1),
                shops=seen,followCost=total*max(0,minimum-need))


def _value(w,base,held,cash,cost,*,gear=False):
    m=w["model"]
    after=_forecast(w,held,cash-cost)
    gain=after["benefit"]-base["benefit"]
    lee=m["lee"]["present"] if "老鲤" in held else 0.
    # 未来可卖回的单张只参与比较。电话落空不保证回收任何一金。
    opportunity=cost-len(held)+after["followCost"]-base["followCost"]
    if held and w.get("slotDebt"):
        opportunity+=.5*w["slotDebt"]
    # 流动资金越接近底线，用一笔钱买掉下次刷新机会的代价越高。
    spare=max(0,cash-cost-w["floor"])
    pressure=max(0,3-spare)*min(1,cost/3)*.5
    net=gain+lee-opportunity-pressure
    progress=after["chance"]-base["chance"]
    score=54+5*net+14*progress+min(10,3*after["triggers"])
    # 即使最终没凑齐，单拿老鲤也可以回本。不能为尚未购买的后续成员扣掉这条独立路线。
    if len(held)==1 and lee:
        score=max(score,61+5*(lee+1-cost)-2*pressure)
    if m["miracle"] and held:
        score+=10
    if gear and not held:
        score=0.
    return dict(score=max(0.,min(98.,score)),chance=after["chance"],expected=after["triggers"],
                extra=gain,lee=lee,opportunity=opportunity+pressure,net=net)


def _describe(base,stats):
    info={k:round(v,4) for k,v in stats.items()}
    info.update(baseline=round(base["chance"],4),shops=base["shops"],score=round(stats["score"],1))
    info["why"]=(f"预计三投资成型率{base['chance']:.0%}→{info['chance']:.0%}，"
                 f"预计受益{info['expected']:.1f}次，机会成本约{info['opportunity']:.1f}金")
    return info


def card_value(w,name,cash,price):
    if not w or name not in w["seek"]:
        return
    base=_forecast(w,(),cash)
    info=_describe(base,_value(w,base,(name,),cash,price))
    info["affordable"]=cash-price>=w["floor"]
    if w.get("staging"):
        info.update(staging=True,need=w["need"],slotDebt=w["slotDebt"],nextLevel=bool(w.get("nextPool")))
    if not info["affordable"]:
        info["score"]=0
    if name=="老鲤":
        info["why"]+=f"，老鲤剩余名义收入{w['model']['lee']['income']}金"
    return info


def score_investor(q,n,row):
    """单卡原有战力和经济收益独立保留，三投资人的估值与之取高，不叠加两次。"""
    from stronghold.market.yan_trade import investor_plan
    if n=="老鲤":
        row["leeIncome"]=lee_value(q.s)
    if q.held[n] or row.get("excluded") or row.get("defer"):
        return
    w=investor_plan(q)
    if not w or n not in w["seek"]:
        return
    cash=q.s.get("coins",0)-getattr(q,"investorReserve",q.s.get("upgradeReserve",0))
    price=w["model"]["pool"]["cards"][n][1]
    info=card_value(w,n,cash,price)
    row["investor"]=dict(info,independent=row["buyScore"])
    if info["score"]>=60 and not row["breaks"]:
        for key in ("buyScore","plainBuyScore"):
            row[key]=max(row[key],info["score"])
        row["reasons"].append(info["why"])


def group_value(w,group,cash,target):
    """本店一次补齐并买入一张获益牌，比较同店直接拿获益牌。"""
    price=sum(x["cost"] for x in group)
    wallet=cash-target["cost"]
    base=_forecast(w,(),wallet)
    stats=_value(w,base,[x["name"] for x in group],wallet,price)
    extra=(2 if target["name"]=="仇白" else 1)*(w["times"]-1)
    stats["extra"]+=extra
    stats["net"]+=extra
    stats["expected"]+=1
    stats["score"]=min(98,stats["score"]+5*extra+3)
    return _describe(base,stats)


def recruit_value(window,outcomes,cash,price,*,hr=False,owned=False):
    """同一组寻呼候选只选价值最高的一人。进阶通讯机按同时获得的不同名字算。"""
    if not window.get("model"):
        return dict(score=0,chance=0,baseline=0,why="缺少余池信息")
    base=_forecast(window,(),cash)
    cards=window["model"]["pool"]["cards"]
    rows=[]
    cache={}
    for names,p in outcomes.items():
        if p<=0:
            continue
        groups=[tuple(names)] if not names or window.get("recruitAll") else [(n,) for n in names]
        values=[]
        for group in groups:
            if group not in cache:
                cost=price+(sum(cards[n][1] for n in group) if hr else 0)
                cache[group]=_value(window,base,group,cash,cost,gear=True)
            values.append(cache[group])
        rows.append((p,max(values,key=lambda v:(v["score"],v["net"]))))
    stats={k:fsum(p*v[k] for p,v in rows) for k in rows[0][1]}
    # 已有道具没有本次买价。低概率未中时仍可先核对，不抬高直接招募概率。
    if owned:
        stats["score"]=min(98.,stats["score"]+5)
    return _describe(base,stats)
