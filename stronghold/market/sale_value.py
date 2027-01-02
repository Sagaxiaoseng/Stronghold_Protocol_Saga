"""从整队逐张计算变现损失和实际可回收的资金。"""
from collections import Counter
from itertools import combinations, chain
from stronghold.strategy.operator_traits import sale_refund

from stronghold.core.board import blocker, is_healer, RULES, OPS, shop
from stronghold.strategy.operator_traits import member_bonds, estimate, own_casts, HIRES, affiliations, BONDS, trait_sale, faces, ACQUIRE
from stronghold.market.market_guards import sale_units, INVESTOR_MIN, vision_guard
from stronghold.market.lee_income import lee_loss
from stronghold.market.yan_trade import yan_line, investor_candidates, suzuran_qiu
from stronghold.strategy.ratings import counts, activated, stage, battle
from stronghold.strategy.roster_value import IBERIA_CORE, IBERIA_MEDICS, mech_healing
from stronghold.strategy.bond_goals import tier_weight
from stronghold.strategy.finishers import main_plan, CHEN, BLAZE, QIU, qiu_fallback
from stronghold.strategy.miracle import fee, market
from stronghold.strategy.reconstruction import bench_count
from stronghold.market.offer_value import value, PASS
from stronghold.strategy import victoria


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
    from stronghold.strategy.victoria import protected
    keep=protected(q) if getattr(q,"victoria",None) else {}
    from stronghold.strategy.finishers import courtyard_terminals
    keep.update(courtyard_terminals(q))
    if q.s["round"]>=11 and "维什戴尔" in keep:
        # 最后一名搭档还在整备区时，当前激活数不能反映卖掉后的损失。
        for bond,needed in (("协防干员",2),("精准",3),("聚合",3)):
            options={u["name"] for u in q.roster if not (u.get("unavailable") or u.get("benchOnly"))
                     and bond in member_bonds(u)}
            if len(options)==needed or bond=="聚合" and len(options)==2:
                for n in sorted(options):
                    keep.setdefault(n,f"保留{bond}首领阵容的不同名搭档")
        guards={u["name"] for u in q.roster if "协防干员" in member_bonds(u)
                and not (u.get("unavailable") or u.get("benchOnly")) and blocker(u)}
        if len(guards)==1:
            keep.setdefault(next(iter(guards)),"保留唯一能接敌的协防前排")
    plan=main_plan(q.routes)
    if qiu_fallback(q) and q.held[QIU] and ("炎" in q.active or q.s.get("route") in ("炎灵巧","炎")):
        keep[QIU]="没有可用火陈，保留仇白作为终端"
    for n in plan.get("finishers",[])[:1]:
        if any(u["name"]==n and not u.get("benchOnly") and not u.get("unavailable") for u in q.roster):
            keep[n]=plan["name"]+"的主输出，卖出前先复核替代人选"
    if (q.s["round"]>=14 or getattr(q,"court",None) and q.s["round"]>=12) and q.limit>=3:
        # 保护首领战调入三聚合的选择。金普风絮只算一个名字，留牌不强制上场。
        healers={u["name"] for u in q.roster if not (u.get("unavailable") or u.get("benchOnly"))
                 and "聚合" in member_bonds(u)}
        if len(healers)==3:
            for n in sorted(healers):
                keep.setdefault(n,"卖掉将失去三聚合备选阵容，先复核首领生存与输出")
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


