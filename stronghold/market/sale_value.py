"""从整队逐张计算变现的损失。分数属于策略估值，每张实体实际返还 1 金。"""
from collections import Counter
from itertools import combinations

from stronghold.core.board import blocker, is_healer, RULES, OPS, shop
from stronghold.strategy.operator_traits import member_bonds, estimate, own_casts, HIRES, affiliations, BONDS, trait_sale, faces, ACQUIRE
from stronghold.market.market_guards import sale_units, INVESTOR_MIN, vision_guard
from stronghold.market.lee_income import lee_loss
from stronghold.market.yan_trade import yan_line, investor_candidates, suzuran_qiu
from stronghold.strategy.ratings import counts, activated, stage, battle
from stronghold.strategy.roster_value import IBERIA_CORE, IBERIA_MEDICS, mech_healing
from stronghold.strategy.bond_goals import tier_weight
from stronghold.strategy.finishers import main_plan, CHEN, BLAZE
from stronghold.strategy.miracle import fee, market
from stronghold.market.offer_value import value


# ACQUIRE 只含固定数值叠层。截云按等级结算，其余还包括赠品、特殊刷新和转职球。
ON_GAIN=set(ACQUIRE)|{"截云","奥斯塔","承曦格雷伊","车尔尼","卡涅利安","耶拉","凯瑟琳",
                      "奥尔佳","诗怀雅","灵知","缪尔赛思"}


def yan_funding(q):
    """只为当前终端和玩家点名的关键干员考虑变现，不能以投资人熄灭前的收益买获得牌。"""
    plan=main_plan(q.routes)
    carry=(plan.get("finishers") or [BLAZE if q.s.get("route")=="炎迅捷" else CHEN])[0]
    targets=q.s.get("targets") or []
    if isinstance(targets,str):
        targets=[targets]
    return [n for n in dict.fromkeys([carry,q.s.get("target"),*targets]) if n in OPS and n not in ON_GAIN]


def protected_growth(q):
    """只要求保住最后一张，重复牌仍能用于筹资。后备组件是换位潜力，不是已生效的加成。"""
    keep={}
    plan=main_plan(q.routes)
    for n in plan.get("finishers",[])[:1]:
        if any(u["name"]==n and not u.get("benchOnly") and not u.get("unavailable") for u in q.roster):
            keep[n]=plan["name"]+"的主输出，卖出前先复核替代人选"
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
    if "伊比利亚" in q.primary_goals and not q.danger:
        for n in IBERIA_CORE:
            if q.held[n]:
                keep[n]="伊比利亚主线，保留蓝毒作为后期输出" if n=="蓝毒" else "保留旅骨和海沫的售价叠层组合"
    # 风絮和华法琳同场既可结算双盟约，也能稳定覆盖。仅剩这两个来源时先复核换人。
    available=[u for u in q.roster if "聚合" in member_bonds(u) and not u.get("benchOnly")
               and not u.get("unavailable")]
    if (q.limit>=2 and {u["name"] for u in available}=={"华法琳","风絮"}
            and any(u in q.field for u in available)
            and (q.danger or q.s.get("hires") or "炎" in q.active)):
        for n in ("华法琳","风絮"):
            keep[n]="仅有风絮和华法琳可开二聚合，优先保留双回复及招募叠层"
    if mech_healing(q) and all(q.held[n] for n in IBERIA_MEDICS):
        for n in IBERIA_MEDICS:
            keep[n]="械前保留本家双聚合，换位覆盖海沫"
    return keep


INVESTOR_RESERVE="铃兰正对仇白，先卖其他闲牌，保留两名不同投资人等待第三名"


def reserve_investors(q):
    """差一名且有下一次触发机会才留牌。高危局先补战力，不预支未点亮的倍率。"""
    if q.danger or q.s["round"]>=15 or not suzuran_qiu(q.s):
        return False
    state=dict(q.s,active=q.active,layers=q.layers)
    return bool(investor_candidates(state,market(state)))


