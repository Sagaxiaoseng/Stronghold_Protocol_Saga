"""分档刷新时，按已确认的持牌寻找只缺一名的关键盟约。"""
from stronghold.strategy.operator_traits import CORE, DATA, member_bonds, affiliations
from stronghold.strategy.miracle import market


def missing_members(q):
    """在场和可调入的成员分开数。已有第三人时只提示调入，不追第四人。"""
    held={b:{} for b in CORE}
    field={b:set() for b in CORE}
    for u in q.roster:
        for b in member_bonds(u):
            if b not in held:
                continue
            n=u["name"]
            held[b][n]=u
            if u.get("pos") or u.get("deploy"):
                field[b].add(n)
    gaps={}
    pending={}
    for b,roster in held.items():
        threshold=q.thresholds[b][0]
        if b in q.active or not roster:
            continue
        # 调和只取当前已在场的贡献。同名金卡、白卡和转职重复全都去重。
        count=len(roster)+int(bool(q.raw["调和"]))
        anchors={n for n in roster if (DATA[n].get("tier") or q.s.get("custom",{}).get(n,0))>=4}
        key=b=="谢拉格" and {"凛御银灰","圣聆初雪"}<=roster.keys()
        focused=b in q.focus.need or q.layers.get(b,0)>0
        if not (key or len(anchors)>=2 or (focused and anchors)):
            continue
        bench=[n for n in roster if n not in field[b]]
        # 首领轮没有任何该阵营干员上场时，避免只为两个备选挂件提出整队换位。
        if q.s["round"]>=14 and not field[b] and not (key or q.layers.get(b,0) or b in (q.s.get("bondGoals") or {})):
            continue
        if count>=threshold:
            if bench:
                pending[b]=bench
        elif count==threshold-1:
            gaps[b]=dict(held=sorted(roster),bench=bench,priority=key or len(anchors)>=2)
    return gaps,pending


def room_for(q, names):
    """只验证互不冲突的合法空格存在。站位、射程和朝向仍需部署时规划。"""
    if not q.board or len(q.field)+len(names)>q.limit or any(not a.get("pos") for a in q.field):
        return False
    empty=set(q.board.grid)-{tuple(a["pos"]) for a in q.field}
    choices=sorted(([p for p in empty if q.board.legal({"name":n},p)] for n in names),key=len)
    def assign(i,used):
        return i==len(choices) or any(assign(i+1,used|{p}) for p in choices[i] if p not in used)
    return assign(0,set())


def reweight(previous,table):
    """比较本批开始时的局面与此刻，避免每次买入后反复加同一笔分。"""
    for n,v in table.items():
        old=previous["table"].get(n)
        if not old or v["model"]==0 or v["reason"] or v["firstPart"]:
            continue
        base=old.get("baseline",old["dynamic"])
        delta=v["dynamic"]-base
        if abs(delta)<.01:
            continue
        v["baseline"]=base
        # 名单内牌的动态分差按全额计入，85/15 已计了 15%。其余只到复核档。
        if v["model"] is not None:
            move=max(-25,min(25,.85*delta))
            v["score"]=round(min(100,max(0,v["score"]+move)),1)
        elif delta>=15 and v["kind"]=="unit" and v["dynamic"]>=60:
            v["score"]=max(v["score"],round(min(74,v["dynamic"]),1))


def update_targets(q,orders,table):
    """在本批次基础分上重建候选，上一笔的临时加分不传给下一笔。"""
    if not orders.get("dynamicTargets",True) or q.s["round"]<=2:
        return {},{}
    gaps,pending=missing_members(q)
    if not gaps:
        return {},pending
    pool=market(q.s)
    for b,need in gaps.items():
        candidates=[]
        for n,card in pool.cards.items():
            if (n not in table or n in need["held"] or card.tier>q.s["level"] or not card.remaining
                    or b not in affiliations(n)):
                continue
            v=table[n]
            if v["model"]==0 or v["reason"] or v["merge"] or q.held[n]:
                continue
            # 原本只做过渡的低阶卡也能成为第三人，缺部署位时先复核换人。
            fit=room_for(q,[*need["bench"],n])
            auto=bool(fit and need["priority"] and not q.danger and q.s["round"]<14
                      and not q.s.get("setupPending") and q.s.get("remainingSeconds",99)>5
                      and not (q.s.get("target") or q.s.get("targets")))
            benefit=round(min(8,.08*v["dynamic"])-1.5*(v["cost"]-2),1)
            lift=round((86 if auto else 69)+benefit,1)
            why=f"{'、'.join(need['held'])}已持有，补{n}可开{b}"
            if need["bench"]:
                why+="，需调入"+"、".join(need["bench"])
            why+="，需确认换位" if not fit else "，部署后生效"
            candidates.append(n)
            if lift>v["score"]:
                v.update(initial=v.get("initial",v["score"]),score=lift,
                         opportunity=dict(bond=b,auto=auto,why=why))
        need["candidates"]=sorted(candidates,key=lambda n:(-table[n]["score"],table[n]["cost"],n))
    return gaps,pending


def changes(old,new):
    """只展示跨越档位的变化，完整表留在本地。"""
    low,high=new["orders"].get("low",60),new["orders"].get("high",80)
    def band(x):
        return int(x>=low)+int(x>=high)
    result=[]
    for n,v in new["table"].items():
        before=old["table"].get(n,{}).get("score",0)
        if band(before)!=band(v["score"]):
            result.append([n,before,v["score"]])
    return sorted(result,key=lambda x:-abs(x[2]-x[1]))
