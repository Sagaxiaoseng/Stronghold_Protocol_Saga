"""洛洛维按当前店面和余池比较四本三连、五本直搜及装备成本。"""
from stronghold.core.board import shop
from stronghold.strategy.victoria import M,J,STAINLESS,KNIFE


def timing(q,pool,choices,roll_buy):
    s=q.s
    lv,r=s["level"],s["round"]
    free=s.get("free",0)
    vision=q.layers.get("远见",0)
    v=q.victoria
    card=pool.cards.get(M)
    need=bool(card and card.remaining and q.held[M]==q.plain[M])
    missing=[n for n in (J,STAINLESS) if not q.held[n] and n in pool.cards and pool.cards[n].remaining]
    choice=0.
    if need and card.tier==5:
        size=pool.counts[4]
        choice=shop.at_least_one(size,card.remaining,min(3,size))
    # 在四本继续追现有对子时，只给一次随机三选一的期望，不能预支莫菲丝。
    pairs=[n for n,k in q.plain.items() if k==2 and n in pool.cards and pool.cards[n].remaining]
    ladder=[]
    for row in choices:
        k,w=row["level"],row["wallet"]
        pair=roll_buy(pool,k,pairs,w,free,vision) if k==4 else 0.
        direct=roll_buy(pool,k,[M],w,free,vision) if need else 0.
        setup=roll_buy(pool,k,missing,w,free,vision)
        count=sum(max(0,shop.gear_capacity(n)-pool.gear_held[n]) for n,g in shop.GEAR.items() if g["tier"]<=k)
        single=max(0,shop.gear_capacity(KNIFE)-pool.gear_held[KNIFE])/max(1,count) if k>=3 else 0.
        chance=1-(1-single)**(free+max(0,w-2)) if w>=2 else 0.
        # 调整的是相对运营价值，普通刷新直接收益已经在 comparison 内计算。
        access=26*(pair*choice+direct)+14*setup+12*chance*(v["gear"][KNIFE]<2)
        ladder.append(dict(level=k,viaPair=round(pair*choice,4),direct=round(direct,4),
                           knife=round(chance,4),setup=round(setup,4),access=round(access,2)))
    prefer_four=bool(lv<=4 and (not need or r<9 or
        (r<12 and (missing or pairs and not v["gear"][KNIFE]) and not pool.guarantee)))
    for row,odds in zip(choices,ladder):
        k=row["level"]
        delta=odds["access"]-ladder[0]["access"]
        hold=k>lv and (k>=6 or (k==5 and (prefer_four or row["wallet"]<4+int(not free))))
        if k>lv:
            if lv==1 and k==2:
                delta+=10 if r>=2 and q.roster else 0
            if lv<=2 and k>=3:
                ready=q.plain["云迹"]>=2 or q.held["云迹"]>q.plain["云迹"] or q.held["空弦"] and q.held["渡桥"]
                delta+=16 if r>=6 or ready else -12
            if lv<=3 and k==4:
                delta+=10+min(14,4*max(0,r-5)) if missing or need else 0
            if k==5:
                # 道中缺叠层引擎先留本。最后四轮不再允许早期缺件压过终端的出场窗口。
                delta+=8*int(pool.guarantee)+5*max(0,r-10)+7*int(not q.held[M])
                if r<12:
                    delta-=8*len(missing)+min(12,len(pairs)*4)
                elif need and odds["direct"]>0:
                    delta+=min(13,55*odds["direct"])+5*int(not q.held[M])
        row.update(levelDelta=round(delta,2),victoriaHold=hold)
    reason=("尽早升至四本找杰西卡、白铁，保留升级后的买牌费" if lv<4 else
            "保留四本，补杰西卡、白铁、装备和三连" if prefer_four else
            "比较五本直搜莫菲丝与四本碰牌，升级后留出刷新和购买费用" if lv<=4 else
            "留五本完成终端和辅助，不为六阶稀释装备池")
    return dict(preferFour=prefer_four,reason=reason,odds=ladder,missing=missing,pairs=pairs,
                needMorphis=need,guaranteed=pool.guarantee)


def choose(s,q,result,reserve):
    """使用共享报价，不替代危险局的救场或特殊交易核对。"""
    lv=s["level"]
    cash=s["coins"]-reserve
    if s.get("target") or s.get("targets") or not q.roster or s.get("sellPlan"):
        return
    rows=result["comparison"]
    now=rows[0]
    before_roll=0 if s.get("free") else 1
    upgrade=next((row for row in rows if row["level"]==lv+1 and not row["defer"]),None)
    candidates=[a for a in result["offers"] if a["cost"]<=cash and not a.get("defer") and
                not a.get("avoidSale") and not a.get("hireTrade") and a["value"]>0]
    best=max(candidates,key=lambda a:a["value"],default=None)
    investment=best and best.get("gear",{}).get("investment") and (
        best["value"]>max(now["net"] or 0,(upgrade or {}).get("net") or 0))
    high=best and (investment or best["value"]>=34 or best["name"] in (M,J,KNIFE,STAINLESS))
    if high and (best.get("rating",{}).get("victoria") or best.get("gear",{}).get("victoria")):
        return dict(op="gear" if best.get("gear") else "buy",name=best["name"],cost=best["cost"],
                    slot=best["slot"],text=best.get("gear",{}).get("reason") or best["rating"]["victoria"]["reason"])
    if not upgrade or high:
        return
    wallet=upgrade["wallet"]
    if q.danger and (lv<3 or wallet<3+before_roll or best and best["value"]>=18):
        return
    late=lv==4 and s["round"]>=12 and result["victoria"]["needMorphis"]
    due=lv in (2,3) and (s["round"]>=6 or lv==3 and result["victoria"]["pairs"])
    feasible=wallet>=before_roll+(4 if lv==4 else 3)
    if lv==1 and s["round"]>=2 and len(q.roster)>=2 and not q.danger:
        due=True
    if (feasible or due and not q.danger and not best) and (
            due or late or (upgrade["net"] or 0)>max(0,now["net"] or 0,best["value"] if best else 0)):
        return dict(op="upgrade",level=lv+1,cost=s["upgradeCost"],
                    text=f"洛洛维升至{lv+1}本，重读商店和余款。" + result["victoria"]["reason"])