def sale_warning(book,selected,*,buy=None,shortage=None):
    left={u["name"] for i,u in enumerate(book["roster"]) if i not in selected and not u.get("benchOnly")}
    for n,why in book.get("protect",{}).items():
        if n not in left:
            return f"暂停出售最后一张{n}，{why}"
    if any(i in selected for i in book.get("supportsQiu",())):
        return "凛御银灰正在面向仇白，保留当前叠层组合"
    reserve=book.get("yanInvestorReserve")
    investors=reserve or book.get("yanInvestors")
    if not investors or not selected or not selected.intersection(investors):
        return
    rows=book["rows"]
    names={rows[i]["name"] for i in investors if i not in selected}
    if reserve:
        return INVESTOR_RESERVE if len(names)<INVESTOR_MIN-1 else None
    if len(names)>=INVESTOR_MIN:
        return
    # 必须先卖后买。买仇白、诗怀雅等获得牌时不能预支已经熄灭的投资人倍率。
    if buy in ON_GAIN:
        return f"这笔出售会让投资人熄灭，不能按投资人加成预估{buy}的获得收益"
    if book["round"]!=15 or buy not in book["yanFunding"]:
        return "炎队先保留三名不同投资人，避免失去获得时的额外次数"
    if shortage not in (1,2) or len(selected)!=shortage:
        return "只在核心轮差一到两金买关键干员时，考虑按差价拆投资人"
    if any(rows[i]["field"] or rows[i]["keep"] for i in selected):
        return "拆投资人优先检查整备区闲牌，保留在场和已保护的成员"


def check_sell_plan(s,book):
    intent=s.get("sellPlan") or {}
    plan=intent.get("sell")
    if plan:
        sold=sale_units(s,plan)
        buy=intent.get("buy")
        shortage=None
        if book.get("yanInvestors") and buy in book["yanFunding"]:
            # 先按同店实际标价复核。无标价时再考虑自编和远见折扣。
            cost=next((x[k] for x in s.get("store") or [] if isinstance(x,dict) and x.get("name")==buy
                       for k in ("price","cost") if type(x.get(k)) is int),None)
            if cost is None:
                price=OPS[buy].get("price") or shop.RULES["customPool"]["price"][str(s.get("custom",{}).get(buy,5))]
                cost=fee(buy,price,book["layers"].get("远见",0))
            shortage=cost-s["coins"]
        return sale_warning(book,{i for i,u in enumerate(s["roster"]) if any(u is a for a in sold)},
                            buy=buy,shortage=shortage)