def sale_warning(book,selected,*,buy=None,shortage=None,make_space=False,reserve=0,compare_pair=True):
    left={u["name"] for i,u in enumerate(book["roster"]) if i not in selected
          and not (u.get("benchOnly") or u.get("unavailable"))}
    for i in selected:
        if i in book.get("terminals", ()):
            return f"保留{book['roster'][i]['name']}终端本体，低阶或不可用副本不能替代"
    for n,why in book.get("protect",{}).items():
        if n not in left:
            return f"暂停出售最后一张{n}，{why}"
    if QIU in book.get("protect",{}):
        golden={i for i,u in enumerate(book["roster"]) if u["name"]==QIU and u.get("elite")
                and not (u.get("unavailable") or u.get("benchOnly"))}
        if golden and golden<=set(selected):
            return "保留最后一张金仇白，普通副本不能替代其输出"
    if any(i in selected for i in book.get("supportsQiu",())):
        return "凛御银灰正在面向仇白，保留当前叠层组合"
    # 拆对只为实际缺口。多选了几张时，若卖散牌就已足够，提醒保留对子。
    rows=book["rows"]
    for i in sorted(selected):
        card=rows[i]
        if not card.get("lowPairBonus"):
            continue
        others=[rows[j] for j in selected if j!=i]
        needs_cash=shortage is not None and shortage+reserve>sum(a["refund"] for a in others)
        needs_slot=((make_space or book.get("benchFull")) and not card["field"]
                    and not any(not a["field"] for a in others))
        if not (needs_cash or needs_slot):
            return f"无需拆{card['name']}对子筹钱或腾位，先留着等三连"
    if (compare_pair and buy and shortage is not None and 0<shortage+reserve<=2
            and any(rows[i].get("lowPairBonus") for i in selected)):
        # 人工提供的筹资名单也要和其余整备区散牌整组比较。建议可以包含金卡，自动卖牌仍限白卡。
        need=shortage+reserve
        singles=[a for a in rows if not (a["field"] or a["keep"] or a["name"]==buy
                 or a["lowPairBonus"] or sum(b["name"]==a["name"] for b in rows)>1
                 or any(book["roster"][a["index"]].get(k) for k in ("equipment","extraBond","primary","unavailable","benchOnly")))]
        loss=group_loss(book,[rows[i] for i in selected])[0]
        best=None
        for size in range(1,min(len(selected),need)+1):
            for group in combinations(singles,size):
                refund=sum(a["refund"] for a in group)
                if refund<need or any(refund-a["refund"]>=need for a in group):
                    continue
                ids={a["index"] for a in group}
                if sale_warning(book,ids,buy=buy,shortage=shortage,reserve=reserve,compare_pair=False):
                    continue
                cost,lost=group_loss(book,group)
                if not lost and cost<loss:
                    loss,best=cost,group
        if best:
            names="、".join(("金" if a["elite"] else "")+a["name"] for a in best)
            return f"保留低费对子，优先核对{names}，足够筹齐{need}金且损失更低"
    pending=book.get("yanInvestorReserve")
    investors=pending or book.get("yanInvestors")
    if not investors or not selected or not selected.intersection(investors):
        return
    names={rows[i]["name"] for i in investors if i not in selected}
    if pending:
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
        if buy in OPS:
            # 先按同店实际标价复核。无标价时再考虑自编和远见折扣。
            cost=next((x[k] for x in s.get("store") or [] if isinstance(x,dict) and x.get("name")==buy
                       for k in ("price","cost") if type(x.get(k)) is int),None)
            if cost is None:
                price=OPS[buy].get("price") or shop.RULES["customPool"]["price"][str((s.get("custom") or {}).get(buy,5))]
                cost=fee(buy,price,book["layers"].get("远见",0))
            shortage=cost-s["coins"]
        return sale_warning(book,{i for i,u in enumerate(s["roster"]) if any(u is a for a in sold)},
                            buy=buy,shortage=shortage,reserve=s.get("upgradeReserve") or 0)


def sale_values(q,weights=None):
    """估算当前使用、后备替换、对子、装备和叠层辅助的价值，批量出售再重查人数。"""
    weights=weights or {}
    rows=[]
    protect=protected_growth(q)
    from stronghold.strategy.finishers import courtyard_terminals
    terminals=set()
    for n in courtyard_terminals(q):
        live=[i for i,u in enumerate(q.roster) if u["name"]==n
              and not (u.get("unavailable") or u.get("benchOnly"))]
        def priority(i):
            unit=q.roster[i]
            return bool(unit.get("elite")),bool(unit.get("equipment")),bool(unit.get("pos"))
        best=max(map(priority,live))
        if sum(priority(i)==best for i in live)==1:
            terminals.add(max(live,key=priority))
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
        pair_bonus=0
        if q.plain[n]>=2 and not elite:
            profile=q.next_copy(n)["lineup"]
            reward=profile["rewardOnly"]
            triple=profile.get("triple",{})
            if triple.get("missing")==1 and triple["cost"]<=2:
                price=triple["cost"]
                bonus=24 if price<=1 else 18
                if n=="拜松" and yan:
                    bonus+=6
                # 只计未来三连的选择权，买入时已拿到的层数不能折算成卖牌损失。
                pair_bonus=bonus if q.s["round"]<15 else 6
                note(pair_bonus,f"低费对子，再花{price}金可三连")
            else:
                note(4 if reward else 18 if q.s["round"]<15 else 6,"仅三连奖励" if reward else "持有对子")
        if weights.get(n,0)>=60:
            note((weights[n]-50)*.36,"本轮追牌")
        phone=getattr(q,"investorPhone",None)
        if phone and phone["carrier"]==n and q.held[n]==1:
            # 名单禁买同名不代表放弃已持有的唯一电话目标。只加留牌价值，不改变售价。
            note(30,"唯一投资人，保留给通讯机定向补不同名投资人")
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
        court_keep=False
        if getattr(q,"court",None) and 4<=q.s["round"]<14:
            if n in ("空弦","华法琳"):
                same=q.held[n]-q.plain[n] if elite else q.plain[n]
                court_keep=same==1 and (n=="华法琳" or elite or q.held[n]==1)
                note(35 if court_keep else 19,"四合院保留独立叠层档或三连进度")
            if n=="阿米娅（医疗）" and q.held["华法琳"] and q.held[n]==1:
                note(26,"医兔可放大华法琳的成功触发")
        if q.victoria and not field and q.held[n]==1 and victoria.usable(u):
            # 对同一张牌估算重新调入的价值，不把“再买一张”的副本分当作本体保留分。
            # 退出损失按门槛以上的收益折算，回收金在 trade 中另计，不含已给的装备。
            support=victoria.support_value(q,n)
            if support and (len(q.field)<q.limit or any(not (a.get("keep") or a.get("fixed")) for a in q.field)):
                points,reason=support
                floor=max(0,points-PASS)*.8
                if floor>use:
                    note(floor-use,"可调入"+reason+"，不重复计算赠品")
        last=i in terminals or n in protect and (q.held[n]==1 or n==QIU and elite and q.held[n]-q.plain[n]==1)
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
        expired=bool(n=="云迹" and q.court and q.court["online"] and q.s["round"]>=13
                     and q.layers.get("奇迹",0)==0 and not field and q.held[n]==1
                     and not elite and not weights.get(n) and "维什戴尔" in protect)
        if expired:
            # 道中从未叠出永久奇迹且已有终端。只按替补战力估价，仍需核算退盟损失。
            use=min(use, .15*power+7)
            reasons.append("已过奇迹启动期，保留替补战力估值")
        rows.append(dict(index=i,uid=u.get("uid"),name=n,elite=elite,field=field,refund=sale_refund(u),
                         growthExpired=expired,
                         use=round(use,1),why=reasons,lowPairBonus=pair_bonus,
                         keep=bool(court_keep or last or paired or required or u.get("keep") or u.get("fixed"))))
    return dict(rows=rows,roster=q.roster,active=q.active,layers=q.layers,round=q.s["round"],
                protectVision=protect_vision,benchFull=bool(q.s.get("benchFull") or bench_count(q)>=RULES["maxDeck"]),
                danger=q.danger,protect=protect,terminals=sorted(terminals),yanInvestors=investors,yanInvestorReserve=reserve,supportsQiu=supports,
                yanFunding=yan_funding(q) if investors and q.s["round"]==15 else [])


