"""从整队逐张计算变现的损失。分数属于策略估值，每张实体实际返还 1 金。"""
from itertools import combinations

from stronghold.core.board import blocker, is_healer, RULES
from stronghold.strategy.operator_traits import member_bonds, estimate, own_casts, HIRES, affiliations, BONDS
from stronghold.market.market_guards import sale_units
from stronghold.strategy.ratings import counts, activated, stage, battle
from stronghold.market.offer_value import value


def protected_growth(q):
    """只要求保住最后一张，重复牌仍能用于筹资。后备组件是换位潜力，不是已生效的加成。"""
    keep={}
    if q.s["round"]>=15:
        return keep
    if q.held["凛御银灰"] and q.held["华法琳"] and q.held["仇白"]:
        potential=activated(counts([dict(u,deploy=True) for u in q.roster if not u.get("benchOnly")]))
        uses=max((own_casts(u,q.ctx["waveSeconds"],potential,q.layers)
                  for u in q.roster if u["name"]=="仇白" and not u.get("benchOnly")),default=0)
        if ({"灵巧","炎"} & potential.keys() and (uses>7 or q.s["round"]<14)
                and q.limit>=3 and all(any(u["name"]==n and not u.get("benchOnly") for u in q.roster)
                                       for n in ("凛御银灰","华法琳","仇白"))):
            why="华法琳和凛御银灰可同时面向仇白，超过7次开技可突破原上限"
            for n in ("凛御银灰","仇白","华法琳"):
                keep[n]=why
    for u in q.field:
        n=u["name"]
        if n in ("风絮","夕") and any(b in q.active and BONDS[b]["canStack"] for b in affiliations(n)):
            keep[n]=f"保留{n}结算本轮招募叠层（最多{HIRES[n]}次）"
    return keep


def sale_warning(book,selected):
    left={u["name"] for i,u in enumerate(book["roster"]) if i not in selected and not u.get("benchOnly")}
    for n,why in book.get("protect",{}).items():
        if n not in left:
            return f"暂停出售最后一张{n}，{why}"


def check_sell_plan(s,book):
    plan=(s.get("sellPlan") or {}).get("sell")
    if plan:
        sold=sale_units(s,plan)
        return sale_warning(book,{i for i,u in enumerate(s["roster"]) if any(u is a for a in sold)})