def sale_values(q,weights=None):
    """估算当前使用、后备替换、对子、装备和叠层辅助的价值，批量出售再重查人数。"""
    weights=weights or {}
    rows=[]
    protect=protected_growth(q)
    yan=yan_line(q)
    supports=[]
    members=[i for i,u in enumerate(q.roster) if yan and "投资人" in member_bonds(u)]
    investor_names=Counter(q.roster[i]["name"] for i in members)
    investors=members if q.active.get("投资人",0)>=INVESTOR_MIN else []
    reserve=members if not investors and len(investor_names)==INVESTOR_MIN-1 and reserve_investors(q) else []
    # 只作为转型储备使用，不把尚未上场的成员计入实际激活人数。
    ready=[dict(u,deploy=True) for u in q.roster]
    potential=activated(counts(ready))
    guard=vision_guard(q.s)
    protect_vision=bool(guard["keep"] or guard["income"]["protect"])
    care=Counter(u["name"] for u in q.roster if "聚合" in member_bonds(u)
                 and not u.get("benchOnly") and not u.get("unavailable"))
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
        if n=="老鲤":
            lost=lee_loss(q.s["round"],q.roster,{i})
            if lost["income"]:
                note(lost["bonus"],f"卖出会少收{lost['income']}金，未来{lost['rounds']}回合折现约{lost['present']:.2f}金")
        if n=="海沫" and q.held["旅骨"] and trait_sale(u)>1 and q.s["round"]<14:
            note(min(36,(trait_sale(u)-1)*3*min(2,q.held["旅骨"])),"旅骨可利用海沫当前售价叠层")
        if q.plain[n]>=2 and not elite:
            reward=q.next_copy(n)["lineup"]["rewardOnly"]
            note(4 if reward else 18 if q.s["round"]<15 else 6,"仅三连奖励" if reward else "持有对子")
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
        if (len(care)==2 and q.limit>=2 and care[n]==1 and "聚合" in member_bonds(u)
                and not u.get("benchOnly") and not u.get("unavailable")):
            note(14 if q.danger or "风絮" in care or q.s["round"]>=14 else 6,
                 "双聚合治疗及元素回复，需同场覆盖")
        if n in ("华法琳","风絮","空弦","霍尔海雅","云迹") and q.s["round"]<14 and q.held[n]==1:
            # 只保护实际有目标的成长组件。
            if any((b in q.active or b in q.focus.need) and (b!="远见" or protect_vision)
                   for b in member_bonds(u)):
                note(9,"道中成长")
        last=n in protect and q.held[n]==1
        if last:
            note(32,protect[n])
        paired=bool(yan and n=="凛御银灰" and field and
                    any(v["name"]=="仇白" and faces(u,v.get("pos")) for v in q.field))
        required=(i in (investors or reserve) and len(investor_names)<=INVESTOR_MIN
                  and investor_names[n]==1 and q.s["round"]<15)
        if paired:
            supports.append(i)
            reasons.append("在场面向仇白，保留灵巧叠层上限")
        if required:
            reasons.append(INVESTOR_RESERVE if reserve else "保留炎队三投资人的获得加成")
        rows.append(dict(index=i,uid=u.get("uid"),name=n,elite=elite,field=field,refund=1,
                         use=round(use,1),why=reasons,
                         keep=bool(last or paired or required or u.get("keep") or u.get("fixed"))))
    return dict(rows=rows,roster=q.roster,active=q.active,layers=q.layers,round=q.s["round"],
                protectVision=protect_vision,
                danger=q.danger,protect=protect,yanInvestors=investors,yanInvestorReserve=reserve,supportsQiu=supports,
                yanFunding=yan_funding(q) if investors and q.s["round"]==15 else [])


def group_loss(book,selected):
    """每次重算整组移除后的档位，不能把两张分别可卖的牌直接相加。"""
    removed={a["index"] for a in selected}
    remaining=[u for i,u in enumerate(book["roster"]) if i not in removed]
    before=book["active"]
    after=activated(counts(remaining))
    lost=sorted(b for b,k in before.items() if stage(b,k)>stage(b,after.get(b,0)))
    impact=sum(a["use"] for a in selected)
    # 重复老鲤单独卖可能不损失收入，全部卖掉时要计一份。替换单张估值避免重复。
    lees={a["index"] for a in selected if a["name"]=="老鲤"}
    if len(lees)>1:
        def loss(ids):
            return lee_loss(book["round"],book["roster"],ids)["bonus"]
        impact+=loss(lees)-sum(loss({i}) for i in lees)
    for b in lost:
        if b=="远见" and not book.get("protectVision",True):
            # 返款无望时不再为历史层数和点亮图标加分，前排、治疗等独立价值照算。
            continue
        if b=="投资人" and book.get("yanInvestors") and book["round"]==15:
            # 终局最后一笔无获得特质的购买，不再为下轮或过去拿到的层数付费。
            continue
        impact+=tier_weight(b,after.get(b,0),book["round"],book.get("danger",False))*(20+min(30,.2*book["layers"].get(b,0)))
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
        if sale_warning(book,{a["index"] for a in sold},buy=item["name"],
                        shortage=item["cost"]-cash-reserve):
            continue
        if best and sum(a["use"] for a in sold)>=best["loss"]:
            continue
        loss,lost=group_loss(book,sold)
        if ("远见" in lost and book.get("protectVision",True)) or (best and loss>=best["loss"]):
            continue
        best=dict(sell=[dict(a) for a in sold],buy=item["name"],refund=need,
                  balance=cash+reserve+need-item["cost"],loss=loss,lost=lost,
                  gain=gain,net=round(gain-loss,1))
    if best:
        best["worth"]=best["net"]>0
    return best