def group_loss(book,selected):
    """每次重算整组移除后的档位，不能把两张分别可卖的牌直接相加。"""
    removed={a["index"] for a in selected}
    remaining=[u for i,u in enumerate(book["roster"]) if i not in removed]
    before=book["active"]
    after=activated(counts(remaining))
    lost=sorted(b for b,k in before.items() if stage(b,k)>stage(b,after.get(b,0)))
    impact=base_loss(selected)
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


def base_loss(selected):
    """卖掉同一对中的两张，也只失去一次等三连的机会。"""
    seen=set()
    loss=0
    for a in selected:
        loss+=a["use"]
        if a.get("lowPairBonus"):
            if a["name"] in seen:
                loss-=a["lowPairBonus"]
            seen.add(a["name"])
    return loss


def trade(book,item,cash,bench,*,lock=False,reserve=0):
    """只为眼前这张牌补差价或腾一个空位，不动预留资金。净分非正就保留原阵容。"""
    full=bench>=RULES["maxDeck"]
    need=max(item["cost"]-cash,int(full))
    if need<=0:
        return
    rows=[a for a in book["rows"] if not a["keep"] and a["name"]!=item["name"]]
    if need>sum(a.get("refund",1) for a in rows):
        return
    outright=value(item["score"],item["cost"]-need)
    gain=outright
    # 可直接锁整店时，变现的收益主要是早一轮上场。不能把锁住的另一张也算成买入收益。
    if lock and not item.get("merge"):
        gain*=.5
    gain=round(gain,1)
    best=None
    options=(combinations(rows,k) for k in range(1,min(need,len(rows))+1))
    for sold in chain.from_iterable(options):
        refund=sum(a.get("refund",1) for a in sold)
        if refund<need:
            continue
        if full and all(a["field"] for a in sold):
            continue
        # 多卖一张既不能增加买牌收益，也不应成为拆掉低评分干员的理由。
        if len(sold)>1 and any(refund-a.get("refund",1)>=need and
                (not full or any(b is not a and not b["field"] for b in sold)) for a in sold):
            continue
        if sale_warning(book,{a["index"] for a in sold},buy=item["name"],
                        shortage=item["cost"]-cash-reserve,make_space=full,reserve=reserve,compare_pair=False):
            continue
        if best and base_loss(sold)>=best["loss"]:
            continue
        loss,lost=group_loss(book,sold)
        if ("远见" in lost and book.get("protectVision",True)) or (best and loss>=best["loss"]):
            continue
        best=dict(sell=[dict(a) for a in sold],buy=item["name"],refund=refund,
                  balance=cash+reserve+refund-item["cost"],loss=loss,lost=lost,
                  gain=gain,net=round(gain-loss,1),netNow=round(outright-loss,1))
    if best:
        best["worth"]=best["net"]>0
    return best