def sale_values(q,weights=None):
    """估算当前使用、后备替换、对子、装备和叠层辅助的价值，批量出售再重查人数。"""
    weights=weights or {}
    rows=[]
    protect=protected_growth(q)
    # 只作为转型储备使用，不把尚未上场的成员计入实际激活人数。
    ready=[dict(u,deploy=True) for u in q.roster]
    potential=activated(counts(ready))
    for i,u in enumerate(q.roster):
        n=u["name"]
        v=q.hold[id(u)]
        field=v["field"]
        elite=bool(u.get("elite"))
        power=v["combat"] if field else battle(n,elite,q.ctx["waveSeconds"],q.env,q.active,
                   q.layers,q.shortage,bonds=member_bonds(u))[0]
        # 在场牌重视即战力，后备牌重视能否填补岗位，以及目前是否仍在追同名。
        use=(.46*power+.24*v["stack"] if field else .12*power)+.2*v["score"]
        reasons=[]
        def note(points,label):
            nonlocal use
            use+=points
            reasons.append(label)
        if field:
            note(6,"在场")
            if u is q.stack_core:
                note(24,"叠层核心")
            if v["layers"].get("link"):
                note(8,"搭配"+v["layers"]["link"])
        elif len(q.roster)<=q.limit:
            note(.46*power,"阵容尚未满编，可直接部署")
        if elite:
            note(10,"精锐")
        if q.plain[n]>=2 and not elite:
            note(18 if q.s["round"]<15 else 6,"持有对子")
        if weights.get(n,0)>=60:
            note((weights[n]-50)*.36,"本轮追牌")
        if u.get("equipment") or u.get("extraBond"):
            note(10 if u.get("extraBond") else 5,"带装备或转职")
        if not field and ((blocker(u) and q.shortage["front"]) or (is_healer(u) and q.shortage["heal"])):
            note(10,"可补当前缺口")
        if not field and q.s["round"]<15:
            less=activated(counts(ready[:i]+ready[i+1:]))
            pivot=sorted(b for b,k in potential.items() if b not in q.active and stage(b,k)>stage(b,less.get(b,0)))
            if pivot:
                note(min(14,6*len(pivot)),"可调入点亮"+"、".join(pivot))
            # 只计下一次能触发的叠层潜力，已拿到的赠品与获得时效果不再计一次。
            nxt=estimate(n,elite,q.active,q.ctx,q.neighbors(n,q.field))
            gain=sum(nxt["gain"].values())+nxt.get("support",0)
            if gain and not v["layers"]["gain"]:
                note(min(12,gain)*(.5 if q.s["round"]==14 else 1),"可调入叠层")
        if n in ("华法琳","风絮","空弦","霍尔海雅","云迹") and q.s["round"]<14 and q.held[n]==1:
            # 只保护实际有目标的成长组件。
            if any(b in q.active or b in q.focus.need for b in member_bonds(u)):
                note(9,"道中成长")
        last=n in protect and q.held[n]==1
        if last:
            note(32,protect[n])
        rows.append(dict(index=i,uid=u.get("uid"),name=n,elite=elite,field=field,refund=1,
                         use=round(use,1),why=reasons,keep=bool(last or u.get("keep") or u.get("fixed"))))
    return dict(rows=rows,roster=q.roster,active=q.active,layers=q.layers,round=q.s["round"],protect=protect)


def group_loss(book,selected):
    """每次重算整组移除后的档位，不能把两张分别可卖的牌直接相加。"""
    removed={a["index"] for a in selected}
    remaining=[u for i,u in enumerate(book["roster"]) if i not in removed]
    before=book["active"]
    after=activated(counts(remaining))
    lost=sorted(b for b,k in before.items() if stage(b,k)>stage(b,after.get(b,0)))
    impact=sum(a["use"] for a in selected)
    for b in lost:
        impact+=20+min(30,.2*book["layers"].get(b,0))
    if any(a["field"] for a in selected):
        for role in (blocker,is_healer):
            if (any(role(book["roster"][a["index"]]) for a in selected if a["field"])
                    and not any(role(u) and (u.get("pos") or u.get("deploy")) for u in remaining)):
                impact+=30
    return round(impact,1),lost


def trade(book,item,cash,bench,*,lock=False,reserve=0):
    """只为眼前这张牌补差价或腾一个空位，不动预留资金。净分非正就保留原阵容。"""
    full=bench>=RULES["maxDeck"]
    need=max(item["cost"]-cash,int(full))
    if need<=0:
        return
    rows=[a for a in book["rows"] if not a["keep"] and a["name"]!=item["name"]]
    if need>len(rows):
        return
    gain=value(item["score"],item["cost"]-need)
    # 可直接锁整店时，变现的收益主要是早一轮上场。不能把锁住的另一张也算成买入收益。
    if lock and not item.get("merge"):
        gain*=.5
    gain=round(gain,1)
    best=None
    for sold in combinations(rows,need):
        if full and all(a["field"] for a in sold):
            continue
        if sale_warning(book,{a["index"] for a in sold}):
            continue
        if best and sum(a["use"] for a in sold)>=best["loss"]:
            continue
        loss,lost=group_loss(book,sold)
        if "远见" in lost or (best and loss>=best["loss"]):
            continue
        best=dict(sell=[dict(a) for a in sold],buy=item["name"],refund=need,
                  balance=cash+reserve+need-item["cost"],loss=loss,lost=lost,
                  gain=gain,net=round(gain-loss,1))
    if best:
        best["worth"]=best["net"]>0
    return best
