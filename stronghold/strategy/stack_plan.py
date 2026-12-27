"""可执行的叠层站位与选牌修正。建议站位和已结算层数始终分开。"""
from collections import Counter
from itertools import combinations

from stronghold.core.board import DIRECTIONS
from stronghold.strategy.operator_traits import estimate, extra_bond

# 低本能多回合持续叠灵巧的牌。参考分与首张购买分分开，均不改面板伤害。
AGILITY = {"卡达":10, "陨星":14, "云迹":8}
WARF, ARCHER = "华法琳", "空弦"


def early_agility(q,n,active,v,bench):
    r=q.s["round"]
    if (q.danger or bench or q.held[n] or r>8 or
            ("灵巧" in (q.s.get("bans") or ()) and "灵巧" not in active)):
        return 0
    gain=v["gain"].get("灵巧",0)
    if n not in AGILITY:
        return 6 if r<=2 and "灵巧" in active and (gain or v["acquire"].get("灵巧")) else 0
    # 没亮时只给开局留种的价值。首两回合尽快上两名不同成员，后续按实际触发给分。
    if "灵巧" not in active:
        return AGILITY[n]+8 if r<=2 else 0
    if not gain:
        return 0
    return round((AGILITY[n]+min(9,3*gain))*(1 if r<=2 else .6 if r<=4 else .25),1)


def legal(q,n,pos):
    if not (1<=pos[0]<=7 and 1<=pos[1]<=4):
        return False
    if pos in map(tuple,q.s.get("avoidTiles",())):
        return False
    if q.board is None:
        return True
    from stronghold.core.terrain import blast_zone
    if q.board.grid.get(pos)=="!" or (q.s["round"]<=4 and pos in blast_zone(q.s,q.board)):
        return False
    return q.board.legal({"name":n},pos)


def benefit(q,gain):
    need=q.ctx.get("focusNeed",{})
    weights=q.ctx.get("focusWeight",{})
    return sum(k+min(k,need.get(b,0))*weights.get(b,1) for b,k in gain.items())


def archer_pair(q,first,second,active,field,slot=None):
    """第一张不挪格，第二张可以上空格或指定的换位格。只检查两张对向后的合计。"""
    if not first.get("pos") or q.s["round"]>=15:
        return None
    x,y=first["pos"]
    occupied={tuple(u["pos"]) for u in field if u is not second and u.get("pos")}
    choices=[]
    if not legal(q,ARCHER,(x,y)):
        return None
    for direct,(dx,dy) in DIRECTIONS.items():
        if first.get("fixed") and first.get("facing") and first["facing"]!=direct:
            continue
        pos=x+dx,y+dy
        if (slot and tuple(slot)!=pos) or pos in occupied or not legal(q,ARCHER,pos):
            continue
        reverse=next(k for k,v in DIRECTIONS.items() if v==(-dx,-dy))
        if second.get("fixed") and (tuple(second.get("pos") or ())!=pos or second.get("facing",reverse)!=reverse):
            continue
        moves=[dict(uid=u.get("uid"),pos=list(dst),facing=d) for u,dst,d in
               ((first,(x,y),direct),(second,pos,reverse))]
        changes=sum(tuple(u.get("pos") or ())!=tuple(a["pos"]) or u.get("facing")!=a["facing"]
                    for u,a in zip((first,second),moves))
        choices.append((changes,moves))
    if not choices:
        return None
    total=Counter()
    for a,b in ((first,second),(second,first)):
        ctx=dict(q.ctx,extraBond=extra_bond(a))
        total.update(estimate(ARCHER,bool(a.get("elite")),active,ctx,[b])["gain"])
    if not total:
        return None
    changes,moves=min(choices,key=lambda a:a[0])
    return dict(units=moves,changes=changes,nextRest=dict(total))


def second_archer(q,field,active,slot,elite,bench):
    if bench or q.danger or q.s["round"]>=14:
        return None
    plans=[]
    for u in field:
        if u["name"]!=ARCHER:
            continue
        pair=archer_pair(q,u,dict(name=ARCHER,elite=elite),active,field,slot)
        if not pair:
            continue
        prior=q.hold[id(u)]["layers"]["gain"]
        extra=benefit(q,pair["nextRest"])-benefit(q,prior)
        if extra>0:
            # 作为配合加分，不再把两人合计加进新卡个人的 gain。
            pair["bonus"]=round(min(18,1.6*extra),1)
            plans.append(pair)
    return max(plans,key=lambda a:a["bonus"],default=None)


def stack_plan(q):
    """给当前在场干员提出朝向建议。华法琳同档不重复指向同一人，金白可以。"""
    if q.danger or q.s["round"]>=14:
        return None
    result={}
    placed=[u for u in q.field if u.get("pos")]
    archers=[u for u in placed if u["name"]==ARCHER]
    plans=[]
    for a,b in combinations(archers,2):
        p=archer_pair(q,a,b,q.active,placed)
        if p and a.get("facing") and b.get("facing"):
            old=sum(benefit(q,q.hold[id(u)]["layers"]["gain"]) for u in (a,b))
            if benefit(q,p["nextRest"])<old:
                continue
        if p:
            plans.append(p)
    best=max(plans,key=lambda p:(benefit(q,p["nextRest"]),-p["changes"]),default=None)
    occupied={tuple(u["pos"]) for u in placed}
    if best:
        result["archers"]=best
        occupied.update(tuple(a["pos"]) for a in best["units"])
        # 调整空弦后，华法琳按建议的新位置选人。
        for a in best["units"]:
            if a["uid"] is not None:
                placed=[dict(u,pos=a["pos"]) if u.get("uid")==a["uid"] else u for u in placed]
    if not q.held[WARF]:
        return result or None
    result.update(core=WARF,aims=[])
    used=set()
    for src in sorted((u for u in placed if u["name"]==WARF),key=lambda u:not u.get("elite")):
        gold=bool(src.get("elite"))
        options=[]
        for target in placed:
            dst=tuple(target["pos"])
            if src is target or (gold,dst) in used:
                continue
            gain=estimate(WARF,gold,q.active,q.ctx,[target])["gain"]
            if not gain:
                continue
            for facing,(dx,dy) in DIRECTIONS.items():
                pos=dst[0]-dx,dst[1]-dy
                stay=pos==tuple(src["pos"])
                if not stay and (pos in occupied or not legal(q,WARF,pos)):
                    continue
                aim=dict(uid=src.get("uid"),elite=gold,pos=list(pos),facing=facing,
                         target=target["name"],at=list(dst),conditional=gain)
                options.append(((benefit(q,gain),stay,src.get("facing")==facing),aim))
        if options:
            pick=max(options,key=lambda a:a[0])[1]
            used.add((gold,tuple(pick["at"])))
            occupied.add(tuple(pick["pos"]))
            result["aims"].append(pick)
    if not result["aims"]:
        result["note"]="先部署华法琳，对准已点亮盟约且能频繁开技的干员"
    return result
